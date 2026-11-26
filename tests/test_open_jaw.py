"""Flexible home and destination airports (lists, city codes, country codes) and open-jaw round trips."""

import csv
import json
import threading
import time
from datetime import date

import pytest
from test_cli import FLIGHTS
from test_gui import request

from bermuda import cli, service
from bermuda.airports import (
    COUNTRY_NAMES,
    HUB_AIRPORTS,
    KNOWN_AIRPORTS,
    METRO_CODES,
    NON_HUB_AIRPORTS,
    city_name,
    country_of,
    expand_airports,
    resolve_hubs,
)
from bermuda.combine import Pairing, SameAirports, cheapest_by, date_matrix, lowest_total
from bermuda.gui import App, default_form, make_server, params_from_json
from bermuda.report import best_pairing, different_airports, json_document
from bermuda.search import LegFetcher, search_direction
from bermuda.service import InvalidSearch, SearchParams, airport_list_note, resolve, run_search
from helpers import leg
from test_search import FakeBackend

GREECE = [code for code, (_, cc) in KNOWN_AIRPORTS.items() if cc == "GR"]
DEST, HOME, BOTH = SameAirports(dest=True), SameAirports(home=True), SameAirports(dest=True, home=True)

# Fly into SKG or ATH through VIE. Fly home from SKG or ATH through BGY.
OPEN_JAW_FLIGHTS = [
    leg("STN", "VIE", "2026-12-19 08:00", "2026-12-19 11:00", 50, "FR 1"),
    leg("VIE", "SKG", "2026-12-19 15:00", "2026-12-19 18:00", 40, "FR 2"),
    leg("VIE", "ATH", "2026-12-19 15:30", "2026-12-19 18:30", 60, "FR 3"),
    leg("ATH", "BGY", "2027-01-09 08:00", "2027-01-09 10:00", 20, "FR 4"),
    leg("SKG", "BGY", "2027-01-09 09:00", "2027-01-09 11:00", 70, "FR 5"),
    leg("BGY", "STN", "2027-01-09 15:00", "2027-01-09 16:00", 30, "FR 6"),
]


def _backend(flights):
    backend = FakeBackend(flights)
    backend.on_wait, backend.requests_made = None, 0
    return backend


def _params(tmp_path, **kw):
    base = dict(
        depart=(date(2026, 12, 19), date(2026, 12, 19)),
        ret=(date(2027, 1, 9), date(2027, 1, 9)),
        origin="STN",
        dest="SKG,ATH",
        stay=(0, 1),
        via="VIE,BGY",
        cache_file=tmp_path / "c.sqlite3",
    )
    return SearchParams(**(base | kw))


# ----------------------------------------------------------------- the --from and --to text


def test_airport_codes_by_length():
    assert expand_airports("SKG") == ["SKG"]
    assert expand_airports("skg, ath,SKG") == ["SKG", "ATH"]
    assert expand_airports("MIL") == ["MXP", "LIN", "BGY"]  # 3 letters in the metro table: a city.
    greece = expand_airports("GR")  # 2 letters: a country.
    assert greece == GREECE and greece[:2] == ["ATH", "SKG"]
    assert {"JMK", "JTR", "ZTH", "CFU", "HER"} <= set(greece)
    assert expand_airports("SKG, GR") == ["SKG", *[a for a in GREECE if a != "SKG"]]
    assert expand_airports("CY") == ["LCA", "PFO"]
    uk = expand_airports("GB")  # The London airports first, in the order of LON.
    assert tuple(uk[:6]) == METRO_CODES["LON"] and {"MAN", "EDI", "BFS"} <= set(uk)
    assert expand_airports("LON, GB") == uk
    assert expand_airports("XYZ") == ["XYZ"]  # Bermuda uses an unknown airport code as you give it.
    with pytest.raises(ValueError, match="knows no airports in UK"):  # The ISO code of the UK is GB.
        expand_airports("UK")


