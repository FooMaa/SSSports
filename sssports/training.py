"""Combine local workout notes with Garmin summaries, keeping raw imports intact."""
from datetime import date, datetime, timedelta
from math import exp, isfinite
from statistics import median
import re

SPORTS = ("Лёд", "Вело", "Силовая", "Бег", "Ролики", "Имитация", "Прыжки",
          "Лыжи", "Плавание", "ОФП", "Восстановление", "Другое")
BLOCKS = ("Круги", "Ускорения", "Отрезки", "Упражнение")
WINDOW = 7
DAILY_RETENTION = .55


def sport_name(key, name=""):
    if key in ("other", "indoor_cardio", "cardio", ""):
        name = name.casefold()
        if re.search(r"\b(ролик\w*|inline|roller\w*)\b", name):
            return "Ролики"
        if re.search(r"\b(л[её]д|льду|коньк\w*|конькобеж\w*|(?:ice |speed ?)?skating)\b", name):
            return "Лёд"
    for label, fragments in (
        ("Ролики", ("inline", "roller")), ("Лёд", ("ice_skating", "speed_skating")),
        ("Вело", ("cycling", "biking", "bike")), ("Силовая", ("strength", "weight_training")),
        ("Бег", ("running",)), ("Лыжи", ("skiing",)), ("Плавание", ("swimming",)),
        ("ОФП", ("cardio", "hiit")), ("Восстановление", ("yoga", "stretching", "walking")),
    ):
        if any(fragment in key for fragment in fragments):
            return label
    return "Другое"


def numeric(text, title, low, high, *, integer=False, optional=False):
    text = str(text).strip().replace(",", ".")
    if optional and not text:
        return None
    try:
        value = float(text)
        if isfinite(value) and low <= value <= high and (not integer or value.is_integer()):
            return int(value) if integer else value
    except ValueError:
        pass
    kind = "целое число" if integer else "число"
    raise ValueError(f"{title} — {kind} от {low} до {high}.")


def seconds(text):
    parts = text.split(":")
    if len(parts) == 1:
        return numeric(text, "Время в секундах", 0.01, 86400)
    if len(parts) != 2:
        raise ValueError("Введите секунды или минуты и секунды, например 1:15,2.")
    return (60 * numeric(parts[0], "Минуты", 0, 1440, integer=True)
            + numeric(parts[1], "Секунды", 0, 59.999))


def make_block(kind, count, *, times="", meters="", watts="", rest="", exercise="", reps="", kg=""):
    count = numeric(count, "Количество", 1, 1000, integer=True)
    if kind == "Упражнение":
        if not exercise.strip():
            raise ValueError("Укажите название упражнения.")
        return dict(kind=kind, count=count, exercise=exercise.strip(),
                    reps=numeric(reps, "Повторения", 1, 1000, integer=True),
                    kg=numeric(kg or "0", "Вес в кг", 0, 1000))
    durations = [seconds(item) for item in times.split()]
    if len(durations) not in (1, count) or min(durations) <= 0:
        raise ValueError("Укажите одно время на все повторы или время каждого через пробел.")
    return dict(kind=kind, count=count, times=durations,
                meters=numeric(meters, "Длина в метрах", 1, 500000, optional=kind != "Круги"),
                watts=numeric(watts, "Мощность в ваттах", 1, 4000, optional=True),
                rest=numeric(rest, "Пауза в секундах", 0, 7200, optional=True) or 0)


def work_seconds(block):
    return sum(block["times"]) * block["count"] / len(block["times"])


def validate_entry(entry, today):
    try:
        stamp = datetime.strptime(entry["date"] + " " + entry["time"], "%Y-%m-%d %H:%M")
        if stamp.strftime("%Y-%m-%d %H:%M") != entry["date"] + " " + entry["time"]:
            raise ValueError
    except ValueError:
        raise ValueError("Укажите дату ГГГГ-ММ-ДД и время ЧЧ:ММ.") from None
    if stamp.date() > today:
        raise ValueError("В дневник можно внести только прошедшие дни или сегодня.")
    timed = [b for b in entry["blocks"] if "times" in b]
    elapsed = sum(work_seconds(b) + (b["count"] - 1) * b["rest"] for b in timed)
    if elapsed > entry["minutes"] * 60 + 1:
        raise ValueError("Время отрезков с паузами больше длительности занятия.")
    if entry.get("hr") and entry.get("peak") and entry["hr"] > entry["peak"]:
        raise ValueError("Средний пульс выше максимального.")


def block_text(b):
    n = b["count"]
    if "exercise" in b:
        return f'{b["exercise"]} · {n} × {b["reps"]} × {b["kg"]:g} кг'
    length = f' по {b["meters"]:g} м' if b["meters"] else ""
    power = f' · {b["watts"]:g} Вт' if b["watts"] else ""
    pause = f' · пауза {b["rest"]:g} с' if b["rest"] else ""
    times = " / ".join(f"{t:g}" for t in b["times"]).replace(".", ",")
    return f'{b["kind"]} · {n}{length} · {times} с{power}{pause}'


