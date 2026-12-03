"""Airport data: codes for metropolitan areas, airports in the same city, other airports, and the hub zones.

The hub tables are in the hub zones (``zones.json``, see the module ``zones``). The default zone,
``schengen``, is large on purpose. If there is no ``--via`` list, Bermuda examines each airport in
the zone (but not the excluded countries) for flights to and from the destination. Thus a hub is in
the results only if it has a nonstop flight.

This module keeps the old names of the 1.2 tables (``SCHENGEN_AIRPORTS``, ``NON_SCHENGEN_HUBS``,
``HUB_AIRPORTS`` and ``SCHENGEN_COUNTRIES``). They contain the built-in zone data.
"""

from __future__ import annotations

import re

from .zones import DEFAULT_ZONE, Zone, ZoneError, builtin, get_zone, known_hubs, load

# Codes that include more than one airport, for use with --from and --to.
METRO_CODES: dict[str, tuple[str, ...]] = {
    "LON": ("LHR", "LGW", "STN", "LTN", "LCY", "SEN"),
    "MIL": ("MXP", "LIN", "BGY"),
    "ROM": ("FCO", "CIA"),
    "PAR": ("CDG", "ORY", "BVA"),
    "STO": ("ARN", "BMA", "NYO"),
}

# Airports in the same city, with a ground connection between them.
# Bermuda uses this table when you land at one airport and the next flight leaves from a different airport.
CITY_GROUPS: dict[str, tuple[str, ...]] = {
    "Milan": ("MXP", "LIN", "BGY"),
    "Rome": ("FCO", "CIA"),
    "Paris": ("CDG", "ORY", "BVA"),
    "Brussels": ("BRU", "CRL"),
    "Venice": ("VCE", "TSF"),
    "Stockholm": ("ARN", "BMA", "NYO"),
    "Oslo": ("OSL", "TRF"),
    "Warsaw": ("WAW", "WMI"),
    "Istanbul": ("IST", "SAW"),
    "Dubai": ("DXB", "SHJ"),
}

_CITY_OF: dict[str, str] = {code: name for name, group in CITY_GROUPS.items() for code in group}


def city_key(airport: str) -> str:
    """Return the same key for all airports in one city. For other airports, return the airport code."""
    return _CITY_OF.get(airport, airport)


def same_city_airports(airport: str) -> tuple[str, ...]:
    return CITY_GROUPS.get(_CITY_OF.get(airport, ""), (airport,))


def place_label(key: str) -> str:
    """Return a name for a city_key that persons can read: "Milan (MXP/LIN/BGY)" or "VIE Vienna"."""
    if key in CITY_GROUPS:
        return f"{key} ({'/'.join(CITY_GROUPS[key])})"
    return f"{key} {city_name(key)}"


# Airports that are not hubs in the built-in zones. Bermuda never uses them as hubs.
# A country code in --from or --to (for example, GR) uses the airports of that country in this table and in the zones.
# Each airport here has international flights, at least in summer.
_NON_HUB_RAW = """
JMK|Mykonos|GR
JTR|Santorini|GR
KGS|Kos|GR
ZTH|Zakynthos|GR
EFL|Kefalonia|GR
PVK|Preveza|GR
KVA|Kavala|GR
VOL|Volos|GR
JSI|Skiathos|GR
MJT|Mytilene|GR
SMI|Samos|GR
LHR|London Heathrow|GB
LGW|London Gatwick|GB
STN|London Stansted|GB
LTN|London Luton|GB
LCY|London City|GB
SEN|London Southend|GB
MAN|Manchester|GB
BHX|Birmingham|GB
EDI|Edinburgh|GB
GLA|Glasgow|GB
PIK|Glasgow Prestwick|GB
BRS|Bristol|GB
NCL|Newcastle|GB
LBA|Leeds Bradford|GB
LPL|Liverpool|GB
EMA|East Midlands|GB
BFS|Belfast International|GB
BHD|Belfast City|GB
ABZ|Aberdeen|GB
INV|Inverness|GB
CWL|Cardiff|GB
EXT|Exeter|GB
BOH|Bournemouth|GB
SOU|Southampton|GB
NWI|Norwich|GB
"""


def _parse_raw(raw: str) -> dict[str, tuple[str, str]]:
    table: dict[str, tuple[str, str]] = {}
    for line in raw.strip().splitlines():
        code, city, country = line.split("|")
        table[code] = (city, country)
    return table


