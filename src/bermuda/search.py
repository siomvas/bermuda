"""Plan and run the Google Flights queries for one direction of the trip.

A direction (e.g. London -> SKG) is built from three kinds of results:

* leg 1: start airports -> hub, nonstop
* leg 2: hub -> end airports, nonstop
* one-ticket: start -> end with exactly one stop, restricted to the hub list

To keep the request count down, the side touching the *smaller* airport set (usually
the single destination, SKG) is scanned first against every candidate hub; only hubs
that actually have flights there are then queried on the other side.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Sequence
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Protocol

from .airports import same_city_airports
from .cache import PageCache
from .google import MAX_AIRPORTS_PER_SIDE, GoogleFlights, ParsedPage, ParseError, QueryRejected, VerificationRequired
from .models import Itinerary, TimeLimits, hub_day


@dataclass(frozen=True)
class Query:
    day: date
    origins: tuple[str, ...]
    destinations: tuple[str, ...]
    max_stops: int | None = 0
    connecting: tuple[str, ...] = ()

    def split(self) -> list[Query] | None:
        """Halve the larger airport side; None when both sides are single airports."""
        if len(self.destinations) >= len(self.origins) and len(self.destinations) > 1:
            mid = len(self.destinations) // 2
            parts = [self.destinations[:mid], self.destinations[mid:]]
            return [Query(self.day, self.origins, p, self.max_stops, self.connecting) for p in parts]
        if len(self.origins) > 1:
            mid = len(self.origins) // 2
            parts = [self.origins[:mid], self.origins[mid:]]
            return [Query(self.day, p, self.destinations, self.max_stops, self.connecting) for p in parts]
        return None

    def describe(self) -> str:
        return f"{','.join(self.origins)} -> {','.join(self.destinations)} on {self.day}"


def _chunks(items: Sequence[str], max_size: int) -> list[tuple[str, ...]]:
    if not items:
        return []
    n = math.ceil(len(items) / max_size)
    size = math.ceil(len(items) / n)
    return [tuple(items[i : i + size]) for i in range(0, len(items), size)]


def plan(
    days: Iterable[date],
    origins: Sequence[str],
    destinations: Sequence[str],
    *,
    max_stops: int | None = 0,
    connecting: Sequence[str] = (),
) -> list[Query]:
    queries = []
    for day in sorted(set(days)):
        for o in _chunks(origins, MAX_AIRPORTS_PER_SIDE):
            for d in _chunks(destinations, MAX_AIRPORTS_PER_SIDE):
                queries.append(Query(day, o, d, max_stops, tuple(connecting)))
    return queries


def day_range(first: date, last: date) -> list[date]:
    return [first + timedelta(days=i) for i in range((last - first).days + 1)]


class Reporter(Protocol):
    def start(self, label: str, total: int) -> None: ...
    def advance(self, n: int = 1) -> None: ...
    def add_total(self, n: int) -> None: ...
    def finish(self) -> None: ...
    def note(self, message: str) -> None: ...


class NullReporter:
    def start(self, label: str, total: int) -> None: ...
    def advance(self, n: int = 1) -> None: ...
    def add_total(self, n: int) -> None: ...
    def finish(self) -> None: ...
    def note(self, message: str) -> None: ...


class SearchBackend(Protocol):
    """What the fetcher needs from Google (lets tests plug in a fake)."""

    def url_for(
        self,
        day: date,
        origins: Sequence[str],
        destinations: Sequence[str],
        *,
        max_stops: int | None = 0,
        connecting: Iterable[str] = (),
    ) -> str: ...

    def search(
        self,
        day: date,
        origins: Sequence[str],
        destinations: Sequence[str],
        *,
        max_stops: int | None = 0,
        connecting: Iterable[str] = (),
    ) -> ParsedPage: ...


@dataclass
class LegFetcher:
    backend: SearchBackend | GoogleFlights
    cache: PageCache | None = None
    workers: int = 3
    reporter: Reporter = field(default_factory=NullReporter)
    warnings: list[str] = field(default_factory=list)

    def fetch(self, queries: list[Query], label: str) -> list[Itinerary]:
        """Run queries (splitting truncated/rejected ones), return de-duplicated itineraries."""
        best: dict[tuple, Itinerary] = {}
        rejected_once: set[Query] = set()
        self.reporter.start(label, len(queries))
        executor = ThreadPoolExecutor(max_workers=max(1, self.workers))
        pending: dict[Future[ParsedPage], Query] = {}
        try:
            for q in queries:
                pending[executor.submit(self._run, q)] = q
            while pending:
                done, _ = wait(pending, return_when=FIRST_COMPLETED)
                for fut in done:
                    q = pending.pop(fut)
                    self.reporter.advance()
                    try:
                        page = fut.result()
                    except QueryRejected:
                        # Google's error payload is sometimes transient: retry once as-is first.
                        if q not in rejected_once:
                            rejected_once.add(q)
                            self._submit(executor, pending, [q])
                            continue
                        parts = q.split()
                        if parts:
                            self._submit(executor, pending, parts)
                        else:
                            self.warnings.append(f"Google rejected query {q.describe()} (unknown airport?)")
                        continue
                    except VerificationRequired as exc:
                        # The bot check targets heavy queries; lighter halves usually get results.
                        parts = q.split()
                        if parts:
                            self._submit(executor, pending, parts)
                        else:
                            self.warnings.append(f"Could not read results for {q.describe()}: {exc}")
                        continue
                    except ParseError as exc:
                        self.warnings.append(f"Could not read results for {q.describe()}: {exc}")
                        continue
                    if page.truncated:
                        parts = q.split()
                        if parts:  # children cover the same ground without hitting the cap
                            self._submit(executor, pending, parts)
                            continue
                        self.warnings.append(f"Results capped at 100 for {q.describe()}; some flights may be missing")
                    for itin in page.itineraries:
                        key = itin.identity()
                        if key not in best or (itin.price or 10**9) < (best[key].price or 10**9):
                            best[key] = itin
        except BaseException:
            for fut in pending:
                fut.cancel()
            cancel = getattr(self.backend, "cancel", None)
            if cancel is not None:
                cancel()  # wake threads sleeping in a back-off so shutdown is quick
            raise
        finally:
            executor.shutdown(wait=True, cancel_futures=True)
            self.reporter.finish()
        return list(best.values())

    def _submit(self, executor: ThreadPoolExecutor, pending: dict, parts: list[Query]) -> None:
        self.reporter.add_total(len(parts))
        for part in parts:
            pending[executor.submit(self._run, part)] = part

    def _run(self, q: Query) -> ParsedPage:
        url = self.backend.url_for(q.day, q.origins, q.destinations, max_stops=q.max_stops, connecting=q.connecting)
        if self.cache is not None:
            cached = self.cache.get(url)
            if cached is not None:
                return cached
        page = self.backend.search(q.day, q.origins, q.destinations, max_stops=q.max_stops, connecting=q.connecting)
        if self.cache is not None:
            self.cache.put(url, page)
        return page


@dataclass
class DirectionResult:
    direction: str
    first_legs: list[Itinerary]
    second_legs: list[Itinerary]
    one_ticket: list[Itinerary]


def _with_same_city(airports: Iterable[str], allowed: set[str]) -> list[str]:
    out: set[str] = set()
    for a in airports:
        out.update(x for x in same_city_airports(a) if x in allowed)
    return sorted(out)


def onward_days(leg: Itinerary, stays: Iterable[int]) -> set[date]:
    """Days the flight out of the hub can leave on after ``leg`` lands there.

    Stays count from ``hub_day``, so a night landing (00:00-05:59) already counts one
    night; days before the landing date can't connect and are skipped.
    """
    start, landed = hub_day(leg.arrive), leg.arrive.date()
    return {day for s in stays if (day := start + timedelta(days=s)) >= landed}


def search_direction(
    fetcher: LegFetcher,
    *,
    direction: str,
    starts: Sequence[str],
    ends: Sequence[str],
    hubs: Sequence[str],
    travel_days: Sequence[date],
    stay_min: int,
    stay_max: int,
    one_ticket: bool = True,
    airport_change: bool = True,
    times: TimeLimits | None = None,
) -> DirectionResult:
    times = times or TimeLimits()
    hub_set = set(hubs)
    stays = range(stay_min, stay_max + 1)
    src_label = _label(starts)
    dst_label = _label(ends)

    def nonstop_via_hub(itins: list[Itinerary], hub_end: str) -> list[Itinerary]:
        # A leg outside the time limits can't start (leg 1) or end (leg 2) a trip, so it is
        # dropped here and plans no follow-up queries. One-ticket results are filtered in combine.
        def in_time(i: Itinerary) -> bool:
            return times.leaves_ok(i.depart) if hub_end == "destination" else times.lands_ok(i.arrive)

        return [i for i in itins if i.stops == 0 and getattr(i, hub_end) in hub_set and in_time(i)]

    if len(starts) <= len(ends):
        # Scan start -> every hub first, then only the hubs that turned up -> end.
        leg1 = fetcher.fetch(plan(travel_days, starts, hubs), f"{direction}: {src_label} -> {len(hubs)} hubs")
        leg1 = nonstop_via_hub(leg1, "destination")
        found = {i.destination for i in leg1}
        onward = _with_same_city(found, hub_set) if airport_change else sorted(found)
        need = {d for i in leg1 for d in onward_days(i, stays)}
        leg2 = fetcher.fetch(plan(need, onward, ends), f"{direction}: {len(onward)} hubs -> {dst_label}")
        leg2 = nonstop_via_hub(leg2, "origin")
    else:
        # Scan every hub -> end first, then start -> only the hubs that turned up.
        days2 = day_range(min(travel_days) + timedelta(days=stay_min), max(travel_days) + timedelta(days=stay_max))
        leg2 = fetcher.fetch(plan(days2, hubs, ends), f"{direction}: {len(hubs)} hubs -> {dst_label}")
        leg2 = nonstop_via_hub(leg2, "origin")
        found = {i.origin for i in leg2}
        arrival = _with_same_city(found, hub_set) if airport_change else sorted(found)
        leg1 = fetcher.fetch(plan(travel_days, starts, arrival), f"{direction}: {src_label} -> {len(arrival)} hubs")
        leg1 = nonstop_via_hub(leg1, "destination")
        # Onward days outside the scanned window: a flight that takes off after midnight and
        # lands before 06:00 counts the night before (one day earlier), and one landing the
        # next day after 06:00 needs a day later.
        extra = {d for i in leg1 for d in onward_days(i, stays)} - set(days2)
        if extra:
            more = fetcher.fetch(plan(extra, sorted(found), ends), f"{direction}: late arrivals")
            leg2 += nonstop_via_hub(more, "origin")

    direct: list[Itinerary] = []
    if one_ticket:
        found_any = fetcher.fetch(
            plan(travel_days, starts, ends, max_stops=1, connecting=sorted(hub_set)),
            f"{direction}: one-ticket connections",
        )
        direct = [i for i in found_any if i.stops == 1 and i.via[0] in hub_set]

    return DirectionResult(direction=direction, first_legs=leg1, second_legs=leg2, one_ticket=direct)


def _label(airports: Sequence[str]) -> str:
    return "/".join(airports) if len(airports) <= 3 else f"{len(airports)} airports"
