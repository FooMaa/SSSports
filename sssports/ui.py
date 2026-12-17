"""Desktop onboarding, projections, and race history."""
from datetime import date, timedelta
import queue
import sys
from threading import Thread
import tkinter as tk
from tkinter import messagebox, ttk
import webbrowser

from . import analysis_view, diary_view, storage
from .training import combine, imported_activities, make_block, training_days
from .model import clock_time, forecast
from .venues import race_kind, target_kind
from .sources import (GARMIN_HISTORY_DAYS, GARMIN_KEY_PAGE, ZONES, SourceError, garmin_overview,
                      sync_local_garmin, sync_skater)

from .theme import (ACCENT, BG, BLUE, CARD, INK, INTENSITIES, LINE, METRICS, MUTED, NAVY, banner, configure,
                    choice, font, logo, scroll_columns, scroll_page, selection_detail, skating_art)


class App:
    def __init__(self, root, profile=None):
        self.root = root
        self.data = storage.load() if profile is None else profile
        self.key = None
        self.key_saved = False
        self.garmin_error = ""
        self.pending_refresh = None
        self.pending_weather = False
        self.analysis_section = "Разница в секундах"
        self.remember_key = tk.BooleanVar(value=self.data.get("remember_key", True))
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
        width = min(1410, root.winfo_screenwidth() - 70)
        height = min(980, root.winfo_screenheight() - 100)
        root.geometry(f"{width}x{height}")
        root.minsize(960, 650)
        root.configure(background=BG)
        configure(root)
        top = tk.Frame(root, bg=NAVY, padx=24, pady=10)
        top.pack(fill="x")
        logo(top)
        tk.Label(top, text="SSSports", bg=NAVY, fg="white", font=font(21, "bold")).pack(side="left")
        nav = tk.Frame(top, bg=NAVY)
        nav.pack(side="right")
        self.nav_buttons = {}
        for name in ("Прогноз", "Анализ", "Дневник", "Забеги", "Источники"):
            button = ttk.Button(nav, text=name, width=0, command=lambda panel=name: self.show(panel))
            button.pack(side="left", padx=3)
            self.nav_buttons[name] = button
        footer = tk.Frame(root, bg=BG, padx=24, pady=5)
        footer.pack(side="bottom", fill="x")
        self.garmin_button = ttk.Button(footer, text="Обновить Garmin", command=lambda: self.refresh(refresh_races=False))
        status = ttk.Label(footer, textvariable=self.status, style="Status.TLabel", padding=(0, 4))
        self.status_label = status
        status.pack(side="left", fill="x", expand=True)
        status.bind("<Configure>", lambda e: status.configure(wraplength=max(400, e.width - 55)))
        self.container = tk.Frame(root, bg=BG, padx=24, pady=14)
        self.container.pack(fill="both", expand=True)
        self.body = None
        self._pages = {}
        self._page_state = None
        self._training = None
        self.show()
        root.after(100, self.poll)
        if self.data.get("garmin_linked") and self.remember_key.get():
            self.run("Проверяем подключение Garmin…", storage.read_key, self.key_loaded)
        elif self.data.get("garmin_linked"):
            self.status.set("Введите ключ в «Источниках», чтобы обновить Garmin.")
            self.update_rinks()

    def label(self, parent, text, size=11, *, tone=INK, bold=False, bg=BG, padx=1, pady=1, **kwargs):
        return ttk.Label(parent, text=text, foreground=tone, background=bg, padding=(padx, pady),
                         font=font(size, "bold" if bold else "normal"), anchor="w", **kwargs)

    def card(self, parent, **kwargs):
        return tk.Frame(parent, bg=CARD, padx=18, pady=14, highlightthickness=1, highlightbackground=LINE, **kwargs)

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
        if not self.busy and self.pending_refresh:
            options, self.pending_refresh = self.pending_refresh, None
            self.refresh(**options)
        if not self.busy and self.pending_weather:
            self.pending_weather = False
            if self.open_panel in ("Прогноз", "Анализ") and self.data.get("skater"):
                analysis_view.update_weather(self, date.today())
        self.root.after(100, self.poll)

    def key_loaded(self, key):
        self.key = key
        self.key_saved = bool(key)
        self.status.set("" if key else "Сохранённый ключ Garmin недоступен. Проверьте раздел «Источники».")
        if key and (not self.data.get("garmin_report") or self.data.get("garmin_date") != date.today().isoformat()):
            self.refresh(refresh_races=False)
        elif self.open_panel in ("Источники", "Анализ"):
            self.show()
        else:
            self.update_rinks()

    def update_rinks(self, *, force=False):
        if not self.data.get("skater") or self.busy:
            return
        if self.open_panel == "Прогноз" and self.data.get("start_conditions"):
            analysis_view.update_weather(self, date.today(), force=force)
        elif self.open_panel != "Анализ":
            analysis_view.update_catalog(self, date.today())

    def training_snapshot(self):
        # Sync and diary edits replace these collections. The forecast, report
        # and journal can share their derived values until either is replaced.
        daily, notes = self.data.get("daily"), self.data.get("diary")
        if self._training is None or self._training[0] is not daily or self._training[1] is not notes:
            imports = imported_activities(self.data)
            sessions = combine(imports, notes or [])
            self._training = daily, notes, (imports, sessions, training_days(self.data, sessions=sessions))
        return self._training[2]

    def _view_state(self):
        return (date.today(), id(self.data), id(self.data.get("skater")), self.data.get("demo"),
                id(self.data.get("daily")), id(self.data.get("diary")),
                self.distance.get(), self.horizon.get(), self.data.get("garmin_linked"))

    def discard_hidden_pages(self):
        for body, _, _ in self._pages.values():
            body.destroy()
        self._pages.clear()

    def show(self, panel=None):
        # Only navigation can reuse a page. An explicit refresh (show without
        # a panel) rebuilds the view after changes to results, weather or filters.
        navigate = panel is not None and self._page_state == self._view_state() and bool(self.data.get("skater"))
        if not navigate:
            self.discard_hidden_pages()
        if self.body is not None:
            if navigate and self.open_panel != "Источники":
                if self.open_panel == panel:
                    return
                self.body.pack_forget()
                self._pages[self.open_panel] = self.body, self.page, self.chart
            else:
                self.body.destroy()
        if panel:
            self.open_panel = panel
        if self.data.get("garmin_linked") and not self.data.get("demo"):
            self.garmin_button.pack(side="right", padx=(8, 0), before=self.status_label)
        else:
            self.garmin_button.pack_forget()
        for name, button in self.nav_buttons.items():
            button.configure(style="Selected.TButton" if name == self.open_panel else "Nav.TButton")
        if self.open_panel in self._pages:
            self.body, self.page, self.chart = self._pages.pop(self.open_panel)
            self.body.pack(fill="both", expand=True)
            if self.open_panel == "Анализ":
                analysis_view.update_weather(self, date.today())
            return
        self.body = tk.Frame(self.container, bg=BG)
        self.body.pack(fill="both", expand=True)
        self.chart = None
        self.page = self.body
        if self.open_panel in ("Прогноз", "Источники"):
            self.page = scroll_page(self.body, expand=self.open_panel == "Прогноз")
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
        self._page_state = self._view_state()
        if not self.data:
            self._training = None

    def onboarding(self, step):
        frame = tk.Frame(self.page, bg=CARD)
        frame.pack(fill="x", pady=(20, 0), padx=24)
        art = tk.Canvas(frame, width=290, bg="#112e55", highlightthickness=0)
        art.pack(side="left", fill="y")
        art.create_text(24, 38, anchor="w", text="SSSports", fill="white", font=font(21, "bold"))
        art.create_text(24, 86, anchor="w", text="Прогноз времени и анализ тренировок", width=250,
                        fill="#bad4ed", font=font(11))
        skating_art(art, 280, 305, 1.15)
        box = self.card(frame)
        box.pack(fill="both", expand=True)
        garmin = step == "garmin"
        self.label(box, "01  /  02" if garmin else "02  /  02", 11, tone=ACCENT, bg=CARD, bold=True).pack(fill="x")
        title = "Подключите Garmin Connect" if garmin else "Добавьте свои результаты"
        self.label(box, title, 21, bg=CARD, bold=True, wraplength=490, justify="left").pack(fill="x", pady=(12, 8))
        if garmin:
            self.garmin_form(box)
            ttk.Button(box, text="Открыть демо", command=self.demo).pack(anchor="w", pady=12)
        else:
            self.skater_form(box)

    def copy_key(self):
        if not self.key:
            self.status.set("Сначала подключите Garmin.")
            return
        try:
            self.root.clipboard_clear()
            self.root.clipboard_append(self.key)
        except tk.TclError:
            self.status.set("Не удалось скопировать ключ. Буфер обмена недоступен.")
            return
        self.status.set("Ключ Garmin скопирован. Через 30 секунд приложение очистит его из буфера обмена.")
        if getattr(self, "clipboard_timer", None):
            self.root.after_cancel(self.clipboard_timer)
        key = self.key

        def clear():
            self.clipboard_timer = None
            try:
                if self.root.clipboard_get() == key:
                    self.root.clipboard_clear()
                    self.status.set("Ключ Garmin удалён из буфера обмена.")
            except tk.TclError:
                pass

        self.clipboard_timer = self.root.after(30000, clear)

    def toggle_key(self):
        if not self.key:
            return
        remember = self.remember_key.get()
        if self.busy:
            self.remember_key.set(self.key_saved)
            self.status.set("Дождитесь окончания загрузки, чтобы изменить хранение ключа.")
            return
        ok = storage.write_key(self.key) if remember else storage.delete_key()
        if not ok:
            self.remember_key.set(self.key_saved)
            self.status.set("Не удалось изменить хранение ключа. Проверьте системное хранилище.")
            return
        self.key_saved = remember
        self.data["remember_key"] = remember
        storage.save(self.data)
        self.status.set("Ключ сохранён." if remember else "Сохранённый ключ удалён. До выхода он доступен в приложении.")

    def key_controls(self, parent):
        tools = tk.Frame(parent, bg=CARD)
        tools.pack(fill="x", pady=(6, 12))
        hint = self.label(tools, "", 9, bg=CARD, tone=MUTED, wraplength=410, justify="left")

        def describe_storage():
            if self.key_saved:
                text = "Ключ сохранён в системном хранилище."
            elif self.remember_key.get():
                text = ("Сохранённый ключ пока недоступен." if self.data.get("garmin_linked")
                        else "Ключ сохранится в системном хранилище.")
            else:
                text = "Ключ останется в памяти до выхода из приложения."
            hint.configure(text=text)

        def change():
            self.toggle_key()
            describe_storage()

        switch = ttk.Checkbutton(tools, text="Запомнить ключ на этом компьютере", variable=self.remember_key,
                                 command=change, style="Switch.TCheckbutton", cursor="hand2", takefocus=True)
        switch.grid(row=0, column=0, sticky="w")
        hint.grid(row=1, column=0, sticky="w", columnspan=2, padx=(65, 0))
        describe_storage()
        if self.key:
            ttk.Button(tools, text="Скопировать ключ", command=self.copy_key).grid(
                row=0, column=1, sticky="w", padx=20)

    def garmin_form(self, parent):
        prompt = ("Ключ уже подключён. Для замены вставьте новый Personal API Key."
                  if self.key else "Войдите на сайте Garmin, создайте Personal API Key и вставьте его сюда.")
        self.label(parent, prompt,
                   bg=CARD, tone=MUTED, wraplength=490, justify="left").pack(fill="x", pady=(0, 10))
        ttk.Button(parent, text="Открыть Garmin Connect", command=lambda: webbrowser.open(GARMIN_KEY_PAGE)).pack(
            anchor="w", pady=(0, 10))
        if not self.data.get("garmin_linked"):
            self.key_controls(parent)
        entry = ttk.Entry(parent, show="•", font=font(10), exportselection=False)
        entry.pack(fill="x", pady=(0, 10))
        ttk.Button(parent, text="Заменить ключ" if self.key else "Подключить Garmin", style="Accent.TButton",
                   command=lambda: self.connect(entry.get().strip())).pack(anchor="w")
        entry.bind("<Return>", lambda _: self.connect(entry.get().strip()))

    def connect(self, key):
        previous = self.data if key == self.key else None
        first_connection = not self.data.get("garmin_linked")
        remember = self.remember_key.get()

        def work():
            try:
                update, errors = sync_local_garmin(key, date.today(), previous=previous, remember=remember)
            except SourceError as exc:
                # Keep the first key for a retry during an outage. A replacement
                # must authenticate before it can supersede an existing key.
                if not first_connection or exc.status not in (429, 500, 502, 503, 504) or (remember and storage.read_key()):
                    raise
                return {}, [], remember and storage.write_key(key), str(exc)
            return update, errors, remember and storage.write_key(key), ""

        def done(result):
            update, errors, saved, self.garmin_error = result
            settings = dict(self.data)
            if settings.get("demo"):
                settings = {}
            settings.update(update, garmin_linked=True, remember_key=saved)
            self.remember_key.set(saved)
            storage.save(settings)
            self.data, self.key, self.key_saved = settings, key, saved
            notices = [self.garmin_error or "Garmin подключён."]
            if errors:
                notices.append("Часть истории Garmin пока недоступна: " + ", ".join(errors) + ".")
            if not remember:
                notices.append("Ключ доступен до закрытия приложения.")
            elif not saved:
                notices.append("Ключ доступен до закрытия приложения: системное хранилище недоступно.")
            self.status.set(" ".join(notices))
            self.open_panel = "Источники" if self.garmin_error else "Прогноз"
            self.show()

        self.run("Загружаем историю Garmin за два года. Первый импорт может занять несколько минут…", work, done)

    def skater_form(self, parent, previous=""):
        self.label(parent, "Вставьте ссылку на свою страницу SpeedSkatingResults.", bg=CARD, tone=MUTED, wraplength=480, justify="left").pack(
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
            self.update_rinks()

        self.run("Загружаем историю забегов…", lambda: sync_skater(link), done)

    def refresh(self, *, refresh_races=True, full=False):
        if self.data.get("demo"):
            self.status.set("Демо использует вымышленные данные.")
            return
        if self.busy:
            queued = self.pending_refresh or {}
            self.pending_refresh = {"refresh_races": refresh_races or queued.get("refresh_races", False),
                                    "full": full or queued.get("full", False)}
            self.status.set("Обновление Garmin начнётся после текущей операции.")
            return
        skater = self.data.get("skater", {})
        current_key = self.key
        remember = self.remember_key.get()
        previous = self.data

        def work():
            result, notices = {}, []
            key = current_key or (storage.read_key() if remember else None)
            error = ""
            if key:
                try:
                    update, errors = sync_local_garmin(key, date.today(), previous=previous, full=full, remember=remember)
                    result.update(update)
                    pages = update["garmin_report"]["Тренировки"]["pages"]
                    notices.append(f"Garmin · страниц тренировок с данными — {pages}.")
                    if errors:
                        notices.append("История загружена частично. Подробнее в «Источниках».")
                    else:
                        notices.append("Все разделы обновлены.")
                except SourceError as exc:
                    error = str(exc)
            else:
                error = "Ключ Garmin недоступен. Проверьте подключение в разделе «Источники»."
            if error:
                notices.append(error)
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
            return result, " ".join(notices), key, error

        def done(update):
            result, status, key, self.garmin_error = update
            if key and not current_key:
                self.key, self.key_saved = key, True
            if result:
                self.data.update(result)
                storage.save(self.data)
            self.status.set(status)
            if result or self.open_panel == "Источники":
                self.show()
            self.update_rinks(force=refresh_races)

        status = "Обновляем Garmin и забеги…" if refresh_races else "Обновляем все разделы Garmin…"
        if full or not previous.get("garmin_coverage"):
            status = "Загружаем историю Garmin за два года. Первый импорт может занять несколько минут…"
        self.run(status, work, done)

    def garmin_report(self, parent):
        report = self.data.get("garmin_report", {})
        grid = tk.Frame(parent, bg=CARD)
        grid.pack(fill="x")
        rows = [("Раздел", "Дни истории", "Найдено", "Последняя запись", "Загрузка")]
        for name, covered, count, last in garmin_overview(self.data, date.today()):
            info = report.get(name, {})
            found = f"{count} зан." if name == "Тренировки" else f"{count} дн."
            status = "Нет отчёта" if not info else info.get("error") or f'{info["days"]} дн.'
            if name == "Тренировки" and info and not info.get("error"):
                status += f' · {info.get("pages", 0)} стр.'
            rows.append((name, f"{covered} / {GARMIN_HISTORY_DAYS}", found,
                         date.fromisoformat(last).strftime("%d.%m.%Y") if last else "—", status))
        zones = report.get(ZONES, {})
        rows.append((ZONES, "—", str(zones.get("count", "—")), "—",
                     zones.get("error") or ("Обновлены" if zones else "Нет отчёта")))
        for i, row in enumerate(rows):
            tint = "#e4edf8" if i == 0 else "#f3f7fc" if i % 2 == 0 else CARD
            for j, text in enumerate(row):
                grid.grid_columnconfigure(j, weight=1, uniform="stats")
                failed = j == 4 and report.get(row[0], {}).get("error")
                self.label(grid, text, 9, bg=tint, tone="#aa4426" if failed else INK, bold=i == 0,
                           wraplength=150, justify="left", padx=6, pady=5).grid(row=i, column=j, sticky="nsew")
        self.label(parent, "Дни истории показывают проверенные даты, даже если в них нет измерений. "
                   "Последняя колонка относится к последней загрузке. При ошибке прежние записи сохраняются.",
                   9, bg=CARD, tone=MUTED, wraplength=820, justify="left").pack(fill="x", pady=(6, 14))

    def source_panel(self):
        self.label(self.page, "Источники данных", 24, bold=True).pack(fill="x")
        health = self.card(self.page)
        health.pack(fill="x", pady=12)
        self.label(health, "Garmin Connect", 15, bg=CARD, bold=True).pack(fill="x")
        if self.data.get("garmin_date"):
            stamp = self.data.get("garmin_updated", self.data["garmin_date"]).replace("T", " ")
            self.label(health, "Последняя загрузка данных · " + stamp,
                       10, bg=CARD, tone=MUTED).pack(fill="x", pady=(3, 10))
        if not self.data.get("demo"):
            self.key_controls(health)
            if self.garmin_error:
                self.label(health, self.garmin_error, 10, tone="#aa4426", bg=CARD,
                           wraplength=825, justify="left").pack(fill="x", pady=6)
            actions = tk.Frame(health, bg=CARD)
            actions.pack(fill="x", pady=(10, 12))
            ttk.Button(actions, text="Обновить последние дни", style="Accent.TButton",
                       command=lambda: self.refresh(refresh_races=False)).pack(side="left")
            ttk.Button(actions, text="Перезагрузить два года",
                       command=lambda: self.refresh(refresh_races=False, full=True)).pack(side="left", padx=8)
            self.garmin_report(health)
            self.garmin_form(health)
        athlete = self.card(self.page)
        athlete.pack(fill="x", pady=(0, 12))
        self.label(athlete, "SpeedSkatingResults", 15, bg=CARD, bold=True).pack(fill="x", pady=(0, 6))
        if not self.data.get("demo"):
            self.skater_form(athlete, self.data.get("skater", {}).get("link", ""))
        else:
            self.label(athlete, "Демо использует вымышленные данные.", 10, bg=CARD, tone=MUTED).pack(fill="x")
        actions = tk.Frame(self.page, bg=BG)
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
            self.key_saved = False
            self.remember_key.set(True)
            self.garmin_error = ""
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
             "location": "Демо-каток", "kind": "Крытый"}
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
        header.columnconfigure(0, weight=1)
        left.grid(row=0, column=0, sticky="w")
        self.label(left, title, 22, bold=True).pack(fill="x")
        self.label(left, user["name"], 10, tone=MUTED, wraplength=340, justify="left").pack(fill="x", pady=(2, 0))
        choices = tk.Frame(header, bg=BG)
        choices.grid(row=0, column=1, sticky="se")

        def fit(event):
            stacked = event.width < left.winfo_reqwidth() + choices.winfo_reqwidth() + 10
            if int(choices.grid_info()["row"]) != int(stacked):
                choices.grid_configure(row=int(stacked), column=0 if stacked else 1,
                                       sticky="w" if stacked else "se", pady=(5 if stacked else 0, 0))

        header.bind("<Configure>", fit)
        distances = [str(d) for d in sorted({race["distance"] for race in user["races"]})]
        if self.distance.get() not in distances:
            self.distance.set(distances[0])
        if not history:
            if not analysis:
                ttk.Button(choices, text="Обновить", command=self.refresh).pack(side="right", padx=(10, 0))
            self.label(choices, "Дней до старта", 10, tone=MUTED).pack(side="left", padx=(0, 4))
            box = choice(choices, "Violet", state="readonly", values=list(range(8)), width=2,
                         textvariable=self.horizon, justify="center", font=font(10, "bold"))
            box.pack(side="left", padx=(0, 12))
            box.bind("<<ComboboxSelected>>", lambda _: self.show())
        self.label(choices, "Дистанция, м", 10, tone=MUTED).pack(side="left", padx=(0, 4))
        dist = choice(choices, "Blue", state="readonly", values=distances, width=6,
                      textvariable=self.distance, justify="center", font=font(10, "bold"))
        dist.pack(side="left")

        def distance_changed(_):
            self.show()
            if self.open_panel == "Прогноз" and self.data.get("start_conditions"):
                analysis_view.update_weather(self, date.today())

        dist.bind("<<ComboboxSelected>>", distance_changed)

    def race_forecast(self, today):
        races = analysis_view.recent_starts(self.data["skater"]["races"], int(self.distance.get()), today)
        target = self.data.get("start_conditions", {}).get("rink") or (races[0].get("location", "") if races else "")
        kind = target_kind(self.data, target)
        classified = [{**race, "kind": race_kind(self.data, race)} for race in races]
        return forecast(classified, int(self.distance.get()), self.training_snapshot()[2],
                        today, int(self.horizon.get()), target_kind=kind)

    def save_start_conditions(self):
        try:
            storage.save(self.data)
        except OSError:
            self.status.set("Не удалось сохранить параметры катка.")

    def analysis(self):
        self.header(self.body, analysis=True)
        today = date.today()
        analysis_view.render(self, today, self.race_forecast(today))

    def dashboard(self):
        self.header(self.page)
        today = date.today()
        daily = self.training_snapshot()[2]
        controls = tk.Frame(self.page, bg=BG)
        controls.pack(fill="x", pady=(0, 10))
        controls.columnconfigure(1, weight=1)
        self.label(controls, "Каток прогноза", 10, bold=True).grid(row=0, column=0, padx=(0, 10))
        picker = analysis_view.rink_picker(self, controls, today)
        picker.grid(row=0, column=1, sticky="ew")
        self.label(controls, "Свой город + Enter", 9, tone=MUTED).grid(row=0, column=2, padx=12)
        selection_detail(controls, [picker])
        ttk.Button(controls, text="Анализ и PDF  →", style="Accent.TButton",
                   command=lambda: self.show("Анализ")).grid(row=0, column=3)
        result = analysis_view.with_environment(self, today, self.race_forecast(today))

        if not result:
            box = self.card(self.page)
            box.pack(fill="x")
            self.label(box, "Нет забегов на этой дистанции за последние 120 дней.",
                       15, bg=CARD, bold=True).pack(fill="x")
            ttk.Button(box, text="Открыть историю", command=lambda: self.show("Забеги")).pack(anchor="w", pady=(10, 0))
            return

        _, rink, _, _, _, _ = analysis_view.scenario(self, today)
        first, last = result.points[0], result.points[-1]
        def interval(point):
            return f"{clock_time(point.time - point.margin)} – {clock_time(point.time + point.margin)}"

        items = [(f"Старт  ·  {last.day:%d.%m}", clock_time(last.time, 2), interval(last))]
        if last.day > today:
            items.append(("Сегодня", clock_time(first.time, 2), interval(first)))
        else:
            items.append(("База по забегам", clock_time(result.baseline, 2), f"Дат забегов  ·  {result.race_count}"))
        items.append(("Нагрузка сегодня", first.intensity.name, f"Данные Garmin  ·  {result.signals} из 6"))
        banner(self.page, items)
        row = tk.Frame(self.page, bg=BG)
        row.pack(fill="x", pady=(0, 12))
        if rink:
            factors, _, _ = analysis_view.environment(self, today, result.baseline, last.day)
            known = [value for value in factors.values() if value is not None]
            weather = (f"   ·   Поправка условий {analysis_view.format_delta(sum(known))}" if known
                       else "   ·   Нет поправки условий")
            self.label(row, weather.strip(" ·"), 10, tone=ACCENT, bold=True).pack(side="right")
        self.label(row, result.rink_note, 10, tone=MUTED, wraplength=590, justify="left").pack(side="left")
        footer = tk.Frame(self.page, bg=BG)
        footer.pack(side="bottom", fill="x", pady=(6, 0))
        if len(result.alternatives) > 1:
            options = "  ·  ".join(f"{option.name}: {clock_time(seconds, 2)}" for option, seconds in result.alternatives)
            self.label(footer, "При смене нагрузки сегодня    " + options, 9,
                       bg=BG, wraplength=855, justify="left").pack(fill="x")
        self.label(footer, "Сценарная оценка. Поправки Garmin пока не откалиброваны на ваших стартах.",
                   9, tone=MUTED).pack(fill="x")
        if result.reasons:
            self.label(footer, " · ".join(result.reasons), 9, tone=MUTED, wraplength=855,
                       justify="left").pack(fill="x")

        self.metrics(daily, today)
        middle = tk.Frame(self.page, bg=BG)
        middle.pack(fill="both", expand=True)
        plan = self.card(middle)
        plan.pack(side="right", fill="y")
        graph = self.card(middle)
        graph.pack(side="left", fill="both", expand=True, padx=(0, 10))
        self.label(graph, "Прогноз по дням", 15, bold=True, bg=CARD).pack(fill="x")
        self.label(graph, "Голубая полоса показывает диапазон прогноза.", 10, tone=MUTED,
                   wraplength=430, justify="left", bg=CARD).pack(fill="x", pady=(1, 0))
        note = tk.StringVar(value="Наведите на точку, чтобы увидеть время и нагрузку.")
        tk.Label(graph, textvariable=note, bg=CARD, fg=MUTED, font=font(9), height=2,
                 anchor="w", justify="left", wraplength=465).pack(
            side="bottom", fill="x", pady=(2, 0))
        self.chart = tk.Canvas(graph, bg=CARD, highlightthickness=0, height=200, width=250)
        self.chart.pack(fill="both", expand=True, pady=(6, 0))
        self.chart.bind("<Configure>", lambda e: self.draw_chart(result.points) if e.widget == self.chart else None)
        self.chart.bind("<Motion>", lambda event: self.chart_status(event, result.points, note))
        def leave(event):
            event.widget.delete("hover")
            event.widget.hover_index = None
            note.set("Наведите на точку, чтобы увидеть время и нагрузку.")
        self.chart.bind("<Leave>", leave)

        self.label(plan, "План к старту", 15, bold=True, bg=CARD).pack(fill="x", pady=(0, 9))
        for point in result.points:
            color, tint = INTENSITIES[point.intensity.name]
            row = tk.Frame(plan, bg=tint, padx=5, pady=4)
            row.pack(fill="x", pady=1)
            self.label(row, point.day.strftime("%d.%m"), 9, tone=MUTED, bg=tint, width=6, pady=0).pack(side="left")
            dot = tk.Canvas(row, bg=tint, width=16, height=14, highlightthickness=0)
            dot.create_oval(2, 3, 10, 11, fill=color, outline="")
            dot.pack(side="left")
            self.label(row, point.intensity.name, 9, bg=tint, tone=color, width=14, pady=0,
                       bold=point is first or point is last).pack(side="left")
            self.label(row, clock_time(point.time, 2), 9, bg=tint, tone=BLUE if point is last else INK,
                       bold=True, pady=0).pack(side="right")
        if len(result.alternatives) <= 1:
            self.label(plan, first.intensity.detail, 9, tone=MUTED, bg=CARD, wraplength=240,
                       justify="left").pack(fill="x", pady=(8, 0))

    def metrics(self, daily, today):
        descriptions = (
            ("sleep", "Сон", " ч", 1, 2), ("hrv", "ВСР", " мс", 0, 2), ("rhr", "Пульс", " уд/мин", 0, 2),
            ("minutes", "Тренировки", " мин", 0, 1), ("weight", "Вес", " кг", 1, 30),
            ("battery", "Body Battery", "", 0, 2), ("stress", "Стресс", "", 0, 2), ("vo2", "VO₂ max", "", 1, 30),
        )
        bar = tk.Frame(self.page, bg=BG)
        bar.pack(side="bottom", fill="x", pady=(12, 0))
        for column, (key, title, unit, decimals, period) in enumerate(descriptions):
            reading = None
            for offset in range(period):
                day = today - timedelta(days=offset)
                reading = daily.get(day.isoformat(), {}).get(key)
                if reading is not None:
                    break
            color, tint = METRICS[key]
            block = tk.Frame(bar, bg=tint, padx=6, pady=7)
            block.grid(column=column, row=0, sticky="nsew", padx=(0, 4 if column < len(descriptions)-1 else 0))
            bar.grid_columnconfigure(column, weight=1)
            self.label(block, title, 9, tone=color, bg=tint, bold=True).pack(fill="x")
            metric = f"{reading:.{decimals}f}".replace(".", ",") + unit if reading is not None else "—"
            self.label(block, metric, 10, bg=tint, bold=True).pack(fill="x")
            if reading is not None and day != today:
                self.label(block, f"{day:%d.%m}", 9, bg=tint, tone=MUTED).pack(fill="x")
            else:
                series = [daily.get((today - timedelta(days=i)).isoformat(), {}).get(key)
                          for i in reversed(range(10))]
                self.sparkline(block, series, color)

    @staticmethod
    def sparkline(parent, series, color):
        plot = tk.Canvas(parent, width=76, height=24, highlightthickness=0, bg=parent.cget("bg"))
        plot.pack(anchor="w", pady=(3, 0))
        values = [v for v in series if v is not None]
        if len(values) < 2:
            return
        lo, hi = min(values), max(values)
        previous = None
        for i, value in enumerate(series):
            if value is None:
                previous = None
                continue
            x = 3 + i * 7.7
            y = 12 if hi == lo else 20 - 16 * (value - lo) / (hi - lo)
            if previous:
                plot.create_line(*previous, x, y, width=2, fill=color, capstyle="round")
            plot.create_oval(x-1, y-1, x+1, y+1, fill=color, outline="")
            previous = x, y

    def position(self, count):
        width = self.chart.winfo_width()
        return [78 + (width - 113) * (i / (count - 1) if count > 1 else 0.5) for i in range(count)]

    def draw_chart(self, points):
        canvas = self.chart
        canvas.delete("all")
        canvas.hover_index = None
        width, height = canvas.winfo_width(), canvas.winfo_height()
        if width < 130 or height < 100:
            return
        left, right, top, bottom = 78, width - 35, 34, height - 43
        lo = min(point.time - point.margin for point in points)
        hi = max(point.time + point.margin for point in points)
        xs = self.position(len(points))

        def y(seconds):
            return bottom - (seconds - lo) / (hi - lo) * (bottom - top)

        for fraction in ((0, 0.25, 0.5, 0.75, 1) if bottom - top >= 106 else (0, 0.5, 1)):
            value = lo + (hi - lo) * fraction
            canvas.create_line(left, y(value), right, y(value), fill=LINE)
            canvas.create_text(left - 9, y(value), anchor="e", text=clock_time(value), fill=MUTED, font=font(9))
        if len(points) > 1:
            upper = [(x, y(p.time + p.margin)) for x, p in zip(xs, points)]
            lower = [(x, y(p.time - p.margin)) for x, p in reversed(list(zip(xs, points)))]
            canvas.create_polygon(upper + lower, fill="#e1edff", outline="")
            canvas.create_line([(x, y(p.time)) for x, p in zip(xs, points)], fill=BLUE, width=3)
        else:
            point = points[0]
            canvas.create_rectangle(xs[0] - 13, y(hi), xs[0] + 13, y(lo), fill="#e1edff", outline="")
        last_date = -100
        for index, (x, point) in enumerate(zip(xs, points)):
            v = y(point.time)
            if index == len(points) - 1:
                canvas.create_oval(x - 10, v - 10, x + 10, v + 10, fill="#b9d1ff", outline="")
                canvas.create_oval(x - 6, v - 6, x + 6, v + 6, fill=BLUE, outline=CARD, width=2)
            else:
                canvas.create_oval(x - 5, v - 5, x + 5, v + 5, fill=CARD, outline=BLUE, width=3)
            if index in (0, len(points)-1) and height >= 130:
                canvas.create_text(x, v-22, text=clock_time(point.time, 2), fill=INK, font=font(9, "bold"),
                                   anchor="w" if index == 0 else "e")
            if index in (0, len(xs) - 1) or (x - last_date >= 56 and xs[-1] - x >= 56):
                canvas.create_text(x, bottom + 24, text=point.day.strftime("%d.%m"), fill=MUTED, font=font(9))
                last_date = x

    def chart_status(self, event, points, note):
        if event.widget != self.chart:
            return
        xs = self.position(len(points))
        index = min(range(len(points)), key=lambda i: abs(xs[i] - event.x))
        if getattr(self.chart, "hover_index", None) == index:
            return
        self.chart.hover_index = index
        point = points[index]
        self.chart.delete("hover")
        self.chart.create_line(xs[index], 8, xs[index], self.chart.winfo_height()-36,
                               fill=BLUE, dash=(3, 4), tags="hover")
        note.set(f"{point.day:%d.%m}  ·  {clock_time(point.time, 2)}  ·  {point.intensity.detail}")

    def history(self):
        self.header(self.body, history=True)
        box = self.card(self.body)
        box.pack(fill="both", expand=True)
        races = [row for row in self.data["skater"]["races"] if row["distance"] == int(self.distance.get())]
        races.sort(key=lambda row: row["date"], reverse=True)
        best = min(race["seconds"] for race in races)
        self.label(box, "Лучшее время  " + clock_time(best, 2), 14, bold=True, bg=CARD).pack(fill="x", pady=(0, 8))
        table = ttk.Treeview(box, show="headings", columns=("date", "time", "track", "kind"))
        scroll = ttk.Scrollbar(box, orient="vertical", command=table.yview)
        table.configure(yscrollcommand=scroll.set)
        for key, title, width in (("date", "Дата", 140), ("time", "Результат", 140), ("track", "Каток", 320), ("kind", "Тип катка", 170)):
            table.heading(key, text=title, anchor="w")
            table.column(key, width=width, stretch=key == "track")
        table.tag_configure("stripe", background="#f3f7fc")
        table.tag_configure("best", foreground=ACCENT, font=font(10, "bold"))
        for index, race in enumerate(races):
            day = date.fromisoformat(race["date"])
            table.insert("", "end", tags=("best" if race["seconds"] == best else "stripe" if index % 2 else "",),
                         values=(day.strftime("%d.%m.%Y"), clock_time(race["seconds"], 2), race["location"],
                                 race_kind(self.data, race) or "Неизвестен"))
        scroll.pack(side="right", fill="y")
        table.pack(fill="both", expand=True)
        scroll_columns(table, "track", (race["location"] for race in races), bold=True)


