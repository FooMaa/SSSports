"""Desktop onboarding, projections, and race history."""
from datetime import date, timedelta
import queue
import sys
from threading import Thread
import tkinter as tk
from tkinter import messagebox, ttk
import webbrowser

from . import analysis_view, diary_view, storage
from .training import make_block, training_days
from .model import clock_time, forecast
from .sources import GARMIN_KEY_PAGE, SourceError, sync_garmin, sync_skater

BG = "#eef3f8"
CARD = "#ffffff"
INK = "#16283e"
MUTED = "#536980"
ACCENT = "#087d77"
NAVY = "#10253d"
LINE = "#dce6ee"
FONT = "Segoe UI"


def font(size, weight="normal"):
    return FONT, -round(size * 1.35), weight


class App:
    def __init__(self, root, profile=None):
        self.root = root
        self.data = storage.load() if profile is None else profile
        self.key = None
        self.events = queue.Queue()
        self.busy = False
        self.open_panel = "Прогноз"
        self.distance = tk.StringVar()
        self.horizon = tk.StringVar(value="7")
        self.status = tk.StringVar()
        self.chart = None
        self.comparison_race = None
        self.rink_weather = {}
        self.rink_conditions = {}
        root.title("SSSports — прогноз для конькобежцев")
        root.geometry("1140x850")
        root.minsize(960, 720)
        root.configure(background=BG)
        self.configure_styles()
        top = tk.Frame(root, bg=NAVY, padx=26, pady=14)
        top.pack(fill="x")
        tk.Label(top, text="SSSports", bg=NAVY, fg="white", font=font(21, "bold")).pack(side="left")
        tk.Label(top, text="Конькобежный спорт", bg=NAVY, fg="#afc7dc", font=font(11),
                 padx=18).pack(side="left")
        nav = tk.Frame(top, bg=NAVY)
        nav.pack(side="right")
        self.nav_buttons = {}
        for name in ("Прогноз", "Анализ", "Дневник", "Забеги", "Источники"):
            button = ttk.Button(nav, text=name, command=lambda panel=name: self.show(panel))
            button.pack(side="left", padx=3)
            self.nav_buttons[name] = button
        ttk.Label(root, textvariable=self.status, style="Status.TLabel", padding=(24, 6), wraplength=850).pack(
            side="bottom", fill="x")
        self.body = tk.Frame(root, bg=BG, padx=24, pady=14)
        self.body.pack(fill="both", expand=True)
        self.show()
        root.after(100, self.poll)
        if self.data.get("garmin_linked"):
            self.run("Проверяем подключение Garmin…", storage.read_key, self.key_loaded)

    def configure_styles(self):
        style = ttk.Style(self.root)
        style.theme_use("clam")
        style.configure(".", font=font(10), foreground=INK)
        style.configure("TButton", background="#e2ecf4", padding=(12, 6), borderwidth=0)
        style.map("TButton", background=[("active", "#cddfeb")])
        style.configure("Accent.TButton", background=ACCENT, foreground="white", padding=(16, 8))
        style.map("Accent.TButton", background=[("active", "#066864")])
        style.configure("Nav.TButton", background=NAVY, foreground="#d0dfed")
        style.map("Nav.TButton", background=[("active", "#234460")])
        style.configure("Selected.TButton", background="#234460", foreground="white")
        style.map("Selected.TButton", background=[("active", "#2c506d")])
        style.configure("TEntry", padding=8)
        style.configure("TCombobox", padding=5, fieldbackground=CARD)
        style.configure("Status.TLabel", background=BG, foreground=MUTED)
        style.configure("Treeview", background=CARD, fieldbackground=CARD, rowheight=27, borderwidth=0)
        style.configure("Treeview.Heading", font=font(10, "bold"), background="#e6eff6", padding=(6, 6), relief="flat")
        self.root.option_add("*TCombobox*Listbox.font", font(10))

    def label(self, parent, text, size=11, *, tone=INK, bold=False, bg=BG, **kwargs):
        return tk.Label(parent, text=text, fg=tone, bg=bg,
                        font=font(size, "bold" if bold else "normal"), anchor="w", **kwargs)

    def card(self, parent, **kwargs):
        return tk.Frame(parent, bg=CARD, padx=18, pady=12, **kwargs)

    def run(self, status, work, done):
        if self.busy:
            return
        self.busy = True
        self.status.set(status)

        def worker():
            try:
                self.events.put((done, work(), None))
            except (SourceError, ValueError, OSError) as exc:
                self.events.put((done, None, str(exc)))
            except Exception:
                self.events.put((done, None, "Ошибка при обработке данных. Попробуйте обновить источники."))

        Thread(target=worker, daemon=True).start()

    def poll(self):
        try:
            done, result, error = self.events.get_nowait()
        except queue.Empty:
            pass
        else:
            self.busy = False
            if error:
                self.status.set(error)
                messagebox.showerror("SSSports", error, parent=self.root)
            else:
                try:
                    done(result)
                except OSError:
                    self.status.set("Не удалось сохранить данные профиля.")
        self.root.after(100, self.poll)

    def key_loaded(self, key):
        self.key = key
        self.status.set("")
        if key and (not self.data.get("activity_import") or self.data.get("garmin_date") != date.today().isoformat()):
            self.refresh(refresh_races=False)
        elif self.open_panel in ("Источники", "Анализ"):
            self.show()
        elif self.open_panel == "Прогноз" and self.data.get("skater") and self.data.get("start_conditions"):
            analysis_view.update_weather(self, date.today())

    def show(self, panel=None):
        if panel:
            self.open_panel = panel
        for name, button in self.nav_buttons.items():
            button.configure(style="Selected.TButton" if name == self.open_panel else "Nav.TButton")
        for child in self.body.winfo_children():
            child.destroy()
        self.chart = None
        if not self.data.get("garmin_linked") and not self.data.get("demo"):
            self.onboarding("garmin")
        elif self.open_panel == "Источники":
            self.source_panel()
        elif self.open_panel == "Дневник":
            diary_view.render(self, bg=BG, card=CARD, muted=MUTED, accent=ACCENT, font=font)
        elif not self.data.get("skater"):
            self.onboarding("skater")
        elif self.open_panel == "Забеги":
            self.history()
        elif self.open_panel == "Анализ":
            self.analysis()
        else:
            self.dashboard()

    def onboarding(self, step):
        box = self.card(self.body)
        box.pack(fill="x", pady=(48, 0), padx=48)
        garmin = step == "garmin"
        self.label(box, "01  /  02" if garmin else "02  /  02", 11, tone=ACCENT, bg=CARD, bold=True).pack(fill="x")
        title = "Подключите Garmin Connect" if garmin else "Добавьте свои результаты"
        self.label(box, title, 26, bg=CARD, bold=True).pack(fill="x", pady=(12, 8))
        if garmin:
            self.garmin_form(box)
            ttk.Button(box, text="Открыть демо", command=self.demo).pack(anchor="w", pady=12)
        else:
            self.skater_form(box)

    def garmin_form(self, parent):
        self.label(parent, "Войдите на сайте Garmin, создайте Personal API Key и вставьте его сюда.",
                   bg=CARD, tone=MUTED, wraplength=700, justify="left").pack(fill="x", pady=(0, 10))
        ttk.Button(parent, text="Открыть Garmin Connect", command=lambda: webbrowser.open(GARMIN_KEY_PAGE)).pack(
            anchor="w", pady=(0, 10))
        entry = ttk.Entry(parent, show="•", font=font(10))
        entry.pack(fill="x", pady=(0, 10))
        ttk.Button(parent, text="Подключить Garmin", style="Accent.TButton",
                   command=lambda: self.connect(entry.get().strip())).pack(anchor="w")
        entry.bind("<Return>", lambda _: self.connect(entry.get().strip()))

    def connect(self, key):
        previous = self.data if key == self.key else None

        def work():
            update, errors = sync_garmin(key, date.today(), previous=previous)
            return update, errors, storage.write_key(key)

        def done(result):
            update, errors, saved = result
            settings = dict(self.data)
            if settings.get("demo"):
                settings = {}
            settings.update(update, garmin_linked=True)
            storage.save(settings)
            self.data, self.key = settings, key
            notices = ["Garmin подключён."]
            if errors:
                notices.append("Часть истории Garmin пока недоступна: " + ", ".join(errors) + ".")
            if not saved:
                notices.append("Ключ доступен до закрытия приложения: системное хранилище недоступно.")
            self.status.set(" ".join(notices))
            self.open_panel = "Прогноз"
            self.show()

        self.run("Загружаем историю Garmin за два года. Первый импорт может занять несколько минут…", work, done)

    def skater_form(self, parent, previous=""):
        self.label(parent, "Вставьте ссылку на свою страницу SpeedSkatingResults.", bg=CARD, tone=MUTED).pack(
            fill="x", pady=(0, 8))
        entry = ttk.Entry(parent, font=font(10))
        entry.insert(0, previous)
        entry.pack(fill="x", pady=(0, 10))
        ttk.Button(parent, text="Загрузить результаты", style="Accent.TButton",
                   command=lambda: self.load_skater(entry.get())).pack(anchor="w")
        entry.bind("<Return>", lambda _: self.load_skater(entry.get()))

    def load_skater(self, link):
        def done(result):
            athlete, errors = result
            self.data["skater"] = athlete
            storage.save(self.data)
            self.distance.set("")
            self.comparison_race = None
            self.rink_weather.clear()
            self.rink_conditions.clear()
            self.status.set("Загружено забегов: " + str(len(athlete["races"])) +
                            (". Только рекорды на дистанциях: " + ", ".join(errors) if errors else ""))
            self.show("Прогноз")

        self.run("Загружаем историю забегов…", lambda: sync_skater(link), done)

    def refresh(self, *, refresh_races=True):
        if self.data.get("demo"):
            self.status.set("Демо использует вымышленные данные.")
            return
        skater = self.data.get("skater", {})
        key = self.key
        previous = self.data
        if not key and not refresh_races:
            self.status.set("Для обновления Garmin подключите ключ в разделе «Источники».")
            return

        def work():
            result, notices = {}, []
            if key:
                try:
                    update, errors = sync_garmin(key, date.today(), previous=previous)
                    result.update(update)
                    notices.append("Garmin обновлён.")
                    if errors:
                        notices.append("Часть истории Garmin пока недоступна: " + ", ".join(errors) + ".")
                except SourceError as exc:
                    notices.append(str(exc))
            elif refresh_races:
                notices.append("Для обновления Garmin подключите ключ в разделе «Источники».")
            if refresh_races and skater:
                try:
                    athlete, errors = sync_skater(skater["link"])
                    failed = {int(label.split()[0]) for label in errors}
                    recovered = {row["distance"] for row in skater["races"] if row["distance"] in failed}
                    athlete["races"] = [row for row in athlete["races"] if row["distance"] not in recovered]
                    athlete["races"].extend(row for row in skater["races"] if row["distance"] in recovered)
                    result["skater"] = athlete
                    notices.append("Результаты обновлены.")
                    if errors:
                        notices.append("История недоступна на дистанциях: " + ", ".join(errors) + ".")
                except SourceError as exc:
                    notices.append(str(exc))
            return result, " ".join(notices)

        def done(update):
            result, status = update
            self.data.update(result)
            storage.save(self.data)
            self.status.set(status)
            self.show()
            if self.open_panel == "Прогноз" and self.data.get("skater") and self.data.get("start_conditions"):
                analysis_view.update_weather(self, date.today(), force=refresh_races)

        status = "Обновляем источники…"
        if key and not previous.get("garmin_coverage"):
            status = "Загружаем историю Garmin за два года. Первый импорт может занять несколько минут…"
        self.run(status, work, done)

    def source_panel(self):
        self.label(self.body, "Источники данных", 24, bold=True).pack(fill="x")
        health = self.card(self.body)
        health.pack(fill="x", pady=12)
        self.label(health, "Garmin Connect", 15, bg=CARD, bold=True).pack(fill="x")
        if self.data.get("garmin_date"):
            self.label(health, "Последняя синхронизация: " + self.data["garmin_date"],
                       10, bg=CARD, tone=MUTED).pack(fill="x", pady=(3, 10))
        if not self.data.get("demo"):
            dates = [day for day, metrics in self.data.get("daily", {}).items()
                     if any(key not in ("load", "minutes", "activities") or bool(value) for key, value in metrics.items())]
            if dates:
                first = date.fromisoformat(min(dates)).strftime("%d.%m.%Y")
                last = date.fromisoformat(max(dates)).strftime("%d.%m.%Y")
                self.label(health, f"Дни с данными Garmin: {len(dates)}  ·  {first} — {last}",
                           10, bg=CARD, tone=MUTED).pack(fill="x", pady=(0, 8))
            self.garmin_form(health)
        athlete = self.card(self.body)
        athlete.pack(fill="x", pady=(0, 12))
        self.label(athlete, "SpeedSkatingResults", 15, bg=CARD, bold=True).pack(fill="x", pady=(0, 6))
        if not self.data.get("demo"):
            self.skater_form(athlete, self.data.get("skater", {}).get("link", ""))
        else:
            self.label(athlete, "Демо использует вымышленные данные.", 10, bg=CARD, tone=MUTED).pack(fill="x")
        actions = tk.Frame(self.body, bg=BG)
        actions.pack(fill="x")
        if not self.data.get("demo"):
            ttk.Button(actions, text="Обновить данные", command=self.refresh).pack(side="left", padx=(0, 8))
        ttk.Button(actions, text="Выйти из демо" if self.data.get("demo") else "Удалить локальный профиль",
                   command=self.reset).pack(side="left")

    def reset(self):
        if self.busy:
            return
        demo = self.data.get("demo")
        if demo or messagebox.askyesno("Удалить профиль", "Удалить профиль и загруженные данные с этого компьютера?",
                                        parent=self.root):
            if not demo and not storage.delete_key():
                self.status.set("Системное хранилище недоступно. Удалите сохранённый ключ через настройки системы.")
                return
            storage.save({})
            self.key = None
            self.data = {}
            self.comparison_race = None
            self.rink_weather.clear()
            self.rink_conditions.clear()
            self.distance.set("")
            self.status.set("")
            self.show("Прогноз")

    def demo(self):
        today = date.today()
        races = [
            {"distance": distance, "seconds": seconds * (1 + (offset % 5 - 2) * 0.006),
             "date": (today - timedelta(days=offset)).isoformat(),
             "location": "Демо-каток"}
            for distance, seconds in [(500, 40.3), (1000, 80.4), (1500, 125.1), (3000, 265.8)]
            for offset in (3, 8, 15, 23, 31, 55)
        ]
        daily = {(today - timedelta(days=i)).isoformat(): {
            "hrv": 57 + (i % 7), "rhr": 47 + i % 4, "sleep": 7.3 + i % 5 / 4,
            "weight": 74.4 + (i % 3) / 5, "battery": 77 + i % 9,
            "stress": 28 + i % 11, "load": 24.0 if i % 3 else 0,
            "minutes": 50 if i % 3 else 0, "vo2": 57.1, "steps": 7400 + 80 * i,
        } for i in range(30)}
        diary = []
        for i in range(30):
            day = (today - timedelta(days=i)).isoformat()
            row = daily[day]
            row["activities"] = []
            if i % 3 == 0:
                continue
            sport = ("Лёд", "Вело", "Силовая")[i % 5 % 3]
            activity = dict(id=str(i), date=day, time="10:00", minutes=50, sport=sport,
                            name={"Лёд": "Серии", "Вело": "Станок", "Силовая": "Ноги"}[sport],
                            hr=135 + i % 17, peak=172, resting=48, maximum=192, zones=[8, 15, 17, 7, 3])
            row["activities"].append(activity)
            if sport == "Лёд":
                block = make_block("Круги", 5, meters="400", times="35 34,8 34 33,9 33,5")
            elif sport == "Вело":
                block = make_block("Ускорения", 6, times="40", watts="320", rest="90")
            else:
                block = make_block("Упражнение", 4, exercise="Приседания", reps="6", kg="80")
            diary.append(dict(id=f"demo-{i}", date=day, time="10:00", minutes=50, sport=sport,
                              blocks=[block], link=str(i), rpe=6))
        self.data = {"demo": True, "daily": daily, "diary": diary,
                     "skater": {"name": "Демо-спортсмен", "races": races}}
        self.status.set("Демо · вымышленные Garmin-данные и результаты")
        self.show("Прогноз")

    def header(self, parent, history=False, analysis=False):
        user = self.data["skater"]
        title = "История забегов" if history else "Анализ готовности" if analysis else "Прогноз результата"
        header = tk.Frame(parent, bg=BG)
        header.pack(fill="x", pady=(0, 12))
        left = tk.Frame(header, bg=BG)
        left.pack(side="left")
        self.label(left, title, 25, bold=True).pack(fill="x")
        self.label(left, user["name"], 11, tone=MUTED).pack(fill="x", pady=(2, 0))
        choices = tk.Frame(header, bg=BG)
        choices.pack(side="right", anchor="s")
        distances = [str(d) for d in sorted({race["distance"] for race in user["races"]})]
        if self.distance.get() not in distances:
            self.distance.set(distances[0])
        if not history:
            if not analysis:
                ttk.Button(choices, text="Обновить", command=self.refresh).pack(side="right", padx=(10, 0))
            self.label(choices, "Дней до старта", 10, tone=MUTED).pack(side="left", padx=(0, 4))
            box = ttk.Combobox(choices, state="readonly", values=list(range(8)), width=3,
                               textvariable=self.horizon, font=font(10))
            box.pack(side="left", padx=(0, 12))
            box.bind("<<ComboboxSelected>>", lambda _: self.show())
        self.label(choices, "Дистанция, м", 10, tone=MUTED).pack(side="left", padx=(0, 4))
        dist = ttk.Combobox(choices, state="readonly", values=distances, width=6,
                            textvariable=self.distance, font=font(10))
        dist.pack(side="left")

        def distance_changed(_):
            self.show()
            if self.open_panel == "Прогноз" and self.data.get("start_conditions"):
                analysis_view.update_weather(self, date.today())

        dist.bind("<<ComboboxSelected>>", distance_changed)

    def race_forecast(self, today):
        return forecast(self.data["skater"]["races"], int(self.distance.get()), training_days(self.data),
                        today, int(self.horizon.get()))

    def save_start_conditions(self):
        try:
            storage.save(self.data)
        except OSError:
            self.status.set("Не удалось сохранить параметры катка.")

    def analysis(self):
        self.header(self.body, analysis=True)
        today = date.today()
        analysis_view.render(self, today, self.race_forecast(today),
                             bg=BG, card=CARD, muted=MUTED, accent=ACCENT, font=font)

    def dashboard(self):
        self.header(self.body)
        today = date.today()
        daily = training_days(self.data)
        result = analysis_view.with_environment(self, today, self.race_forecast(today))

        if not result:
            box = self.card(self.body)
            box.pack(fill="x")
            self.label(box, "Нет забегов на этой дистанции за последние 120 дней.",
                       15, bg=CARD, bold=True).pack(fill="x")
            ttk.Button(box, text="Открыть историю", command=lambda: self.show("Забеги")).pack(anchor="w", pady=(10, 0))
            return

        _, rink, _, _, _, _ = analysis_view.scenario(self, today)
        if rink:
            row = tk.Frame(self.body, bg=BG)
            row.pack(fill="x", pady=(0, 7))
            factors, _, _ = analysis_view.environment(self, today, result.baseline, result.points[-1].day)
            known = [value for value in factors.values() if value is not None]
            weather = (f" · поправка условий {analysis_view.format_delta(sum(known))}" if known
                       else " · поправка условий пока недоступна")
            self.label(row, "Каток: " + rink + weather, 10, tone=MUTED).pack(side="left")
            ttk.Button(row, text="Условия и причины", command=lambda: self.show("Анализ")).pack(side="right")
        first, last = result.points[0], result.points[-1]
        highlights = tk.Frame(self.body, bg=BG)
        highlights.pack(fill="x", pady=(0, 10))
        for column, (caption, point) in enumerate((
            ("Сегодня", first),
            ("Старт · " + last.day.strftime("%d.%m"), last),
        )):
            tile = self.card(highlights)
            tile.grid(row=0, column=column, sticky="ew", padx=(0, 8))
            highlights.grid_columnconfigure(column, weight=1, uniform="stats")
            self.label(tile, caption, 10, tone=MUTED, bg=CARD).pack(fill="x")
            self.label(tile, clock_time(point.time), 27, tone=ACCENT, bg=CARD, bold=True).pack(fill="x")
            low, high = clock_time(point.time - point.margin), clock_time(point.time + point.margin)
            self.label(tile, f"Диапазон {low}–{high}", 10, tone=MUTED, bg=CARD).pack(fill="x")
        tile = self.card(highlights)
        tile.grid(row=0, column=2, sticky="nsew")
        highlights.grid_columnconfigure(2, weight=1, uniform="stats")
        self.label(tile, "Нагрузка сегодня", 10, tone=MUTED, bg=CARD).pack(fill="x")
        self.label(tile, first.intensity.name, 22, bg=CARD, bold=True).pack(fill="x", pady=(3, 0))
        self.label(tile, f"Дат забегов: {result.race_count}  ·  Сигналов восстановления: {result.signals}",
                   9, tone=MUTED, bg=CARD, wraplength=230, justify="left").pack(fill="x")

        self.metrics(daily, today)
        footer = tk.Frame(self.body, bg=BG)
        footer.pack(side="bottom", fill="x", pady=(6, 0))
        if len(result.alternatives) > 1:
            options = "  ·  ".join(f"{option.name}: {clock_time(seconds)}" for option, seconds in result.alternatives)
            self.label(footer, "Время старта при смене нагрузки сегодня   " + options, 9,
                       bg=BG, wraplength=875, justify="left").pack(fill="x")
        self.label(footer, "Сценарная оценка. Поправки Garmin пока не откалиброваны на ваших стартах.",
                   9, tone=MUTED).pack(fill="x")
        if result.reasons:
            self.label(footer, " · ".join(result.reasons), 9, tone=MUTED, wraplength=875,
                       justify="left").pack(fill="x")

        middle = tk.Frame(self.body, bg=BG)
        middle.pack(fill="both", expand=True)
        plan = self.card(middle)
        plan.pack(side="right", fill="y")
        graph = self.card(middle)
        graph.pack(side="left", fill="both", expand=True, padx=(0, 10))
        self.label(graph, "Оценка времени по дням", 15, bold=True, bg=CARD).pack(fill="x")
        self.label(graph, "Цветная полоса показывает ориентировочный диапазон.", 10, tone=MUTED,
                   bg=CARD).pack(fill="x", pady=(1, 0))
        note = tk.StringVar(value="Наведите на точку, чтобы увидеть время и нагрузку.")
        ttk.Label(graph, textvariable=note, background=CARD, foreground=MUTED, wraplength=490).pack(
            side="bottom", fill="x", pady=(2, 0))
        self.chart = tk.Canvas(graph, bg=CARD, highlightthickness=0, height=140)
        self.chart.pack(fill="both", expand=True, pady=(6, 0))
        self.chart.bind("<Configure>", lambda _: self.draw_chart(result.points))
        self.chart.bind("<Motion>", lambda event: self.chart_status(event, result.points, note))
        self.chart.bind("<Leave>", lambda _: note.set("Наведите на точку, чтобы увидеть время и нагрузку."))

        self.label(plan, "План к старту", 15, bold=True, bg=CARD).pack(fill="x")
        for point in result.points:
            row = tk.Frame(plan, bg=CARD)
            row.pack(fill="x")
            self.label(row, point.day.strftime("%d.%m"), 9, tone=MUTED, bg=CARD, width=7, pady=0).pack(side="left")
            self.label(row, point.intensity.name, 9, bg=CARD, width=15, pady=0,
                       bold=point is first or point is last).pack(side="left")
            self.label(row, clock_time(point.time), 9, bg=CARD, tone=ACCENT, pady=0).pack(side="right")
        if len(result.alternatives) <= 1:
            self.label(plan, first.intensity.detail, 9, tone=MUTED, bg=CARD, wraplength=240,
                       justify="left").pack(fill="x", pady=(8, 0))

    def metrics(self, daily, today):
        descriptions = (
            ("sleep", "Сон", " ч", 1, 2), ("hrv", "ВСР", " мс", 0, 2), ("rhr", "Пульс", " уд/мин", 0, 2),
            ("minutes", "Тренировки", " мин", 0, 1), ("weight", "Вес", " кг", 1, 30),
            ("battery", "Body Battery", "", 0, 2), ("stress", "Стресс", "", 0, 2), ("vo2", "VO₂ max", "", 1, 30),
        )
        bar = self.card(self.body)
        bar.pack(side="bottom", fill="x", pady=(6, 0))
        for column, (key, title, unit, decimals, period) in enumerate(descriptions):
            reading = None
            for offset in range(period):
                day = today - timedelta(days=offset)
                reading = daily.get(day.isoformat(), {}).get(key)
                if reading is not None:
                    break
            block = tk.Frame(bar, bg=CARD)
            block.grid(column=column, row=0, sticky="w")
            bar.grid_columnconfigure(column, weight=1)
            self.label(block, title, 9, tone=MUTED, bg=CARD).pack(fill="x")
            metric = f"{reading:.{decimals}f}".replace(".", ",") + unit if reading is not None else "—"
            suffix = f" · {day:%d.%m}" if reading is not None and day != today else ""
            self.label(block, metric + suffix, 9, bg=CARD, bold=True).pack(fill="x")

    def position(self, count):
        width = self.chart.winfo_width()
        return [72 + (width - 100) * (i / (count - 1) if count > 1 else 0.5) for i in range(count)]

    def draw_chart(self, points):
        canvas = self.chart
        canvas.delete("all")
        width, height = canvas.winfo_width(), canvas.winfo_height()
        if width < 130 or height < 75:
            return
        left, right, top, bottom = 72, width - 28, 12, height - 31
        lo = min(point.time - point.margin for point in points)
        hi = max(point.time + point.margin for point in points)
        xs = self.position(len(points))

        def y(seconds):
            return bottom - (seconds - lo) / (hi - lo) * (bottom - top)

        for fraction in (0, 0.25, 0.5, 0.75, 1):
            value = lo + (hi - lo) * fraction
            canvas.create_line(left, y(value), right, y(value), fill=LINE)
            canvas.create_text(left - 9, y(value), anchor="e", text=clock_time(value), fill=MUTED, font=font(9))
        if len(points) > 1:
            upper = [(x, y(p.time + p.margin)) for x, p in zip(xs, points)]
            lower = [(x, y(p.time - p.margin)) for x, p in reversed(list(zip(xs, points)))]
            canvas.create_polygon(upper + lower, fill="#d9f0ed", outline="")
            canvas.create_line([(x, y(p.time)) for x, p in zip(xs, points)], fill=ACCENT, width=3)
        else:
            point = points[0]
            canvas.create_rectangle(xs[0] - 13, y(hi), xs[0] + 13, y(lo), fill="#d9f0ed", outline="")
        for index, (x, point) in enumerate(zip(xs, points)):
            v = y(point.time)
            canvas.create_oval(x - 4, v - 4, x + 4, v + 4, fill=ACCENT, outline=CARD, width=1)
            if len(xs) <= 5 or width >= 480 or index in (0, len(points) - 1) or index % 2 == 0:
                canvas.create_text(x, bottom + 16, text=point.day.strftime("%d.%m"), fill=MUTED, font=font(9))

    def chart_status(self, event, points, note):
        xs = self.position(len(points))
        index = min(range(len(points)), key=lambda i: abs(xs[i] - event.x))
        point = points[index]
        note.set(f"{point.day:%d.%m}  ·  {clock_time(point.time)}  ·  {point.intensity.detail}")

    def history(self):
        self.header(self.body, history=True)
        box = self.card(self.body)
        box.pack(fill="both", expand=True)
        races = [row for row in self.data["skater"]["races"] if row["distance"] == int(self.distance.get())]
        races.sort(key=lambda row: row["date"], reverse=True)
        best = min(race["seconds"] for race in races)
        self.label(box, "Лучшее время  " + clock_time(best, 2), 14, bold=True, bg=CARD).pack(fill="x", pady=(0, 8))
        table = ttk.Treeview(box, show="headings", columns=("date", "time", "track"))
        scroll = ttk.Scrollbar(box, orient="vertical", command=table.yview)
        table.configure(yscrollcommand=scroll.set)
        for key, title, width in (("date", "Дата", 140), ("time", "Результат", 140), ("track", "Каток", 420)):
            table.heading(key, text=title, anchor="w")
            table.column(key, width=width, stretch=key == "track")
        for race in races:
            day = date.fromisoformat(race["date"])
            table.insert("", "end", values=(day.strftime("%d.%m.%Y"), clock_time(race["seconds"], 2), race["location"]))
        table.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")


def main():
    root = tk.Tk()
    if sys.argv[1:] == ["--smoke-test"]:
        app = App(root, profile={})
        try:
            root.update()
            app.demo()
            root.update()
            app.draw_chart(forecast(app.data["skater"]["races"], 500, app.data["daily"], date.today(), 7).points)
            if not app.chart.find_all():
                raise RuntimeError("The forecast chart did not render.")
            app.show("Дневник")
            root.update()
            editor = diary_view.Editor(app, {}, {}, CARD, MUTED, font)
            editor.fields["minutes"].var.set("40")
            editor.values["count"].var.set("3")
            editor.values["times"].var.set("34,5 34 33,9")
            editor.save()
            root.update()
            if app.data["diary"][-1]["blocks"][0]["count"] != 3:
                raise RuntimeError("The training diary did not save laps.")
            app.show("Забеги")
            root.update()
            app.show("Анализ")
            root.update()
            app.show("Источники")
            root.update()
        finally:
            root.destroy()
        return
    App(root)
    root.mainloop()
