from __future__ import annotations

import threading
from datetime import date, time, timedelta

import pytest

from helpers import connection, leg
from triangle_fares.google import ParsedPage, QueryRejected, RateLimited, VerificationRequired
from triangle_fares.models import TimeLimits
from triangle_fares.search import LegFetcher, Query, plan, search_direction

LON = ["LHR", "LGW", "STN", "LTN", "LCY", "SEN"]


class FakeBackend:
    """Serves itineraries from a list, honouring origins/destinations/day/stops like Google."""

    def __init__(self, flights, cap: int | None = None, reject_if=None):
        self.flights = flights
        self.cap = cap
        self.reject_if = reject_if or (lambda q: False)
        self.queries: list[Query] = []
        self._lock = threading.Lock()

    def url_for(self, day, origins, destinations, *, max_stops=0, connecting=()):
        return f"{day}|{','.join(origins)}|{','.join(destinations)}|{max_stops}|{','.join(connecting)}"

    def search(self, day, origins, destinations, *, max_stops=0, connecting=()):
        q = Query(day, tuple(origins), tuple(destinations), max_stops, tuple(connecting))
        with self._lock:
            self.queries.append(q)
        assert len(origins) <= 10 and len(destinations) <= 10, "Google rejects >10 airports per side"
        if self.reject_if(q):
            raise QueryRejected("nope")
        hits = [
            f for f in self.flights
            if f.origin in origins and f.destination in destinations and f.depart.date() == day
            and (max_stops is None or f.stops <= max_stops)
            and (not connecting or all(v in connecting for v in f.via))
        ]  # fmt: skip
        truncated = self.cap is not None and len(hits) >= self.cap
        return ParsedPage(hits[: self.cap] if self.cap else hits, truncated)


def test_plan_chunks_both_sides_evenly():
    hubs = [f"H{i:02d}" for i in range(23)]
    queries = plan([date(2026, 12, 19), date(2026, 12, 20)], LON, hubs)
    assert len(queries) == 2 * 3
    assert all(len(q.destinations) <= 10 for q in queries)
    assert sorted(len(q.destinations) for q in queries[:3]) == [7, 8, 8]


def test_truncated_pages_are_split_until_complete():
    day = date(2026, 12, 19)
    flights = [leg(o, d, f"2026-12-19 {h:02d}:00", f"2026-12-19 {h + 2:02d}:00", 50, flight=f"X{o}{d}{h}")
               for o in LON for d in ("MUC", "FRA") for h in range(6, 9)]  # fmt: skip
    backend = FakeBackend(flights, cap=10)
    got = LegFetcher(backend, workers=3).fetch(plan([day], LON, ["MUC", "FRA"]), "t")
    assert len(got) == len(flights) == 36
    assert len(backend.queries) > 1


def test_rejected_query_is_split_and_bad_airport_reported():
    day = date(2026, 12, 19)
    flights = [leg("MUC", "SKG", "2026-12-19 10:00", "2026-12-19 13:00")]
    backend = FakeBackend(flights, reject_if=lambda q: "XXX" in q.origins)
    fetcher = LegFetcher(backend, workers=2)
    got = fetcher.fetch(plan([day], ["MUC", "XXX", "VIE"], ["SKG"]), "t")
    assert got == flights
    assert any("XXX" in w for w in fetcher.warnings)


def test_rate_limit_aborts_the_fetch():
    class Limited(FakeBackend):
        def search(self, *a, **kw):
            raise RateLimited("slow down")

    with pytest.raises(RateLimited):
        LegFetcher(Limited([]), workers=2).fetch(plan([date(2026, 12, 19)], LON, ["MUC"]), "t")


