import json
import os
from datetime import date
from pathlib import Path

import pytest

from bermuda import zones
from bermuda.airports import (
    COUNTRY_NAMES,
    HUB_AIRPORTS,
    NON_SCHENGEN_HUBS,
    SCHENGEN_AIRPORTS,
    SCHENGEN_COUNTRIES,
    city_key,
    city_name,
    country_names,
    country_of,
)
from bermuda.service import InvalidSearch, SearchParams, resolve, run_search
from bermuda.zones import ZoneError, caution, get_zone, known_hubs, load, user_zones_path
from helpers import leg
from test_search import LON, FakeBackend

DEC19 = (date(2026, 12, 19), date(2026, 12, 19))


def tables_1_2() -> dict[str, dict[str, tuple[str, str]]]:
    """Read the hub tables of Bermuda 1.2 from tests/data/hubs-1.2.txt."""
    tables: dict[str, dict[str, tuple[str, str]]] = {}
    current: dict[str, tuple[str, str]] = {}
    for line in (Path(__file__).parent / "data" / "hubs-1.2.txt").read_text().splitlines():
        if line.startswith("#") or not line.strip():
            continue
        if line.startswith("["):
            current = tables.setdefault(line.strip("[]"), {})
            continue
        code, city, country = line.split("|")
        current[code] = (city, country)
    return tables


