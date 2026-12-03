"""Find airport codes from the name of a city, an airport or a country. This module does not use the network.

The MCP tool ``find_airports`` uses this module. Persons usually give a name ("Thessaloniki"),
but Bermuda needs a code ("SKG"). The module also finds codes that Bermuda does not know.

The tables in ``data/`` come from OurAirports (https://ourairports.com/data/), which gives its
data to the public domain. They contain the airports with an IATA code and scheduled flights,
and all large airports. To make the tables again, use ``scripts/update_airports.py``.
"""

from __future__ import annotations

import difflib
import math
import unicodedata
from collections import Counter, defaultdict
from dataclasses import dataclass
from functools import cache
from importlib import resources

from .airports import CITY_GROUPS, HUB_AIRPORTS, METRO_CODES, SCHENGEN_AIRPORTS

SIZES = {"L": "large", "M": "medium", "S": "small", "O": "other"}

# Other names that persons use for some countries. Each value is an ISO 3166-1 alpha-2 code.
COUNTRY_ALIASES = {
    "uk": "GB",
    "britain": "GB",
    "great britain": "GB",
    "england": "GB",
    "scotland": "GB",
    "wales": "GB",
    "northern ireland": "GB",
    "holland": "NL",
    "the netherlands": "NL",
    "czech republic": "CZ",
    "turkiye": "TR",
    "usa": "US",
    "america": "US",
    "united states of america": "US",
}


@dataclass(frozen=True)
class Airport:
    """One row of ``data/airports.tsv``."""

    code: str
    size: str  # L (large), M (medium), S (small) or O (other).
    name: str
    city: str  # The municipality from OurAirports, for example "London, Essex".
    country: str  # ISO 3166-1 alpha-2 code.
    keywords: str = ""
    lat: float | None = None  # Degrees, + is north. None: not known.
    lon: float | None = None  # Degrees, + is east.


@dataclass(frozen=True)
class Place:
    """One result of ``find_places``."""

    code: str  # An airport code (SKG), a city code with more than one airport (LON), or a country code (GR).
    kind: str  # "airport", "metro" or "country".
    name: str
    city: str
    country_code: str
    country: str
    airports: tuple[str, ...]  # A metro: its airports. A country: its hub airports. An airport: the airport.
    hub: bool  # Bermuda can use this place as a hub (all its airports are in a hub table).
    schengen: bool  # All its airports are in the table of Schengen hubs.
    size: str = ""  # Airports only: "large", "medium", "small" or "other".


def normalize(text: str) -> str:
    """Return the text in lower case, without accents, with one space between the words."""
    decomposed = unicodedata.normalize("NFKD", text)
    plain = "".join(c for c in decomposed if not unicodedata.combining(c)).casefold()
    return " ".join("".join(c if c.isalnum() else " " for c in plain).split())


def _rows(name: str) -> list[list[str]]:
    text = resources.files("bermuda").joinpath(f"data/{name}").read_text(encoding="utf-8")
    return [line.split("\t") for line in text.splitlines() if line and not line.startswith("#")]


@cache
def airports() -> dict[str, Airport]:
    """Return all airports in the table, by code."""
    table = {}
    for row in _rows("airports.tsv"):
        row += [""] * (8 - len(row))
        lat, lon = (float(x) if x else None for x in row[6:8])
        table[row[0]] = Airport(*row[:6], lat=lat, lon=lon)
    return table


EARTH_RADIUS_KM = 6371.0
NEARBY_SIZES = ("L", "M")
"""The nearby airports are the large and medium airports of the table. The small airports have few flights."""


def distance_km(a: Airport, b: Airport) -> float:
    """Return the distance between two airports on the surface of the earth (the great-circle distance), in km."""
    if a.lat is None or a.lon is None or b.lat is None or b.lon is None:
        raise ValueError(f"Bermuda does not know the position of {a.code if a.lat is None else b.code}")
    p1, p2 = math.radians(a.lat), math.radians(b.lat)
    dp, dl = p2 - p1, math.radians(b.lon - a.lon)
    h = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * EARTH_RADIUS_KM * math.asin(min(1.0, math.sqrt(h)))