def measure(s):
    """Bounded scenario load, in the same units as legacy minutes × effort²."""
    hr, minutes = s.get("hr"), s["minutes"]
    low, high = s.get("resting"), s.get("maximum")
    if hr and low and high and low < high:
        effort, source = (hr - low) / (high - low), f"резерв ЧСС {low:g}–{high:g}"
    elif hr:
        low, high = low or 50, high or 200
        if high <= low:
            low, high = 50, 200
        effort, source = (hr - low) / (high - low), f"ЧСС, шкала {low:g}–{high:g}"
    elif s.get("effect"):
        effort, source = 0.25 + 0.15 * s["effect"], "эффект Garmin"
    else:
        effort, source = 0.5, "только время"
    rate = min(1, max(0.15, effort)) ** 2
    zones = s.get("zones", [])
    if sum(zones):
        zone_rate = sum(t * w for t, w in zip(zones, (.10, .22, .40, .65, .90))) / sum(zones)
        weight = min(1, sum(zones) / minutes) * (0.65 if hr else 1)
        rate += weight * (zone_rate - rate)
        source = source + " + зоны" if hr or s.get("effect") else "зоны"
    if s.get("rpe"):
        weight = 0.35 if hr or sum(zones) or s.get("effect") else 1
        rate += weight * (s["rpe"] / 10 - rate)
        source = source + " + усилие" if weight < 1 else "усилие"
    base = minutes * rate
    extra = volume = repeats = laps = work = meters = 0
    strength = False
    for b in s.get("blocks", []):
        if "exercise" in b:
            strength = True
            reps = b["count"] * b["reps"]
            volume += reps * b["kg"]
            repeats += reps
        else:
            duration = work_seconds(b) / 60
            work += duration
            meters += (b["meters"] or 0) * b["count"]
            if b["kind"] == "Круги":
                laps += b["count"]
            intensity = 0.75 if b["kind"] == "Ускорения" else 0.35
            if b["watts"]:
                intensity = min(1, b["watts"] / 400)
            elif s["sport"] in ("Лёд", "Ролики") and b["meters"]:
                # Work duration × squared speed, evaluated separately for each split.
                intensity = sum(t * min(1, b["meters"] / t / 14) ** 2
                                for t in b["times"]) / sum(b["times"])
            density = duration / (duration + b["rest"] * (b["count"] - 1) / 60)
            extra += duration * intensity * (0.5 + 0.5 * density)
    if not strength:
        volume, repeats = s.get("volume", 0), s.get("reps", 0)
    extra = min(minutes * .25, extra * .3 + volume / 500 + repeats / 30)
    return dict(load=base + extra, base=base, extra=extra, source=source, volume=volume, reps=repeats,
                laps=laps, work=work, meters=meters)


def describe(s):
    parts = []
    if s["laps"]:
        lap_time = sum(work_seconds(b) for b in s["blocks"] if b["kind"] == "Круги")
        parts.append(f'{s["laps"]} кр. по {lap_time / s["laps"]:.2f} с в среднем')
    intervals = [b for b in s.get("blocks", []) if b["kind"] in ("Ускорения", "Отрезки")]
    if intervals:
        parts.append(f'{sum(b["count"] for b in intervals)} отр.')
        powers = [b["watts"] for b in intervals if b["watts"]]
        if powers:
            parts.append(f'до {max(powers):g} Вт')
    if s["meters"]:
        parts.append(f'{s["meters"]/1000:g} км по отрезкам')
    elif s.get("distance"):
        parts.append(f'{s["distance"]/1000:.2f} км')
    if s["work"]:
        parts.append(f'{s["work"]:.1f} мин работы')
    if s["reps"]:
        names = list(dict.fromkeys(b["exercise"] for b in s.get("blocks", []) if "exercise" in b))
        if names:
            parts.append(", ".join(names))
        parts.append(f'{s["reps"]} повт. · {s["volume"]:g} кг' if s["volume"] else f'{s["reps"]} повт.')
    if s.get("power"):
        parts.append(f'{s["power"]:g} Вт в среднем')
    if s.get("rpe"):
        parts.append(f'усилие {s["rpe"]}/10')
    return " · ".join(parts) or "Без отрезков"


def pulse(s):
    value = lambda key: f'{s[key]:.0f}' if s.get(key) else "—"
    text = f'{value("hr")} / {value("peak")}'
    if sum(s.get("zones", [])):
        text += f' · З4–5 {sum(s["zones"][3:]):.1f} мин'
    return text


def matches(note, activity):
    def minute(t):
        return int(t[:2]) * 60 + int(t[3:5])
    return (note["date"] == activity["date"] and note["sport"] == activity["sport"]
            and abs(minute(note["time"]) - minute(activity["time"])) <= 20
            and abs(note["minutes"] - activity["minutes"]) <= max(3, activity["minutes"] * .15))


