"""Join the legs from Google into options with a price, and find the best combinations."""

from __future__ import annotations

from bisect import bisect_right
from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta

from .airports import city_key
from .models import Itinerary, Option, TimeLimits, hub_day
from .search import DirectionResult


@dataclass(frozen=True)
class Rules:
    stay_min: int  # Nights at the hub, by calendar date. 0 is a connection on the same day. See models.hub_day.
    stay_max: int
    min_connection: timedelta  # The minimum time for a self-transfer between two tickets.
    airport_change_buffer: timedelta | None  # Extra time to go to a different airport. None: do not change airports.
    max_price: int | None = None


def build_options(
    result: DirectionResult,
    travel_days: Iterable[date],
    rules: Rules,
    arrive_by: date | None = None,
    times: TimeLimits | None = None,
) -> list[Option]:
    """Return all valid options for one direction, with the lowest price first.

    ``arrive_by`` removes the options that land at the last airport after that date.
    ``times`` sets limits for the time of day of the first departure and the last landing.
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
    """Keep the option with the lowest price for each date, hub city, stay and ticket type.

    This removes options that are almost the same (the same route, but a flight time with a
    slightly higher price). The top of the list then shows different trips.
    ``options`` must be in order of price.
    """
    return list(cheapest_by(options, lambda o: (o.travel_date, o.hub_city, o.stay_days, o.one_ticket)).values())


def cheapest_by(options: Sequence[Option], key) -> dict:
    """Return the option with the lowest price for each value of key(option)."""
    best: dict = {}
    for option in options:  # The options are in order of price, lowest first.
        best.setdefault(key(option), option)
    return best


@dataclass(frozen=True)
class Pairing:
    outbound: Option
    inbound: Option

    @property
    def price(self) -> int:
        return self.outbound.price + self.inbound.price


class _Departures:
    """The return options of one date, in order of departure. Find the best option that leaves after a time."""

    def __init__(self, options: Sequence[Option]):
        ordered = sorted(options, key=lambda o: o.legs[0].depart)
        self.times = [o.legs[0].depart for o in ordered]
        self.lowest = min((o.price for o in options), default=0)
        # best_from[k]: the option with the lowest sort key in ordered[k:].
        self.best_from: list[Option | None] = [None] * (len(ordered) + 1)
        for k in range(len(ordered) - 1, -1, -1):
            later = self.best_from[k + 1]
            self.best_from[k] = ordered[k] if later is None or ordered[k].sort_key() <= later.sort_key() else later

    def best_after(self, moment: datetime) -> Option | None:
        return self.best_from[bisect_right(self.times, moment)]


def _cheapest_pairing(outs: Sequence[Option], returns: _Departures) -> Pairing | None:
    """Return the pair with the lowest total price. The return must leave after the outbound trip lands.

    ``outs`` must be in order of price. Usually the first outbound option and the first return
    option agree, and the loop stops after one step. If the date ranges overlap, the loop finds
    the best pair that agrees.
    """
    best: Pairing | None = None
    for o in outs:
        if best is not None and o.price + returns.lowest >= best.price:
            break
        back = returns.best_after(o.arrive)
        if back is not None and (best is None or o.price + back.price < best.price):
            best = Pairing(o, back)
    return best


def date_matrix(outbound: Sequence[Option], inbound: Sequence[Option]) -> dict[tuple[date, date], Pairing]:
    """Return the round trip with the lowest price for each pair of outbound date and return date.

    The return trip must leave after the outbound trip lands. A pair of dates with no such trip is not in the result.
    The lists must be in order of price, lowest first (as ``build_options`` gives them).
    """
    out_by: dict[date, list[Option]] = defaultdict(list)
    for o in outbound:
        out_by[o.travel_date].append(o)
    in_by: dict[date, list[Option]] = defaultdict(list)
    for i in inbound:
        in_by[i.travel_date].append(i)
    returns = {d_in: _Departures(options) for d_in, options in in_by.items()}
    matrix = {}
    for d_out, outs in out_by.items():
        for d_in, later in returns.items():
            if pairing := _cheapest_pairing(outs, later):
                matrix[(d_out, d_in)] = pairing
    return matrix
