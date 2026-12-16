"""Track metadata from ISU and recent track bests from SpeedSkatingResults."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import date
from functools import lru_cache
from html.parser import HTMLParser
import re
from unicodedata import normalize
from urllib.parse import parse_qs, urlsplit

from .sources import SSR, SourceError, items, number, obj, parse_race_date, race_seconds, request


ISU = "https://api.isuresults.eu"


def name_key(value):
    ascii_parts = normalize("NFKD", value.casefold().replace("ł", "l"))
    return "".join(char for char in ascii_parts if char.isalnum())


def location_parts(text):
    label, separator, place = text.partition("|")
    if not separator:
        place = label
    place = place.strip()
    match = re.fullmatch(r"(.+?)\s*\(([A-Za-z]{2,3})\)", place)
    return (match[1].strip(), match[2].upper()) if match else (place, "")


@dataclass(frozen=True)
class Track:
    id: int
    name: str
    country: str


@dataclass(frozen=True)
class Venue:
    track: Track | None
    name: str
    kind: str | None = None
    altitude: float | None = None
    coordinates: tuple[float, float] | None = None
    city: str = ""
    source: str = ""


@dataclass(frozen=True)
class TrackMark:
    season: int
    gender: int
    athlete: str
    day: date
    time: float
    official: bool = False


def link_id(href, page, param):
    url = urlsplit(href)
    query = parse_qs(url.query)
    value = query.get(param, [""])[0]
    if url.path == "index.php" and query.get("p") == [str(page)] and value.isascii() and value.isdigit():
        return int(value)
    return None


class TrackDirectory(HTMLParser):
    def __init__(self, html):
        super().__init__(convert_charrefs=True)
        self.tracks = {}
        self.country = ""
        self.in_table = False
        self.track_id = None
        self.text = []
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        attrib = dict(attrs)
        if tag == "div" and re.fullmatch(r"[A-Z]{3}", attrib.get("id", "")):
            self.country = attrib["id"]
        elif tag == "table":
            self.in_table = "tracklist" in attrib.get("class", "").split()
        elif tag == "a" and self.in_table:
            self.track_id = link_id(attrib.get("href", ""), 50, "t")

    def handle_data(self, data):
        if self.track_id is not None:
            self.text.append(data)

    def handle_endtag(self, tag):
        if tag == "a" and self.track_id is not None:
            track = Track(self.track_id, " ".join("".join(self.text).split()), self.country)
            self.tracks[track.id] = track
            self.track_id = None
            self.text.clear()
        if tag == "table":
            self.in_table = False


class TrackResults(HTMLParser):
    def __init__(self, html, gender, *, official=False):
        super().__init__(convert_charrefs=True)
        self.marks = []
        self.gender = gender
        self.official = official
        self.in_table = False
        self.field = ""
        self.text = []
        self.time = self.athlete = None
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        attrib = dict(attrs)
        if tag == "table":
            table_class = "records" if self.official else "topn"
            self.in_table = table_class in attrib.get("class", "").split()
        elif tag == "td" and self.in_table:
            self.field = attrib.get("class", "").strip()
        elif tag == "span" and self.official and self.in_table and "date" in attrib.get("class", "").split():
            self.field = "date"
        elif tag == "a" and self.field == "name":
            self.athlete = link_id(attrib.get("href", ""), 17, "s")

    def handle_data(self, data):
        if self.field in ("time", "date"):
            self.text.append(data)

    def handle_endtag(self, tag):
        if tag == "td" or (tag == "span" and self.official and self.field == "date"):
            text = " ".join("".join(self.text).split())
            if self.field == "time":
                self.time = race_seconds(text)
                self.athlete = None
            elif self.field == "date":
                day = parse_race_date(text)
                if self.time and self.athlete and day:
                    self.marks.append(TrackMark(season_year(day), self.gender, str(self.athlete), day,
                                                self.time, self.official))
                self.time = self.athlete = None
            self.text.clear()
            self.field = ""
        elif tag == "table":
            self.in_table = False


@lru_cache(maxsize=3)
def track_directory(today):
    tracks = TrackDirectory(request(SSR, "/index.php", {"p": 49}, response_type="text")).tracks
    if not tracks:
        raise SourceError("SpeedSkatingResults: каталог катков недоступен.")
    return tracks


@lru_cache(maxsize=3)
def isu_venues(today):
    rows = items(obj(request(ISU, "/tracks/")).get("results"))
    if not rows:
        raise SourceError("ISU: каталог катков недоступен.")
    return rows


_COUNTRY_CODES = {"RU": "RUS", "NL": "NED", "US": "USA", "CA": "CAN", "NO": "NOR", "DE": "GER",
                  "IT": "ITA", "PL": "POL", "FI": "FIN", "JP": "JPN", "CN": "CHN", "KZ": "KAZ",
                  "KR": "KOR", "SE": "SWE", "CH": "SUI", "FR": "FRA", "AT": "AUT"}
_CITY_ALIASES = {"коломна": "Kolomna", "челябинск": "Chelyabinsk", "москва": "Moscow",
                 "иркутск": "Irkutsk", "санктпетербург": "Saint Petersburg", "киров": "Kirov",
                 "кемерово": "Kemerovo", "вологда": "Vologda", "минск": "Minsk", "хельсинки": "Helsinki"}
# Named aliases only where the two catalogs identify the same oval.
_ISU_NAMES = {1: "Utah Olympic Oval", 5: "Olympic Oval", 9: "Thialf",
              57: "Uralskaya Molniya", 58: "Arena Lodowa", 60: "Oulunkylän Liikuntapuisto",
              83: "Skating Palace Krylatskoe", 101: "Kometa", 191: "Vår Energi Arena Sørmarka"}
_LOCAL_VENUES = {
    257: ("Открытый", "Стадион им. Б. А. Шилкова", "Saint Petersburg (RUS)", "Дирекция спортсооружений СПб"),
    75: ("Открытый", "Стадион «Динамо»", "Kirov (RUS)", "ГТРК Вятка"),
    238: ("Открытый", "Стадион «Локомотив»", "Vologda (RUS)", "Вологда Регион"),
    237: ("Крытый", "Ледовый дворец «Кузбасс»", "Kemerovo (RUS)", "ЕГРН / МГИС Кемерово"),
    287: ("Крытый", "Ледовый дворец «Байкал»", "Irkutsk (RUS)", "Ледовый дворец «Байкал»"),
}


def resolve_venue(location, track_id, tracks, isu):
    place, country = location_parts(location)
    if not place:
        return Venue(None, "")
    place = _CITY_ALIASES.get(name_key(place), place)
    country = _COUNTRY_CODES.get(country, country)
    label = location.partition("|")[0].strip() if "|" in location else ""
    if track_id not in tracks and label:
        # A custom venue must match by name; a city alone may contain other ovals.
        lookup = name_key(label)
    else:
        lookup = name_key(place)
    choices = [track for track in tracks.values() if name_key(track.name) == lookup
               and (not country or track.country == country)]
    track = tracks.get(track_id) or (choices[0] if len(choices) == 1 else None)
    if track:
        country = track.country
    candidates = [row for row in isu if not country or row.get("country") == country]
    venue_label = _ISU_NAMES.get(track.id, label) if track else label
    if venue_label:
        candidates = [row for row in candidates if name_key(row.get("name", "")) == name_key(venue_label)
                      and name_key(row.get("city", "")) == name_key(track.name if track else place)]
    else:
        candidates = [row for row in candidates if name_key(row.get("city", "")) == lookup]
    if len(candidates) != 1:
        if track and track.id in _LOCAL_VENUES:
            kind, name, city, source = _LOCAL_VENUES[track.id]
            return Venue(track, name, kind, city=city, source=source)
        city = f"{place} ({track.country})" if track and track.country and not country else location
        return Venue(track, track.name if track else location, city=city)
    row = candidates[0]
    if track is None:
        city_tracks = [item for item in tracks.values() if item.country == row.get("country")
                       and name_key(item.name) == name_key(row.get("city", ""))]
        if len(city_tracks) == 1 and (not label or _ISU_NAMES.get(city_tracks[0].id) == row.get("name")):
            track = city_tracks[0]
    try:
        lat = number(float(row.get("latitude")), -90, 90)
        lon = number(float(row.get("longitude")), -180, 180)
    except (TypeError, ValueError):
        lat = lon = None
    outdoor = row.get("isOutdoor")
    kind = ("Открытый" if outdoor else "Крытый") if isinstance(outdoor, bool) else None
    return Venue(track, row.get("name") or location, kind, number(row.get("altitude"), -400, 5000),
                 (lat, lon) if lat is not None and lon is not None else None, source="ISU")


# Known SSR ovals remain available on first launch without a network connection.
_OFFLINE_TRACKS = {
    57: ("Chelyabinsk", "RUS", "Крытый"), 83: ("Moscow", "RUS", "Крытый"),
    101: ("Kolomna", "RUS", "Крытый"), 96: ("Minsk", "BLR", "Крытый"),
    102: ("Changchun", "CHN", "Крытый"), 60: ("Helsinki", "FIN", "Открытый"),
    1: ("Salt Lake City", "USA", "Крытый"), 5: ("Calgary", "CAN", "Крытый"),
    9: ("Heerenveen", "NED", "Крытый"),
    **{key: (location_parts(city)[0], "RUS", kind) for key, (kind, _, city, _) in _LOCAL_VENUES.items()},
}


def kind_catalog(tracks, isu):
    result = {}
    for track in tracks.values():
        venue = resolve_venue(track.name, track.id, tracks, isu)
        if venue.kind:
            result[str(track.id)] = [track.name, track.country, venue.kind]
    return result


def known_kind(data, location, track_id=None):
    catalog = data.get("track_kinds", {})
    if track_id:
        entry = catalog.get(str(track_id)) or _OFFLINE_TRACKS.get(track_id)
        return entry[2] if entry else None
    if location in data.get("resolved_rinks", {}):
        return data["resolved_rinks"][location]
    if "|" in location:
        return None
    place, country = location_parts(location)
    lookup = name_key(_CITY_ALIASES.get(name_key(place), place))
    country = _COUNTRY_CODES.get(country, country)
    entries = {str(k): v for k, v in _OFFLINE_TRACKS.items()}
    entries.update(catalog)
    kinds = {kind for name, code, kind in entries.values()
             if (not country or country == code) and name_key(name) == lookup}
    return kinds.pop() if len(kinds) == 1 else None


def race_kind(data, race):
    config = data.get("start_conditions", {})
    location = race.get("location", "")
    reference = "|".join((str(race["distance"]), race["date"], location))
    override = config.get("references", {}).get(reference, {}).get("kind")
    if override in ("Крытый", "Открытый"):
        return override
    # A future rink selected by city must not reclassify a known historical oval.
    actual = race.get("kind") or known_kind(data, location, race.get("track_id"))
    if actual:
        return actual
    selected = config.get("rinks", {}).get(location, {}).get("kind")
    return selected if selected in ("Крытый", "Открытый") else None


def target_kind(data, rink):
    override = data.get("start_conditions", {}).get("rinks", {}).get(rink, {}).get("kind")
    if override in ("Крытый", "Открытый"):
        return override
    if data.get("demo"):
        return "Крытый"
    return known_kind(data, rink)


def three_year_start(today):
    return date(today.year - 3, today.month, 28 if (today.month, today.day) == (2, 29) else today.day)


def season_year(day):
    return day.year - (day.month < 7)


@lru_cache(maxsize=384)
def track_marks(track_id, distance, season, gender, today):
    params = {"p": 48 if season is None else 16, "t": track_id, "d": distance, "g": gender}
    if season is not None:
        params["y"] = season
    html = request(SSR, "/index.php", params, response_type="text")
    start = three_year_start(today)
    return [mark for mark in TrackResults(html, gender, official=season is None).marks if start <= mark.day <= today]


def venue_records(venues, distance, today):
    ids = {venue.track.id for venue in venues if venue.track}
    records = {track_id: [] for track_id in ids}
    issues = set()
    seasons = [None, *range(season_year(three_year_start(today)), season_year(today) + 1)]
    with ThreadPoolExecutor(max_workers=4) as executor:
        tasks = {executor.submit(track_marks, track_id, distance, year, gender, today): track_id
                 for track_id in ids for year in seasons for gender in (0, 1)}
        for task, track_id in tasks.items():
            try:
                records[track_id].extend(task.result())
            except SourceError:
                issues.add(track_id)
    return records, issues
