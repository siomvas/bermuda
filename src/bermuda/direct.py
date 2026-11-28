"""Nonstop flights from home to the destination and back. The GUI compares them with the trips through a hub.

With ``SearchParams.direct``, the search also reads the nonstop flights of its route: from the home airports
to the destination airports on the dates to leave home, and back on the dates to leave the destination.
Bermuda sends one query for each date and direction. (With more than 10 airports on one side, it sends one
query for each group of 10 airports.) Thus LON -> SKG with 8 dates out and 9 dates back is 17 requests.
The cache keeps these pages, as it keeps the other pages. This phase comes after the trips through a hub.

The direct flights obey the same limits as the trips through a hub: the times of day, the dates "land at
the destination by" and "back home by", the maximum price for each direction and the excluded airlines.
The cabin-bag filter applies in the query (see ``google.GoogleFlights.cabin_bag``).
"""

from __future__ import annotations

import csv
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any, TextIO

from .airlines import ticket_link
from .combine import SameAirports
from .costs import CostSettings, estimate, rank
from .models import Itinerary, Segment, TimeLimits
from .report import COST_FIELDS, CSV_FIELDS, best_pairing
from .search import LegFetcher, Query, plan


@dataclass(frozen=True)
class DirectOption:
    """One nonstop flight from home to the destination ("outbound") or back ("return").

    It has the attributes of ``models.Option`` that the cost estimate, the date grid and the exports read.
    Thus ``costs.estimate``, ``costs.rank`` and ``report.best_pairing`` also accept a direct option.
    A direct option has one ticket, no hub and no stay.
    """

    direction: str
    flight: Itinerary

    stay_days = 0
    changes_airport = False
    one_ticket = True

    @property
    def legs(self) -> tuple[Itinerary, ...]:
        return (self.flight,)

    @property
    def segments(self) -> tuple[Segment, ...]:
        return self.flight.segments

    @property
    def price(self) -> int:
        return self.flight.price or 0

    @property
    def travel_date(self) -> date:
        return self.flight.depart.date()

    @property
    def start(self) -> str:
        return self.flight.origin

    @property
    def end(self) -> str:
        return self.flight.destination

    @property
    def depart(self) -> datetime:
        return self.flight.depart

    @property
    def arrive(self) -> datetime:
        return self.flight.arrive

    @property
    def duration(self) -> timedelta:
        """Return the time from the takeoff to the landing in local times, as ``Option.duration``.

        The two airports can be in different time zones. Thus this is not the time in the air. But the
        difference to a trip through a hub on the same route is correct, because the two start at home
        and end at the destination.
        """
        return self.flight.arrive - self.flight.depart

    def sort_key(self) -> tuple:
        return (self.price, self.duration, self.flight.depart)

    def to_dict(self, currency: str, adults: int = 1) -> dict[str, Any]:
        """Return the flight for the JSON file, in the format of ``Option.to_dict`` without the hub fields."""
        link = ticket_link(self.flight, adults)
        return {
            "direction": self.direction,
            "from": self.start,
            "to": self.end,
            "price": self.price,
            "currency": currency,
            "travel_date": self.travel_date.isoformat(),
            "tickets": 1,
            "legs": [{**self.flight.to_dict(), "airline_link": link.to_dict() if link else None}],
        }


@dataclass(frozen=True)
class DirectFlights:
    """The direct flights of one search. Each list has the lowest price first (or the lowest estimated total)."""

    outbound: list[DirectOption]
    inbound: list[DirectOption] | None  # None: a one-way search.
    problem: str | None = None  # Why Bermuda has no direct flights, for example a rate limit. None: no problem.

    @classmethod
    def ordered(
        cls, outbound: Iterable[DirectOption], inbound: Iterable[DirectOption] | None, costs: CostSettings | None
    ) -> DirectFlights:
        """Return the flights in order of the fare, or of the estimated total if ``costs`` is given."""

        def order(options: Iterable[DirectOption]) -> list[DirectOption]:
            return rank(options, costs) if costs is not None else sorted(options, key=DirectOption.sort_key)  # type: ignore[arg-type]

        return cls(order(outbound), order(inbound) if inbound is not None else None)

    @property
    def all(self) -> list[DirectOption]:
        return [*self.outbound, *(self.inbound or [])]

    def to_dict(
        self, currency: str, adults: int = 1, same: SameAirports | None = None, costs: CostSettings | None = None
    ) -> dict[str, Any]:
        """Return the direct flights for the JSON file: the cheapest round trip, and the flights of each direction."""
        best = best_pairing(self.outbound, self.inbound, same, costs) if self.inbound else None  # type: ignore[arg-type]

        def item(o: DirectOption) -> dict[str, Any]:
            d = o.to_dict(currency, adults)
            if costs is not None:
                d["estimate"] = estimate(o, costs).to_dict()  # type: ignore[arg-type]
            return d

        return {
            "cheapest_round_trip": (
                {
                    "total": best.price,
                    "airports": best.airports,
                    "open_jaw": best.open_jaw,
                    "outbound": item(best.outbound),  # type: ignore[arg-type]
                    "return": item(best.inbound),  # type: ignore[arg-type]
                }
                if best
                else None
            ),
            "outbound": [item(o) for o in self.outbound],
            "return": [item(o) for o in self.inbound] if self.inbound is not None else None,
            "problem": self.problem,
        }


