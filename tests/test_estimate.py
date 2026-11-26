"""The estimate before a search: requests, pages in the cache and time. The estimate sends no requests."""

import json
import random
import sqlite3
from datetime import date, datetime, time, timedelta

import pytest
from test_cli import FLIGHTS
from test_gui import FORM, request, server  # noqa: F401 (the fixture)

from bermuda import cli, service
from bermuda.estimate import LARGE_SEARCH, Estimate, duration, estimate_search
from bermuda.models import Itinerary, Segment
from bermuda.service import SearchParams, run_search
from test_search import FakeBackend

CHRISTMAS = dict(depart=(date(2026, 12, 18), date(2026, 12, 20)), ret=(date(2027, 1, 8), date(2027, 1, 10)))


def backend(flights=FLIGHTS) -> FakeBackend:
    fake = FakeBackend(flights)
    fake.on_wait, fake.requests_made = None, 0
    return fake


def pages(path) -> int:
    with sqlite3.connect(path) as db:
        return db.execute("SELECT count(*) FROM pages").fetchone()[0]


def many_flights(seed: int = 3) -> list[Itinerary]:
    """Return nonstop flights London -> hubs -> SKG and back, on all days of CHRISTMAS, at random times."""
    rnd = random.Random(seed)
    flights = []
    routes = [
        ("STN", "VIE"),
        ("LGW", "MLA"),
        ("LTN", "BGY"),
        ("VIE", "SKG"),
        ("MLA", "SKG"),
        ("MXP", "SKG"),
        ("BUD", "SKG"),
    ]
    routes += [(b, a) for a, b in routes]
    for n, day in enumerate(
        [date(2026, 12, 18) + timedelta(days=i) for i in range(6)]
        + [date(2027, 1, 8) + timedelta(days=i) for i in range(6)]
    ):
        for k, (a, b) in enumerate(routes):
            leave = datetime.combine(day, datetime.min.time()) + timedelta(
                hours=rnd.choice([6, 11, 16, 21]), minutes=5 * k
            )
            seg = Segment(a, b, leave, leave + timedelta(minutes=rnd.choice([120, 200, 330])), f"FR {n}{k}", "Ryanair")
            flights.append(Itinerary((seg,), rnd.randint(20, 90), "Ryanair", "https://example.test"))
    return flights


@pytest.mark.parametrize("flights", [FLIGHTS, many_flights(3), many_flights(8)])
def test_estimate_brackets_the_real_search_and_changes_nothing(tmp_path, flights):
    params = SearchParams(**CHRISTMAS, cache_file=tmp_path / "c.sqlite3")
    fake = backend(flights)
    before = estimate_search(params, fake)
    assert fake.queries == []  # The estimate sends no requests.
    assert pages(params.cache_file) == 0  # The estimate does not write to the cache.
    assert before.cached == 0 and 0 < before.requests_min <= before.requests_max

    run_search(params, backend=fake)
    sent = len(fake.queries)
    assert before.requests_min <= sent <= before.requests_max

    after = estimate_search(params, fake)
    assert (after.requests_min, after.requests_max, after.cached) == (0, 0, sent)
    assert "The cache has all" in after.describe()
    assert len(fake.queries) == sent
    # --refresh ignores the cache. Thus the estimate counts all pages again.
    fresh = estimate_search(SearchParams(**CHRISTMAS, cache_file=params.cache_file, refresh=True), fake)
    assert fresh.cached == 0 and fresh.requests_min <= sent <= fresh.requests_max


def test_estimate_is_exact_when_the_first_queries_are_in_the_cache(tmp_path):
    # The first search finds only the hubs with a landing at SKG by 10:00. Without the limit, Bermuda
    # needs the flights from London to more hubs. The first queries (hubs -> SKG) are in the cache.
    # Thus the estimate knows the hubs and the next queries exactly.
    strict = SearchParams(**CHRISTMAS, cache_file=tmp_path / "c.sqlite3", out_land_by=time(10))
    fake = backend(many_flights())
    run_search(strict, backend=fake)
    loose = SearchParams(**CHRISTMAS, cache_file=strict.cache_file)
    estimate = estimate_search(loose, fake)
    fake.queries.clear()
    run_search(loose, backend=fake)
    assert estimate.requests_min == estimate.requests_max == len(fake.queries) > 0


def test_time_and_size_of_the_estimate():
    small = Estimate(requests_min=10, requests_max=40, cached=5, workers=3, interval=0.7)
    assert small.seconds_per_request == pytest.approx(0.735)
    assert small.describe() == (
        "Requests to Google: 10 to 40, and 5 pages from the cache. "
        "Time: less than 1 minute (3 workers, 0.7 s between requests)."
    )
    one = Estimate(requests_min=100, requests_max=100, cached=1, workers=1, interval=0.7)
    assert one.seconds_per_request == 2.0 and "Requests to Google: 100, and 1 page from the cache" in one.describe()
    assert not small.large and Estimate(0, LARGE_SEARCH + 1, 0, 3, 0.7).large
    assert duration(30, 50) == "less than 1 minute"
    assert duration(20, 100) == "about 1 to 2 minutes"
    assert duration(130, 170) == "about 3 minutes"
    assert duration(150, 290) == "about 3 to 5 minutes"
    assert Estimate(0, 0, 12, 3, 0.7).to_dict()["text"].startswith("The cache has all 12 pages")


def test_cli_plan_prints_the_estimate_and_sends_no_requests(monkeypatch, tmp_path, capsys):
    fake = backend()
    monkeypatch.setattr(service, "GoogleFlights", lambda **kw: fake)
    args = ["--to", "SKG", "--depart", "2026-12-18..2026-12-20", "--return", "2027-01-08..2027-01-10"]
    args += ["--cache-file", str(tmp_path / "c.sqlite3")]
    assert cli.main([*args, "--plan"]) == 0
    printed = " ".join(capsys.readouterr().out.split())
    assert fake.queries == [] and "Requests to Google:" in printed and "Bermuda sent no requests to Google" in printed
    assert cli.main(args) == 0  # A usual search shows the estimate too, then searches.
    assert "Requests to Google:" in capsys.readouterr().out and fake.queries
    assert cli.main([*args, "--plan"]) == 0
    assert "The cache has all" in " ".join(capsys.readouterr().out.split())


def test_gui_estimate_endpoint(server):  # noqa: F811
    status, _, body = request(server, "POST", "/api/estimate", FORM)
    data = json.loads(body)
    assert status == 200, data
    assert data["requests_min"] <= data["requests_max"] and data["cached"] == 0 and data["hubs"] > 100
    assert data["large"] is False and data["text"].startswith("Requests to Google:")
    status, _, body = request(server, "POST", "/api/estimate", {**FORM, "depart_from": "nope"})
    assert status == 400 and "not a date" in json.loads(body)["error"]
