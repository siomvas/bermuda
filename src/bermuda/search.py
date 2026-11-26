"""Plan and run the Google Flights queries for one direction of the trip.

Bermuda makes one direction (for example, London -> SKG) from three types of results:

* leg 1: nonstop flights from the start airports to a hub
* leg 2: nonstop flights from a hub to the end airports
* one ticket: flights from the start to the end with one stop, at a hub in the hub list

To send fewer requests, Bermuda first searches the side with *fewer* airports (usually the
destination, SKG) against all possible hubs. Then it searches the other side only for the
hubs that have flights.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Iterable, Sequence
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
        """Divide the side with more airports into two halves. Return None if each side has one airport."""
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
    """The progress of a search. A reporter can also have ``partial(direction, options)``.

    Then ``run_search`` gives it the outbound options before the return search starts.
    """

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
    """The functions that the fetcher uses from Google. Tests can use a fake backend with the same functions."""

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
    # The fetcher calls this function before each request to Google, but not for a page from the cache.
    # run_search uses it to take the search lock (see the module searchlock).
    before_request: Callable[[], None] | None = None

    def fetch(self, queries: list[Query], label: str) -> list[Itinerary]:
        """Run the queries and return each itinerary one time.

        Divide each query that is incomplete or that Google does not accept.
        """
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
                        # Sometimes the error from Google is temporary. Thus, send the same query again one time.
                        if q not in rejected_once:
                            rejected_once.add(q)
                            self._submit(executor, pending, [q])
                            continue
                        parts = q.split()
                        if parts:
                            self._submit(executor, pending, parts)
                        else:
                            self.warnings.append(
                                f"Google did not accept the query {q.describe()}. Make sure that the airport codes are correct."
                            )
                        continue
                    except VerificationRequired as exc:
                        # Google uses the bot check on large queries. Smaller queries usually receive results.
                        parts = q.split()
                        if parts:
                            self._submit(executor, pending, parts)
                        else:
                            self.warnings.append(f"Bermuda cannot read the results for {q.describe()}: {exc}")
                        continue
                    except ParseError as exc:
                        self.warnings.append(f"Bermuda cannot read the results for {q.describe()}: {exc}")
                        continue
                    if page.truncated:
                        parts = q.split()
                        if parts:  # The smaller queries find the same flights, with fewer than 100 results each.
                            self._submit(executor, pending, parts)
                            continue
                        self.warnings.append(
                            f"Google shows a maximum of 100 results for {q.describe()}. Some flights can be missing."
                        )
                    for itin in page.itineraries:
                        key = itin.identity()
                        if key not in best or (itin.price or 10**9) < (best[key].price or 10**9):
                            best[key] = itin
        except BaseException:
            for fut in pending:
                fut.cancel()
            cancel = getattr(self.backend, "cancel", None)
            if cancel is not None:
                cancel()  # Wake the threads that wait after a back-off. Thus the shutdown is quick.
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
        if self.before_request is not None:
            self.before_request()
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
    """Return the days on which the flight from the hub can leave after ``leg`` lands there.

    Bermuda counts the stay from ``hub_day``. Thus a landing in the night (00:00-05:59) already
    counts as one night. Bermuda ignores the days before the landing date, because no connection
    is possible on those days.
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
        # A leg out of the time limits cannot start a trip (leg 1) or end a trip (leg 2).
        # Thus Bermuda removes it here, and it causes no more queries.
        # The module combine filters the one-ticket results.
        def in_time(i: Itinerary) -> bool:
            return times.leaves_ok(i.depart) if hub_end == "destination" else times.lands_ok(i.arrive)

        return [i for i in itins if i.stops == 0 and getattr(i, hub_end) in hub_set and in_time(i)]

    if len(starts) <= len(ends):
        # First, search from the start to all hubs. Then search from the hubs found to the end.
        leg1 = fetcher.fetch(plan(travel_days, starts, hubs), f"{direction}: {src_label} -> {len(hubs)} hubs")
        leg1 = nonstop_via_hub(leg1, "destination")
        found = {i.destination for i in leg1}
        onward = _with_same_city(found, hub_set) if airport_change else sorted(found)
        need = {d for i in leg1 for d in onward_days(i, stays)}
        leg2 = fetcher.fetch(plan(need, onward, ends), f"{direction}: {len(onward)} hubs -> {dst_label}")
        leg2 = nonstop_via_hub(leg2, "origin")
    else:
        # First, search from all hubs to the end. Then search from the start to the hubs found.
        days2 = day_range(min(travel_days) + timedelta(days=stay_min), max(travel_days) + timedelta(days=stay_max))
        leg2 = fetcher.fetch(plan(days2, hubs, ends), f"{direction}: {len(hubs)} hubs -> {dst_label}")
        leg2 = nonstop_via_hub(leg2, "origin")
        found = {i.origin for i in leg2}
        arrival = _with_same_city(found, hub_set) if airport_change else sorted(found)
        leg1 = fetcher.fetch(plan(travel_days, starts, arrival), f"{direction}: {src_label} -> {len(arrival)} hubs")
        leg1 = nonstop_via_hub(leg1, "destination")
        # Find the days for leg 2 that are not in the searched range.
        # A flight that takes off after midnight and lands before 06:00 counts as the night before
        # (one day earlier). A flight that lands on the next day after 06:00 needs one day later.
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
