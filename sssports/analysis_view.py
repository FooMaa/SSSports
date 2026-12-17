"""Rink selection and readiness breakdown."""
from datetime import date
import tkinter as tk
from tkinter import ttk, filedialog, messagebox

from .analysis_data import (KINDS, build_report, environment, format_delta, load_conditions,
                            race_choice, recent_starts, scenario, weather_key, with_environment)
from .model import clock_time
from .sources import SourceError
from .theme import ACCENT, BG, CARD, CORAL, INK, MINT, MUTED, SKY, choice, font, scroll_page, selection_detail
from .venues import isu_venues, kind_catalog, race_kind, track_directory

def update_catalog(app, today):
    """Classify history without requesting weather for an unselected rink."""
    if app.data.get("demo") or app.data.get("track_catalog_date") == today.isoformat():
        return
    status = app.status.get()

    def done(catalog):
        app.status.set(status)
        if not catalog:
            return
        app.data.setdefault("track_kinds", {}).update(catalog)
        app.data["track_catalog_date"] = today.isoformat()
        app.save_start_conditions()
        app.discard_hidden_pages()
        if app.open_panel in ("Анализ", "Прогноз", "Забеги"):
            app.show()

    def load():
        try:
            return kind_catalog(track_directory(today), isu_venues(today))
        except SourceError:
            return None

    app.run("Проверяем типы катков…", load, done)


def update_weather(app, today, *, force=False):
    context = scenario(app, today)
    _, target, _, _, _, _ = context
    distance = int(app.distance.get())
    key = weather_key(today, context)
    rink_key = key, distance
    if app.data.get("demo") or not context[0] or not target or (rink_key in app.rink_conditions and not force):
        return

    if app.busy:
        app.pending_weather = True
        return

    def done(result):
        current, previous, issues, comparison = result
        if comparison.catalog or comparison.target.kind:
            app.data.setdefault("track_kinds", {}).update(comparison.catalog or {})
            if comparison.target.kind:
                app.data.setdefault("resolved_rinks", {})[target] = comparison.target.kind
            app.save_start_conditions()
        old_current, old_previous, _ = app.rink_weather.get(key, ({}, {}, []))
        app.rink_weather[key] = {**old_current, **current}, previous or old_previous, issues
        old = app.rink_conditions.get(rink_key)
        if old is None or not comparison.partial or not (old.past_marks and old.future_marks):
            app.rink_conditions[rink_key] = comparison
        notice = " ".join(issues) if issues else "Обновлены данные катков и погода"
        app.status.set(" ".join(filter(None, (app.garmin_error, notice))))
        app.discard_hidden_pages()
        if app.open_panel in ("Анализ", "Прогноз", "Забеги"):
            app.show()
            if app.open_panel == "Прогноз" and weather_key(today, scenario(app, today)) != key:
                update_weather(app, today)

    app.run("Загружаем катки, погоду и сезонные результаты SpeedSkatingResults…",
            lambda: load_conditions(context, distance, today), done)


def ice_value(text):
    if not text.strip():
        return None
    value = float(text.replace(",", "."))
    if not -3 <= value <= 3:
        raise ValueError
    return value


def select_rink(app, chosen):
    chosen = chosen.strip()
    if not chosen:
        app.status.set("Введите город или выберите каток из списка.")
        return
    config = app.data.setdefault("start_conditions", {})
    if config.get("rink") != chosen:
        config["rink"] = chosen
        config.setdefault("rinks", {}).setdefault(chosen, {})
        app.comparison_race = None
        if not app.data.get("demo"):
            app.save_start_conditions()
    app.show()
    if app.open_panel == "Прогноз":
        update_weather(app, date.today())


def rink_picker(app, parent, today):
    locations = {row["location"] for row in app.data["skater"]["races"] if row.get("location")}
    locations.update(app.data.get("start_conditions", {}).get("rinks", {}))
    current = scenario(app, today)[1]
    if current:
        locations.add(current)
    box = choice(parent, "Teal", values=sorted(locations), width=15)
    box.set(current)
    box.bind("<<ComboboxSelected>>", lambda _: select_rink(app, box.get()))
    box.bind("<Return>", lambda _: select_rink(app, box.get()))
    box.bind("<Escape>", lambda _: box.set(current))
    return box


