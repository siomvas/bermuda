"""Direct flights: the nonstop queries, the filters, the search phase, the estimate and the exports.

All tests use fake backends. They send no requests to Google.
"""

import base64
import csv
import io
import json
import threading
import time as clock
from dataclasses import replace
from datetime import date, time
from importlib import resources

import pytest
from golden import on
from test_cli import FLIGHTS
from test_google import _fields
from test_gui import FORM, request

from bermuda.costs import CostSettings, estimate
from bermuda.direct import DirectFlights, DirectOption, direct_queries, keep_direct
from bermuda.estimate import estimate_search
from bermuda.google import RateLimited, encode_query
from bermuda.gui import App, default_form, make_server, params_from_json
from bermuda.models import TimeLimits
from bermuda.search import Query
from bermuda.service import SearchParams, run_search
from helpers import connection, leg
from test_search import LON, FakeBackend

OUT_DAYS = [date(2026, 12, 18), date(2026, 12, 19), date(2026, 12, 20)]
BACK_DAYS = [date(2027, 1, 8), date(2027, 1, 9), date(2027, 1, 10)]
CHRISTMAS = dict(depart=(OUT_DAYS[0], OUT_DAYS[-1]), ret=(BACK_DAYS[0], BACK_DAYS[-1]))
# Nonstop flights London <-> SKG. The times are local: Greece is 2 hours later than London.
DIRECT = [
    on(leg("LGW", "SKG", "2026-12-19 06:40", "2026-12-19 12:15", 74), "U2 8233", "easyJet"),
    leg("STN", "SKG", "2026-12-18 15:25", "2026-12-18 21:05", 58, "FR 2652"),
    leg("SKG", "STN", "2027-01-09 19:50", "2027-01-09 21:45", 55, "FR 2653"),
    on(leg("SKG", "LGW", "2027-01-08 10:45", "2027-01-08 12:35", 71), "U2 8234", "easyJet"),
]


def backend(flights=FLIGHTS + DIRECT, cls=FakeBackend) -> FakeBackend:
    fake = cls(flights)
    fake.on_wait, fake.requests_made = None, 0
    return fake


def is_direct(q: Query) -> bool:
    """Return True for a nonstop query between the home airports and SKG. (A query to a hub has a hub on one side.)"""
    a, b = set(q.origins), set(q.destinations)
    return q.max_stops == 0 and ((a <= set(LON) and b == {"SKG"}) or (a == {"SKG"} and b <= set(LON)))


def ends(options) -> list[tuple[str, str, int]]:
    return [(o.start, o.end, o.price) for o in options]


# --------------------------------------------------------------------------- queries


def test_direct_queries_are_nonstop_one_for_each_date():
    queries = direct_queries(OUT_DAYS, LON, ["SKG"])
    assert [q.day for q in queries] == OUT_DAYS
    assert all(q.origins == tuple(LON) and q.destinations == ("SKG",) for q in queries)
    assert all(q.max_stops == 0 and q.connecting == () for q in queries)
    # More than 10 airports on one side: one query for each group (Google accepts a maximum of 10).
    many = [f"A{i:02d}" for i in range(23)]
    assert [len(q.origins) for q in direct_queries([OUT_DAYS[0]], many, ["SKG"])] == [8, 8, 7]


def test_direct_query_uses_the_nonstop_encoding():
    q = direct_queries([OUT_DAYS[1]], ["LHR", "LGW"], ["SKG"])[0]
    info = _fields(base64.b64decode(encode_query(q.day, q.origins, q.destinations, max_stops=q.max_stops)))
    leg_fields = _fields(info[0][1])
    assert dict(leg_fields)[2] == b"2026-12-19" and dict(leg_fields)[5] == 0  # Nonstop: maximum 0 stops.
    assert [dict(_fields(v))[2] for f, v in leg_fields if f == 13] == [b"LHR", b"LGW"]
    assert [dict(_fields(v))[2] for f, v in leg_fields if f == 14] == [b"SKG"]
    assert not [v for f, v in leg_fields if f == 15]  # No connecting airports.
    assert dict(info)[19] == 2  # One way.


