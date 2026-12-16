"""Transparent start-to-start comparisons for air and rink conditions."""
from statistics import median

from .model import clamp


def altitude_fraction(past_altitude, future_altitude):
    if past_altitude is None or future_altitude is None:
        return None
    ratio = (1 - 2.25577e-5 * future_altitude) / (1 - 2.25577e-5 * past_altitude)
    return clamp(0.11 * (ratio ** 5.25588 - 1), -0.02, 0.02)


def comparison_factors(baseline, past, future, past_ice=None, target_ice=None, both_outdoor=False, *,
                       past_altitude=None, future_altitude=None, rink_fraction=None):
    pressure = temperature = ice = None
    height_fraction = altitude_fraction(past_altitude, future_altitude)
    height = baseline * height_fraction if height_fraction is not None else None
    if "pressure" in past and "pressure" in future:
        # A heuristic near the order of magnitude reported for junior long-track
        # skating (PMID 26390249). A positive difference means slower.
        pressure = baseline * clamp((future["pressure"] / past["pressure"] - 1) * 0.11, -0.02, 0.02)
        if height is not None:
            pressure -= height
    if both_outdoor and "temperature" in past and "temperature" in future:
        kelvin_ratio = (past["temperature"] + 273.15) / (future["temperature"] + 273.15)
        temperature = baseline * clamp(0.11 * (kelvin_ratio - 1), -0.012, 0.012)
    if past_ice is not None and target_ice is not None:
        ice = baseline * (target_ice - past_ice) / 100
    return {"Высота катка": height, "Давление": pressure, "Температура воздуха": temperature,
            "Результаты катков за 3 года": baseline * rink_fraction if rink_fraction is not None else None, "Лёд": ice}


def compare_track_marks(past, future, past_altitude, future_altitude):
    """Compare the best mark per skater and season, then give each skater one vote."""
    def best(marks):
        times = {}
        for mark in marks:
            key = mark.gender, mark.athlete, mark.season
            times[key] = min(times.get(key, mark.time), mark.time)
        return times

    previous, target = best(past), best(future)
    athletes = {}
    for gender, athlete, season in previous.keys() & target.keys():
        key = gender, athlete, season
        athletes.setdefault((gender, athlete), []).append(target[key] / previous[key] - 1)
    count = len(athletes)
    height = altitude_fraction(past_altitude, future_altitude)
    if count < 4 or height is None:
        return None, count
    difference = median(median(ratios) for ratios in athletes.values()) - height
    return clamp(difference * count / (count + 12), -0.01, 0.01), count


def recent_starts(races, distance, today):
    return [race for race in sorted(races, key=lambda row: row["date"], reverse=True)
            if race["distance"] == distance and race["date"] <= today.isoformat()]
