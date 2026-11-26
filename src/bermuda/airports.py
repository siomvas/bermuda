"""Airport data: codes for metropolitan areas, airports in the same city, and possible hubs.

There are two tables of hubs:

* ``SCHENGEN_AIRPORTS``: the default hubs. This table is large on purpose. If there is no
  ``--via`` list, Bermuda examines each airport in it (but not the excluded countries) for
  flights to and from the destination. Thus a hub is in the results only if it has a nonstop flight.
* ``NON_SCHENGEN_HUBS``: a selected set of airports out of the Schengen area. Each airport can
  connect London with the Balkans or the east of the Mediterranean. Bermuda uses this table only
  with ``--any-hub`` (in the GUI: "Schengen hubs only" is clear).

You can change these tables. They contain only data.
"""

from __future__ import annotations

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


# IATA|City|Country (ISO 3166-1 alpha-2). The Schengen members at the end of 2026 are:
# AT BE BG HR CZ DK EE FI FR DE GR HU IS IT LV LI LT LU MT NL NO PL PT RO SK SI ES SE CH.
# Bulgaria and Romania are full members from 1 January 2025.
# These are not in the Schengen area: the UK, Ireland, Cyprus and all countries out of the EU and EFTA.
# Cyprus will possibly join in 2027. Then move LCA and PFO into this table.
_SCHENGEN_RAW = """
VIE|Vienna|AT
SZG|Salzburg|AT
INN|Innsbruck|AT
GRZ|Graz|AT
LNZ|Linz|AT
BRU|Brussels|BE
CRL|Brussels Charleroi|BE
SOF|Sofia|BG
VAR|Varna|BG
BOJ|Burgas|BG
PDV|Plovdiv|BG
ZAG|Zagreb|HR
SPU|Split|HR
DBV|Dubrovnik|HR
ZAD|Zadar|HR
PRG|Prague|CZ
BRQ|Brno|CZ
CPH|Copenhagen|DK
BLL|Billund|DK
AAR|Aarhus|DK
AAL|Aalborg|DK
TLL|Tallinn|EE
HEL|Helsinki|FI
CDG|Paris Charles de Gaulle|FR
ORY|Paris Orly|FR
BVA|Paris Beauvais|FR
LYS|Lyon|FR
MRS|Marseille|FR
NCE|Nice|FR
TLS|Toulouse|FR
BOD|Bordeaux|FR
NTE|Nantes|FR
MPL|Montpellier|FR
SXB|Strasbourg|FR
LIL|Lille|FR
BSL|Basel-Mulhouse|FR
FRA|Frankfurt|DE
MUC|Munich|DE
BER|Berlin|DE
HAM|Hamburg|DE
DUS|Dusseldorf|DE
CGN|Cologne Bonn|DE
STR|Stuttgart|DE
HAJ|Hannover|DE
NUE|Nuremberg|DE
LEJ|Leipzig|DE
DRS|Dresden|DE
BRE|Bremen|DE
DTM|Dortmund|DE
FMM|Memmingen|DE
NRN|Weeze|DE
HHN|Frankfurt Hahn|DE
FKB|Karlsruhe Baden-Baden|DE
FMO|Munster Osnabruck|DE
PAD|Paderborn|DE
SCN|Saarbrucken|DE
ATH|Athens|GR
SKG|Thessaloniki|GR
HER|Heraklion|GR
CHQ|Chania|GR
RHO|Rhodes|GR
CFU|Corfu|GR
KLX|Kalamata|GR
BUD|Budapest|HU
DEB|Debrecen|HU
KEF|Reykjavik|IS
FCO|Rome Fiumicino|IT
CIA|Rome Ciampino|IT
MXP|Milan Malpensa|IT
LIN|Milan Linate|IT
BGY|Milan Bergamo|IT
VCE|Venice|IT
TSF|Treviso|IT
BLQ|Bologna|IT
NAP|Naples|IT
PSA|Pisa|IT
FLR|Florence|IT
BRI|Bari|IT
BDS|Brindisi|IT
CTA|Catania|IT
PMO|Palermo|IT
TRN|Turin|IT
VRN|Verona|IT
CAG|Cagliari|IT
GOA|Genoa|IT
TRS|Trieste|IT
AOI|Ancona|IT
PSR|Pescara|IT
SUF|Lamezia Terme|IT
RIX|Riga|LV
VNO|Vilnius|LT
KUN|Kaunas|LT
LUX|Luxembourg|LU
MLA|Malta|MT
AMS|Amsterdam|NL
EIN|Eindhoven|NL
RTM|Rotterdam|NL
OSL|Oslo|NO
TRF|Oslo Torp|NO
BGO|Bergen|NO
SVG|Stavanger|NO
WAW|Warsaw Chopin|PL
WMI|Warsaw Modlin|PL
KRK|Krakow|PL
KTW|Katowice|PL
GDN|Gdansk|PL
WRO|Wroclaw|PL
POZ|Poznan|PL
RZE|Rzeszow|PL
LIS|Lisbon|PT
OPO|Porto|PT
FAO|Faro|PT
OTP|Bucharest|RO
CLJ|Cluj-Napoca|RO
TSR|Timisoara|RO
IAS|Iasi|RO
SBZ|Sibiu|RO
BTS|Bratislava|SK
KSC|Kosice|SK
LJU|Ljubljana|SI
MAD|Madrid|ES
BCN|Barcelona|ES
AGP|Malaga|ES
VLC|Valencia|ES
PMI|Palma de Mallorca|ES
ALC|Alicante|ES
SVQ|Seville|ES
BIO|Bilbao|ES
ARN|Stockholm Arlanda|SE
BMA|Stockholm Bromma|SE
NYO|Stockholm Skavsta|SE
GOT|Gothenburg|SE
MMX|Malmo|SE
ZRH|Zurich|CH
GVA|Geneva|CH
BRN|Bern|CH
LUG|Lugano|CH
"""