# --------------------------------------------------------------------------- filters


def test_keep_direct_removes_the_flights_that_do_not_fit_the_route():
    good = DIRECT[0]
    found = [
        good,
        connection(
            "LHR", "MUC", "SKG", ("2026-12-19 07:00", "2026-12-19 10:00", "2026-12-19 12:00", "2026-12-19 15:00")
        ),
        leg("LGW", "ATH", "2026-12-19 07:00", "2026-12-19 12:40", 50, "FR 9"),  # A different destination.
        leg("BCN", "SKG", "2026-12-19 07:00", "2026-12-19 10:40", 50, "FR 8"),  # Not from home.
        leg("LGW", "SKG", "2026-12-21 07:00", "2026-12-21 12:40", 50, "FR 7"),  # A different date.
        leg("STN", "SKG", "2026-12-19 08:00", "2026-12-19 13:40", None, "FR 6"),  # No price.
    ]
    kept = keep_direct(found, direction="outbound", starts=LON, ends=["SKG"], days=[OUT_DAYS[1]])
    assert [o.flight for o in kept] == [good]
    assert kept[0].direction == "outbound" and kept[0].one_ticket and kept[0].stay_days == 0


def test_keep_direct_applies_the_limits_of_the_search():
    early = leg("STN", "SKG", "2026-12-19 05:30", "2026-12-19 11:05", 40, "FR 1")
    late = leg("STN", "SKG", "2026-12-19 22:30", "2026-12-20 04:05", 30, "FR 2")  # Lands on the next day.
    pricey = on(leg("LHR", "SKG", "2026-12-19 11:50", "2026-12-19 17:20", 139), "A3 607", "Aegean Airlines")
    flights = [DIRECT[0], early, late, pricey]

    def kept(**limits) -> list[str]:
        found = keep_direct(flights, direction="outbound", starts=LON, ends=["SKG"], days=[OUT_DAYS[1]], **limits)
        return [o.flight.flights for o in found]

    assert kept() == ["U2 8233", "FR 1", "FR 2", "A3 607"]
    assert kept(times=TimeLimits(leave_after=time(6))) == ["U2 8233", "FR 2", "A3 607"]
    assert kept(times=TimeLimits(land_by=time(23))) == ["U2 8233", "FR 1", "A3 607"]  # 04:05 is after 23:00.
    assert kept(last_day=OUT_DAYS[1]) == ["U2 8233", "FR 1", "A3 607"]
    assert kept(max_price=100) == ["U2 8233", "FR 1", "FR 2"]
    assert kept(excluded=lambda itin: itin.airline == "Ryanair") == ["U2 8233", "A3 607"]


# --------------------------------------------------------------------------- the search


def test_search_reads_the_direct_flights_only_with_the_option(tmp_path):
    plain = backend()
    without = run_search(SearchParams(**CHRISTMAS, cache_file=tmp_path / "a.sqlite3"), backend=plain)
    assert without.direct is None and not any(is_direct(q) for q in plain.queries)

    fake = backend()
    params = SearchParams(**CHRISTMAS, direct=True, cache_file=tmp_path / "b.sqlite3")
    outcome = run_search(params, backend=fake)
    sent = [q for q in fake.queries if is_direct(q)]
    assert sorted(q.day for q in sent) == OUT_DAYS + BACK_DAYS  # One request for each date and direction.
    assert len(fake.queries) == len(plain.queries) + len(sent)
    assert fake.queries[-len(sent) :] == sent  # The direct flights come after the trips through a hub.
    assert ends(outcome.direct.outbound) == [("STN", "SKG", 58), ("LGW", "SKG", 74)]  # The lowest price first.
    assert ends(outcome.direct.inbound) == [("SKG", "STN", 55), ("SKG", "LGW", 71)]
    assert outcome.direct.problem is None
    # The trips through a hub do not change.
    assert [o.price for o in outcome.outbound] == [o.price for o in without.outbound] == [242]
    assert [o.price for o in outcome.inbound] == [104]

    again = backend()  # The cache keeps the direct pages.
    assert ends(run_search(params, backend=again).direct.outbound) == ends(outcome.direct.outbound)
    assert again.queries == []