# The 1.2 tables, from the built-in zones. To change the hubs, change zones.json, or add a user zone file.
# The notes of the zone schengen in zones.json give the Schengen members at the end of 2026.
SCHENGEN_AIRPORTS: dict[str, tuple[str, str]] = dict(builtin().zones["schengen"].hubs)
NON_SCHENGEN_HUBS: dict[str, tuple[str, str]] = dict(builtin().zones["non-schengen"].hubs)
# The hubs of the zone "any", with the Schengen airports first. --any-hub uses this table when there is no --via.
HUB_AIRPORTS: dict[str, tuple[str, str]] = dict(builtin().zones["any"].hubs)
SCHENGEN_COUNTRIES: frozenset[str] = builtin().zones["schengen"].countries
NON_HUB_AIRPORTS: dict[str, tuple[str, str]] = _parse_raw(_NON_HUB_RAW)
# The built-in airports that Bermuda knows, with a city and a country: the hubs first, then the other airports.
# known_airports() also includes the hubs of a user zone file.
KNOWN_AIRPORTS: dict[str, tuple[str, str]] = {**builtin().hubs, **NON_HUB_AIRPORTS}


COUNTRY_NAMES: dict[str, str] = {
    "AT": "Austria",
    "BE": "Belgium",
    "BG": "Bulgaria",
    "HR": "Croatia",
    "CZ": "Czechia",
    "DK": "Denmark",
    "EE": "Estonia",
    "FI": "Finland",
    "FR": "France",
    "DE": "Germany",
    "GR": "Greece",
    "HU": "Hungary",
    "IS": "Iceland",
    "IT": "Italy",
    "LV": "Latvia",
    "LI": "Liechtenstein",
    "LT": "Lithuania",
    "LU": "Luxembourg",
    "MT": "Malta",
    "NL": "Netherlands",
    "NO": "Norway",
    "PL": "Poland",
    "PT": "Portugal",
    "RO": "Romania",
    "SK": "Slovakia",
    "SI": "Slovenia",
    "ES": "Spain",
    "SE": "Sweden",
    "CH": "Switzerland",
    "TR": "Turkey",
    "RS": "Serbia",
    "AL": "Albania",
    "MK": "North Macedonia",
    "ME": "Montenegro",
    "BA": "Bosnia and Herzegovina",
    "XK": "Kosovo",
    "CY": "Cyprus",
    "IE": "Ireland",
    "MD": "Moldova",
    "GE": "Georgia",
    "IL": "Israel",
    "QA": "Qatar",
    "AE": "United Arab Emirates",
    "BH": "Bahrain",
    "KW": "Kuwait",
    "OM": "Oman",
    "SA": "Saudi Arabia",
    "JO": "Jordan",
    "EG": "Egypt",
    "GB": "United Kingdom",
}


def country_names() -> dict[str, str]:
    """Return the names of the countries: the airport table, the table above, and the names from the zone files."""
    from .places import countries  # The module places imports this module.

    try:
        extra = load().countries
    except ZoneError:
        extra = builtin().countries
    return {**countries(), **COUNTRY_NAMES, **extra}


def known_airports() -> dict[str, tuple[str, str]]:
    """Return all airports that Bermuda knows: the hubs of all zones, then the airports that are not hubs."""
    return {**known_hubs(), **NON_HUB_AIRPORTS}


def country_of(airport: str) -> str | None:
    """Return the country of an airport: from the known airports, else from the airport table. Else None."""
    if entry := known_airports().get(airport):
        return entry[1]
    from .places import airports  # The module places imports this module.

    found = airports().get(airport)
    return found.country if found else None


def city_name(airport: str) -> str:
    if entry := known_airports().get(airport):
        return entry[0]
    from .places import city_of

    return city_of(airport)


def table_airports(country: str) -> list[str]:
    """Return the airports of a country from the airport table (OurAirports, the airports with scheduled flights).

    Bermuda uses the large airports. If the country has no large airport, it uses the medium airports.
    The small airports usually have only domestic flights.
    """
    from .places import airports

    in_country = [a for a in airports().values() if a.country == country]
    for size in ("L", "M"):
        if found := sorted(a.code for a in in_country if a.size == size):
            return found
    return []


_NEARBY = re.compile(r"([A-Z]{3})\+(\d{1,4})(KM|MI)?")
MAX_NEARBY_KM = 1000
KM_PER_MILE = 1.609344