def main():
    root = tk.Tk(className="sssports")
    if sys.argv[1:] == ["--smoke-test"]:
        errors = []
        root.report_callback_exception = lambda kind, error, tb: errors.append(error)
        app = App(root, profile={})
        try:
            root.update()
            app.demo()
            root.update()
            app.draw_chart(forecast(app.data["skater"]["races"], 500, app.data["daily"], date.today(), 7).points)
            if not app.chart.find_all():
                raise RuntimeError("The forecast chart did not render.")
            root.geometry("960x680")
            root.update()
            if app.chart.winfo_height() < 130 or app.page.winfo_height() < app.page.winfo_reqheight():
                raise RuntimeError("The forecast does not fit the scrollable layout.")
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
            from tempfile import TemporaryDirectory
            from pathlib import Path
            from .pdf_report import save_pdf
            with TemporaryDirectory() as folder:
                target = Path(folder) / "report.pdf"
                today = date.today()
                save_pdf(analysis_view.build_report(app, today, app.race_forecast(today)), target)
                if not target.read_bytes().startswith(b"%PDF-"):
                    raise RuntimeError("The PDF export failed.")
            app.show("Источники")
            root.update()
            if errors:
                raise errors[0]
        finally:
            root.destroy()
        return
    App(root)
    root.mainloop()