def test_one_way_search_has_no_direct_return():
    outcome = run_search(SearchParams(depart=CHRISTMAS["depart"], direct=True), backend=backend(), lock=False)
    assert ends(outcome.direct.outbound) == [("STN", "SKG", 58), ("LGW", "SKG", 74)]
    assert outcome.direct.inbound is None


def test_direct_flights_obey_the_limits_of_the_search(tmp_path):
    params = SearchParams(
        **CHRISTMAS,
        direct=True,
        exclude_airlines="Wizz Air, easyJet",
        max_price=70,
        back_leave_after=time(12),
        cache_file=tmp_path / "c.sqlite3",
    )
    outcome = run_search(params, backend=backend())
    assert ends(outcome.direct.outbound) == [("STN", "SKG", 58)]
    assert ends(outcome.direct.inbound) == [("SKG", "STN", 55)]
    # The warning about excluded airlines is about the trips through a hub, as before.
    assert any("Wizz Air" in w for w in outcome.warnings)


def test_rate_limit_in_the_direct_phase_keeps_the_trips_through_a_hub(tmp_path):
    class Limited(FakeBackend):
        def search(self, day, origins, destinations, *, max_stops=0, connecting=()):
            if is_direct(Query(day, tuple(origins), tuple(destinations), max_stops, tuple(connecting))):
                raise RateLimited("slow down")
            return super().search(day, origins, destinations, max_stops=max_stops, connecting=connecting)

    params = SearchParams(**CHRISTMAS, direct=True, cache_file=tmp_path / "d.sqlite3")
    outcome = run_search(params, backend=backend(cls=Limited))
    assert [o.price for o in outcome.outbound] == [242] and [o.price for o in outcome.inbound] == [104]
    assert outcome.direct.outbound == [] and outcome.direct.inbound == []
    assert outcome.direct.problem and outcome.direct.problem in outcome.warnings


def test_direct_options_use_the_cost_estimate():
    stn, lgw = DirectOption("outbound", DIRECT[1]), DirectOption("outbound", DIRECT[0])
    costs = CostSettings(checked_bags=1, bag_fees={"FR": 45, "U2": 10}, night_cost=80, hour_value=6)
    est = estimate(stn, costs)
    # One ticket, no night and no change of airport. The time is 5h40 in local times (as for the trips through a hub).
    assert (est.fare, est.bags, est.nights, est.airport_change, est.time) == (58, 45, 0, 0, 34)
    assert [o.price for o in DirectFlights.ordered([stn, lgw], None, None).outbound] == [58, 74]
    assert [o.price for o in DirectFlights.ordered([stn, lgw], None, costs).outbound] == [74, 58]  # 118 < 137.


# --------------------------------------------------------------------------- estimate


def test_estimate_counts_the_requests_for_the_direct_flights(tmp_path):
    params = SearchParams(**CHRISTMAS, cache_file=tmp_path / "e.sqlite3")
    fake = backend()
    without = estimate_search(params, fake)
    with_direct = estimate_search(replace(params, direct=True), fake)
    assert fake.queries == []  # The estimate sends no requests.
    assert (without.direct, with_direct.direct) == (0, 6)
    assert with_direct.requests_min == without.requests_min + 6
    assert with_direct.requests_max == without.requests_max + 6
    assert "(6 for the direct flights)" in with_direct.describe() and "direct" not in without.describe()
    assert with_direct.to_dict()["direct"] == 6

    run_search(replace(params, direct=True), backend=fake)
    sent = len(fake.queries)
    assert with_direct.requests_min <= sent <= with_direct.requests_max
    after = estimate_search(replace(params, direct=True), fake)
    assert (after.requests_max, after.direct) == (0, 0) and "The cache has all" in after.describe()


