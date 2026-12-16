"""Rink controls and an explanation of the selected race forecast."""
from dataclasses import dataclass, replace
from datetime import date, timedelta
import tkinter as tk
from tkinter import ttk

from .conditions import compare_track_marks, comparison_factors, recent_starts
from .model import (clock_time, compare_recovery, fatigue_coefficient, recovery_readings,
                    recovery_seconds)
from .sources import SourceError
from .theme import INK, NAVY, MINT
from .training import DAILY_RETENTION, WINDOW, describe, preparation, pulse, sport_summary, training_days
from .venues import Track, TrackMark, Venue, isu_venues, resolve_venue, three_year_start, track_directory, venue_records
from .weather import fetch_weather

KINDS = ("Авто", "Крытый", "Открытый")


@dataclass(frozen=True)
class RinkComparison:
    previous: Venue
    target: Venue
    past_altitude: float | None
    future_altitude: float | None
    past_marks: list[TrackMark]
    future_marks: list[TrackMark]
    fraction: float | None
    athletes: int
    partial: bool


def load_conditions(context, distance, today):
    race, target, past_city, past_day, _, _ = context
    issues = []
    try:
        tracks = track_directory(today)
    except SourceError as exc:
        tracks = {}
        issues.append(str(exc))
    try:
        catalog = isu_venues(today)
    except SourceError as exc:
        catalog = []
        issues.append(str(exc))
    previous = resolve_venue(past_city, (race or {}).get("track_id"), tracks, catalog)
    target_venue = resolve_venue(target, None, tracks, catalog)
    forecast_weather, past_weather, weather_issues = fetch_weather(
        target, past_city, past_day, today, target_venue=target_venue, past_venue=previous,
    )
    issues.extend(weather_issues)
    past_altitude = previous.altitude if previous.altitude is not None else past_weather.get("elevation")
    future_altitude = target_venue.altitude
    if future_altitude is None:
        future_altitude = next((row["elevation"] for row in forecast_weather.values()
                                if row.get("elevation") is not None), None)
    records, failed = venue_records((previous, target_venue), distance, today)
    past_id = previous.track.id if previous.track else None
    target_id = target_venue.track.id if target_venue.track else None
    past_marks, future_marks = records.get(past_id, []), records.get(target_id, [])
    fraction, athletes = compare_track_marks(past_marks, future_marks, past_altitude, future_altitude)
    if past_id and past_id == target_id:
        fraction = 0.0
        shared_altitude = next((value for value in (previous.altitude, target_venue.altitude, past_altitude,
                                                    future_altitude) if value is not None), None)
        past_altitude = future_altitude = shared_altitude
    if failed:
        issues.append("Часть таблиц SpeedSkatingResults недоступна.")
    return (forecast_weather, past_weather, issues,
            RinkComparison(previous, target_venue, past_altitude, future_altitude, past_marks,
                           future_marks, fraction, athletes, bool(failed)))



def race_choice(app, today):
    races = recent_starts(app.data["skater"]["races"], int(app.distance.get()), today)
    if not races:
        return [], None
    race = next((row for row in races if row == app.comparison_race), races[0])
    return races, race


def scenario(app, today):
    races, race = race_choice(app, today)
    config = app.data.get("start_conditions", {})
    past_rink = (race or {}).get("location", "")
    target = config.get("rink") or (races[0].get("location", "") if races else "")
    past_day = date.fromisoformat(race["date"]) if race else None
    reference = (int(app.distance.get()), past_day, past_rink)
    overrides = config.get("references", {}).get("|".join(map(str, reference)), {})
    past_city = overrides.get("city") or past_rink
    return race, target, past_city, past_day, config.get("rinks", {}).get(target, {}), overrides


def weather_key(today, context):
    _, target, past_city, past_day, _, _ = context
    return today, target, past_city, past_day


def rink_comparison(app, today, context):
    if app.data.get("demo"):
        venue = Venue(Track(0, "Демо-каток", ""), "Демо-каток", "Крытый", 140, source="демо")
        return RinkComparison(venue, venue, 140, 140, [], [], 0.0, 0, False)
    return getattr(app, "rink_conditions", {}).get((weather_key(today, context), int(app.distance.get())))


def rink_kind(options, venue):
    selected = options.get("kind")
    if selected in KINDS[1:]:
        return selected
    return venue.kind if venue else None