def rink_options(app, today):
    reference, rink, past_city, past_day, target_options, past_options = scenario(app, today)
    dialog = tk.Toplevel(app.root, class_=app.root.winfo_class(), background=CARD, padx=24, pady=20)
    dialog.transient(app.root)
    dialog.title("Параметры катков")
    dialog.grab_set()
    dialog.bind("<Escape>", lambda _: dialog.destroy())
    app.label(dialog, "Тип катка и качество льда", 16, bold=True, bg=CARD).pack(fill="x")
    fields = tk.Frame(dialog, bg=CARD)
    fields.pack(fill="x", pady=12)
    columns = []
    for col, (title, city, options) in enumerate((
        (f"Прошлый старт · {past_day:%d.%m.%Y}", past_city, past_options),
        ("Каток прогноза", rink, target_options),
    )):
        fields.columnconfigure(col, weight=1, uniform="rink")
        frame = tk.Frame(fields, bg=CARD)
        frame.grid(row=0, column=col, sticky="ew", padx=(0, 10))
        app.label(frame, title, 11, bold=True, bg=CARD).pack(fill="x")
        def caption(text):
            app.label(frame, text, 9, tone=MUTED, bg=CARD).pack(fill="x", pady=(8, 2))
        caption("Город или каток")
        place = ttk.Entry(frame, width=30, font=font(10))
        place.insert(0, city)
        if col:
            place.configure(state="readonly")
        place.pack(fill="x")
        caption("Тип катка")
        kind = choice(frame, "Teal", values=KINDS, state="readonly")
        kind.set(options.get("kind") or "Авто")
        kind.pack(fill="x")
        caption("Поправка льда, %")
        ice = ttk.Entry(frame, font=font(10))
        if options.get("ice") is not None:
            ice.insert(0, str(options["ice"]))
        ice.pack(fill="x")
        columns.append((place, kind, ice))
    app.label(dialog, "0 — привычный лёд. Если лёд замедляет на 1%, введите 1. Если ускоряет на 1%, "
              "введите −1. Оставьте поле пустым, если качество льда неизвестно.",
              10, tone=MUTED, bg=CARD, wraplength=565, justify="left").pack(fill="x")
    error = app.label(dialog, "", 10, tone="#aa4426", bg=CARD)
    error.pack(fill="x", pady=6)

    def apply():
        try:
            old, new = ({"kind": kind.get(), "ice": ice_value(ice.get().replace("−", "-"))}
                        for _, kind, ice in columns)
        except ValueError:
            error.configure(text="Введите число от −3 до +3 или оставьте поле пустым.")
            return
        old["city"] = columns[0][0].get().strip()
        config = app.data.setdefault("start_conditions", {})
        config["rink"] = rink
        config.setdefault("rinks", {})[rink] = new
        key = "|".join((app.distance.get(), str(past_day), reference.get("location", "")))
        config.setdefault("references", {})[key] = old
        if not app.data.get("demo"):
            app.save_start_conditions()
        dialog.destroy()
        update_weather(app, today, force=True)
        app.show()

    ttk.Button(dialog, text="Применить", style="Accent.TButton", command=apply).pack(side="right")
    ttk.Button(dialog, text="Отмена", command=dialog.destroy).pack(side="right", padx=10)


def export_pdf(app, report):
    path = filedialog.asksaveasfilename(
        parent=app.root, title="Сохранить отчёт", defaultextension=".pdf",
        filetypes=[("Документ PDF", "*.pdf")],
        initialfile=f"SSSports-{report.target_day}-{report.distance}m.pdf",
    )
    if not path:
        return
    try:
        from .pdf_report import save_pdf
        save_pdf(report, path)
    except Exception as exc:
        messagebox.showerror("Отчёт PDF", f"Не удалось сохранить отчёт.\n{exc}", parent=app.root)
        return
    app.status.set(f"Отчёт сохранён · {path}")