def test_outbound_scans_destination_side_first_and_prunes_hubs():
    hubs = ["MUC", "VIE", "BGY", "MXP", "ZRH", "CPH"]
    flights = [
        leg("VIE", "SKG", "2026-12-20 18:35", "2026-12-20 21:25", 119),
        leg("MXP", "SKG", "2026-12-19 18:45", "2026-12-19 21:50", 220),
        leg("STN", "VIE", "2026-12-19 19:40", "2026-12-19 22:50", 123),
        leg("STN", "BGY", "2026-12-19 06:25", "2026-12-19 09:20", 90),
        leg("STN", "CPH", "2026-12-19 06:25", "2026-12-19 09:20", 90),  # CPH has no SKG flight
        connection(
            "LHR", "MUC", "SKG", ("2026-12-19 07:00", "2026-12-19 10:00", "2026-12-19 11:00", "2026-12-19 14:00")
        ),
    ]
    backend = FakeBackend(flights)
    result = search_direction(
        LegFetcher(backend, workers=2),
        direction="outbound", starts=LON, ends=["SKG"], hubs=hubs,
        travel_days=[date(2026, 12, 19)], stay_min=0, stay_max=1,
    )  # fmt: skip
    first_phase = [q for q in backend.queries if q.destinations == ("SKG",) and q.max_stops == 0]
    assert {q.day for q in first_phase} == {date(2026, 12, 19), date(2026, 12, 20)}
    london_side = [q for q in backend.queries if q.origins == tuple(LON) and q.max_stops == 0]
    queried_hubs = {h for q in london_side for h in q.destinations}
    assert queried_hubs == {"VIE", "MXP", "BGY"}  # BGY added as a Milan airport; CPH/MUC/ZRH skipped
    assert {i.destination for i in result.first_legs} == {"VIE", "BGY"}
    assert [i.via for i in result.one_ticket] == [("MUC",)]


def test_return_scans_destination_side_first_and_fetches_exact_onward_days():
    flights = [
        leg("SKG", "BGY", "2027-01-09 11:30", "2027-01-09 12:40", 88),
        leg("BGY", "STN", "2027-01-11 12:40", "2027-01-11 13:45", 16),
    ]
    backend = FakeBackend(flights)
    result = search_direction(
        LegFetcher(backend, workers=1),
        direction="return", starts=["SKG"], ends=LON, hubs=["BGY", "MXP", "VIE"],
        travel_days=[date(2027, 1, 9)], stay_min=0, stay_max=2, one_ticket=False,
    )  # fmt: skip
    onward_days = {q.day for q in backend.queries if q.destinations == tuple(LON)}
    assert onward_days == {date(2027, 1, 9) + timedelta(days=s) for s in range(3)}
    assert {h for q in backend.queries if q.destinations == tuple(LON) for h in q.origins} == {"BGY", "MXP"}
    assert result.second_legs == [flights[1]]
    assert result.one_ticket == []


def test_night_landing_counts_the_night_before_when_planning_onward_days():
    flights = [
        leg("LTN", "OTP", "2026-12-22 21:30", "2026-12-23 02:30", 30),  # lands after midnight
        leg("OTP", "SKG", "2026-12-23 10:00", "2026-12-23 11:30", 30),  # 1 night (the night of the 22nd)
        leg("OTP", "SKG", "2026-12-24 10:00", "2026-12-24 11:30", 30),  # 2 nights: outside --stay 0-1
    ]
    backend = FakeBackend(flights)
    result = search_direction(
        LegFetcher(backend, workers=1),
        direction="outbound", starts=LON, ends=["SKG"], hubs=["OTP"],
        travel_days=[date(2026, 12, 22)], stay_min=0, stay_max=1, one_ticket=False,
    )  # fmt: skip
    onward = {q.day for q in backend.queries if q.destinations == ("SKG",)}
    assert onward == {date(2026, 12, 22), date(2026, 12, 23)}  # the scanned window; no extra day
    assert result.second_legs == [flights[1]]


def test_after_midnight_takeoff_fetches_an_earlier_onward_day():
    flights = [
        leg("LTN", "OTP", "2026-12-22 00:30", "2026-12-22 05:45", 30),  # counts as arriving on the 21st
        leg("OTP", "SKG", "2026-12-23 10:00", "2026-12-23 11:30", 30),  # makes OTP a known hub
        leg("OTP", "SKG", "2026-12-22 15:00", "2026-12-22 16:30", 30),  # 1 night: before the 23-only window
    ]
    backend = FakeBackend(flights)
    result = search_direction(
        LegFetcher(backend, workers=1),
        direction="outbound", starts=LON, ends=["SKG"], hubs=["OTP"],
        travel_days=[date(2026, 12, 22)], stay_min=1, stay_max=1, one_ticket=False,
    )  # fmt: skip
    assert flights[2] in result.second_legs


def test_return_night_landing_fetches_onward_days_from_the_night_before():
    flights = [leg("SKG", "BGY", "2027-01-09 22:50", "2027-01-10 00:20", 88)]
    backend = FakeBackend(flights)
    search_direction(
        LegFetcher(backend, workers=1),
        direction="return", starts=["SKG"], ends=LON, hubs=["BGY"],
        travel_days=[date(2027, 1, 9)], stay_min=0, stay_max=2, one_ticket=False,
    )  # fmt: skip
    onward_days = {q.day for q in backend.queries if q.destinations == tuple(LON)}
    assert onward_days == {date(2027, 1, 10), date(2027, 1, 11)}  # 1 and 2 nights; the 9th can't connect