def nearby(code: str, km: float) -> list[str]:
    """Return the airport and the large and medium airports in ``km`` of it, nearest first.

    The distance is a straight line, not the distance by road. Raises ValueError for an airport that is not in the
    table, or that has no position.
    """
    table = airports()
    center = table.get(code.upper())
    if center is None:
        raise ValueError(f"{code}: Bermuda does not know this airport. Use an airport code for a nearby search.")
    found = [
        (distance_km(center, a), a.code)
        for a in table.values()
        if a.code != center.code and a.size in NEARBY_SIZES and a.lat is not None and a.lon is not None
    ]
    return [center.code] + [c for d, c in sorted(found) if d <= km]


@cache
def countries() -> dict[str, str]:
    """Return the country names, by ISO 3166-1 alpha-2 code."""
    return {row[0]: row[1] for row in _rows("countries.tsv") if len(row) >= 2}


def _main_city(airport: Airport) -> str:
    return airport.city.split(",")[0].strip()


def city_of(code: str) -> str:
    """Return a short city name for an airport code. Use the hub tables first, because their names are shorter."""
    if code in HUB_AIRPORTS:
        return HUB_AIRPORTS[code][0]
    airport = airports().get(code)
    return (_main_city(airport) or airport.name) if airport else code


@cache
def metro_names() -> dict[str, str]:
    """Return a city name for each city code with more than one airport (for example, LON: London)."""
    table = airports()
    names = {}
    for code, group in METRO_CODES.items():
        name = next((city for city, members in CITY_GROUPS.items() if set(members) == set(group)), None)
        if name is None:
            cities = Counter(_main_city(table[a]) for a in group if a in table)
            name = cities.most_common(1)[0][0] if cities else code
        names[code] = name
    return names


def is_known(code: str) -> bool:
    """Return True if the code is a city code with more than one airport, or an airport in the table."""
    code = code.strip().upper()
    return code in METRO_CODES or code in airports()


def _country_code(q: str, raw: str) -> str | None:
    names = countries()
    if len(raw) == 2 and raw.upper() in names:
        return raw.upper()
    if q in COUNTRY_ALIASES:
        return COUNTRY_ALIASES[q]
    return next((cc for cc, name in names.items() if normalize(name) == q), None)


def _airport_place(a: Airport) -> Place:
    return Place(
        code=a.code,
        kind="airport",
        name=a.name,
        city=city_of(a.code),
        country_code=a.country,
        country=countries().get(a.country, a.country),
        airports=(a.code,),
        hub=a.code in HUB_AIRPORTS,
        schengen=a.code in SCHENGEN_AIRPORTS,
        size=SIZES.get(a.size, "other"),
    )


def _metro_place(code: str) -> Place:
    group = METRO_CODES[code]
    first = airports().get(group[0])
    country = first.country if first else ""
    city = metro_names()[code]
    return Place(
        code=code,
        kind="metro",
        name=f"{city} (all airports: {', '.join(group)})",
        city=city,
        country_code=country,
        country=countries().get(country, country),
        airports=tuple(group),
        hub=all(a in HUB_AIRPORTS for a in group),
        schengen=all(a in SCHENGEN_AIRPORTS for a in group),
    )


def _country_place(cc: str) -> Place:
    hubs = tuple(sorted(code for code, (_, country) in HUB_AIRPORTS.items() if country == cc))
    name = countries().get(cc, cc)
    return Place(
        code=cc,
        kind="country",
        name=name,
        city="",
        country_code=cc,
        country=name,
        airports=hubs,
        hub=bool(hubs),
        schengen=bool(hubs) and all(a in SCHENGEN_AIRPORTS for a in hubs),
    )


