"""Turn fetched legs into priced options and pick the best combinations."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date, timedelta

from .airports import city_key
from .models import Itinerary, Option, TimeLimits, hub_day
from .search import DirectionResult


@dataclass(frozen=True)
class Rules:
    stay_min: int  # nights at the hub, by calendar date (0 = same-day connection); see models.hub_day
    stay_max: int
    min_connection: timedelta  # self-transfer between two separate tickets
    airport_change_buffer: timedelta | None  # extra time when changing airports; None = never
    max_price: int | None = None


def build_options(
    result: DirectionResult,
    travel_days: Iterable[date],
    rules: Rules,
    arrive_by: date | None = None,
    times: TimeLimits | None = None,
) -> list[Option]:
    """All valid options for one direction, cheapest first.

    ``arrive_by`` drops options landing at the final airport after that date. ``times``
    limits the first take-off and the final landing by time of day.
    """
    days = set(travel_days)
    options: list[Option] = []

    onward: dict[tuple[str, date], list[Itinerary]] = defaultdict(list)
    for leg in result.second_legs:
        if leg.price is not None:
            onward[(city_key(leg.origin), leg.depart.date())].append(leg)

    for first in result.first_legs:
        if first.price is None or first.depart.date() not in days:
            continue
        for stay in range(rules.stay_min, rules.stay_max + 1):
            day = hub_day(first.arrive) + timedelta(days=stay)
            for second in onward.get((city_key(first.destination), day), ()):
                changes_airport = second.origin != first.destination
                if changes_airport and rules.airport_change_buffer is None:
                    continue
                needed = rules.min_connection + (rules.airport_change_buffer if changes_airport else timedelta(0))
                if second.depart - first.arrive < needed:
                    continue
                options.append(Option(result.direction, (first, second)))

    for ticket in result.one_ticket:
        if ticket.price is None or ticket.depart.date() not in days:
            continue
        option = Option(result.direction, (ticket,))
        if rules.stay_min <= option.stay_days <= rules.stay_max:
            options.append(option)

    if rules.max_price is not None:
        options = [o for o in options if o.price <= rules.max_price]
    if arrive_by is not None:
        options = [o for o in options if o.arrive.date() <= arrive_by]
    if times:
        options = [o for o in options if times.leaves_ok(o.legs[0].depart) and times.lands_ok(o.arrive)]
    options.sort(key=Option.sort_key)
    return options


def distinct(options: Sequence[Option]) -> list[Option]:
    """Keep the cheapest option per (date, hub city, days at hub, ticket type).

    Hides near-duplicates (same trip shape, a slightly pricier flight time) so the top
    of the list shows genuinely different choices. ``options`` must be sorted.
    """
    return list(cheapest_by(options, lambda o: (o.travel_date, o.hub_city, o.stay_days, o.one_ticket)).values())


def cheapest_by(options: Sequence[Option], key) -> dict:
    """Cheapest option per key(option)."""
    best: dict = {}
    for option in options:  # options are sorted cheapest first
        best.setdefault(key(option), option)
    return best


@dataclass(frozen=True)
class Pairing:
    outbound: Option
    inbound: Option

    @property
    def price(self) -> int:
        return self.outbound.price + self.inbound.price


def date_matrix(outbound: Sequence[Option], inbound: Sequence[Option]) -> dict[tuple[date, date], Pairing]:
    """Cheapest round trip for every (outbound date, return date) pair."""
    best_out = cheapest_by(outbound, lambda o: o.travel_date)
    best_in = cheapest_by(inbound, lambda o: o.travel_date)
    return {
        (d_out, d_in): Pairing(o, i)
        for d_out, o in best_out.items()
        for d_in, i in best_in.items()
        if i.legs[0].depart > o.arrive
    }