def test_time_limits_prune_follow_up_queries():
    flights = [
        leg("SKG", "BGY", "2027-01-09 07:00", "2027-01-09 08:10", 20),  # leaves SKG too early
        leg("SKG", "VIE", "2027-01-09 11:30", "2027-01-09 12:30", 60),
        leg("VIE", "STN", "2027-01-09 16:00", "2027-01-09 17:30", 40),
    ]
    backend = FakeBackend(flights)
    result = search_direction(
        LegFetcher(backend, workers=1),
        direction="return", starts=["SKG"], ends=LON, hubs=["BGY", "MXP", "VIE"],
        travel_days=[date(2027, 1, 9)], stay_min=0, stay_max=0, one_ticket=False,
        times=TimeLimits(leave_after=time(10)),
    )  # fmt: skip
    assert [i.destination for i in result.first_legs] == ["VIE"]
    assert {h for q in backend.queries if q.destinations == tuple(LON) for h in q.origins} == {"VIE"}

    flights = [
        leg("VIE", "SKG", "2026-12-19 23:10", "2026-12-20 01:55", 30),  # lands after 23:00
        leg("MXP", "SKG", "2026-12-19 18:45", "2026-12-19 21:50", 50),
    ]
    backend = FakeBackend(flights)
    result = search_direction(
        LegFetcher(backend, workers=1),
        direction="outbound", starts=LON, ends=["SKG"], hubs=["BGY", "MXP", "VIE"],
        travel_days=[date(2026, 12, 19)], stay_min=0, stay_max=0, one_ticket=False,
        times=TimeLimits(land_by=time(23)),
    )  # fmt: skip
    assert [i.origin for i in result.second_legs] == ["MXP"]
    london_side = {h for q in backend.queries if q.origins == tuple(LON) for h in q.destinations}
    assert london_side == {"BGY", "MXP"}  # Milan airports only; VIE never asked


def test_transient_rejection_is_retried_before_splitting():
    day = date(2026, 12, 19)
    flights = [leg("MUC", "SKG", "2026-12-19 10:00", "2026-12-19 13:00")]
    seen: set = set()

    def flaky(q):  # reject each distinct query the first time only
        if q in seen:
            return False
        seen.add(q)
        return True

    backend = FakeBackend(flights, reject_if=flaky)
    fetcher = LegFetcher(backend, workers=1)
    got = fetcher.fetch(plan([day], ["MUC", "VIE"], ["SKG"]), "t")
    assert got == flights
    assert len(backend.queries) == 2  # same query twice, never split
    assert fetcher.warnings == []


class BotCheckedBackend(FakeBackend):
    """Shows Google's bot check for any query with more than `limit` airports on a side."""

    def __init__(self, flights, limit: int):
        super().__init__(flights)
        self.limit = limit

    def search(self, day, origins, destinations, *, max_stops=0, connecting=()):
        if max(len(origins), len(destinations)) > self.limit:
            with self._lock:
                self.queries.append(Query(day, tuple(origins), tuple(destinations), max_stops, tuple(connecting)))
            raise VerificationRequired('Google showed its "Verifying…" bot check')
        return super().search(day, origins, destinations, max_stops=max_stops, connecting=connecting)


def test_bot_checked_query_is_split_until_it_gets_results():
    day = date(2026, 12, 23)
    times = ("2026-12-23 07:00", "2026-12-23 10:00", "2026-12-23 12:00", "2026-12-23 15:00")
    flights = [connection(o, "MUC", "SKG", times) for o in LON]
    backend = BotCheckedBackend(flights, limit=2)
    fetcher = LegFetcher(backend, workers=2)
    got = fetcher.fetch(plan([day], LON, ["SKG"], max_stops=1, connecting=["MUC", "VIE"]), "t")
    assert sorted(i.origin for i in got) == sorted(LON)
    assert fetcher.warnings == []
    assert max(len(q.origins) for q in backend.queries) == 6 and min(len(q.origins) for q in backend.queries) <= 2


def test_bot_check_on_a_single_airport_query_is_reported():
    backend = BotCheckedBackend([], limit=0)
    fetcher = LegFetcher(backend, workers=1)
    assert fetcher.fetch(plan([date(2026, 12, 23)], ["STN"], ["SKG"]), "t") == []
    assert len(fetcher.warnings) == 1 and "Verifying" in fetcher.warnings[0] and "STN -> SKG" in fetcher.warnings[0]