def test_a_country_with_no_known_airports_uses_the_airport_table():
    morocco = expand_airports("MA")  # Bermuda has no Moroccan airports in its own tables.
    assert {"CMN", "RAK", "AGA"} <= set(morocco) and morocco == sorted(morocco)
    assert country_of("CMN") == "MA" and city_name("CMN") == "Casablanca"
    assert len(expand_airports("US")) > 10  # Only the large airports. The GUI and the CLI show a warning.
    # The countries in the tables of Bermuda do not change.
    assert expand_airports("GR") == GREECE and expand_airports("CY") == ["LCA", "PFO"]
    plan = resolve(SearchParams(depart=(date(2026, 12, 19),) * 2, dest="MA"))
    assert plan.dests == morocco and plan.excluded_countries == ["MA"]


def test_non_hub_airports_are_never_hubs():
    assert not set(NON_HUB_AIRPORTS) & set(HUB_AIRPORTS)
    assert {cc for _, cc in NON_HUB_AIRPORTS.values()} == {"GR", "GB"}
    assert country_of("JMK") == "GR" and city_name("JTR") == "Santorini"
    assert country_of("STN") == "GB" and city_name("LHR") == "London Heathrow"
    assert {cc for _, cc in KNOWN_AIRPORTS.values()} <= set(COUNTRY_NAMES)
    assert not set(NON_HUB_AIRPORTS) & set(resolve_hubs(None, set(), set(), any_hub=True))


def test_resolve_uses_every_destination_country():
    plan = resolve(SearchParams(depart=(date(2026, 12, 19),) * 2, dest="GR"))
    assert plan.dests == GREECE and plan.excluded_countries == ["GR"]
    assert not {"ATH", "SKG", "HER"} & set(plan.hubs)

    plan = resolve(SearchParams(depart=(date(2026, 12, 19),) * 2, dest="SKG,LCA", any_hub=True))
    assert plan.excluded_countries == ["CY", "GR"]
    assert not {"ATH", "LCA", "PFO"} & set(plan.hubs) and "IST" in plan.hubs

    # A destination that is not in the hub tables still removes the hubs in its country.
    plan = resolve(SearchParams(depart=(date(2026, 12, 19),) * 2, dest="JMK"))
    assert plan.excluded_countries == ["GR"] and "ATH" not in plan.hubs

    with pytest.raises(InvalidSearch, match="knows no airports in UK"):
        resolve(SearchParams(depart=(date(2026, 12, 19),) * 2, dest="UK"))


def test_from_accepts_the_same_codes():
    plan = resolve(SearchParams(depart=(date(2026, 12, 19),) * 2, origin="GR", dest="LON"))
    assert plan.origins == GREECE and plan.dests == ["LHR", "LGW", "STN", "LTN", "LCY", "SEN"]
    assert not set(GREECE) & set(plan.hubs)  # Bermuda never uses a home airport as a hub.
    assert resolve(SearchParams(depart=(date(2026, 12, 19),) * 2, origin="SKG,ATH")).origins == ["SKG", "ATH"]
    uk = resolve(SearchParams(depart=(date(2026, 12, 19),) * 2, origin="GB"))
    london = resolve(SearchParams(depart=(date(2026, 12, 19),) * 2, origin="LON"))
    assert uk.origins == expand_airports("GB") and uk.hubs == london.hubs  # The UK airports are never hubs.
    with pytest.raises(InvalidSearch, match="knows no airports in UK"):
        resolve(SearchParams(depart=(date(2026, 12, 19),) * 2, origin="UK"))


def test_airport_list_note_for_large_lists():
    assert airport_list_note("destination", ["SKG"]) is None
    assert airport_list_note("destination", GREECE[:10]) is None
    note = airport_list_note("destination", GREECE)
    assert note and f"The destination list has {len(GREECE)} airports" in note and "approximately 2 times" in note
    assert airport_list_note("home", GREECE).startswith("The home list has")


