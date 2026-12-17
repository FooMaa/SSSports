"""Shared analysis for the desktop view and the printable report."""
from dataclasses import dataclass, replace
from datetime import date, timedelta

from .conditions import compare_track_marks, comparison_factors, recent_starts
from .model import (clock_time, compare_recovery, fatigue_coefficient, recovery_readings,
                    recovery_seconds)
from .sources import SourceError
from .training import DAILY_RETENTION, WINDOW, describe, preparation, pulse, sport_summary, training_days
from .venues import Track, TrackMark, Venue, isu_venues, resolve_venue, three_year_start, track_directory, venue_records
from .venues import kind_catalog, race_kind, target_kind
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
    catalog: dict | None = None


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
                           future_marks, fraction, athletes, bool(failed), kind_catalog(tracks, catalog)))


def race_choice(app, today):
    races = recent_starts(app.data["skater"]["races"], int(app.distance.get()), today)
    if not races:
        return [], None
    target = app.data.get("start_conditions", {}).get("rink") or races[0].get("location", "")
    kind = target_kind(app.data, target)
    cutoff = (today - timedelta(days=120)).isoformat()
    preferred = next((r for r in races if r["date"] >= cutoff and kind and race_kind(app.data, r) == kind), races[0])
    race = next((row for row in races if row == app.comparison_race), preferred)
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


def environment(app, today, baseline, day, *, context=None):
    context = context or scenario(app, today)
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
    past_kind = rink_kind(past_options, None) or (race_kind(app.data, context[0]) if context[0] else None)
    past_kind = past_kind or rink_kind(past_options, prior)
    future_kind = target_kind(app.data, context[1]) or rink_kind(target_options, target)
    if context[0] and context[1] == context[0].get("location") and not past_kind:
        past_kind = future_kind
    factors = comparison_factors(
        baseline, past, future, past_options.get("ice"), target_options.get("ice"),
        past_kind == future_kind == "Открытый",
        past_altitude=comparison.past_altitude if comparison else None,
        future_altitude=comparison.future_altitude if comparison else None,
        rink_fraction=comparison.fraction if comparison else None,
    )
    if past_kind and future_kind and past_kind != future_kind:
        # Keep the weather and track tables visible, without transferring conditions
        # of an explicitly selected outdoor race onto an indoor baseline (or vice versa).
        factors = {name: None for name in factors}
    elif not past_kind or not future_kind:
        factors["Результаты катков за 3 года"] = None
    return factors, past, future


def with_environment(app, today, result):
    if result is None:
        return None
    points = []
    correction = 0.0
    context = scenario(app, today)
    for point in result.points:
        factors, _, _ = environment(app, today, result.baseline, point.day, context=context)
        correction = sum(value or 0 for value in factors.values())
        points.append(replace(point, time=point.time + correction))
    return replace(result, points=points,
                   alternatives=[(option, seconds + correction) for option, seconds in result.alternatives])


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


@dataclass(frozen=True)
class Section:
    title: str
    description: str
    headers: tuple
    rows: list


@dataclass(frozen=True)
class Report:
    athlete: str
    distance: int
    created: date
    target_day: date
    rink: str
    kind: str
    past_day: date
    past_rink: str
    previous: float
    projected: float | None
    interval: str
    explanation: str
    readiness: str
    rink_note: str
    conditions_note: str
    effects: list
    sections: dict
    plan: list

    @property
    def difference(self):
        return displayed_gap(self.projected, self.previous)


def displayed_gap(projected, previous):
    # Use the same centiseconds the skater sees in the two clocks.
    return (round(projected * 100) - round(previous * 100)) / 100