def nearby_distance(token: str) -> tuple[str, float] | None:
    """Return the airport and the distance in km of a nearby code such as ``SKG+150`` or ``SKG+90mi``.

    Return None if the token is not a nearby code. Raises ValueError if the distance is 0 or too large.
    """
    match = _NEARBY.fullmatch(token.upper())
    if match is None:
        return None
    code, number, unit = match.groups()
    km = int(number) * (KM_PER_MILE if unit == "MI" else 1)
    if not 0 < km <= MAX_NEARBY_KM:
        raise ValueError(f"{token}: the distance must be more than 0 and not more than {MAX_NEARBY_KM} km")
    return code, km


def expand_airports(spec: str) -> list[str]:
    """Change the --from or --to text into a list of airports. Each airport is in the list one time.

    The rule for each code:

    * 2 letters: a country code. ``GR`` gives all airports in Greece that Bermuda knows: the hubs and
      the airports in ``NON_HUB_AIRPORTS``. For a country with none of them (for example ``MA``),
      Bermuda uses the large airports of the airport table (see ``table_airports``).
    * 3 letters: a metropolitan-area code if it is in ``METRO_CODES`` (``LON``). Else, an airport code.
    * An airport code or a metropolitan-area code, "+" and a distance: the airports of the code, and the large and
      medium airports in that distance (see ``places.nearby``). The unit is km, or miles with ``mi``: ``SKG+150``
      or ``SKG+90mi``.

    IATA airport codes always have 3 letters. Thus a code cannot be a country and an airport.
    Raises ValueError for a country with no airports, and for a nearby code that is not correct.
    """
    out: list[str] = []
    for token in _tokens(spec):
        if "+" in token:
            near = nearby_distance(token)
            if near is None:
                raise ValueError(
                    f"{token}: for the nearby airports, use an airport code, + and a distance, "
                    "for example SKG+150 (km) or SKG+90mi"
                )
            from .places import nearby  # The module places imports this module.

            center, km = near
            codes = []
            for code in METRO_CODES.get(center, (center,)):  # LON+50: the airports near each London airport.
                codes += [c for c in nearby(code, km) if c not in codes]
        elif len(token) == 2:
            codes = [c for c, (_, cc) in known_airports().items() if cc == token] or table_airports(token)
            if not codes:
                raise ValueError(
                    f"Bermuda knows no airports in {token}. Use a 2-letter ISO country code (GB, not UK), "
                    "or use airport codes."
                )
        else:
            codes = METRO_CODES.get(token, (token,))
        out += [c for c in codes if c not in out]
    return out


def resolve_hubs(
    spec: str | None,
    exclude_countries: set[str],
    exclude_airports: set[str],
    any_hub: bool = False,
    zone: Zone | str | None = None,
) -> list[str]:
    """Return the possible hubs from airport codes and 2-letter country codes, without the excluded ones.

    ``None`` means "all hubs of the zone". The default zone is ``schengen``. ``any_hub`` is the old
    name for the zone ``any``. A country code changes into the airports of that country in the zone.
    If the zone has the rule ``open_via``, it changes into the airports of that country in all zones.
    Bermuda uses airport codes as you give them.
    """
    if not isinstance(zone, Zone):
        zone = get_zone(zone or ("any" if any_hub else DEFAULT_ZONE))
    if spec is None:
        candidates = list(zone.hubs)
    else:
        table = known_hubs() if zone.open_via else zone.hubs
        candidates = []
        for token in _tokens(spec):
            if len(token) == 2:  # A country code.
                if not zone.open_via and token not in zone.countries:
                    raise ValueError(
                        f"{token} is not a country in the zone {zone.name} (to use it, select a different zone)"
                    )
                in_country = [c for c, (_, cc) in table.items() if cc == token]
                if not in_country:
                    raise ValueError(f"Bermuda knows no hub airports in {token}")
                candidates += in_country
            else:
                candidates += list(METRO_CODES.get(token, (token,)))
    hubs: list[str] = []
    for code in candidates:
        country = zone.hubs[code][1] if code in zone.hubs else country_of(code)
        if code in exclude_airports or code in hubs:
            continue
        if country is not None and country in exclude_countries:
            continue
        hubs.append(code)
    return hubs


def not_in_zone(zone: Zone, airports: list[str]) -> list[str]:
    """Return the airports that are not in the zone. With the rule open_via: the airports that are in no zone.

    Bermuda uses this for warnings about --via.
    """
    table = known_hubs() if zone.open_via else zone.hubs
    return [a for a in airports if a not in table]


def _tokens(spec: str) -> list[str]:
    return [t.strip().upper() for t in spec.replace(" ", ",").split(",") if t.strip()]