def test_queries_obey_the_airport_limit_for_many_destinations():
    hubs = ["VIE", "MUC", "BGY"]
    flights = [
        leg("STN", "VIE", "2026-12-19 06:00", "2026-12-19 09:00", 50),
        leg("VIE", "JMK", "2026-12-19 12:00", "2026-12-19 15:00", 80),
    ]
    backend = FakeBackend(flights)  # Makes sure that each side has a maximum of 10 airports.
    result = search_direction(
        LegFetcher(backend, workers=2),
        direction="outbound", starts=["STN"], ends=GREECE, hubs=hubs,
        travel_days=[date(2026, 12, 19)], stay_min=0, stay_max=0,
    )  # fmt: skip
    onward = [q for q in backend.queries if q.origins == ("VIE",) and q.max_stops == 0]
    assert sorted(len(q.destinations) for q in onward) == [9, 9]  # 18 airports in two groups.
    assert {a for q in onward for a in q.destinations} == set(GREECE)
    one_ticket = [q for q in backend.queries if q.max_stops == 1]
    assert len(one_ticket) == 2 and all(len(q.destinations) <= 10 for q in one_ticket)
    assert [i.destination for i in result.second_legs] == ["JMK"]


# ----------------------------------------------------------------- pairing


def test_open_jaw_by_default_and_same_airport_on_request(tmp_path):
    outcome = run_search(_params(tmp_path), backend=_backend(OPEN_JAW_FLIGHTS))
    assert sorted((o.end, o.price) for o in outcome.outbound) == [("ATH", 110), ("SKG", 90)]
    assert sorted((o.start, o.price) for o in outcome.inbound) == [("ATH", 50), ("SKG", 100)]

    best = best_pairing(outcome.outbound, outcome.inbound)
    assert best.price == 140 and best.open_jaw  # Fly into SKG, fly home from ATH.
    assert best.airports == {"leave_home": "STN", "land_at": "SKG", "return_from": "ATH", "land_back_at": "STN"}
    assert different_airports(best) == ["you land at SKG, and the return leaves from ATH"]

    best = best_pairing(outcome.outbound, outcome.inbound, DEST)
    assert best.price == 160 and not best.open_jaw  # ATH in both directions.
    assert best.airports["land_at"] == best.airports["return_from"] == "ATH"
    assert different_airports(best) == []
    assert best_pairing(outcome.outbound, outcome.inbound, HOME).price == 140  # One home airport: no effect.
    assert lowest_total(outcome.outbound, outcome.inbound) == 140
    assert lowest_total(outcome.outbound, outcome.inbound, DEST) == 160


def test_the_two_ends_have_separate_rules(tmp_path):
    flights = [*OPEN_JAW_FLIGHTS, leg("BGY", "LGW", "2027-01-09 15:00", "2027-01-09 16:00", 10, "FR 7")]
    outcome = run_search(_params(tmp_path, origin="STN,LGW"), backend=_backend(flights))
    out, back = outcome.outbound, outcome.inbound
    assert sorted((i.start, i.end, i.price) for i in back) == [
        ("ATH", "LGW", 30), ("ATH", "STN", 50), ("SKG", "LGW", 80), ("SKG", "STN", 100),
    ]  # fmt: skip

    def trip(same):
        pair = best_pairing(out, back, same)
        a = pair.airports
        return pair.price, a["leave_home"], a["land_at"], a["return_from"], a["land_back_at"]

    assert trip(None) == (120, "STN", "SKG", "ATH", "LGW")  # Different airports at the two ends.
    assert trip(DEST) == (140, "STN", "ATH", "ATH", "LGW")  # The same destination airport only.
    assert trip(HOME) == (140, "STN", "SKG", "ATH", "STN")  # The same home airport only.
    assert trip(BOTH) == (160, "STN", "ATH", "ATH", "STN")
    assert different_airports(best_pairing(out, back)) == [
        "you land at SKG, and the return leaves from ATH",
        "you leave from STN, and the return lands at LGW",
    ]
    assert different_airports(best_pairing(out, back, HOME)) == ["you land at SKG, and the return leaves from ATH"]
    assert [lowest_total(out, back, same) for same in (None, DEST, HOME, BOTH)] == [120, 140, 140, 160]
    assert not SameAirports() and DEST and HOME


