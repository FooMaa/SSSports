"""Clients for Garmin Connect Personal API and SpeedSkatingResults."""
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, timedelta
from html.parser import HTMLParser
import json
from math import isfinite
import re
from threading import Event
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from .training import measure, sport_name

GARMIN = "https://personal.connectapi.garmin.com"
GARMIN_KEY_PAGE = "https://connect.garmin.com/app/settings/personalApiToken"
SSR = "https://speedskatingresults.com"


class SourceError(ValueError):
    def __init__(self, message, status=None):
        super().__init__(message)
        self.status = status


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def request(base, path, query=None, *, auth=None, method="GET", response_type="json"):
    url = base + path + ("?" + urlencode(query) if query else "")
    accept = "application/json" if base == GARMIN and response_type == "json" else "*/*"
    headers = {"User-Agent": "SSSports/0.1", "Accept": accept}
    if auth:
        headers["Authorization"] = auth
    source = {GARMIN: "Garmin", SSR: "SpeedSkatingResults", "https://api.isuresults.eu": "ISU"}.get(base, "Источник")
    try:
        with build_opener(NoRedirect()).open(Request(url, headers=headers, method=method), timeout=12) as response:
            payload = response.read(8 * 1024 * 1024 + 1)
            encoding = response.headers.get_content_charset() or "utf-8"
        if len(payload) > 8 * 1024 * 1024:
            raise SourceError(f"{source}: ответ слишком большой.")
        if response_type == "json":
            return json.loads(payload) if payload.strip() else None
        return payload.decode(encoding)
    except HTTPError as exc:
        raise SourceError(f"{source}: ошибка HTTP {exc.code}.", exc.code) from None
    except (URLError, OSError):
        raise SourceError(f"{source}: проверьте подключение к интернету.") from None
    except (ValueError, LookupError) as exc:
        if isinstance(exc, SourceError):
            raise
        raise SourceError(f"{source}: неожиданный формат ответа.") from None


def number(value, lower, upper):
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if isfinite(value) and lower <= value <= upper:
            return float(value)
    return None


def items(value):
    return [row for row in value if isinstance(row, dict)] if isinstance(value, list) else []


def obj(value):
    return value if isinstance(value, dict) else {}


def iso(value):
    try:
        return date.fromisoformat(value).isoformat()
    except (TypeError, ValueError):
        return None


def garmin_key_token(key):
    if not key or any(not 33 <= ord(char) <= 126 for char in key):
        raise SourceError("Вставьте персональный ключ Garmin без пробелов.")
    try:
        payload = request(GARMIN, "/personalapitoken-service/personal-api/personal-api-key/token",
                          auth="ApiKey " + key, method="POST", response_type="text")
    except SourceError as exc:
        if exc.status in (400, 401, 403):
            raise SourceError("Garmin отклонил ключ. Проверьте его или создайте новый.") from None
        raise
    token = payload.strip()
    if not re.fullmatch(r"[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+", token):
        raise SourceError("Garmin вернул ответ без токена доступа.")
    return token


# Lengths are inclusive. Use shorter requests than Garmin's published limits
# for dense data such as daily wellness summaries.
GARMIN_HISTORY_DAYS = 730
GARMIN_REFRESH_DAYS = 7
GARMIN_SOURCES = {
    "Тренировки": (90, "/activitylist-service/activities/search/activities", ("load", "minutes", "activities")),
    "Сон": (30, "/sleep-service/sleep/dailySleepSummariesByDate", ("sleep", "sleep_score")),
    "ВСР": (60, "/hrv-service/hrv/daily/{start}/{end}", ("hrv",)),
    "Пульс и самочувствие": (60, "/usersummary-service/v2/dailysummaries",
                            ("rhr", "stress", "battery", "steps", "spo2", "respiration", "hydration")),
    "Вес": (180, "/weight-service/weight/all/{start}/{end}", ("weight",)),
    "VO₂ max": (30, "/metrics-service/metrics/maxmet/daily/{start}/{end}", ("vo2", "vo2_cycling", "vo2_rowing")),
}


def calendar_days(start, end):
    return [(start + timedelta(days=offset)).isoformat() for offset in range((end - start).days + 1)]


def garmin_windows(today, covered, limit):
    earliest = today - timedelta(days=GARMIN_HISTORY_DAYS - 1)
    recent = today - timedelta(days=GARMIN_REFRESH_DAYS - 1)
    covered = set(covered)
    end = today
    while end >= earliest:
        if end < recent and end.isoformat() in covered:
            end -= timedelta(days=1)
            continue
        start = end
        while start > earliest and (end - start).days + 1 < limit:
            previous = start - timedelta(days=1)
            if previous < recent and previous.isoformat() in covered:
                break
            start = previous
        yield start, end
        end = start - timedelta(days=1)


