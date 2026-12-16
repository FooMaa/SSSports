"""A transparent scenario model with separate race and Garmin inputs."""
from dataclasses import dataclass
from datetime import date, timedelta
from math import exp, sqrt
from statistics import median

from .training import DAILY_RETENTION, preparation


def clamp(value, lower, upper):
    return min(upper, max(lower, value))


@dataclass(frozen=True)
class Intensity:
    name: str
    detail: str
    relative_load: float


REST = Intensity("Отдых", "Без дополнительной нагрузки", 0)
LIGHT = Intensity("Лёгкая", "Лёгкая техника или спокойная аэробная работа", 0.30)
MODERATE = Intensity("Умеренная", "Привычный объём в устойчивом темпе", 0.75)
HIGH = Intensity("Интенсивная", "Привычная скоростная работа с восстановлением", 1.15)
RACE = Intensity("Старт", "Привычная разминка перед дистанцией", 0)


@dataclass(frozen=True)
class Point:
    day: date
    time: float
    margin: float
    intensity: Intensity
    recovery: float = 0.0
    fatigue: float = 0.0
    fatigue_index: float = 0.0
    plan_effect: float = 0.0
    limit_effect: float = 0.0


@dataclass(frozen=True)
class BaselineDay:
    day: date
    median_time: float
    used_time: float
    weight: float
    starts: int
    venues: str = ""


@dataclass(frozen=True)
class Forecast:
    points: list[Point]
    baseline: float
    race_count: int
    signals: int
    reasons: list[str]
    alternatives: list[tuple[Intensity, float]]
    baseline_days: list[BaselineDay]
    target_kind: str | None
    excluded: list[dict]
    rink_note: str


def dated_rows(daily, today, first, last):
    return [daily.get((today - timedelta(days=offset)).isoformat(), {})
            for offset in range(first, last + 1)]


def values(rows, key):
    return [row[key] for row in rows if key in row]


@dataclass(frozen=True)
class RecoveryReading:
    label: str
    unit: str
    day: date | None
    value: float | None
    normal: float | None
    debt: float | None


def recovery_readings(daily, day, *, before_race=False):
    reference = dated_rows(daily, day, 2, 29)
    rules = {
        "sleep": ("Сон", "ч", 1.3, 0.38, -1, 4),
        "hrv": ("ВСР", "мс", 0.20, 0.40, -1, 5),
        "rhr": ("Пульс покоя", "уд/мин", 6, 0.35, 1, 5),
        "stress": ("Стресс", "", 18, 0.16, 1, 5),
        "battery": ("Body Battery", "", 22, 0.19, -1, 5),
        "weight": ("Вес", "кг", 0.06, 0.10, 0, 3),
    }
    readings = {}
    for key, (label, unit, scale, weight, direction, minimum) in rules.items():
        first = 1 if before_race and key not in ("sleep", "hrv", "weight") else 0
        fresh = [(day - timedelta(days=offset), row[key])
                 for offset, row in enumerate(dated_rows(daily, day, first, 1), start=first)
                 if key in row]
        observed, value = fresh[0] if fresh else (None, None)
        history = values(reference, key)
        normal = median(history) if len(history) >= minimum else None
        debt = None
        if value is not None and normal is not None:
            divisor = normal * scale if key in ("hrv", "weight") else scale
            deviation = (value - normal) / divisor
            deviation = deviation * direction if direction else abs(deviation)
            debt = weight * clamp(deviation, -0.75, 1.5)
        readings[key] = RecoveryReading(label, unit, observed, value, normal, debt)
    return readings


def recovery(daily, today):
    readings = recovery_readings(daily, today)
    used = {key for key, row in readings.items() if row.debt is not None}
    reasons = [f"{row.label} отклоняется от личной нормы" for row in readings.values()
               if row.debt is not None and row.debt >= 0.12]
    return recovery_debt(readings), used, reasons


def recovery_debt(readings):
    return clamp(sum(row.debt or 0 for row in readings.values()), -0.8, 1.6)