def show_summary(app, parent, report):
    strip = tk.Frame(parent, bg=BG)
    strip.pack(fill="x", pady=(0, 10))
    diff = report.difference
    direction = "Медленнее" if diff > 0 else "Быстрее" if diff < 0 else "Без изменений"
    rows = [
        (f"Прогноз · {report.target_day:%d.%m.%Y}", clock_time(report.projected, 2),
         report.interval, "#173d82", CARD, SKY),
        (f"Прошлый старт · {report.past_day:%d.%m.%Y}", clock_time(report.previous, 2),
         report.past_rink, "#263663", CARD, "#d4d8ff"),
        (direction, format_delta(diff), "К прошлому результату",
         "#612e34" if diff > 0 else "#064a50", CORAL if diff > 0 else MINT, "#ffe1d7" if diff > 0 else "#b8eee7"),
    ]
    for i, (caption, value, note, tint, color, detail) in enumerate(rows):
        strip.columnconfigure(i, weight=1, uniform="times")
        frame = tk.Frame(strip, bg=tint, padx=18, pady=12)
        frame.grid(row=0, column=i, padx=(0, 5 if i < 2 else 0), sticky="nsew")
        app.label(frame, caption, 10, bg=tint, tone=detail).pack(fill="x")
        app.label(frame, value, 23, bg=tint, tone=color, bold=True).pack(fill="x")
        app.label(frame, note, 9, bg=tint, tone=detail, wraplength=240, justify="left").pack(fill="x")


def show_table(app, parent, section, effects=None):
    box = app.card(parent)
    box.pack(fill="x", pady=(0, 12))
    app.label(box, section.title, 15, bg=CARD, bold=True).pack(fill="x")

    def paragraph(text, tone=MUTED):
        label = app.label(box, text, 10, bg=CARD, tone=tone, wraplength=810, justify="left")
        label.pack(fill="x", pady=(4, 10))
        label.bind("<Configure>", lambda e: label.configure(wraplength=max(400, e.width - 8)))
    paragraph(section.description)
    grid = tk.Canvas(box, bg=CARD, width=1, height=1, highlightthickness=0)
    grid.pack(fill="x")
    widths = (27, 24, 49) if effects else (36, 32, 32) if len(section.headers) == 3 else (25, 27, 27, 21)
    amounts = dict(effects or ())
    maximum = max((abs(v) for v in amounts.values()), default=0) or 1
    last_width = None

    def fit(event):
        nonlocal last_width
        if event.width == last_width or event.width < 100:
            return
        last_width = event.width
        grid.delete("all")
        edges = [round(event.width * sum(widths[:i]) / 100) for i in range(len(widths) + 1)]
        y = 0
        # One canvas per table. Measure the actual wrapped text before placing
        # the next row so long workout names and explanations stay in their cells.
        for i, row in enumerate([section.headers, *section.rows]):
            total = row[0].startswith(("Итого", "Все занятия"))
            bg = "#dfeaff" if not i else "#dff7f0" if total else "#f3f7fc" if i % 2 == 0 else CARD
            background = grid.create_rectangle(0, y, event.width, y, fill=bg, outline="")
            bottom = y
            bar_end = None
            for j, text in enumerate(row):
                delta = text.endswith(" с") and text.startswith(("+", "−"))
                tone = ("#a3401e" if text.startswith("+") else ACCENT) if delta else INK
                bar = j == 1 and row[0] in amounts
                left, right = edges[j] + 10, edges[j + 1] - 10
                item = grid.create_text(right if bar else left, y + 8, anchor="ne" if bar else "nw",
                                        text=text, width=max(1, right - left), fill=tone,
                                        font=font(10 if i else 9, "bold" if not i or total or delta else "normal"))
                bounds = grid.bbox(item)
                bottom = max(bottom, bounds[3] + 8)
                if bar:
                    bar_end = bounds[0] - 10
            grid.coords(background, 0, y, event.width, bottom)
            if bar_end and bar_end > edges[1] + 30:
                amount = amounts[row[0]]
                half = (bar_end - edges[1] - 10) / 2
                mid, center = bar_end - half, (y + bottom) / 2
                grid.create_line(mid, center - 8, mid, center + 8, fill="#94a7be")
                if abs(amount) >= .005:
                    grid.create_rectangle(mid, center - 4, mid + amount / maximum * half, center + 4,
                                          fill="#ed754a" if amount > 0 else "#03a08a", outline="")
            y = bottom
        grid.configure(height=y)

    grid.bind("<Configure>", fit)


SECTIONS = {
    "Разница в секундах": ("seconds",),
    "Тренировки": ("weekly", "sports", "sessions", "older"),
    "Garmin": ("garmin",),
    "База прогноза": ("baseline", "excluded"),
    "Условия": ("weather", "venues"),
}