def explain_difference(effects, difference):
    if abs(difference) < .005:
        return "До сотой секунды прогноз совпадает с прошлым результатом."
    pieces = []
    for slower in (difference > 0, difference < 0):
        subset = [(name, value) for name, value in effects if abs(value) >= .005 and (value > 0) == slower]
        if subset:
            name, value = max(subset, key=lambda pair: abs(pair[1]))
            amount = format_delta(abs(value)).lstrip("+")
            if name == "База по забегам":
                direction = "медленнее" if slower else "быстрее"
                pieces.append(f"По недавним забегам базовое время на {amount} {direction} прошлого старта.")
            else:
                verb = "добавляет" if slower else "сокращает время на"
                if name in ("Проведённые тренировки", "Результаты катков за 3 года"):
                    verb = "добавляют" if slower else "сокращают время на"
                pieces.append(f"{name} {verb} {amount}.")
    return " ".join(pieces)


def build_report(app, today, result, *, daily=None):
    context = scenario(app, today)
    reference, rink, past_city, past_day, target_options, past_options = context
    if not reference:
        return None
    comparison = rink_comparison(app, today, context)
    sections = {}
    effects = []
    final = None
    interval = readiness_text = explanation_text = ""
    conditions_note = ""
    if not comparison:
        conditions_note = "Данные катков пока недоступны."

    past_type = race_kind(app.data, reference) or (comparison.previous.kind if comparison else None)
    future_type = target_kind(app.data, rink) or (comparison.target.kind if comparison else None)
    mixed = past_type and future_type and past_type != future_type
    if mixed:
        conditions_note = "Типы катков различаются. Условия и рекорды прошлого старта на прогноз не влияют."
    point = result.points[-1] if result else None
    target_day = today if point is None else point.day
    factors, past, future = environment(app, today, result.baseline if result else 0, target_day, context=context)
    if not mixed and (not future or not past):
        conditions_note += " Для сравнения погоды не хватает данных."
    if result is None:
        factors = {label: None for label in factors}
    current = recovery_readings(app.data.get("daily", {}), today)
    historical = recovery_readings(app.data.get("daily", {}), past_day, before_race=True)
    if daily is None:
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

    weather_delta = sum(value or 0 for value in factors.values())
    individual = {}
    recovery_rows = []
    load_comparable = historical_load and current_load
    if point:
        final = point.time + weather_delta
        previous_time = reference["seconds"]
        base_gap = result.baseline - previous_time
        interval = f"{clock_time(final - point.margin, 2)} – {clock_time(final + point.margin, 2)}"
        individual, now, past_recovery, recovery_limit = compare_recovery(
            current, historical, result.baseline, (target_day - today).days,
        )
        recovery_gap = now - past_recovery
        past_load = scale * historic_fatigue
        fatigue_gap = point.fatigue - past_load if load_comparable else None
        readiness = recovery_gap + (fatigue_gap or 0)
        if individual or load_comparable:
            direction = "хуже" if readiness > 0.05 else "лучше" if readiness < -0.05 else "почти не изменилась"
            readiness_text = f"Готовность по сопоставимым данным {direction} ({format_delta(readiness)})."
            if individual:
                readiness_text += f" Восстановление {format_delta(recovery_gap)}."
            if load_comparable:
                readiness_text += f" Утомление {format_delta(fatigue_gap)}."
            else:
                readiness_text += " Для сравнения нагрузки не хватает данных."
        else:
            readiness_text = "Для сравнения готовности не хватает общих данных Garmin."

        def contribution(label, value, reason):
            if value is not None:
                effects.append((label, value))
            return label, format_delta(value) if value is not None else "Нет данных", reason

        rows = [contribution("База по забегам", base_gap, f"База {clock_time(result.baseline, 2)} минус результат {clock_time(previous_time, 2)}.")]
        raw = {}
        for key, reading in current.items():
            raw[key] = recovery_seconds(result.baseline, reading.debt, (target_day - today).days) if reading.debt is not None else None
            reason = metric_text(reading) if raw[key] is not None else "Нет свежего замера или личной нормы."
            rows.append(contribution(reading.label, raw[key], reason))
        cap = point.recovery - sum(value or 0 for value in raw.values())
        if abs(cap) > 1e-9:
            rows.append(contribution("Ограничение восстановления", cap,
                                     "Модель ограничила сумму поправок отдельных метрик Garmin."))
        rows.append(contribution("Проведённые тренировки", recorded if current_load or recent["rows"] else None,
                                 f'Занятий за неделю и сегодня — {len(recent["rows"])}. '
                                 + ("Подробнее в разделе «Тренировки»." if current_load else "История неполная.")))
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
        if abs(point.limit_effect) > 1e-9:
            rows.append(contribution("Ограничение прогноза", point.limit_effect,
                                     "Ограничение общей поправки модели."))
        difference = displayed_gap(final, previous_time)
        explanation_text = explain_difference(effects, difference)
        contributions = dict(effects)
        rows.sort(key=lambda row: -abs(contributions.get(row[0], 0)))
        rows.append(("Итого к прошлому старту", format_delta(difference),
                                 f"Прогноз {clock_time(final, 2)} и факт {clock_time(previous_time, 2)}."))
        sections["seconds"] = Section("Каждая секунда прогноза",
              "Плюс замедляет, минус ускоряет. Вклады округлены до сотых. "
              "Для Garmin указаны замер / личная норма и дата.",
              ("Компонент", "Разница", "Почему"), rows)

        trimmed = any(row.used_time != row.median_time for row in result.baseline_days)
        baseline_rows = [
            (f"{row.day:%d.%m.%Y} · {row.venues}" + (f" · {row.starts} забега" if row.starts > 1 else ""),
             clock_time(row.median_time, 2) + (f" → {clock_time(row.used_time, 2)}" if row.used_time != row.median_time else ""),
             f"{row.weight:.1%}".replace(".", ","),
             format_delta(row.weight * (row.used_time - previous_time)))
            for row in result.baseline_days
        ]
        sections["baseline"] = Section("Почему база отличается от прошлого результата",
              "База — взвешенное время по последним 12 датам в пределах 120 дней. Чем свежее забег, "
              "тем больше его вес. Для нескольких забегов за день берётся их медиана. "
              "Последний столбец показывает вклад каждой даты в разницу с выбранным стартом."
              + (" Стрелкой отмечено время после ограничения выбросов." if trimmed else ""),
              ("Дата и каток", "Время", "Вес даты", "Вклад к факту"), baseline_rows)
        if result.excluded:
            sections["excluded"] = Section("Какие забеги исключены",
                  "Эти результаты за 120 дней не влияют на базу, разброс времени и выбор плана.",
                  ("Дата", "Каток", "Тип", "Время · вес"),
                  [(date.fromisoformat(r["date"]).strftime("%d.%m.%Y"), r.get("location") or "—",
                    r.get("kind") or "Неизвестен", clock_time(r["seconds"], 2) + " · 0%")
                   for r in result.excluded])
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
        series = (f'{total(state, "laps")} кр. · ' + f'{total(state, "work"):.1f} мин'.replace(".", ",")
                  if total(state, "work") else "Нет записей о сериях")
        volume = total(state, "volume")
        strength = f'{total(state, "reps"):g} повт.' if total(state, "reps") else "—"
        if volume:
            strength += f' · {volume:g} кг'
        return [f'{len(rows)} · {total(state, "minutes"):.0f} мин', weighted_hr(state),
                f"{sum(zones):.1f} мин".replace(".", ",") if zones else "—", series, strength,
                f'{total(state, "load"):.1f}'.replace(".", ",") + " усл. ед.",
                f'{state["typical"]:.1f}'.replace(".", ",") + (" · ориентир" if state["fallback"] else " · личная"),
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

    sections["weekly"] = Section("Тренировки перед стартом", explanation,
                         ("Показатель", dates(past_day), dates(today)), weekly_rows)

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
        sections["sports"] = Section("Как изменилась нагрузка по видам спорта",
              "Показаны минуты, средний пульс и вклад в утомление с учётом сегодняшних занятий. Разница зависит от давности и личной нормы. "
              "План сюда не входит. При неполной истории разница скрыта. Суммы рассчитаны до округления.",
              ("Вид", "Перед прошлым стартом", "Сейчас / к старту", "Разница"), groups)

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
        sections["sessions" if state is recent else "older"] = Section(title, note, ("Дата и занятие", "Мин · ЧСС ср. / макс.", "Объём", "Нагрузка и вклад"), rows)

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
                        f"Индекс {historic_fatigue:.2f}".replace(".", ",") if historical_load else "Нет данных",
                        f"Индекс {point.fatigue_index:.2f}".replace(".", ",") if point and current_load else "Нет данных",
                        format_delta(fatigue_gap) if point and load_comparable else "Недостаточно данных"))
    sections["garmin"] = Section("Что изменилось в Garmin",
          "В ячейках: измерение / личная норма · дата измерения. В последнем столбце показана разница ко времени "
          "прошлого старта по общим метрикам. Модель ограничивает суммарную поправку восстановления, поэтому "
          "отдельные сигналы могут измениться, а итог остаться прежним. Нагрузка прошлого старта учитывает дни до него.",
          ("Показатель", "Перед прошлым стартом", "Сейчас / к старту", "Разница"), metric_rows)

    def reading(weather, name, unit):
        return f"{weather[name]:.1f} {unit}".replace(".", ",") if name in weather else "—"

    if comparison:
        def venue_name(venue):
            return venue.name or "—"

        def kind_text(options, venue, kind):
            if options.get("kind") in KINDS[1:]:
                return kind + " · вручную"
            return " · ".join(filter(None, (kind, venue.source))) if kind else "Тип не найден"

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
        if mixed or not past_type or not future_type:
            record_note += " Поправка по результатам применяется только при совпадении известных типов катка."
        elif same_track:
            record_note = "Один и тот же каток."
        elif comparison.fraction is None:
            record_note += " Для поправки нужны высоты обоих катков и минимум четыре сопоставимых спортсмена."
        if comparison.partial:
            record_note += " Некоторые сезонные таблицы недоступны."
        sections["venues"] = Section("Катки и лучшие результаты за три года",
              f"Период с {three_year_start(today):%d.%m.%Y} по {today:%d.%m.%Y}. "
              "Используем историю рекордов и сезонные топ-20 SpeedSkatingResults. Для поправки сравниваем лучшие "
              "времена одних и тех же спортсменов в одном сезоне на обоих катках. Вычитаем поправку на высоту "
              "и уменьшаем вклад малой выборки. Строка рекорда может быть пустой, если его не обновляли в этот период. "
              + record_note,
              ("Показатель", "Прошлый старт", "Будущий старт", "Поправка"),
              [("Каток", venue_name(comparison.previous), venue_name(comparison.target), "—"),
               ("Тип", kind_text(past_options, comparison.previous, past_type), kind_text(target_options, comparison.target, future_type), "—"),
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
    sections["weather"] = Section("Погода и качество льда",
          "Погода — суточная оценка для города катка. Давление взято у поверхности, температура и ветер относятся "
          "к наружному воздуху. Если известны обе высоты, строка давления показывает разницу сверх высотной поправки. "
          "Лёд оценивается по вашим отметкам для обоих стартов.",
          ("Условие", "Прошлый старт", "Будущий старт", "Поправка"), weather_rows)


    plan = [(p.day, p.intensity.name, p.time) for p in with_environment(app, today, result).points] if result else []
    return Report(app.data["skater"].get("name", ""), int(app.distance.get()), today, target_day,
                  rink, future_type or "Тип неизвестен", past_day, reference.get("location") or past_city,
                  reference["seconds"], final, interval, explanation_text, readiness_text,
                  result.rink_note if result else "", conditions_note.strip(), effects, sections, plan)
