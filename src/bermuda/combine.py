"""Join the legs from Google into options with a price, and find the best combinations."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from datetime import date, timedelta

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
class SameAirports:
    """The ends of a round trip that must use the same airport in the two directions.

    By default, the two ends can use different airports (an open-jaw trip).
    """

    dest: bool = False  # The return leaves from the airport where the outbound trip landed.
    home: bool = False  # The return lands at the airport where the outbound trip started.

    def __bool__(self) -> bool:
        return self.dest or self.home

    def allows(self, outbound: Option, inbound: Option) -> bool:
        """Return True if the outbound option and the return option obey the rule."""
        return (not self.dest or inbound.start == outbound.end) and (not self.home or inbound.end == outbound.start)

    def key(self, option: Option) -> tuple:
        """Return the key that groups the options before the pairing: the date, and the airports if a rule is on."""
        return (option.travel_date, option.start, option.end) if self else (option.travel_date,)


@dataclass(frozen=True)
class Pairing:
    outbound: Option
    inbound: Option

    @property
    def price(self) -> int:
        return self.outbound.price + self.inbound.price

    @property
    def airports(self) -> dict[str, str]:
        """Return the airport at each end of the two directions."""
        return {
            "leave_home": self.outbound.start,
            "land_at": self.outbound.end,
            "return_from": self.inbound.start,
            "land_back_at": self.inbound.end,
        }

    @property
    def open_jaw(self) -> bool:
        """Return True if the airports at the destination or at home are different."""
        return not SameAirports(dest=True, home=True).allows(self.outbound, self.inbound)


def date_matrix(
    outbound: Sequence[Option],
    inbound: Sequence[Option],
    same: SameAirports | None = None,
    value: Callable[[Option], int] | None = None,
) -> dict[tuple[date, date], Pairing]:
    """Return the round trip with the lowest value for each pair of outbound date and return date.

    By default, the return can use different airports (an open-jaw trip). ``same`` sets the ends
    of the trip that must use the same airport. ``value`` ranks the options (default: the fare).
    The options must be in order of the same value.
    """
    same = same or SameAirports()
    value = value or _fare
    best_out = cheapest_by(outbound, same.key)
    best_in = cheapest_by(inbound, same.key)
    matrix: dict[tuple[date, date], Pairing] = {}
    totals: dict[tuple[date, date], int] = {}
    for o in best_out.values():
        for i in best_in.values():
            if i.legs[0].depart <= o.arrive or not same.allows(o, i):
                continue
            key = (o.travel_date, i.travel_date)
            total = value(o) + value(i)
            if key not in matrix or total < totals[key]:
                matrix[key], totals[key] = Pairing(o, i), total
    return matrix


def lowest_total(
    outbound: Sequence[Option],
    inbound: Sequence[Option],
    same: SameAirports | None = None,
    value: Callable[[Option], int] | None = None,
) -> int | None:
    """Return the lowest value of one outbound option plus one return option. The dates are not examined.

    ``value`` ranks the options (default: the fare). The options must be in order of the same value.
    """
    same = same or SameAirports()
    value = value or _fare
    key = (lambda o: (o.start, o.end)) if same else (lambda o: None)
    outs, ins = cheapest_by(outbound, key).values(), cheapest_by(inbound, key).values()
    totals = [value(o) + value(i) for o in outs for i in ins if same.allows(o, i)]
    return min(totals, default=None)


def _fare(option: Option) -> int:
    return option.price