def garmin_activities(get, path, dates):
    result = []
    page_size = 99
    offset = 0
    seen_pages = set()
    while True:
        page = get(path, {**dates, "limit": page_size, "start": offset})
        if not isinstance(page, list):
            raise SourceError("Garmin: неожиданный формат списка тренировок.")
        result.extend(page)
        if len(page) < page_size:
            return result
        ids = tuple(row.get("activityId") for row in items(page))
        if ids in seen_pages:
            raise SourceError("Garmin: повторилась страница со списком тренировок.")
        seen_pages.add(ids)
        offset += len(page)


def sync_garmin(key, today, *, previous=None):
    token = garmin_key_token(key)
    previous = previous or {}
    daily = {day: dict(row) for day, row in previous.get("daily", {}).items()}
    coverage = {name: set(days) for name, days in previous.get("garmin_coverage", {}).items()}
    # Backfill activity details even when the previous app saved daily totals.
    coverage["Тренировки"] = {day for day in coverage.get("Тренировки", ())
                              if "activities" in daily.get(day, {})}
    stop = Event()

    def get(path, query=None):
        if stop.is_set():
            raise SourceError("Garmin приостановил синхронизацию.")
        try:
            return request(GARMIN, path, query, auth="Bearer " + token)
        except SourceError as exc:
            if exc.status in (401, 429):
                stop.set()
            raise

    errors = set()
    try:
        zones = get("/biometric-service/heartRateZones/v2", {"generateDefaults": "false"})
    except SourceError:
        zones = None
        errors.add("Пульсовые зоны")

    def collect(name, limit, path, fetched):
        normalized = {}
        completed = set()
        failed = False
        for start, end in garmin_windows(today, fetched, limit):
            dates = {"startDate": start.isoformat(), "endDate": end.isoformat()}
            try:
                if name == "Тренировки":
                    rows = garmin_activities(get, path, dates)
                elif "{start}" in path:
                    rows = get(path.format(start=start, end=end))
                else:
                    rows = get(path, dates)
                expected = dict if name in ("ВСР", "Пульс и самочувствие") else list
                if rows is not None and not isinstance(rows, expected):
                    raise SourceError("Garmin: неожиданный формат данных.")
            except SourceError as exc:
                failed = True
                if stop.is_set() or exc.status in (403, 404):
                    break
                continue
            days = calendar_days(start, end)
            completed.update(days)
            records = normalize_garmin({name: rows, "Пульсовые зоны": zones}, start, end)
            normalized.update({day: records[day] for day in days if day in records})
        return normalized, completed, failed

    succeeded = False
    with ThreadPoolExecutor(max_workers=3) as executor:
        tasks = {executor.submit(collect, name, limit, path, coverage.get(name, ())): (name, fields)
                 for name, (limit, path, fields) in GARMIN_SOURCES.items()}
        for task in as_completed(tasks):
            name, fields = tasks[task]
            updates, completed, failed = task.result()
            if failed:
                errors.add(name)
            if not completed:
                continue
            succeeded = True
            coverage.setdefault(name, set()).update(completed)
            for day in completed:
                row = daily.get(day, {})
                for field in fields:
                    row.pop(field, None)
                row.update(updates.get(day, {}))
                if row:
                    daily[day] = row
                else:
                    daily.pop(day, None)

    if not succeeded:
        raise SourceError("Garmin: история недоступна. Проверьте подключение и повторите синхронизацию позже.")
    return {"daily": daily, "garmin_date": today.isoformat(), "activity_import": True,
            "garmin_limited": stop.is_set(),
            "garmin_coverage": {name: sorted(days) for name, days in coverage.items()}}, sorted(errors)


