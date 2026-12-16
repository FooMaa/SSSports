"""Public rink weather. Only location and dates are sent to Open-Meteo."""
from datetime import timedelta
import re
from urllib.error import URLError
from urllib.parse import urlencode
from urllib.request import urlopen
import json

from .sources import SourceError, number, obj


def weather_json(host, path, params):
    try:
        with urlopen(f"https://{host}.open-meteo.com/v1/{path}?{urlencode(params)}", timeout=8) as response:
            result = json.load(response)
    except (URLError, OSError, ValueError):
        raise SourceError("Open-Meteo: не удалось получить данные.") from None
    if not isinstance(result, dict):
        raise SourceError("Open-Meteo: неизвестный формат ответа.")
    return result


_COUNTRIES = {
    "RUS": "RU", "NED": "NL", "CAN": "CA", "USA": "US", "NOR": "NO", "GER": "DE",
    "KAZ": "KZ", "JPN": "JP", "CHN": "CN", "KOR": "KR", "ITA": "IT", "POL": "PL",
    "SWE": "SE", "FIN": "FI", "BLR": "BY", "EST": "EE", "LAT": "LV", "CZE": "CZ",
    "SUI": "CH", "AUT": "AT", "FRA": "FR", "GBR": "GB", "UKR": "UA", "ROU": "RO",
    "AUS": "AU", "NZL": "NZ", "MGL": "MN",
}

FIELDS = {"pressure": ("surface_pressure_mean", 450, 1100),
          "temperature": ("temperature_2m_mean", -90, 65),
          "wind": ("wind_speed_10m_max", 0, 250)}


def coordinates(location):
    place = location.split("|", 1)[-1].strip()
    match = re.fullmatch(r"(.+?)\s*\(([A-Za-z]{2,3})\)", place)
    country = None
    if match:
        place, code = match.groups()
        country = _COUNTRIES.get(code.upper(), code.upper() if len(code) == 2 else None)
        if country is None:
            raise SourceError("Укажите страну двухбуквенным кодом, например «Коломна (RU)».")
    params = {"name": place, "count": 10, "language": "en"}
    if country:
        params["countryCode"] = country
    payload = weather_json("geocoding-api", "search", params)
    matches = [row for row in (payload.get("results") or []) if isinstance(row, dict)
               and (not country or row.get("country_code") == country)]
    exact = [row for row in matches if row.get("name", "").casefold() == place.casefold()]
    if not exact and not country and len(matches) != 1:
        raise SourceError(f"Место «{place}» неоднозначно. Укажите город и код страны.")
    if not exact and not matches:
        raise SourceError(f"Open-Meteo: не найден город «{place}».")
    row = (exact or matches)[0]
    lat = number(row.get("latitude"), -90, 90)
    lon = number(row.get("longitude"), -180, 180)
    if lat is None or lon is None:
        raise SourceError(f"Open-Meteo: координаты «{place}» неизвестны.")
    return {"latitude": lat, "longitude": lon}, f"{row.get('name', place)} ({row.get('country_code', '—')})"


def parse_weather(response, city, source):
    daily = obj(response.get("daily"))
    days = {}
    for index, day in enumerate(daily.get("time") or []):
        values = {}
        for key, (field, low, high) in FIELDS.items():
            series = daily.get(field)
            if isinstance(series, list) and index < len(series):
                value = number(series[index], low, high)
                if value is not None:
                    values[key] = value
        if values:
            elevation = number(response.get("elevation"), -400, 5000)
            days[day] = {**values, "city": city, "source": source, "elevation": elevation}
    return days


def fetch_weather(target_rink, past_rink, past_day, today, *, target_venue=None, past_venue=None):
    current, past, issues = {}, {}, []
    locations = {}

    def fetch(rink, venue, host, path, query, source):
        if not rink:
            return {}
        if venue and venue.coordinates:
            lat, lon = venue.coordinates
            position, city = {"latitude": lat, "longitude": lon}, venue.name
        else:
            location = venue.city if venue and venue.city else rink
            if location not in locations:
                locations[location] = coordinates(location)
            position, city = locations[location]
        if venue and venue.altitude is not None:
            position = {**position, "elevation": venue.altitude}
        response = weather_json(host, path, {**position, "timezone": "auto",
                                "daily": ",".join(field[0] for field in FIELDS.values()), **query})
        return parse_weather(response, city, source)

    try:
        current = fetch(target_rink, target_venue, "api", "forecast", {"forecast_days": 9}, "прогноз")
    except SourceError as exc:
        issues.append(f"Будущий старт. {exc}")
    if past_rink and past_day:
        try:
            if past_day >= today - timedelta(days=6):
                history = fetch(past_rink, past_venue, "api", "forecast",
                                {"start_date": past_day.isoformat(), "end_date": past_day.isoformat()},
                                "модель последних дней")
            else:
                history = fetch(past_rink, past_venue, "archive-api", "archive",
                                {"start_date": past_day.isoformat(), "end_date": past_day.isoformat()}, "архив")
            past = history.get(past_day.isoformat(), {})
            if not past:
                issues.append("Архив погоды за дату прошлого старта пока недоступен.")
        except SourceError as exc:
            issues.append(f"Прошлый старт. {exc}")
    return current, past, issues