def render(app, today, result):
    races, reference = race_choice(app, today)
    report = build_report(app, today, result, daily=app.training_snapshot()[2])
    if not report:
        app.label(app.body, "На этой дистанции пока нет стартов для сравнения.", 14).pack(fill="x")
        return
    controls = tk.Frame(app.body, bg=BG)
    controls.pack(fill="x", pady=(0, 12))
    controls.columnconfigure(0, weight=1, uniform="filters")
    controls.columnconfigure(1, weight=2, uniform="filters")
    for col, caption in enumerate(("Каток прогноза", "Сравнить со стартом")):
        app.label(controls, caption, 9, tone=MUTED).grid(row=0, column=col, sticky="w")
    picker = rink_picker(app, controls, today)
    picker.grid(row=1, column=0, sticky="ew", padx=(0, 8))
    titles = [f"{date.fromisoformat(r['date']):%d.%m.%Y} · {clock_time(r['seconds'], 2)} · "
              f"{r.get('location') or '—'} · {race_kind(app.data, r) or 'тип неизвестен'}" for r in races]
    previous = choice(controls, "Blue", values=titles, state="readonly", width=16)
    previous.current(races.index(reference))
    previous.grid(row=1, column=1, sticky="ew", padx=(0, 8))
    selection_detail(controls, [picker, previous])

    def compare(_):
        app.comparison_race = races[previous.current()]
        app.show()
    previous.bind("<<ComboboxSelected>>", compare)
    ttk.Button(controls, text="Тип и лёд", command=lambda: rink_options(app, today)).grid(row=1, column=2)
    ttk.Button(controls, text="Сохранить PDF", style="Accent.TButton", command=lambda: export_pdf(app, report),
               state="normal" if result else "disabled").grid(row=1, column=3, padx=(10, 0))

    if not result:
        app.label(app.body, "Для прогноза нужен старт на этой дистанции за последние 120 дней.",
                  11, tone=MUTED).pack(fill="x", pady=10)
    tabs = tk.Frame(app.body, bg=BG)
    tabs.pack(fill="x", pady=(0, 10))
    content = tk.Frame(app.body, bg=BG)
    content.pack(fill="both", expand=True)
    buttons = {}
    pages = {}

    def switch(name):
        if app.analysis_section in pages:
            if name == app.analysis_section:
                return
            pages[app.analysis_section].pack_forget()
        app.analysis_section = name
        for title, btn in buttons.items():
            btn.configure(style="ActiveTab.TButton" if name == title else "Section.TButton")
        if name in pages:
            pages[name].pack(fill="both", expand=True)
            return
        pages[name] = tk.Frame(content, bg=BG)
        pages[name].pack(fill="both", expand=True)
        page = scroll_page(pages[name])
        keys = SECTIONS[name]
        if "seconds" in keys:
            show_summary(app, page, report)
        if "weekly" in keys:
            ttk.Button(page, text="Открыть дневник  →", command=lambda: app.show("Дневник")).pack(
                anchor="e", pady=(0, 8))
        if "weather" in keys:
            ttk.Button(page, text="Обновить условия", command=lambda: update_weather(app, today, force=True)).pack(
                anchor="e", pady=(0, 8))
        notes = []
        if "seconds" in keys:
            notes = [report.explanation, report.readiness, report.conditions_note, report.rink_note]
        elif "weather" in keys:
            notes = [report.conditions_note]
        elif "baseline" in keys:
            notes = [report.rink_note]
        if any(notes):
            info = app.card(page)
            info.pack(fill="x", pady=(0, 10))
            for i, text in enumerate(notes):
                if not text:
                    continue
                label = app.label(info, text, 11 if not i else 10, bold=not i, tone=INK if not i else MUTED,
                                  bg=CARD, wraplength=800, justify="left")
                label.pack(fill="x", pady=2)
                label.bind("<Configure>", lambda e: e.widget.configure(wraplength=max(400, e.width - 8)))
        for key in keys:
            if key in report.sections:
                show_table(app, page, report.sections[key], report.effects if key == "seconds" else None)

    for name, keys in SECTIONS.items():
        if keys[0] not in report.sections:
            continue
        button = ttk.Button(tabs, text=name, command=lambda section=name: switch(section))
        button.pack(side="left", fill="x", expand=True, padx=(0, 4))
        buttons[name] = button
    switch(app.analysis_section if app.analysis_section in buttons else next(iter(buttons)))
    update_weather(app, today)