def recovery_seconds(baseline, debt, days_ahead):
    return baseline * 0.006 * debt * exp(-days_ahead / 2.2)


def compare_recovery(current, historical, baseline, days_ahead):
    """Compare only shared signals, exposing the same aggregate cap as the forecast."""
    paired_now = {key: row for key, row in current.items()
                  if row.debt is not None and historical[key].debt is not None}
    paired_past = {key: historical[key] for key in paired_now}
    factor = baseline * 0.006
    decay = exp(-days_ahead / 2.2)
    individual = {key: factor * (decay * row.debt - paired_past[key].debt)
                  for key, row in paired_now.items()}
    now = factor * decay * recovery_debt(paired_now)
    past = factor * recovery_debt(paired_past)
    return individual, now, past, now - past - sum(individual.values())


def load_state(daily, day, *, before_race=False):
    state = preparation(daily, day, before_race=before_race)
    return state["known"], state["typical"], state["started"], state["fatigue"]


def fatigue_coefficient(distance):
    return 0.008 + 0.003 * clamp(distance / 5000, 0.18, 1.0)


def forecast(races, distance, daily, today, target_days, *, target_kind=None):
    cutoff = (today - timedelta(days=120)).isoformat()
    recent_marks = sorted((row for row in races if row["distance"] == distance
                           and cutoff <= row["date"] <= today.isoformat()),
                          key=lambda row: row["date"], reverse=True)
    # Select comparable starts before aggregating, trimming outliers or limiting dates.
    matches = [row for row in recent_marks if target_kind and row.get("kind") == target_kind]
    unknown = [row for row in recent_marks if not row.get("kind")]
    excluded = []
    fallback = False
    if not target_kind:
        marks = recent_marks
        rink_note = "Тип будущего катка неизвестен. В базе все типы. Выберите тип в разделе «Анализ»."
    elif matches:
        marks = matches
        rink_note = f"{target_kind} каток. В базе только старты на катках того же типа."
    else:
        fallback = True
        marks = unknown or recent_marks
        source = "с неизвестным типом катка" if unknown else "на другом типе катка"
        rink_note = f"{target_kind} каток. Нет сопоставимых стартов за 120 дней. Предварительная оценка по забегам {source}."
    if marks is not recent_marks:
        excluded = [row for row in recent_marks if row not in marks]
        if excluded:
            rink_note += f" Исключено забегов — {len(excluded)}."
    distinct = {}
    for row in marks:
        distinct.setdefault(row["date"], []).append(row)
    recent = [(date.fromisoformat(day), median(r["seconds"] for r in rows))
              for day, rows in list(distinct.items())[:12]]
    if not recent:
        return None

    times = [time for _, time in recent]
    weights = [exp(-(today - day).days / 45) for day, _ in recent]
    middle = median(times)
    trimmed = [clamp(time, middle * 0.94, middle * 1.06) for time in times]
    total_weight = sum(weights)
    baseline = sum(time * weight for time, weight in zip(trimmed, weights)) / total_weight
    baseline_days = []
    for (day, time), used, weight in zip(recent, trimmed, weights):
        rows = distinct[day.isoformat()]
        labels = dict.fromkeys(f'{row.get("location") or "—"} · {row.get("kind") or "тип неизвестен"}'
                               for row in rows)
        baseline_days.append(BaselineDay(day, time, used, weight / total_weight, len(rows), ", ".join(labels)))
    spread = 1.48 * median(abs(time - middle) for time in times)
    stale_days = (today - recent[0][0]).days
    debt, signals, reasons = recovery(daily, today)
    load_known, typical, started, fatigue = load_state(daily, today)
    if fatigue > 0.85:
        reasons.append("Накопилась нагрузка последних дней")
    if len(signals & {"sleep", "hrv", "rhr"}) < 2:
        reasons.append("Мало свежих данных по восстановлению")
    if not load_known:
        reasons.append("Неполная история нагрузки · учтены доступные занятия")
    if len(times) < 3:
        reasons.append("Меньше трёх дат забегов за 120 дней")

    strong_data = load_known and len(signals & {"sleep", "hrv", "rhr"}) >= 2
    def contributions(day, tired, stimulus):
        recovery_effect = recovery_seconds(baseline, debt, day)
        fatigue_seconds = baseline * fatigue_coefficient(distance) * tired
        plan_seconds = -0.009 * baseline * stimulus
        change = recovery_effect + fatigue_seconds + plan_seconds
        limit = clamp(change, -0.025 * baseline, 0.045 * baseline) - change
        return recovery_effect, fatigue_seconds, plan_seconds, limit

    def estimate(day, tired, stimulus):
        return baseline + sum(contributions(day, tired, stimulus))

    def advance(tired, stimulus, intensity):
        load = intensity.relative_load
        return (tired + 0.90 * load ** 1.5) * DAILY_RETENTION, stimulus * 0.81 + 0.39 * load

    # Each state holds a plan and the modeled state at the next morning.
    states = [((), fatigue, 0.0, (estimate(0, fatigue, 0),))]
    for day in range(target_days):
        candidates = [REST]
        if load_known and (day > 0 or started < max(typical, 5) * 0.75):
            candidates.append(LIGHT)
        if strong_data and (day > 0 or started < max(typical, 5) * 0.25):
            if target_days - day >= 2 and (day > 0 or debt < 0.55):
                candidates.append(MODERATE)
            if target_days - day >= 4 and (day > 0 or debt < 0.25):
                candidates.append(HIGH)
        next_states = []
        for plan, tired, stimulus, trajectory in states:
            for intensity in candidates:
                if intensity in (MODERATE, HIGH) and (tired >= 0.8 or (plan and plan[-1] in (MODERATE, HIGH))):
                    continue
                next_tired, next_stimulus = advance(tired, stimulus, intensity)
                next_states.append((plan + (intensity,), next_tired, next_stimulus,
                                    trajectory + (estimate(day + 1, next_tired, next_stimulus),)))
        states = next_states
    fastest = min(state[-1][-1] for state in states)
    tolerance = max(0.05, baseline * 0.0007)
    close_plans = [state for state in states if state[-1][-1] <= fastest + tolerance]
    best = min(close_plans, key=lambda state: (sum(day.relative_load for day in state[0]), state[-1][-1]))
    plan, _, _, trajectory = best
    alternatives = {}
    for candidate, *_, times_for_plan in states:
        if candidate:
            intensity = candidate[0]
            alternatives[intensity] = min(alternatives.get(intensity, float("inf")), times_for_plan[-1])
    minimum_margin = 0.015 if len(times) >= 3 else 0.035
    if fallback:
        minimum_margin = max(minimum_margin, 0.05)
    race_margin = max(spread, baseline * minimum_margin)
    missing_margin = 0.0 if strong_data else 0.009
    points = []
    tired, stimulus = fatigue, 0.0
    for day, seconds in enumerate(trajectory):
        margin = sqrt(race_margin ** 2 + (baseline * (missing_margin + stale_days / 6000 + day * 0.0015)) ** 2)
        intensity = plan[day] if day < target_days else RACE
        recovery_effect, fatigue_seconds, plan_seconds, limit = contributions(day, tired, stimulus)
        points.append(Point(today + timedelta(days=day), seconds, margin, intensity,
                            recovery_effect, fatigue_seconds, tired, plan_seconds, limit))
        tired, stimulus = advance(tired, stimulus, intensity)
    return Forecast(points, baseline, len(times), len(signals), reasons,
                    sorted(alternatives.items(), key=lambda entry: entry[1]), baseline_days, target_kind, excluded, rink_note)


def clock_time(seconds, digits=1):
    units = 10 ** digits
    minutes, remainder = divmod(round(max(seconds, 0) * units), 60 * units)
    width = digits + 3 if minutes else 0
    value = f"{remainder / units:0{width}.{digits}f}".replace(".", ",")
    return f"{minutes}:{value}" if minutes else value
