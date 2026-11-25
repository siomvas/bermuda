"""Airport reference data: metro-area codes, same-city airport groups, hub candidates.

Two hub tables:

* ``SCHENGEN_AIRPORTS`` - the default hubs. Deliberately broad: when no ``--via`` list is
  given, every airport here (minus excluded countries) is scanned for flights to/from the
  destination, so a hub only shows up in results if it actually has a nonstop flight.
* ``NON_SCHENGEN_HUBS`` - a curated set of airports outside Schengen that plausibly connect
  London and the Balkans/Eastern Mediterranean. Only used with ``--any-hub`` (GUI: "Schengen
  hubs only" unticked).

Edit freely - it is plain data.
"""

from __future__ import annotations

# Codes that expand to several airports when used with --from / --to.
METRO_CODES: dict[str, tuple[str, ...]] = {
    "LON": ("LHR", "LGW", "STN", "LTN", "LCY", "SEN"),
    "MIL": ("MXP", "LIN", "BGY"),
    "ROM": ("FCO", "CIA"),
    "PAR": ("CDG", "ORY", "BVA"),
    "STO": ("ARN", "BMA", "NYO"),
}

# Airports you can reasonably change between on a stopover (same city, ground link).
# Used when the stopover arrives at one airport and the onward flight leaves another.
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
    """Key shared by airports in the same city (the airport code itself otherwise)."""
    return _CITY_OF.get(airport, airport)


def same_city_airports(airport: str) -> tuple[str, ...]:
    return CITY_GROUPS.get(_CITY_OF.get(airport, ""), (airport,))


def place_label(key: str) -> str:
    """Readable name for a city_key: "Milan (MXP/LIN/BGY)" or "VIE Vienna"."""
    if key in CITY_GROUPS:
        return f"{key} ({'/'.join(CITY_GROUPS[key])})"
    return f"{key} {city_name(key)}"


# IATA|City|Country (ISO 3166-1 alpha-2). Schengen members as of late 2026 (Bulgaria and
# Romania fully since 1 Jan 2025): AT BE BG HR CZ DK EE FI FR DE GR HU IS IT LV LI LT LU MT
# NL NO PL PT RO SK SI ES SE CH.
# Not Schengen: UK, Ireland, Cyprus (expected to join in 2027: move LCA/PFO here when it
# does), and everything outside the EU/EFTA.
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


# Not Schengen: hub candidates for --any-hub. Each has flights to London and is a plausible
# place to connect to SKG/the Balkans; the scan drops any that don't fly the route.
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


def _parse_raw(raw: str) -> dict[str, tuple[str, str]]:
    table: dict[str, tuple[str, str]] = {}
    for line in raw.strip().splitlines():
        code, city, country = line.split("|")
        table[code] = (city, country)
    return table


SCHENGEN_AIRPORTS: dict[str, tuple[str, str]] = _parse_raw(_SCHENGEN_RAW)
NON_SCHENGEN_HUBS: dict[str, tuple[str, str]] = _parse_raw(_NON_SCHENGEN_RAW)
# Every hub candidate, Schengen first: what --any-hub scans when there is no --via.
HUB_AIRPORTS: dict[str, tuple[str, str]] = {**SCHENGEN_AIRPORTS, **NON_SCHENGEN_HUBS}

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
}


def country_of(airport: str) -> str | None:
    entry = HUB_AIRPORTS.get(airport)
    return entry[1] if entry else None


def city_name(airport: str) -> str:
    entry = HUB_AIRPORTS.get(airport)
    return entry[0] if entry else airport


def expand_airports(spec: str) -> list[str]:
    """Expand ``"LON"`` / ``"LHR,STN"`` / ``"MIL,FCO"`` into a de-duplicated airport list."""
    out: list[str] = []
    for token in _tokens(spec):
        for code in METRO_CODES.get(token, (token,)):
            if code not in out:
                out.append(code)
    return out


def resolve_hubs(
    spec: str | None, exclude_countries: set[str], exclude_airports: set[str], any_hub: bool = False
) -> list[str]:
    """Hub candidates: airports and/or 2-letter country codes, filtered by exclusions.

    ``None`` means "every Schengen airport in the table", or with ``any_hub`` every airport
    in both tables. Country codes expand from the same table(s); airport codes are taken
    as given either way.
    """
    table = HUB_AIRPORTS if any_hub else SCHENGEN_AIRPORTS
    if spec is None:
        candidates = list(table)
    else:
        candidates = []
        for token in _tokens(spec):
            if len(token) == 2:  # country code
                if not any_hub and token not in SCHENGEN_COUNTRIES:
                    raise ValueError(f"{token} is not a Schengen country (allow any hub to use it)")
                in_country = [c for c, (_, cc) in table.items() if cc == token]
                if not in_country:
                    raise ValueError(f"No hub airports known in {token}")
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
    """Airports not in the Schengen table (for warnings about --via input)."""
    return [a for a in airports if a not in SCHENGEN_AIRPORTS]


def unknown_hubs(airports: list[str]) -> list[str]:
    """Airports in neither hub table (for warnings about --any-hub --via input)."""
    return [a for a in airports if a not in HUB_AIRPORTS]


def _tokens(spec: str) -> list[str]:
    return [t.strip().upper() for t in spec.replace(" ", ",").split(",") if t.strip()]