def direct_queries(days: Iterable[date], starts: Sequence[str], ends: Sequence[str]) -> list[Query]:
    """Return the nonstop queries from the start airports to the end airports: one for each date (and group of 10)."""
    return plan(days, starts, ends, max_stops=0)


def keep_direct(
    found: Iterable[Itinerary],
    *,
    direction: str,
    starts: Sequence[str],
    ends: Sequence[str],
    days: Iterable[date],
    times: TimeLimits | None = None,
    last_day: date | None = None,
    max_price: int | None = None,
    excluded: Callable[[Itinerary], bool] | None = None,
) -> list[DirectOption]:
    """Return the nonstop flights of the route that obey the limits of the search, as direct options.

    Bermuda removes the flights with stops, the flights to other airports, the flights on other dates, the flights
    with no price and the flights out of the limits: ``times`` (time of day), ``last_day`` (the last landing date),
    ``max_price`` and ``excluded`` (True for a flight on an excluded airline).
    """
    times = times or TimeLimits()
    start_set, end_set, day_set = set(starts), set(ends), set(days)
    kept = []
    for itin in found:
        if itin.stops or itin.price is None:
            continue
        if itin.origin not in start_set or itin.destination not in end_set or itin.depart.date() not in day_set:
            continue
        if not (times.leaves_ok(itin.depart) and times.lands_ok(itin.arrive)):
            continue
        if last_day is not None and itin.arrive.date() > last_day:
            continue
        if max_price is not None and itin.price > max_price:
            continue
        if excluded is not None and excluded(itin):
            continue
        kept.append(DirectOption(direction, itin))
    return kept


def fetch_direct(
    fetcher: LegFetcher,
    *,
    direction: str,
    starts: Sequence[str],
    ends: Sequence[str],
    days: Sequence[date],
    **limits: Any,
) -> list[DirectOption]:
    """Read the nonstop flights of one direction from Google (or from the cache). ``limits`` go to ``keep_direct``."""
    label = f"{direction}: direct flights {_ends(starts)} -> {_ends(ends)}"
    found = fetcher.fetch(direct_queries(days, starts, ends), label)
    return keep_direct(found, direction=direction, starts=starts, ends=ends, days=days, **limits)


def _ends(airports: Sequence[str]) -> str:
    return "/".join(airports) if len(airports) <= 3 else f"{len(airports)} airports"


def write_direct_rows(
    dest: TextIO,
    options: Sequence[DirectOption],
    currency: str,
    costs: CostSettings | None = None,
    adults: int = 1,
) -> None:
    """Add the direct flights to a CSV file of ``report.write_csv``: the same columns, but no header.

    A direct flight has one ticket and no hub. Thus "hub", "stay_days", "connection" and the columns of leg 2 are empty.
    """
    writer = csv.DictWriter(dest, fieldnames=CSV_FIELDS + (COST_FIELDS if costs is not None else []), restval="")
    for o in options:
        seg, link = o.segments[0], ticket_link(o.flight, adults)
        row: dict[str, Any] = {
            "direction": o.direction,
            "total": o.price,
            "currency": currency,
            "travel_date": o.travel_date.isoformat(),
            "tickets": 1,
            "from": o.start,
            "to": o.end,
            "leg1_flights": seg.flight,
            "leg1_from": seg.origin,
            "leg1_depart": seg.depart.isoformat(timespec="minutes"),
            "leg1_to": seg.destination,
            "leg1_arrive": seg.arrive.isoformat(timespec="minutes"),
            "leg1_airline": seg.airline,
            "leg1_price": o.price,
            "leg1_link": o.flight.link,
            "leg1_airline_link": link.url if link else "",
        }
        if costs is not None:
            est = estimate(o, costs)  # type: ignore[arg-type]
            row.update({
                "bags_cost": est.bags,
                "nights_cost": est.nights,
                "airport_change_cost": est.airport_change,
                "time_cost": est.time,
                "estimated_total": est.total,
                "no_bag_fee": " ".join(est.no_fee),
            })  # fmt: skip
        writer.writerow(row)