def environment(app, today, baseline, day):
    context = scenario(app, today)
    _, _, _, _, target_options, past_options = context
    weather, past, _ = app.rink_weather.get(weather_key(today, context), ({}, {}, []))
    future = weather.get(day.isoformat(), {})
    if app.data.get("demo"):
        past = {"pressure": 1018.3, "temperature": -4.5, "wind": 13.0,
                "city": "Демо-каток", "source": "демо"}
        future = {"pressure": 1006.1 + (day - today).days, "temperature": -2.0, "wind": 16.0,
                  "city": "Демо-каток", "source": "демо"}
    comparison = rink_comparison(app, today, context)
    prior = comparison.previous if comparison else None
    target = comparison.target if comparison else None
    past_kind, target_kind = rink_kind(past_options, prior), rink_kind(target_options, target)
    if context[0] and context[1] == context[0].get("location") and not past_kind:
        past_kind = target_kind
    factors = comparison_factors(
        baseline, past, future, past_options.get("ice"), target_options.get("ice"),
        past_kind == target_kind == "Открытый",
        past_altitude=comparison.past_altitude if comparison else None,
        future_altitude=comparison.future_altitude if comparison else None,
        rink_fraction=comparison.fraction if comparison else None,
    )
    return factors, past, future


def with_environment(app, today, result):
    if result is None:
        return None
    points = []
    correction = 0.0
    for point in result.points:
        factors, _, _ = environment(app, today, result.baseline, point.day)
        correction = sum(value or 0 for value in factors.values())
        points.append(replace(point, time=point.time + correction))
    return replace(result, points=points,
                   alternatives=[(option, seconds + correction) for option, seconds in result.alternatives])


def update_weather(app, today, *, force=False):
    context = scenario(app, today)
    _, target, _, _, _, _ = context
    distance = int(app.distance.get())
    key = weather_key(today, context)
    rink_key = key, distance
    if app.data.get("demo") or not target or (rink_key in app.rink_conditions and not force):
        return

    def done(result):
        current, previous, issues, comparison = result
        old_current, old_previous, _ = app.rink_weather.get(key, ({}, {}, []))
        app.rink_weather[key] = {**old_current, **current}, previous or old_previous, issues
        old = app.rink_conditions.get(rink_key)
        if old is None or not comparison.partial or not (old.past_marks and old.future_marks):
            app.rink_conditions[rink_key] = comparison
        app.status.set(" ".join(issues) if issues else "Обновлены данные катков и погода")
        if app.open_panel in ("Анализ", "Прогноз"):
            app.show()

    app.run("Загружаем катки, погоду и сезонные результаты SpeedSkatingResults…",
            lambda: load_conditions(context, distance, today), done)


def format_delta(value):
    if value is None:
        return "—"
    if round(value, 2) == 0:
        return "0,00 с"
    return f"{value:+.2f} с".replace(".", ",").replace("-", "−")


def metric_text(row):
    if row.value is None:
        return "—"
    text = f"{row.value:.1f}".replace(".", ",") + (f" {row.unit}" if row.unit else "")
    if row.normal is not None:
        text += " / " + f"{row.normal:.1f}".replace(".", ",")
    return text + f" · {row.day:%d.%m}"


def ice_value(text):
    if not text.strip():
        return None
    value = float(text.replace(",", "."))
    if not -3 <= value <= 3:
        raise ValueError
    return value