# Possible hubs for --any-hub, out of the Schengen area. Each airport has flights to London and
# can connect to SKG or the Balkans. The search removes the airports that do not fly the route.
_NON_SCHENGEN_RAW = """
IST|Istanbul|TR
SAW|Istanbul Sabiha Gokcen|TR
BEG|Belgrade|RS
INI|Nis|RS
TIA|Tirana|AL
SKP|Skopje|MK
OHD|Ohrid|MK
TGD|Podgorica|ME
TIV|Tivat|ME
SJJ|Sarajevo|BA
TZL|Tuzla|BA
BNX|Banja Luka|BA
PRN|Pristina|XK
LCA|Larnaca|CY
PFO|Paphos|CY
DUB|Dublin|IE
ORK|Cork|IE
RMO|Chisinau|MD
KUT|Kutaisi|GE
TBS|Tbilisi|GE
TLV|Tel Aviv|IL
"""


# Airports that are not in the two hub tables. Bermuda never uses them as hubs.
# A country code in --from or --to (for example, GR) uses the airports of that country in all tables.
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


SCHENGEN_AIRPORTS: dict[str, tuple[str, str]] = _parse_raw(_SCHENGEN_RAW)
NON_SCHENGEN_HUBS: dict[str, tuple[str, str]] = _parse_raw(_NON_SCHENGEN_RAW)
# All possible hubs, with the Schengen airports first. --any-hub uses this table when there is no --via.
HUB_AIRPORTS: dict[str, tuple[str, str]] = {**SCHENGEN_AIRPORTS, **NON_SCHENGEN_HUBS}
NON_HUB_AIRPORTS: dict[str, tuple[str, str]] = _parse_raw(_NON_HUB_RAW)
# All airports that Bermuda knows, with a city and a country: the hubs first, then the other airports.
KNOWN_AIRPORTS: dict[str, tuple[str, str]] = {**HUB_AIRPORTS, **NON_HUB_AIRPORTS}