@dataclass(frozen=True)
class _Entry:
    airport: Airport
    city: str  # The main city, normalized.
    hub_city: str  # The city in the hub tables, normalized. Empty if the airport is not a hub.
    words: str  # The name and the full municipality, normalized, with a space at each end.
    keywords: str  # Normalized, with a space at each end.


@cache
def _index() -> tuple[_Entry, ...]:
    return tuple(
        _Entry(
            airport=a,
            city=normalize(_main_city(a)),
            hub_city=normalize(HUB_AIRPORTS[a.code][0]) if a.code in HUB_AIRPORTS else "",
            words=f" {normalize(a.name)} {normalize(a.city)} ",
            keywords=f" {normalize(a.keywords)} ",
        )
        for a in airports().values()
    )


@cache
def _by_city() -> dict[str, list[_Entry]]:
    cities: dict[str, list[_Entry]] = defaultdict(list)
    for e in _index():
        for name in {e.city, e.hub_city} - {""}:
            cities[name].append(e)
    return dict(cities)


def find_places(query: str, limit: int = 10) -> list[Place]:
    """Return the places that agree with the query, the best match first.

    The order is: an exact code, then the city codes with more than one airport, then the
    airports in a city with this name, then the airports with these words in their name, then
    the airports in a country with this name. Large airports come before small airports.
    A query with fewer than 3 letters finds only codes. If no name agrees, Bermuda finds the
    cities with a name that is almost the same (for example, "Thesaloniki").
    """
    raw = query.strip()
    q = normalize(raw)
    if not q:
        return []
    upper = raw.upper()
    scores: dict[tuple[str, str], int] = {}

    def add(kind: str, code: str, score: int) -> None:
        key = (kind, code)
        scores[key] = max(scores.get(key, 0), score)

    table = airports()
    if len(upper) == 3 and upper.isalpha():
        if upper in METRO_CODES:
            add("metro", upper, 1000)
        if upper in table:
            add("airport", upper, 990)
    cc = _country_code(q, raw)
    if cc:
        add("country", cc, 950)
    if len(q) < 3 and not cc:
        return [_place(kind, code) for (kind, code), _ in scores.items()]
    for code, city in metro_names().items():
        name = normalize(city)
        if name == q:
            add("metro", code, 900)
        elif name.startswith(q) and len(q) >= 3:
            add("metro", code, 700)
    penalty = {"L": 0, "M": 10, "S": 20, "O": 30}
    phrase = f" {q} "
    for e in _index():
        if len(q) >= 3 and q in (e.city, e.hub_city):
            score = 800
        elif len(q) >= 3 and (e.city.startswith(q) or e.hub_city.startswith(q)):
            score = 600
        elif len(q) >= 3 and phrase in e.words:
            score = 500
        elif cc and e.airport.country == cc:
            score = 400
        elif len(q) >= 3 and phrase in e.keywords:
            score = 300
        else:
            continue
        add("airport", e.airport.code, score - penalty.get(e.airport.size, 30))
    if len(q) >= 4 and not any(kind != "country" for kind, _ in scores):
        for code, city in metro_names().items():
            if difflib.SequenceMatcher(None, q, normalize(city)).ratio() >= 0.8:
                add("metro", code, 250)
        cities = _by_city()
        for name in difflib.get_close_matches(q, list(cities), n=5, cutoff=0.8):
            for e in cities[name]:
                add("airport", e.airport.code, 200 - penalty.get(e.airport.size, 30))

    ranked = sorted(scores.items(), key=lambda item: (-item[1], item[0][1]))
    return [_place(kind, code) for (kind, code), _ in ranked[: max(1, limit)]]


def _place(kind: str, code: str) -> Place:
    if kind == "metro":
        return _metro_place(code)
    if kind == "country":
        return _country_place(code)
    return _airport_place(airports()[code])