def combine(activities, notes):
    """Explicit links win. Infer a pair only when unique in both directions."""
    by_id = {a["id"]: a for a in activities}
    links = {n["id"]: n["link"] for n in notes if n.get("link") in by_id}
    available = [a for a in by_id.values() if a["id"] not in links.values()]
    candidates = {n["id"]: [a["id"] for a in available if matches(n, a)]
                  for n in notes if n.get("link") == "auto"}
    for key, ids in candidates.items():
        if len(ids) == 1 and sum(ids[0] in other for other in candidates.values()) == 1:
            links[key] = ids[0]
    result = []
    for n in notes:
        a = by_id.get(links.get(n["id"]), {})
        s = {**a, **n, "activity": a.get("id"), "note": n["id"]}
        if a:
            for field in ("hr", "peak"):
                s[field] = a.get(field) or n.get(field)
            s["origin"] = "Автосвязь" if n["link"] == "auto" else "Garmin + дневник"
        elif n.get("link") not in ("auto", None):
            s["origin"] = "Связь потеряна"
        elif candidates.get(n["id"]):
            s["origin"] = "Уточните связь"
            s["pending"] = True
        else:
            s["origin"] = "Дневник"
        result.append(s)
    for a in available:
        if a["id"] not in links.values():
            result.append({**a, "activity": a["id"], "origin": "Garmin"})
    for s in result:
        s.update(measure(s))
    return sorted(result, key=lambda s: (s["date"], s["time"]), reverse=True)


def imported_activities(data):
    """Use only previously available resting HR if Garmin omitted it in zone settings."""
    daily = data.get("daily", {})
    result = []
    for day, row in daily.items():
        for activity in row.get("activities", []):
            if not activity.get("resting") and activity.get("hr"):
                stamp = date.fromisoformat(day)
                reference = [daily.get((stamp - timedelta(days=i)).isoformat(), {}).get("rhr")
                             for i in range(1, 29)]
                valid = [v for v in reference if v and 20 <= v <= 100]
                if len(valid) >= 5:
                    activity = {**activity, "resting": median(valid)}
            result.append(activity)
    return result


def training_days(data, *, sessions=None):
    if sessions is None:
        sessions = combine(imported_activities(data), data.get("diary", []))
    daily = {day: dict(row) for day, row in data.get("daily", {}).items()}
    for s in sessions:
        if s.get("pending"):
            continue
        day = daily.setdefault(s["date"], {})
        if "sessions" not in day:
            # Replace the aggregate for this day. Never add a diary session
            # to a legacy total whose constituent activities are unknown.
            day.update(sessions=[], minutes=0, load=0)
        day["sessions"].append(s)
        day["minutes"] += s["minutes"]
        day["load"] += s["load"]
    return daily


def preparation(daily, day, *, before_race=False):
    """Rows used in the actual forecast. Never include a past race day."""
    def prior(i):
        return daily.get((day - timedelta(days=i)).isoformat(), {})
    history = [prior(i)["load"] for i in range(WINDOW + 1, WINDOW + 29) if "load" in prior(i)]
    active = [v for v in history if v > 0]
    fallback = len(active) < 3 or len(history) < 10
    typical = 15 if fallback else max(5, median(active))
    start = 1 if before_race else 0
    rows = []
    covered = 0
    for offset in range(start, WINDOW + 1):
        row = prior(offset)
        if "load" not in row:
            continue
        if "activities" in row or not row.get("sessions"):
            covered += 1
        weight = .45 * (exp(-offset / 1.7) if offset else .75) / typical
        for session in row.get("sessions") or ([{"date": (day - timedelta(days=offset)).isoformat(),
                                               "load": row["load"], "minutes": row.get("minutes", 0),
                                               "sport": "Сумма за день", "origin": "Архив"}] if row["load"] else []):
            rows.append((session, session["load"] * weight))
    total = sum(v for _, v in rows)
    cap = min(1, 2.5 / total) if total else 1
    return dict(known=covered == WINDOW + 1 - start and not fallback,
                covered=covered, typical=typical, fallback=fallback,
                started=0 if before_race else prior(0).get("load", 0),
                fatigue=total * cap, rows=[(s, v * cap) for s, v in rows], cap=cap)


def sport_summary(state, scale, horizon=0):
    """Split the fatigue estimate by sport without adding the planned sessions."""
    groups = {}
    for session, index in state["rows"]:
        row = groups.setdefault(session["sport"], dict(minutes=0, hr_minutes=0, beats=0, seconds=0))
        minutes = session["minutes"]
        row["minutes"] += minutes
        if session.get("hr"):
            row["beats"] += session["hr"] * minutes
            row["hr_minutes"] += minutes
        row["seconds"] += scale * index * DAILY_RETENTION ** horizon
    return groups