# The Schengen countries of Bermuda 1.2, in the order of the 1.2 code.
COUNTRIES_1_2 = [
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


def test_schengen_zone_is_the_1_2_table():
    old = tables_1_2()
    schengen, non_schengen, any_zone = get_zone("schengen"), get_zone("non-schengen"), get_zone("any")
    # The same airports, cities, countries and order. The order sets the queries, and thus the cache keys.
    assert list(schengen.hubs.items()) == list(old["schengen"].items())
    assert list(non_schengen.hubs.items()) == list(old["non-schengen"].items())
    assert list(any_zone.hubs.items()) == [*old["schengen"].items(), *old["non-schengen"].items()]
    assert schengen.countries == SCHENGEN_COUNTRIES == frozenset(COUNTRIES_1_2)
    assert schengen.min_connection == any_zone.min_connection == 150
    assert schengen.no_dest_country and any_zone.no_dest_country and not schengen.open_via and any_zone.open_via
    # The old names of the tables still work.
    assert old["schengen"] == SCHENGEN_AIRPORTS and old["non-schengen"] == NON_SCHENGEN_HUBS
    assert list(HUB_AIRPORTS) == [*old["schengen"], *old["non-schengen"]]


@pytest.mark.parametrize(
    ("dest", "via", "exclude", "allow"),
    [
        ("SKG", None, "", False),
        ("MLA", None, "IT, BVA", False),
        ("ATH,SKG", "DE, AT, MIL, ZRH", "", False),
        ("SKG", None, "", True),
        ("BCN", "MUC, VIE, IST", "", False),
    ],
)
def test_default_search_has_the_1_2_hubs(dest, via, exclude, allow):
    """The default search and --zone schengen have the hubs, the rules and the queries of Bermuda 1.2."""
    old = tables_1_2()["schengen"]
    dests = dest.split(",")
    ex_countries = {c.strip() for c in exclude.split(",") if len(c.strip()) == 2}
    ex_airports = {c.strip() for c in exclude.split(",") if len(c.strip()) == 3}
    if not allow:
        ex_countries |= {old[d][1] for d in dests if d in old}
    # The rules of Bermuda 1.2, with the 1.2 table.
    metro = {"MIL": ["MXP", "LIN", "BGY"]}
    if via is None:
        candidates = list(old)
    else:
        candidates = []
        for token in (t.strip() for t in via.split(",")):
            candidates += (
                [c for c, (_, cc) in old.items() if cc == token] if len(token) == 2 else metro.get(token, [token])
            )
    ends = set(LON) | set(dests)
    wanted = [c for c in candidates if c not in ex_airports | ends and old.get(c, ("", ""))[1] not in ex_countries]
    params = {"depart": DEC19, "dest": dest, "via": via, "exclude": exclude, "allow_dest_country": allow}
    default, explicit = resolve(SearchParams(**params)), resolve(SearchParams(**params, zone="schengen"))
    assert default.hubs == explicit.hubs == wanted
    assert default.zone == "schengen" and default.min_connection == 150
    assert default.excluded_countries == sorted(ex_countries)


def test_default_run_search_sends_the_1_2_queries(tmp_path):
    flights = [
        leg("STN", "VIE", "2026-12-19 07:00", "2026-12-19 10:00"),
        leg("VIE", "SKG", "2026-12-19 13:00", "2026-12-19 16:00"),
    ]
    sent = []
    for n, extra in enumerate([{}, {"zone": "schengen"}, {"zone": "SCHENGEN"}]):
        backend = FakeBackend(flights)
        backend.on_wait, backend.requests_made = None, 0
        params = SearchParams(depart=DEC19, stay=(0, 0), cache_file=tmp_path / f"c{n}.sqlite3", **extra)
        outcome = run_search(params, backend=backend)
        assert [(o.hub, o.price) for o in outcome.outbound] == [("VIE", 100)]
        sent.append(sorted(backend.queries, key=repr))
    assert sent[0] == sent[1] == sent[2]
    scanned = {h for q in sent[0] if q.destinations == ("SKG",) and q.max_stops == 0 for h in q.origins}
    assert scanned == {c for c, (_, cc) in tables_1_2()["schengen"].items() if cc != "GR"}


def test_built_in_zones():
    data = load()
    assert list(data.zones) == ["schengen", "non-schengen", "any", "gulf"]
    assert data.user_file is None and data.hubs == known_hubs()
    gulf = get_zone("gulf")
    assert {"IST", "SAW", "DOH", "DXB", "AUH"} <= set(gulf.hubs)
    assert gulf.long_haul and gulf.min_connection > get_zone("schengen").min_connection
    assert [title for title, _ in gulf.sections] == ["Istanbul and the Gulf (long haul)"]
    assert [title for title, _ in get_zone("any").sections] == ["Schengen area", "Not in the Schengen area"]
    assert {cc for _, cc in known_hubs().values()} <= set(COUNTRY_NAMES)
    assert country_of("DOH") == "QA" and city_name("DXB") == "Dubai" and country_names()["AE"] == "United Arab Emirates"
    assert city_key("SHJ") == city_key("DXB") == "Dubai"
    with pytest.raises(ZoneError, match="knows no zone 'asia'"):
        get_zone("asia")


def test_caution_for_zones_other_than_schengen():
    assert caution(get_zone("schengen")) is None
    for name in ("non-schengen", "any", "gulf"):
        text = caution(get_zone(name))
        assert "100 results" in text and "Verifying" in text
    assert "240 minutes" in caution(get_zone("gulf")) and "passport control" in caution(get_zone("gulf"))
    assert "passport control" not in caution(get_zone("any"))


def test_zone_rules_in_resolve():
    gulf = resolve(SearchParams(depart=DEC19, dest="BKK", zone="gulf"))
    assert gulf.hubs == list(get_zone("gulf").hubs) and gulf.zone == "gulf" and gulf.min_connection == 240
    assert resolve(SearchParams(depart=DEC19, dest="BKK", zone="gulf", min_connection=90)).min_connection == 90
    # No hub in the country of the destination: for DXB, no hubs in the United Arab Emirates.
    dubai = resolve(SearchParams(depart=DEC19, dest="DXB", zone="gulf"))
    assert dubai.excluded_countries == ["AE"] and not {"DXB", "SHJ", "AUH"} & set(dubai.hubs)
    assert {"SHJ", "AUH"} <= set(
        resolve(SearchParams(depart=DEC19, dest="DXB", zone="gulf", allow_dest_country=True)).hubs
    )
    # --via: country codes of the zone only. The zone any accepts the countries of all zones.
    assert resolve(SearchParams(depart=DEC19, dest="BKK", zone="gulf", via="AE, QA")).hubs == [
        "DXB",
        "SHJ",
        "AUH",
        "DOH",
    ]
    with pytest.raises(InvalidSearch, match="not a country in the zone gulf"):
        resolve(SearchParams(depart=DEC19, dest="BKK", zone="gulf", via="DE"))
    assert resolve(SearchParams(depart=DEC19, any_hub=True, via="QA")).hubs == ["DOH"]
    assert resolve(SearchParams(depart=DEC19, zone="gulf", via="DOH, FRA")).notes == [
        "Not in the zone gulf (Bermuda uses them): FRA"
    ]
    # any_hub is the old name for the zone any. An explicit zone has priority.
    assert resolve(SearchParams(depart=DEC19, any_hub=True)).zone == "any"
    assert resolve(SearchParams(depart=DEC19, any_hub=True, zone="gulf")).zone == "gulf"
    with pytest.raises(InvalidSearch, match="knows no zone 'nowhere'"):
        resolve(SearchParams(depart=DEC19, zone="nowhere"))


def test_min_connection_follows_the_zone(tmp_path):
    # Land at IST at 12:00, leave at 15:20: a connection of 200 minutes.
    flights = [
        leg("LHR", "IST", "2026-12-19 06:00", "2026-12-19 12:00", 150, "TK 1980"),
        leg("IST", "BKK", "2026-12-19 15:20", "2026-12-20 05:00", 300, "TK 68"),
    ]
    found = {}
    for zone in ("any", "gulf"):
        backend = FakeBackend(flights)
        backend.on_wait, backend.requests_made = None, 0
        params = SearchParams(
            depart=DEC19, origin="LHR", dest="BKK", stay=(0, 0), zone=zone, via="IST", cache_file=tmp_path / "c.sqlite3"
        )
        outcome = run_search(params, backend=backend)
        found[zone] = [(o.hub, o.price) for o in outcome.outbound]
        assert outcome.query_summary()["min_connection"] == {"any": 150, "gulf": 240}[zone]
        assert outcome.query_summary()["zone"] == zone and outcome.query_summary()["schengen_only"] is False
    assert found == {"any": [("IST", 450)], "gulf": []}


def write_zones(tmp_path: Path, monkeypatch, doc) -> Path:
    path = tmp_path / "zones.json"
    path.write_text(doc if isinstance(doc, str) else json.dumps(doc))
    monkeypatch.setenv("BERMUDA_ZONES", str(path))
    return path


ASIA = {
    "zones": {
        "asia": {
            "title": "South-East Asia",
            "description": "Hubs for trips in Asia.",
            "include": ["gulf"],
            "rules": {"min_connection": 300, "long_haul": True},
            "hubs": [["BKK", "Bangkok", "TH"], ["DMK", "Bangkok Don Mueang", "TH"], ["KUL", "Kuala Lumpur", "MY"]],
        },
        "non-schengen": {"title": "Balkans", "hubs": [["BEG", "Belgrade", "RS"], ["TIA", "Tirana", "AL"]]},
        "home": {"title": "Home", "rules": {"no_dest_country": False}, "hubs": [["ATH", "Athens", "GR"]]},
    },
    "countries": {"TH": "Thailand", "MY": "Malaysia"},
}


def test_user_file_adds_and_replaces_zones(tmp_path, monkeypatch):
    assert user_zones_path() != tmp_path / "zones.json"
    path = write_zones(tmp_path, monkeypatch, ASIA)
    assert user_zones_path() == path
    data = load()
    assert list(data.zones) == ["schengen", "non-schengen", "any", "gulf", "asia", "home"]
    assert data.user_file == path and get_zone("asia").source == str(path)
    asia = get_zone("ASIA")
    assert list(asia.hubs)[:3] == ["BKK", "DMK", "KUL"] and "DOH" in asia.hubs
    assert [t for t, _ in asia.sections] == ["South-East Asia", "Istanbul and the Gulf (long haul)"]
    assert asia.min_connection == 300 and asia.long_haul and asia.no_dest_country
    assert country_of("BKK") == "TH" and country_names()["TH"] == "Thailand"
    # A zone with the name of a built-in zone replaces it. The zones that include it change too.
    assert list(get_zone("non-schengen").hubs) == ["BEG", "TIA"]
    assert list(get_zone("any").hubs)[-2:] == ["BEG", "TIA"] and "IST" not in get_zone("any").hubs
    # The rules of the zone apply in the search.
    plan = resolve(SearchParams(depart=DEC19, dest="BKK", zone="asia"))
    assert "DMK" not in plan.hubs and "KUL" in plan.hubs and plan.min_connection == 300
    assert resolve(SearchParams(depart=DEC19, dest="SKG", zone="home")).hubs == ["ATH"]  # no_dest_country is false.
    # Bermuda reads the file again when it changes.
    ASIA2 = {"zones": {"asia": {**ASIA["zones"]["asia"], "rules": {"min_connection": 200}}}}
    path.write_text(json.dumps(ASIA2))
    os.utime(path, ns=(path.stat().st_atime_ns, path.stat().st_mtime_ns + 10**9))
    assert get_zone("asia").min_connection == 200 and "home" not in load().zones


@pytest.mark.parametrize(
    ("doc", "message"),
    [
        ("{not json", "not valid JSON"),
        ({"zone": {}}, 'the key "zones"'),
        ({"zones": {}, "extra": 1}, "unknown keys extra"),
        ({"zones": {"Big Zone": {"hubs": [["BKK", "Bangkok", "TH"]]}}}, "lower-case letters"),
        ({"zones": {"x": {"hubs": [["BKK", "Bangkok"]]}}}, 'write each hub as \\["code", "city", "country"\\]'),
        ({"zones": {"x": {"hubs": [["bkk", "Bangkok", "TH"]]}}}, "write each hub"),
        ({"zones": {"x": {"hubs": []}}}, "the zone has no hubs"),
        ({"zones": {"x": {"include": ["nowhere"]}}}, "includes the zone 'nowhere'"),
        ({"zones": {"x": {"include": ["y"]}, "y": {"include": ["x"]}}}, "include each other: x -> y -> x"),
        ({"zones": {"x": {"include": ["gulf"], "rules": {"min_conection": 200}}}}, "unknown rule 'min_conection'"),
        ({"zones": {"x": {"include": ["gulf"], "rules": {"min_connection": "200"}}}}, "a whole number"),
        ({"zones": {"x": {"include": ["gulf"], "rules": {"min_connection": 5000}}}}, "between 0 and 1440"),
        ({"zones": {"x": {"include": ["gulf"], "rules": {"long_haul": 1}}}}, "true or false"),
        ({"zones": {"x": {"include": ["gulf"], "colour": "red"}}}, "unknown keys colour"),
        ({"zones": {"x": {"include": ["gulf"]}}, "countries": {"Thailand": "TH"}}, "2-letter country code"),
    ],
)
def test_user_file_errors(tmp_path, monkeypatch, doc, message):
    path = write_zones(tmp_path, monkeypatch, doc)
    with pytest.raises(ZoneError, match=message) as error:
        load()
    assert str(path) in str(error.value)
    with pytest.raises(InvalidSearch, match=message):
        resolve(SearchParams(depart=DEC19))
    # The airport names and countries use the built-in zones.
    assert country_of("DOH") == "QA" and known_hubs() == zones.builtin().hubs


def test_readme_example_is_a_valid_user_file(tmp_path, monkeypatch):
    readme = (Path(__file__).parent.parent / "README.md").read_text()
    example = readme.split("### Add or change zones", 1)[1].split("```json\n", 1)[1].split("```", 1)[0]
    write_zones(tmp_path, monkeypatch, example)
    asia = get_zone("asia")
    assert list(asia.hubs)[:3] == ["BKK", "KUL", "SIN"] and asia.long_haul and asia.min_connection == 240
    assert "DOH" in asia.hubs and country_names()["SG"] == "Singapore"