def _old_date_matrix(outbound, inbound):
    """The pairing of Bermuda 1.2, before the rules for the same airports."""
    best_out = cheapest_by(outbound, lambda o: o.travel_date)
    best_in = cheapest_by(inbound, lambda o: o.travel_date)
    return {
        (d_out, d_in): Pairing(o, i)
        for d_out, o in best_out.items()
        for d_in, i in best_in.items()
        if i.legs[0].depart > o.arrive
    }


def test_one_destination_airport_gives_the_same_results(tmp_path, monkeypatch, capsys):
    flights = [
        *FLIGHTS,
        leg("LGW", "VIE", "2026-12-18 07:00", "2026-12-18 10:00", 130, "U2 1"),
        leg("VIE", "SKG", "2026-12-18 15:00", "2026-12-18 18:00", 90, "OS 1"),
        leg("SKG", "BGY", "2027-01-08 11:30", "2027-01-08 12:40", 60, "FR 9"),
        leg("BGY", "LGW", "2027-01-08 17:55", "2027-01-08 19:00", 45, "FR 10"),
    ]
    params = SearchParams(
        depart=(date(2026, 12, 18), date(2026, 12, 20)),
        ret=(date(2027, 1, 8), date(2027, 1, 10)),
        dest="SKG",
        cache_file=tmp_path / "c.sqlite3",
    )
    outcome = run_search(params, backend=_backend(flights))
    out, back = outcome.outbound, outcome.inbound
    assert {o.end for o in out} == {i.start for i in back} == {"SKG"}
    assert len(out) >= 2 and len(back) >= 2
    assert date_matrix(out, back) == _old_date_matrix(out, back)
    assert best_pairing(out, back) == min(_old_date_matrix(out, back).values(), key=lambda p: p.price)
    assert lowest_total(out, back) == out[0].price + back[0].price

    # From one airport to one airport, the rules for the same airports change nothing.
    stn_out = [o for o in out if o.start == "STN"]
    stn_back = [i for i in back if i.end == "STN"]
    for same in (DEST, HOME, BOTH):
        assert date_matrix(stn_out, stn_back, same) == _old_date_matrix(stn_out, stn_back)

    # The CLI shows no extra lines for one destination airport.
    monkeypatch.setattr(service, "GoogleFlights", lambda **kw: _backend(flights))
    args = ["--to", "SKG", "--depart", "2026-12-18..2026-12-20", "--return", "2027-01-08..2027-01-10",
            "--cache-file", str(tmp_path / "c.sqlite3")]  # fmt: skip
    assert cli.main(args) == 0
    printed = capsys.readouterr().out
    assert "destination airports" not in printed and "a different airport for the return" not in printed
    assert "Lowest-price round trip for each pair of dates (GBP)" in printed


# ----------------------------------------------------------------- CLI and exports