def normalize_garmin(data, start, end):
    days = {}

    def record(day, values):
        day = iso(day)
        if day:
            clean = {key: value for key, value in values.items() if value is not None}
            if clean:
                days.setdefault(day, {}).update(clean)

    for row in items(data.get("Сон")):
        row = obj(row.get("dailySleepDTO")) or row
        seconds = number(row.get("sleepTimeSeconds"), 1, 64800)
        record(row.get("calendarDate"), {
            "sleep": seconds / 3600 if seconds else None,
            "sleep_score": number(obj(obj(row.get("sleepScores")).get("overall")).get("value"), 1, 100),
        })
    for row in items(obj(data.get("ВСР")).get("hrvSummaries")):
        record(row.get("calendarDate"), {"hrv": number(row.get("lastNightAvg"), 1, 300)})
    for row in items(obj(data.get("Пульс и самочувствие")).get("data")):
        record(row.get("calendarDate"), {
            "rhr": number(obj(row.get("heartRate")).get("restingValue"), 20, 200),
            "stress": number(obj(row.get("stress")).get("avgLevel"), 0, 100),
            "battery": number(obj(row.get("bodyBattery")).get("maxValue"), 1, 100),
            "steps": number(obj(obj(row.get("movement")).get("steps")).get("value"), 0, 150000),
            "spo2": number(obj(row.get("pulseOx")).get("avgValue"), 50, 100),
            "respiration": number(obj(row.get("respiration")).get("avgValue"), 3, 60),
            "hydration": number(obj(row.get("hydration")).get("consumedInFractionalMl"), 1, 20000),
        })
    for row in sorted(items(data.get("Вес")), key=lambda r: number(r.get("timestampGMT"), 0, 1e15) or 0):
        weight = number(row.get("weight"), 20, 400000)
        if weight and weight >= 20000:
            weight /= 1000
        record(row.get("calendarDate"), {"weight": number(weight, 20, 400)})
    for row in items(data.get("VO₂ max")):
        for sport in ("generic", "cycling", "rowing"):
            result = obj(row.get(sport))
            field = "vo2" if sport == "generic" else f"vo2_{sport}"
            record(result.get("calendarDate"), {
                field: number(result.get("vo2MaxPreciseValue") or result.get("vo2MaxValue"), 10, 100),
            })

    workout_data = data.get("Тренировки")
    if isinstance(workout_data, list):
        for day in calendar_days(start, end):
            record(day, {"load": 0.0, "minutes": 0.0, "activities": []})
    zones = {row.get("sport"): row for row in items(data.get("Пульсовые зоны"))}
    seen = set()
    for row in items(workout_data):
        activity_id = row.get("activityId")
        if isinstance(activity_id, (int, str)) and activity_id:
            activity_id = str(activity_id)
            if activity_id in seen:
                continue
            seen.add(activity_id)
        day = iso(str(row.get("startTimeLocal"))[:10])
        duration = number(row.get("duration"), 1, 86400)
        if day not in days or "activities" not in days[day] or duration is None:
            continue
        key = str(obj(row.get("activityType")).get("typeKey", ""))
        sport = sport_name(key, str(row.get("activityName") or ""))
        zone_key = {"Вело": "CYCLING", "Бег": "RUNNING", "Плавание": "SWIMMING"}.get(sport, "DEFAULT")
        if "rowing" in key:
            zone_key = "ROWING"
        zone = zones.get(zone_key, zones.get("DEFAULT", {}))
        stamp = str(row.get("startTimeLocal"))[11:16]
        if not re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", stamp):
            stamp = "00:00"
        exercises = items(row.get("summarizedExerciseSets"))
        session = {
            "id": str(activity_id or f"{day}-{stamp}-{key}-{duration}"), "date": day, "time": stamp,
            "sport": sport, "name": str(row.get("activityName") or key)[:150], "minutes": duration / 60,
            "hr": number(row.get("averageHR"), 25, 240), "peak": number(row.get("maxHR"), 25, 250),
            "resting": number(zone.get("restingHeartRateUsed"), 20, 120),
            "maximum": number(zone.get("maxHeartRateUsed"), 100, 240),
            "zones": [(number(row.get(f"hrTimeInZone_{i}"), 0, 86400) or 0) / 60 for i in range(1, 6)],
            "effect": number(row.get("aerobicTrainingEffect"), 0.01, 5),
            "distance": number(row.get("distance"), 1, 2000000),
            "power": number(row.get("avgPower"), 1, 4000),
            "reps": number(row.get("totalReps"), 1, 100000) or
                    sum(number(e.get("reps"), 0, 100000) or 0 for e in exercises),
            "volume": sum(number(e.get("volume"), 0, 1e10) or 0 for e in exercises) / 1000,
        }
        days[day]["activities"].append(session)
        days[day]["load"] += measure(session)["load"]
        days[day]["minutes"] += session["minutes"]
    return days