def render(app, today, result, *, bg, card, muted, accent, font):
    races, reference = race_choice(app, today)
    if reference is None:
        app.label(app.body, "На этой дистанции пока нет стартов для сравнения.", 14).pack(fill="x")
        return
    context = scenario(app, today)
    _, rink, past_city, past_day, target_options, past_options = context
    comparison = rink_comparison(app, today, context)

    canvas = tk.Canvas(app.body, bg=bg, borderwidth=0, highlightthickness=0, yscrollincrement=24)
    scroll = ttk.Scrollbar(app.body, orient="vertical", command=canvas.yview)
    canvas.configure(yscrollcommand=scroll.set)
    scroll.pack(side="right", fill="y")
    canvas.pack(side="left", fill="both", expand=True)
    layout = tk.Frame(canvas, bg=bg)
    window = canvas.create_window((0, 0), window=layout, anchor="nw")
    canvas.bind("<Configure>", lambda event: canvas.itemconfigure(window, width=event.width))
    layout.bind("<Configure>", lambda _: canvas.configure(scrollregion=canvas.bbox("all")))

    def wheel(event):
        direction = -1 if event.num == 4 or event.delta > 0 else 1
        canvas.yview_scroll(direction * 2, "units")

    form = app.card(layout)
    form.pack(fill="x", pady=(0, 10))
    app.label(form, "Старт и каток", 15, bg=card, bold=True).pack(fill="x", pady=(0, 5))
    form_fields = tk.Frame(form, bg=card)
    form_fields.pack(fill="x")
    first = ("Последний · " if reference == races[0] else "")
    reference_names = [f"{i + 1}. {row['date']} · {clock_time(row['seconds'], 2)} · {row.get('location') or '—'}"
                       for i, row in enumerate(races)]
    reference_box = ttk.Combobox(form_fields, state="readonly", values=reference_names, font=font(10))
    reference_box.current(races.index(reference))
    locations = {row["location"] for row in app.data["skater"]["races"] if row.get("location")}
    locations.update(app.data.get("start_conditions", {}).get("rinks", {}))
    rink_box = ttk.Combobox(form_fields, values=sorted(locations), font=font(10))
    rink_box.set(rink)

    def text_entry(value):
        entry = ttk.Entry(form_fields, font=font(10))
        if value is not None:
            entry.insert(0, str(value))
        return entry

    def kind_selector(options):
        box = ttk.Combobox(form_fields, values=KINDS, state="readonly", font=font(10))
        selection = options.get("kind")
        box.set(selection if selection in KINDS else KINDS[0])
        return box

    previous_city = text_entry(past_city)
    current_kind, previous_kind = kind_selector(target_options), kind_selector(past_options)
    current_ice, previous_ice = text_entry(target_options.get("ice")), text_entry(past_options.get("ice"))
    fields = (("Прошлый старт", reference_box), ("Город прошлого старта", previous_city),
              ("Будущий каток или город", rink_box), ("Тип прошлого катка", previous_kind),
              ("Поправка льда прошлого старта, %", previous_ice), ("Тип будущего катка", current_kind),
              ("Поправка льда будущего старта, %", current_ice))
    for index, (caption, widget) in enumerate(fields):
        column = index % 3
        row = index // 3 * 2
        form_fields.grid_columnconfigure(column, weight=1, uniform="start")
        app.label(form_fields, caption, 9, bg=card, tone=muted).grid(row=row, column=column, sticky="w")
        widget.grid(row=row + 1, column=column, sticky="ew", padx=(0, 8), pady=(0, 4))
    help_text = "Для другого катка в том же городе укажите «каток | город (код страны)». Для льда: 0 — привычный, +1 — примерно на 1% медленнее. Пустое поле оставляет качество льда неизвестным."
    app.label(form, help_text, 9, bg=card, tone=muted, wraplength=825, justify="left").pack(fill="x")

    def apply():
        if app.busy:
            return
        try:
            ice = ice_value(current_ice.get())
            previous = ice_value(previous_ice.get())
        except ValueError:
            app.status.set("Поправка льда должна быть числом от −3 до +3 процентов. Можно оставить поле пустым.")
            return
        chosen = rink_box.get().strip()
        if not chosen:
            app.status.set("Выберите каток или укажите его город.")
            return
        config = app.data.setdefault("start_conditions", {})
        config["rink"] = chosen
        config.setdefault("rinks", {})[chosen] = {"kind": current_kind.get(), "ice": ice}
        key = "|".join(map(str, (int(app.distance.get()), past_day, reference.get("location", ""))))
        config.setdefault("references", {})[key] = {
            "city": previous_city.get().strip(), "kind": previous_kind.get(), "ice": previous,
        }
        if not app.data.get("demo"):
            app.save_start_conditions()
        app.show()
        update_weather(app, today, force=True)

    def choose(_):
        app.comparison_race = races[reference_box.current()]
        app.show()

    def choose_rink(_):
        options = app.data.get("start_conditions", {}).get("rinks", {}).get(rink_box.get(), {})
        selection = options.get("kind")
        current_kind.set(selection if selection in KINDS else KINDS[0])
        current_ice.delete(0, "end")
        if options.get("ice") is not None:
            current_ice.insert(0, str(options["ice"]))

    reference_box.bind("<<ComboboxSelected>>", choose)
    rink_box.bind("<<ComboboxSelected>>", choose_rink)
    ttk.Button(form, text="Применить и обновить данные", style="Accent.TButton", command=apply).pack(
        anchor="w", pady=(5, 0))

    summary = app.card(layout)
    summary.pack(before=form, fill="x", pady=(0, 10))
    app.label(summary, first + f"{past_day:%d.%m.%Y} · {reference.get('location') or 'каток неизвестен'} · {clock_time(reference['seconds'], 2)}",
              13, bg=card, bold=True).pack(fill="x")
    if comparison:
        def rink_text(venue, altitude, options):
            height = f"{altitude:.0f} м" if altitude is not None else "высота неизвестна"
            if altitude is not None and venue.altitude is None:
                height = "около " + height
            return f"{venue.name or 'каток неизвестен'} · {rink_kind(options, venue) or 'тип неизвестен'} · {height}"

        old = rink_text(comparison.previous, comparison.past_altitude, past_options)
        new = rink_text(comparison.target, comparison.future_altitude, target_options)
        app.label(summary, f"{old}  →  {new}", 10, bg=card, tone=muted,
                  wraplength=825, justify="left").pack(fill="x", pady=(3, 0))
    if result is None:
        app.label(summary, "Для прогноза нужна хотя бы одна отметка на дистанции за последние 120 дней.",
                  10, bg=card, tone=muted, wraplength=810).pack(fill="x")
    point = result.points[-1] if result else None
    target_day = today if point is None else point.day
    factors, past, future = environment(app, today, result.baseline if result else 0, target_day)
    if result is None:
        factors = {label: None for label in factors}
    current = recovery_readings(app.data.get("daily", {}), today)
    historical = recovery_readings(app.data.get("daily", {}), past_day, before_race=True)
    daily = training_days(app.data)
    history = preparation(daily, past_day, before_race=True)
    recent = preparation(daily, today)
    historical_load = history["known"]
    current_load = recent["known"]
    historic_fatigue = history["fatigue"]
    horizon = (target_day - today).days
    scale = result.baseline * fatigue_coefficient(int(app.distance.get())) if result else None
    recorded = recent["fatigue"] * scale * DAILY_RETENTION ** horizon if result else None
    planned = point.fatigue - recorded if point else None

    def table(title, description, headers, rows, *, before=None):
        box = app.card(layout)
        box.pack(fill="x", pady=(0, 10), before=before)
        app.label(box, title, 15, bg=card, bold=True).pack(fill="x")
        detail = app.label(box, description, 9, bg=card, tone=muted, wraplength=825, justify="left")
        detail.pack(fill="x", pady=(4, 12))
        grid = tk.Frame(box, bg=card)
        grid.pack(fill="x")
        count = len(headers)
        for column in range(count):
            grid.grid_columnconfigure(column, weight=1, uniform="compare")
        cells = []
        for index, row in enumerate([headers, *rows]):
            total = str(row[0]).startswith(("Итого", "Все занятия"))
            tint = "#e4edf8" if not index else "#ddf7f1" if total else "#f3f7fc" if index % 2 == 0 else card
            for column, value in enumerate(row):
                delta = str(value).endswith(" с") and str(value).startswith(("+", "−"))
                tone = muted if not index else INK
                if delta:
                    tone = "#aa4426" if str(value).startswith("+") else accent
                cell = app.label(grid, value, 9, bg=tint, tone=tone, bold=not index or total or delta,
                                 wraplength=790 // count, justify="left", padx=10, pady=7)
                cell.grid(row=index, column=column, sticky="nsew")
                cells.append(cell)

        def reflow(event):
            wrap = max(120, event.width // count - 26)
            if int(cells[0].cget("wraplength")) != wrap:
                for cell in cells:
                    cell.configure(wraplength=wrap)
                detail.configure(wraplength=max(400, event.width - 16))

        grid.bind("<Configure>", reflow)
        return box

    weather_delta = sum(value or 0 for value in factors.values())
    individual = {}
    recovery_rows = []
    load_comparable = historical_load and current_load
    if point:
        final = point.time + weather_delta
        previous_time = reference["seconds"]
        base_gap = result.baseline - previous_time
        strip = tk.Frame(summary, bg=NAVY, padx=18, pady=10)
        strip.pack(fill="x", pady=(12, 8))
        for i, (caption, value) in enumerate((
            (f"Прогноз на {point.day:%d.%m}", clock_time(final, 2)),
            ("Прошлый старт", clock_time(previous_time, 2)),
            ("Разница", format_delta(final - previous_time)),
        )):
            strip.grid_columnconfigure(i, weight=1, uniform="times")
            app.label(strip, caption, 9, bg=NAVY, tone="#c6dbf3").grid(row=0, column=i, sticky="w")
            color = MINT if i == 0 or i == 2 and final < previous_time else "#ffbd94" if i == 2 and final > previous_time else card
            app.label(strip, value, 18, bg=NAVY, tone=color, bold=True).grid(row=1, column=i, sticky="w")
        low, high = clock_time(final - point.margin, 2), clock_time(final + point.margin, 2)
        app.label(summary, f"Ориентировочный диапазон {low}–{high}", 9, bg=card, tone=muted).pack(fill="x")
        app.label(summary, f"База по {result.race_count} датам · {clock_time(result.baseline, 2)} "
                  f"· {format_delta(base_gap)} к факту",
                  10, bg=card, wraplength=825).pack(fill="x", pady=(4, 0))

        individual, now, past_recovery, recovery_limit = compare_recovery(
            current, historical, result.baseline, (target_day - today).days,
        )
        recovery_gap = now - past_recovery
        past_load = scale * historic_fatigue
        fatigue_gap = point.fatigue - past_load if load_comparable else None
        readiness = recovery_gap + (fatigue_gap or 0)
        if load_comparable:
            app.label(summary, f"Утомление от выполненных тренировок · было {format_delta(past_load)} "
                      f"· к старту {format_delta(recorded)} · разница {format_delta(recorded - past_load)}",
                      10, bg=card, wraplength=825).pack(fill="x", pady=(4, 0))
        if individual or load_comparable:
            direction = "хуже" if readiness > 0.05 else "лучше" if readiness < -0.05 else "примерно такая же"
            app.label(summary, f"По общим показателям готовность {direction} · {format_delta(readiness)}"
                      f" · общих метрик восстановления: {len(individual)}",
                      10, bg=card, wraplength=825).pack(fill="x", pady=(4, 0))
        else:
            app.label(summary, "Для сравнения готовности нужны записи Garmin перед прошлым стартом.",
                      10, bg=card, tone=muted).pack(fill="x")

        def contribution(label, value, reason):
            return label, format_delta(value) if value is not None else "Нет данных", reason

        rise = sorted(((value, label) for label, value in factors.items() if value is not None and value >= 0.005),
                      reverse=True)
        if base_gap >= 0.005:
            rise.append((base_gap, "база по забегам"))
        if recorded >= 0.005:
            rise.append((recorded, "проведённые тренировки"))
        if planned >= 0.005:
            rise.append((planned, "утомление от плана"))
        if point.recovery >= 0.005:
            rise.append((point.recovery, "восстановление Garmin"))
        if rise:
            drivers = " · ".join(f"{label} {format_delta(seconds)}"
                                 for seconds, label in sorted(rise, reverse=True)[:3])
            app.label(summary, "Что прибавило время: " + drivers, 10, bg=card,
                      wraplength=825, justify="left").pack(fill="x", pady=(4, 0))

        rows = [contribution("База по забегам", base_gap, "Взвешенное время минус прошлый результат. Даты и веса ниже.")]
        raw = {}
        for key, reading in current.items():
            raw[key] = recovery_seconds(result.baseline, reading.debt, (target_day - today).days) if reading.debt is not None else None
            reason = metric_text(reading) if raw[key] is not None else "Нет свежего замера или личной нормы."
            rows.append(contribution(reading.label, raw[key], reason))
        cap = point.recovery - sum(value or 0 for value in raw.values())
        if abs(cap) >= 0.005:
            rows.append(contribution("Ограничение восстановления", cap,
                                     "Модель ограничила сумму поправок отдельных метрик Garmin."))
        rows.append(contribution("Проведённые тренировки", recorded if current_load or recent["rows"] else None,
                                 f'Занятий за неделю и сегодня — {len(recent["rows"])}. '
                                 + ("Разбор по дням ниже." if current_load else "История неполная.")))
        if horizon:
            rows.append(contribution("Утомление от плана", planned, "Предстоящая работа до старта."))
        rows.append(contribution("Эффект плана", point.plan_effect,
                                 "Сценарный эффект выбранного плана к дате старта."))
        env_labels = {
            "Высота катка": "Разница стандартного давления из-за высоты.",
            "Давление": "Остальная разница давления в дни стартов." if factors["Высота катка"] is not None
                         else "Разница давления у поверхности в дни стартов.",
            "Температура воздуха": "Разница температуры для двух открытых катков.",
            "Результаты катков за 3 года": (f"Сравнение {comparison.athletes} общих спортсменов после поправки на высоту."
                                           if comparison and comparison.athletes else "Один и тот же каток."),
            "Лёд": "Разница ваших оценок качества льда.",
        }
        rows.extend(contribution(label, value, env_labels[label]) for label, value in factors.items()
                    if value is not None)
        if abs(point.limit_effect) >= 0.005:
            rows.append(contribution("Ограничение прогноза", point.limit_effect,
                                     "Ограничение общей поправки модели."))
        rows.append(contribution("Итого к фактическому времени", final - previous_time,
                                 f"Прогноз {clock_time(final, 2)} и факт {clock_time(previous_time, 2)}."))
        table("Каждая секунда прогноза",
              "Плюс увеличивает время, минус улучшает его. Здесь вклад каждого фактора именно в прогноз, "
              "а сравнение готовности двух стартов показано ниже. Строки округлены до сотых.",
              ("Компонент", "Разница", "Почему"), rows, before=form)

        trimmed = any(row.used_time != row.median_time for row in result.baseline_days)
        baseline_rows = [
            (f"{row.day:%d.%m.%Y}" + (f" · {row.starts} забега" if row.starts > 1 else ""),
             clock_time(row.median_time, 2) + (f" → {clock_time(row.used_time, 2)}" if row.used_time != row.median_time else ""),
             f"{row.weight:.1%}".replace(".", ","),
             format_delta(row.weight * (row.used_time - previous_time)))
            for row in result.baseline_days
        ]
        table("Почему база отличается от прошлого результата",
              "База — взвешенное время по последним 12 датам в пределах 120 дней. Чем свежее забег, "
              "тем больше его вес. Для нескольких забегов за день берётся их медиана. "
              "Последний столбец показывает вклад каждой даты в разницу с выбранным стартом."
              + (" Стрелкой отмечено время после ограничения выбросов." if trimmed else ""),
              ("Дата", "Время", "Вес даты", "Вклад к факту"), baseline_rows)
        if individual:
            recovery_rows = [
                ("Сумма отдельных сигналов", "—", "—", format_delta(sum(individual.values()))),
                ("Ограничение суммарного эффекта", "—", "—", format_delta(recovery_limit)),
                ("Итого по восстановлению", format_delta(past_recovery), format_delta(now), format_delta(recovery_gap)),
            ]

    def total(state, key):
        return sum(s.get(key, 0) or 0 for s, _ in state["rows"])

    def weighted_hr(state):
        sessions = [s for s, _ in state["rows"] if s.get("hr")]
        if not sessions:
            return "—"
        avg = sum(s["hr"] * s["minutes"] for s in sessions) / sum(s["minutes"] for s in sessions)
        return f"{avg:.0f} уд/мин · {len(sessions)} зан."

    def weekly(state):
        rows = state["rows"]
        if not rows and not state["covered"]:
            return ["—"] * 8
        zones = [sum(s["zones"][3:]) for s, _ in rows if sum(s.get("zones", []))]
        series = (f'{total(state, "laps")} кр. · {total(state, "work"):.1f} мин'
                  if total(state, "work") else "Нет записей о сериях")
        volume = total(state, "volume")
        strength = f'{total(state, "reps"):g} повт.' if total(state, "reps") else "—"
        if volume:
            strength += f' · {volume:g} кг'
        return [f'{len(rows)} · {total(state, "minutes"):.0f} мин', weighted_hr(state),
                f"{sum(zones):.1f} мин" if zones else "—", series, strength,
                f'{total(state, "load"):.1f} усл. ед.',
                f'{state["typical"]:.1f}' + (" · ориентир" if state["fallback"] else " · личная"),
                f'{state["covered"]} из {WINDOW}']

    labels = ["Занятия и время", "Средний пульс по времени", "В зонах 4 и 5", "Круги и время всех серий",
              "Силовая работа", "Суммарная нагрузка", "Норма за активный день", "Дни с полной историей"]
    week = preparation(daily, today, before_race=True)
    weekly_rows = list(zip(labels, weekly(history), weekly(week)))
    today_rows = [(s, v) for s, v in recent["rows"] if s["date"] == today.isoformat()]
    today_text = "Нет занятий" if recent["covered"] > week["covered"] else "Нет данных"
    if today_rows:
        minutes = sum(s["minutes"] for s, _ in today_rows)
        today_text = f'{len(today_rows)} зан. · {minutes:.0f} мин'
        if point:
            today_text += " · " + format_delta(sum(v for _, v in today_rows) * scale * DAILY_RETENTION ** horizon)
    weekly_rows.append(("Дополнительно сегодня", "День забега исключён", today_text))
    if point:
        weekly_rows.append(("Утомление с учётом сегодняшних занятий",
                            format_delta(past_load) if history["rows"] or historical_load else "—",
                            format_delta(recorded) if recent["rows"] or current_load else "—"))
    explanation = ("Сравниваем семь полных дней перед каждой датой. Выполненную сегодня работу добавляем отдельно. "
                   "Средний пульс взвешен по длительности занятий с измерением.")
    if point and load_comparable:
        explanation += f" Разница утомления от выполненной работы к старту {format_delta(recorded - past_load)}."
    elif not load_comparable:
        explanation += " Для сравнения нужны полные недели, данные за сегодня и минимум 10 дней истории с тремя активными днями за четыре предыдущие недели."
    def dates(day):
        return f"{day - timedelta(days=WINDOW):%d.%m.%Y} – {day - timedelta(days=1):%d.%m.%Y}"

    training_box = table("Тренировки перед стартом", explanation,
                         ("Показатель", dates(past_day), dates(today)), weekly_rows, before=form)

    if point and (recent["rows"] or history["rows"]):
        old_groups, new_groups = sport_summary(history, scale), sport_summary(recent, scale, horizon)

        def group_text(group, complete):
            if not group:
                return "0 мин" if complete else "Нет записей"
            hr = f'ЧСС {group["beats"] / group["hr_minutes"]:.0f}' if group["hr_minutes"] else "ЧСС —"
            return f'{group["minutes"]:.0f} мин · {hr} · {format_delta(group["seconds"])}'

        groups = []
        for sport in sorted(old_groups.keys() | new_groups.keys()):
            old, new = old_groups.get(sport, {}), new_groups.get(sport, {})
            delta = new.get("seconds", 0) - old.get("seconds", 0) if load_comparable else None
            groups.append((sport, group_text(old, historical_load), group_text(new, current_load), format_delta(delta)))
        if load_comparable:
            groups.append(("Все занятия", format_delta(past_load), format_delta(recorded), format_delta(recorded - past_load)))
        table("Как изменилась нагрузка по видам спорта",
              "Показаны минуты, средний пульс и вклад в утомление с учётом сегодняшних занятий. Разница зависит от давности и личной нормы. "
              "План сюда не входит. При неполной истории разница скрыта. Суммы рассчитаны до округления.",
              ("Вид", "Перед прошлым стартом", "Сейчас / к старту", "Разница"), groups, before=form)

    def jump():
        canvas.update_idletasks()
        canvas.yview_moveto(training_box.winfo_y() / max(1, layout.winfo_height()))

    actions = tk.Frame(summary, bg=card)
    actions.pack(fill="x", pady=(6, 0))
    def jump_to_form():
        canvas.update_idletasks()
        canvas.yview_moveto(form.winfo_y() / max(1, layout.winfo_height()))

    ttk.Button(actions, text="Старт и каток", command=jump_to_form).pack(side="left", padx=(0, 8))
    ttk.Button(actions, text="Разбор тренировок", style="Accent.TButton", command=jump).pack(side="left")
    ttk.Button(actions, text="Открыть дневник", command=lambda: app.show("Дневник")).pack(side="left", padx=8)
    for state, title, days in ((recent, "Вклад тренировок в прогноз", horizon),
                                (history, "Нагрузка перед прошлым забегом", 0)):
        rows = []
        for s, index in state["rows"]:
            when = date.fromisoformat(s["date"]).strftime("%d.%m") + " " + s.get("time", "")
            seconds = index * scale * DAILY_RETENTION ** days if scale is not None else None
            details = describe(s) if "base" in s else "Нет разбивки"
            why = f'{s["load"]:.2f} ед.'
            if "base" in s:
                why += f' · {s["source"]}'
                if s["extra"]:
                    why += f' · из них {s["extra"]:.2f} за серии'
            rows.append((f'{when} · {s["sport"]} · {s["origin"]}', f'{s["minutes"]:.1f} мин · {pulse(s)}',
                         details, why + " → " + format_delta(seconds)))
        if not rows:
            rows.append(("Занятий нет" if state["covered"] == WINDOW + (state is recent)
                         else "Нет записей за период", "—", "—", "—"))
        if state is recent and point and horizon:
            rows.append(("Будущий план", "Отдельно от дневника", "Утомление к старту", format_delta(planned)))
        if point and (state["rows"] or state["known"]):
            rows.append(("Итого", "", "Утомление к старту",
                         format_delta(point.fatigue if state is recent else past_load)))
        note = ("Чем ближе занятие к старту, тем больше его вес. Нагрузка зависит от времени, пульса, "
                "доли времени в зонах, усилия и серий. Вклад в секундах — сценарная оценка модели. "
                "До общего ограничения он равен нагрузке, делённой на норму, с учётом давности и дистанции.")
        if state is history:
            note += " Этот столбец служит для сравнения и повторно в прогноз не входит."
        elif horizon:
            note += f" До старта {days} дн. Каждый день остаётся 55% предыдущего утомления."
        if state["cap"] < 1:
            note += " Достигнут предел утомления. Вклады уменьшены пропорционально."
        table(title, note, ("Дата и занятие", "Мин · ЧСС ср. / макс.", "Объём", "Нагрузка и вклад"), rows, before=form)

    metric_rows = []
    for key, row in current.items():
        past_row = historical[key]
        hint = "Недостаточно данных"
        if key in individual:
            hint = format_delta(individual[key])
        elif not point and row.debt is not None and past_row.debt is not None:
            hint = "Прогноз недоступен"
        metric_rows.append((row.label, metric_text(past_row), metric_text(row), hint))
    metric_rows.extend(recovery_rows)
    metric_rows.append(("Накопленная нагрузка",
                        f"Индекс {historic_fatigue:.2f}" if historical_load else "Нет данных",
                        f"Индекс {point.fatigue_index:.2f}" if point and current_load else "Нет данных",
                        format_delta(fatigue_gap) if point and load_comparable else "Недостаточно данных"))
    table("Что изменилось в Garmin",
          "В ячейках: измерение / личная норма · дата измерения. В последнем столбце показана разница ко времени "
          "прошлого старта по общим метрикам. Модель ограничивает суммарную поправку восстановления, поэтому "
          "отдельные сигналы могут измениться, а итог остаться прежним. Нагрузка прошлого старта учитывает дни до него.",
          ("Показатель", "Перед прошлым стартом", "Сейчас / к старту", "Разница"), metric_rows)

    def reading(weather, name, unit):
        return f"{weather[name]:.1f} {unit}".replace(".", ",") if name in weather else "—"

    if comparison:
        def venue_name(venue):
            return venue.name or "—"

        def kind_text(options, venue):
            kind = rink_kind(options, venue)
            if options.get("kind") in KINDS[1:]:
                return kind + " · вручную"
            return (kind + " · " + venue.source) if kind else "Тип не найден"

        def altitude_text(altitude, venue):
            if altitude is None:
                return "—"
            source = venue.source if venue.altitude is not None else "оценка Open-Meteo / Copernicus"
            return f"{altitude:.0f} м · {source}"

        def best_time(marks, gender, *, official=False):
            best = min((mark for mark in marks if mark.gender == gender and (mark.official or not official)),
                       key=lambda mark: mark.time, default=None)
            return f"{clock_time(best.time, 2)} · {best.day:%d.%m.%Y}" if best else "—"

        same_track = (comparison.previous.track is not None and comparison.target.track is not None
                      and comparison.previous.track.id == comparison.target.track.id)
        record_note = f"Общих спортсменов: {comparison.athletes}."
        if same_track:
            record_note = "Один и тот же каток."
        elif comparison.fraction is None:
            record_note += " Для поправки нужны высоты обоих катков и минимум четыре сопоставимых спортсмена."
        if comparison.partial:
            record_note += " Некоторые сезонные таблицы недоступны."
        table("Катки и лучшие результаты за три года",
              f"Период с {three_year_start(today):%d.%m.%Y} по {today:%d.%m.%Y}. "
              "Используем историю рекордов и сезонные топ-20 SpeedSkatingResults. Для поправки сравниваем лучшие "
              "времена одних и тех же спортсменов в одном сезоне на обоих катках. Вычитаем поправку на высоту "
              "и уменьшаем вклад малой выборки. Строка рекорда может быть пустой, если его не обновляли в этот период. "
              + record_note,
              ("Показатель", "Прошлый старт", "Будущий старт", "Поправка"),
              [("Каток", venue_name(comparison.previous), venue_name(comparison.target), "—"),
               ("Тип", kind_text(past_options, comparison.previous), kind_text(target_options, comparison.target), "—"),
               ("Высота над уровнем моря", altitude_text(comparison.past_altitude, comparison.previous),
                altitude_text(comparison.future_altitude, comparison.target), format_delta(factors["Высота катка"])),
               ("Лучшее время · мужчины", best_time(comparison.past_marks, 1),
                best_time(comparison.future_marks, 1), "—"),
               ("Лучшее время · женщины", best_time(comparison.past_marks, 0),
                best_time(comparison.future_marks, 0), "—"),
               ("Рекорд в периоде · мужчины", best_time(comparison.past_marks, 1, official=True),
                best_time(comparison.future_marks, 1, official=True), "—"),
               ("Рекорд в периоде · женщины", best_time(comparison.past_marks, 0, official=True),
                best_time(comparison.future_marks, 0, official=True), "—"),
               ("Поправка по результатам", "—", "—", format_delta(factors["Результаты катков за 3 года"]))])

    weather_rows = [
        ("Место / источник", " · ".join(filter(None, (past.get("city"), past.get("source")))) or "—",
         " · ".join(filter(None, (future.get("city"), future.get("source")))) or "—", "Open-Meteo"),
        ("Давление у поверхности", reading(past, "pressure", "гПа"), reading(future, "pressure", "гПа"),
         format_delta(factors["Давление"])),
        ("Температура воздуха", reading(past, "temperature", "°C"), reading(future, "temperature", "°C"),
         format_delta(factors["Температура воздуха"]) if factors["Температура воздуха"] is not None else "Только для открытых катков"),
        ("Макс. ветер за день", reading(past, "wind", "км/ч"), reading(future, "wind", "км/ч"), "Справочно"),
        ("Оценка льда", str(past_options["ice"]) + " %" if past_options.get("ice") is not None else "—",
         str(target_options["ice"]) + " %" if target_options.get("ice") is not None else "—", format_delta(factors["Лёд"])),
    ]
    table("Погода и качество льда",
          "Погода — суточная оценка для города катка. Давление взято у поверхности, температура и ветер относятся "
          "к наружному воздуху. Если известны обе высоты, строка давления показывает разницу сверх высотной поправки. "
          "Лёд оценивается по вашим отметкам для обоих стартов.",
          ("Условие", "Прошлый старт", "Будущий старт", "Поправка"), weather_rows)

    def bind_wheel(widget):
        for event in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
            widget.bind(event, wheel, add="+")
        for child in widget.winfo_children():
            bind_wheel(child)

    bind_wheel(canvas)
    if not app.busy:
        update_weather(app, today)