def test_cli_open_jaw_output_and_exports(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(service, "GoogleFlights", lambda **kw: _backend(OPEN_JAW_FLIGHTS))
    out_csv, out_json = tmp_path / "t.csv", tmp_path / "t.json"
    args = ["--from", "STN", "--to", "SKG,ATH", "--depart", "2026-12-19", "--return", "2027-01-09",
            "--stay", "0-1", "--via", "VIE,BGY", "--cache-file", str(tmp_path / "c.sqlite3")]  # fmt: skip
    assert cli.main([*args, "--csv", str(out_csv), "--json", str(out_json)]) == 0
    printed = capsys.readouterr().out
    assert "2 destination airports · the return can leave from a different one" in printed
    assert "home airports" not in printed  # One home airport.
    assert "Lowest-price round trip: £140" in printed
    assert "Different airports: you land at SKG, and the return leaves from ATH." in printed
    assert "Some round trips use a different airport for the return." in " ".join(printed.split())

    rows = list(csv.DictReader(out_csv.open()))
    assert {(r["direction"], r["from"], r["to"], r["total"]) for r in rows} == {
        ("outbound", "STN", "SKG", "90"),
        ("outbound", "STN", "ATH", "110"),
        ("return", "ATH", "STN", "50"),
        ("return", "SKG", "STN", "100"),
    }
    doc = json.loads(out_json.read_text())
    trip = doc["cheapest_round_trip"]
    assert trip["total"] == 140 and trip["open_jaw"] is True
    assert (trip["airports"]["land_at"], trip["airports"]["return_from"]) == ("SKG", "ATH")
    assert (trip["outbound"]["to"], trip["return"]["from"]) == ("SKG", "ATH")
    assert doc["query"]["to"] == ["SKG", "ATH"]
    assert doc["query"]["same_dest_airport"] is False and doc["query"]["same_home_airport"] is False

    assert cli.main([*args, "--same-dest-airport", "--json", str(out_json)]) == 0
    printed = capsys.readouterr().out
    assert "the return leaves from the arrival airport" in printed
    assert "Lowest-price round trip: £160" in printed and "Different airports" not in printed
    doc = json.loads(out_json.read_text())
    assert doc["cheapest_round_trip"]["open_jaw"] is False and doc["query"]["same_dest_airport"] is True


def test_cli_same_home_airport(tmp_path, monkeypatch, capsys):
    flights = [*OPEN_JAW_FLIGHTS, leg("BGY", "LGW", "2027-01-09 15:00", "2027-01-09 16:00", 10, "FR 7")]
    monkeypatch.setattr(service, "GoogleFlights", lambda **kw: _backend(flights))
    args = ["--from", "STN,LGW", "--to", "SKG,ATH", "--depart", "2026-12-19", "--return", "2027-01-09",
            "--stay", "0-1", "--via", "VIE,BGY", "--cache-file", str(tmp_path / "c.sqlite3")]  # fmt: skip
    assert cli.main(args) == 0
    printed = capsys.readouterr().out
    assert "2 home airports · the return can land at a different one" in printed
    assert "Lowest-price round trip: £120" in printed
    assert "Different airports: you leave from STN, and the return lands at LGW." in printed

    assert cli.main([*args, "--same-home-airport"]) == 0
    printed = capsys.readouterr().out
    assert "2 home airports · the return lands at the start airport" in printed
    assert "Lowest-price round trip: £140" in printed
    assert "the return leaves from ATH" in printed and "the return lands at LGW" not in printed


def test_cli_country_code_and_warning(tmp_path, monkeypatch, capsys):
    assert cli.main(["--to", "GR", "--depart", "2026-12-19", "--list-hubs"]) == 0
    printed = capsys.readouterr().out
    assert "excluded countries: GR" in printed and "ATH Athens" not in printed
    assert cli.main(["--to", "UK", "--depart", "2026-12-19"]) == 2
    assert "knows no airports in UK" in capsys.readouterr().out

    monkeypatch.setattr(service, "GoogleFlights", lambda **kw: _backend([]))
    args = ["--to", "GR", "--depart", "2026-12-19", "--via", "VIE", "--cache-file", str(tmp_path / "c.sqlite3")]
    assert cli.main(args) == 0
    printed = " ".join(capsys.readouterr().out.split())  # Rich can wrap the long lines.
    assert f"{len(GREECE)} destination airports" in printed and "approximately 2 times the requests" in printed

    args = ["--from", "GR", "--to", "STN", "--depart", "2026-12-19", "--via", "VIE",
            "--cache-file", str(tmp_path / "c.sqlite3")]  # fmt: skip
    assert cli.main(args) == 0
    printed = " ".join(capsys.readouterr().out.split())
    assert f"{len(GREECE)} home airports" in printed and f"The home list has {len(GREECE)} airports" in printed


def test_json_document_without_a_round_trip():
    assert json_document({}, [], [], "GBP")["cheapest_round_trip"] is None


# ----------------------------------------------------------------- GUI


@pytest.fixture
def server(tmp_path):
    app = App(backend_factory=lambda params: _backend(OPEN_JAW_FLIGHTS), cache_file=tmp_path / "cache.sqlite3")
    srv = make_server(app, port=0)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield srv
    srv.shutdown()
    srv.server_close()


FORM = {
    "origin": "STN", "dest": "SKG,ATH", "depart_from": "2026-12-19", "depart_to": "2026-12-19",
    "return_from": "2027-01-09", "return_to": "2027-01-09", "stay_min": "0", "stay_max": "1", "via": "VIE,BGY",
}  # fmt: skip


def _job(srv, form):
    status, _, body = request(srv, "POST", "/api/search", form)
    assert status == 200, body
    job = json.loads(body)["job"]
    for _ in range(100):
        data = json.loads(request(srv, "GET", f"/api/job/{job}")[2])
        if data["state"] != "running":
            break
        time.sleep(0.05)
    assert data["state"] == "done", data
    return job, data["result"]


def test_gui_form_has_the_same_airport_options(server):
    form = default_form()
    assert form["same_dest_airport"] is False and form["same_home_airport"] is False
    params = params_from_json(FORM)
    assert params.same_dest_airport is False and params.same_home_airport is False
    params = params_from_json({**FORM, "same_dest_airport": True})
    assert params.same_dest_airport is True and params.same_home_airport is False
    assert params_from_json({**FORM, "same_home_airport": True}).same_home_airport is True
    page = request(server, "GET", "/")[2].decode()
    for marker in ('name="same_dest_airport"', 'name="same_home_airport"', 'id="route-info"', 'id: "dest"'):
        assert marker in page


def test_gui_airports_endpoint(server):
    status, _, body = request(server, "GET", "/api/airports?to=GR")
    data = json.loads(body)
    assert status == 200 and data["airports"] == GREECE and data["countries"] == {"GR": "Greece"}
    assert data["names"]["JMK"] == "Mykonos" and data["warning"].startswith("The destination list")
    assert json.loads(request(server, "GET", "/api/airports?from=GR")[2])["warning"].startswith("The home list")
    data = json.loads(request(server, "GET", "/api/airports?from=LON")[2])
    assert data["airports"] == ["LHR", "LGW", "STN", "LTN", "LCY", "SEN"] and data["warning"] is None
    assert data["countries"] == {"GB": "United Kingdom"} and data["names"]["LGW"] == "London Gatwick"
    data = json.loads(request(server, "GET", "/api/airports?from=GB")[2])
    assert len(data["airports"]) > 10 and data["warning"].startswith("The home list")
    data = json.loads(request(server, "GET", "/api/airports?to=skg,%20ath")[2])
    assert data["airports"] == ["SKG", "ATH"] and data["warning"] is None
    for bad in ("to=UK", "to=SKG%3B", "from=UK"):
        status, _, body = request(server, "GET", f"/api/airports?{bad}")
        assert status == 400 and json.loads(body)["error"]


def test_gui_search_and_exports_show_the_airports(server):
    job, result = _job(server, FORM)
    assert result["query"]["to"] == ["SKG", "ATH"] and result["query"]["same_dest_airport"] is False
    assert result["airports"]["ATH"] == "Athens"
    doc = json.loads(request(server, "GET", f"/api/job/{job}/trips.json")[2])
    assert doc["cheapest_round_trip"]["total"] == 140 and doc["cheapest_round_trip"]["open_jaw"]

    job, result = _job(server, {**FORM, "same_dest_airport": True})
    assert result["query"]["same_dest_airport"] is True and result["query"]["same_home_airport"] is False
    doc = json.loads(request(server, "GET", f"/api/job/{job}/trips.json")[2])
    assert doc["cheapest_round_trip"]["total"] == 160 and not doc["cheapest_round_trip"]["open_jaw"]
    rows = list(csv.DictReader(request(server, "GET", f"/api/job/{job}/trips.csv")[2].decode().splitlines()))
    assert {(r["from"], r["to"]) for r in rows} == {("STN", "SKG"), ("STN", "ATH"), ("ATH", "STN"), ("SKG", "STN")}