def skater_id(link):
    link = link.strip()
    if "://" not in link:
        link = "https://" + link
    url = urlsplit(link)
    params = parse_qs(url.query)
    ids = params.get("s", [])
    if (url.scheme not in ("http", "https") or url.netloc.lower() not in
            ("speedskatingresults.com", "www.speedskatingresults.com")
            or url.path not in ("", "/", "/index.php") or params.get("p") not in
            (["17"], ["18"], ["19"]) or len(ids) != 1
            or not re.fullmatch(r"[1-9][0-9]{0,9}", ids[0])):
        raise SourceError("Вставьте ссылку на профиль конькобежца вида speedskatingresults.com/index.php?p=17&s=…")
    return int(ids[0])


def race_seconds(text):
    text = str(text).strip().replace(",", ".").replace(":", ".")
    parts = text.split(".")
    if not re.fullmatch(r"\d{1,4}(?:\.\d{1,3}){0,2}", text):
        return None
    if len(parts) == 3:
        if int(parts[1]) >= 60:
            return None
        seconds = int(parts[0]) * 60 + float(".".join(parts[1:]))
    else:
        seconds = float(text)
    return number(seconds, 3, 3600)


_MONTHS = "January February March April May June July August September October November December".split()


def parse_race_date(value):
    try:
        day, month, year = value.split()
        return date(int(year), _MONTHS.index(month) + 1, int(day))
    except ValueError:
        return None


class SkaterPage(HTMLParser):
    def __init__(self, html):
        super().__init__(convert_charrefs=True)
        self.name = ""
        self.races = []
        self.table = False
        self.field = None
        self.fragments = []
        self.race = {}
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        classes = dict(attrs).get("class", "").split()
        if tag == "h1" and "underline" in classes:
            self.field = "name"
        if tag == "table" and "skaterdistance" in classes:
            self.table = True
        if tag == "td" and self.table:
            self.field = next((key for key in ("time", "location", "date") if key in classes), None)
        if tag == "a" and self.field == "location":
            query = parse_qs(urlsplit(dict(attrs).get("href", "")).query)
            track = query.get("t", [""])[0]
            if query.get("p") == ["50"] and re.fullmatch(r"[0-9]{1,6}", track):
                self.race["track_id"] = int(track)

    def handle_data(self, data):
        if self.field:
            self.fragments.append(data)

    def handle_endtag(self, tag):
        if tag == "table":
            self.table = False
        if self.field and tag in ("td", "h1"):
            value = " ".join("".join(self.fragments).split())
            if self.field == "name":
                self.name = value
            elif self.field == "time":
                self.race = {"seconds": race_seconds(value)}
            elif self.field == "location":
                self.race["location"] = value
            elif self.field == "date" and self.race.get("seconds"):
                day = parse_race_date(value)
                if day:
                    self.races.append({**self.race, "date": day.isoformat()})
                self.race = {}
            self.field = None
            self.fragments.clear()


def sync_skater(link):
    athlete = skater_id(link)
    canonical = f"{SSR}/index.php?p=17&s={athlete}"
    records = request(SSR, "/api/json/personal_records", {"skater": athlete})
    profile = SkaterPage(request(SSR, "/index.php", {"p": 17, "s": athlete}, response_type="text"))
    personal = {}
    for row in items(obj(records).get("records")):
        distance = row.get("distance")
        seconds = race_seconds(row.get("time"))
        day = iso(row.get("date"))
        if isinstance(distance, int) and distance > 0 and seconds and day:
            personal[distance] = {"distance": distance, "seconds": seconds, "date": day,
                                  "location": str(row.get("location") or "")}
    if not personal:
        raise SourceError("У этого спортсмена в SpeedSkatingResults нет результатов с временем.")

    def history(distance):
        page = request(SSR, "/index.php", {"p": 19, "s": athlete, "d": distance, "y": 9999, "o": 3},
                       response_type="text")
        return [{"distance": distance, **row} for row in SkaterPage(page).races]

    races, errors = [], []
    with ThreadPoolExecutor(max_workers=3) as executor:
        tasks = {d: executor.submit(history, d) for d in personal}
        for distance, task in tasks.items():
            try:
                fetched = task.result()
            except SourceError:
                fetched = []
            if not fetched:
                errors.append(f"{distance} м")
            races.extend(fetched)
            if not any((row["date"], row["seconds"]) == (personal[distance]["date"], personal[distance]["seconds"])
                       for row in fetched):
                races.append(personal[distance])
    races.sort(key=lambda row: row["date"], reverse=True)
    return {"link": canonical, "name": profile.name or f"Спортсмен #{athlete}", "races": races}, errors