# --------------------------------------------------------------------------- GUI


@pytest.fixture
def direct_server(tmp_path):
    fake = backend()
    srv = make_server(App(backend_factory=lambda params: fake, cache_file=tmp_path / "cache.sqlite3"), port=0)
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    yield srv
    srv.shutdown()
    srv.server_close()


def _job(srv, form) -> tuple[str, dict]:
    status, _, body = request(srv, "POST", "/api/search", form)
    assert status == 200, body
    job = json.loads(body)["job"]
    for _ in range(100):
        data = json.loads(request(srv, "GET", f"/api/job/{job}")[2])
        if data["state"] != "running":
            break
        clock.sleep(0.05)
    assert data["state"] == "done", data
    return job, data["result"]


def test_the_page_asks_for_direct_flights_by_default():
    assert default_form()["direct"] is True
    assert params_from_json({**FORM, "direct": True}).direct is True
    assert params_from_json(FORM).direct is False  # Other clients of the API: no extra requests.
    page = resources.files("bermuda").joinpath("static/index.html").read_text()
    assert 'data-main="direct"' in page and 'name="direct"' in page and "function renderDirect(" in page


def test_gui_result_and_downloads_have_the_direct_flights(direct_server):
    estimate_text = json.loads(request(direct_server, "POST", "/api/estimate", {**FORM, "direct": True})[2])["text"]
    assert "(6 for the direct flights)" in estimate_text

    job, result = _job(direct_server, {**FORM, "direct": True})
    direct = result["direct"]
    first = direct["outbound"][0]
    assert first == {"p": 58, "d": "2026-12-18", "l": first["l"], "a": "2026-12-18T21:05", "u": 340}
    leg_ = result["legs"][first["l"][0]]
    assert leg_["segs"][0][:5] == ["STN", "SKG", "2026-12-18T15:25", "2026-12-18T21:05", "FR 2652"]
    assert leg_["airline_link"]["airline"] == "Ryanair"
    assert [x["p"] for x in direct["return"]] == [55, 71] and direct["problem"] is None
    assert result["airports"]["SKG"]  # The names of the airports include the airports of the direct flights.

    status, _, body = request(direct_server, "GET", f"/api/job/{job}/trips.csv")
    rows = list(csv.DictReader(io.StringIO(body.decode())))
    nonstop = [r for r in rows if r["hub"] == ""]
    assert status == 200 and len(rows) == 2 + len(nonstop)
    assert [(r["direction"], r["leg1_flights"], r["total"], r["tickets"]) for r in nonstop] == [
        ("outbound", "FR 2652", "58", "1"),
        ("outbound", "U2 8233", "74", "1"),
        ("return", "FR 2653", "55", "1"),
        ("return", "U2 8234", "71", "1"),
    ]
    assert nonstop[0]["leg2_flights"] == "" and nonstop[0]["leg1_airline_link"].startswith("https://www.ryanair.com/")

    status, _, body = request(direct_server, "GET", f"/api/job/{job}/trips.json")
    doc = json.loads(body)["direct"]
    assert doc["cheapest_round_trip"]["total"] == 58 + 55
    assert doc["cheapest_round_trip"]["airports"]["land_at"] == "SKG"
    assert [o["price"] for o in doc["outbound"]] == [58, 74] and "hub" not in doc["outbound"][0]
    assert doc["outbound"][0]["legs"][0]["airline_link"]["airline"] == "Ryanair"


def test_gui_result_without_the_option_has_no_direct_key(direct_server):
    job, result = _job(direct_server, FORM)
    assert "direct" not in result
    assert "direct" not in json.loads(request(direct_server, "GET", f"/api/job/{job}/trips.json")[2])