SCHENGEN_COUNTRIES: frozenset[str] = frozenset(
    [
        "AT",
        "BE",
        "BG",
        "HR",
        "CZ",
        "DK",
        "EE",
        "FI",
        "FR",
        "DE",
        "GR",
        "HU",
        "IS",
        "IT",
        "LV",
        "LI",
        "LT",
        "LU",
        "MT",
        "NL",
        "NO",
        "PL",
        "PT",
        "RO",
        "SK",
        "SI",
        "ES",
        "SE",
        "CH",
    ]
)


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
    "GB": "United Kingdom",
}


def country_of(airport: str) -> str | None:
    entry = KNOWN_AIRPORTS.get(airport)
    return entry[1] if entry else None


def city_name(airport: str) -> str:
    entry = KNOWN_AIRPORTS.get(airport)
    return entry[0] if entry else airport


def expand_airports(spec: str) -> list[str]:
    """Change the --from or --to text into a list of airports. Each airport is in the list one time.

    The rule for each code:

    * 2 letters: a country code. ``GR`` gives all airports in Greece that Bermuda knows.
    * 3 letters: a metropolitan-area code if it is in ``METRO_CODES`` (``LON``). Else, an airport code.

    IATA airport codes always have 3 letters. Thus a code cannot be a country and an airport.
    Raises ValueError for a country with no known airports.
    """
    out: list[str] = []
    for token in _tokens(spec):
        if len(token) == 2:
            codes: tuple[str, ...] = tuple(c for c, (_, cc) in KNOWN_AIRPORTS.items() if cc == token)
            if not codes:
                raise ValueError(
                    f"Bermuda knows no airports in {token}. Use airport codes, or add the airports to airports.py."
                )
        else:
            codes = METRO_CODES.get(token, (token,))
        out += [c for c in codes if c not in out]
    return out


def resolve_hubs(
    spec: str | None, exclude_countries: set[str], exclude_airports: set[str], any_hub: bool = False
) -> list[str]:
    """Return the possible hubs from airport codes and 2-letter country codes, without the excluded ones.

    ``None`` means "all Schengen airports in the table". With ``any_hub``, it means all airports in
    the two tables. A country code changes into the airports of that country in the same tables.
    Bermuda uses airport codes as you give them.
    """
    table = HUB_AIRPORTS if any_hub else SCHENGEN_AIRPORTS
    if spec is None:
        candidates = list(table)
    else:
        candidates = []
        for token in _tokens(spec):
            if len(token) == 2:  # A country code.
                if not any_hub and token not in SCHENGEN_COUNTRIES:
                    raise ValueError(f"{token} is not a Schengen country (to use it, let Bermuda use all hubs)")
                in_country = [c for c, (_, cc) in table.items() if cc == token]
                if not in_country:
                    raise ValueError(f"Bermuda knows no hub airports in {token}")
                candidates += in_country
            else:
                candidates += list(METRO_CODES.get(token, (token,)))
    hubs: list[str] = []
    for code in candidates:
        country = country_of(code)
        if code in exclude_airports or code in hubs:
            continue
        if country is not None and country in exclude_countries:
            continue
        hubs.append(code)
    return hubs


def non_schengen(airports: list[str]) -> list[str]:
    """Return the airports that are not in the Schengen table. Bermuda uses this for warnings about --via."""
    return [a for a in airports if a not in SCHENGEN_AIRPORTS]


def unknown_hubs(airports: list[str]) -> list[str]:
    """Return the airports that are not in the two hub tables. Bermuda uses this for warnings about --any-hub --via."""
    return [a for a in airports if a not in HUB_AIRPORTS]


def _tokens(spec: str) -> list[str]:
    return [t.strip().upper() for t in spec.replace(" ", ",").split(",") if t.strip()]
