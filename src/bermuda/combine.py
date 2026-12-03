"""Join the legs from Google into options with a price, and find the best combinations."""

from __future__ import annotations

from bisect import bisect_right
from collections import defaultdict
from collections.abc import Callable, Iterable, Sequence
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
    # The maximum time between the two flights of a connection on the same day (0 nights at the hub), for the two
    # types of trip. None: no limit. The connections with nights at the hub have no maximum: ``stay_max`` limits them.
    max_connection: timedelta | None = None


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
    if rules.max_connection is not None:
        options = [o for o in options if o.stay_days > 0 or o.connection <= rules.max_connection]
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
    """The rules for a round trip: the ends that must use the same airport, and the nights at the destination.

    By default, the two ends can use different airports (an open-jaw trip), and the trip can have all numbers of
    nights at the destination. ``bool(rule)`` is True only if an airport rule is on.
    """

    dest: bool = False  # The return leaves from the airport where the outbound trip landed.
    home: bool = False  # The return lands at the airport where the outbound trip started.
    nights: tuple[int, int] | None = None  # The minimum and maximum nights at the destination. None: no limit.

    def __bool__(self) -> bool:
        return self.dest or self.home

    def allows(self, outbound: Option, inbound: Option) -> bool:
        """Return True if the outbound option and the return option obey the rule."""
        return (
            (not self.dest or inbound.start == outbound.end)
            and (not self.home or inbound.end == outbound.start)
            and self.nights_ok(outbound, inbound.travel_date)
        )

    def nights_ok(self, outbound: Option, return_day: date) -> bool:
        """Return True if a return on ``return_day`` gives a number of nights at the destination in the range."""
        if self.nights is None:
            return True
        return self.nights[0] <= nights_at_destination(outbound, return_day) <= self.nights[1]

    def return_group(self, inbound: Option) -> tuple:
        """Return the group of a return option: its airports at the ends that the rule examines."""
        return (inbound.start if self.dest else None, inbound.end if self.home else None)

    def group_for(self, outbound: Option) -> tuple:
        """Return the group of the return options that the rule allows after this outbound option."""
        return (outbound.end if self.dest else None, outbound.start if self.home else None)


def nights_at_destination(outbound: Option, return_day: date) -> int:
    """Return the nights at the destination: from the outbound landing to the date that the return leaves.

    The rule is the same as for the nights at a hub (see ``models.hub_day``). A landing at 00:00-05:59 counts as
    the night before. Example: land on Tuesday at 23:30 or on Wednesday at 01:10, and leave on the next Tuesday:
    7 nights.
    """
    return (return_day - hub_day(outbound.arrive)).days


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

    @property
    def nights(self) -> int:
        """Return the nights at the destination (see ``nights_at_destination``)."""
        return nights_at_destination(self.outbound, self.inbound.travel_date)


class _Departures:
    """The return options of one group, in order of departure. Find the best option that leaves after a time."""

    def __init__(self, options: Sequence[Option], value: Callable[[Option], int]):
        ordered = sorted(options, key=lambda o: o.legs[0].depart)
        self.times = [o.legs[0].depart for o in ordered]
        self.lowest = min((value(o) for o in options), default=0)

        def rank(option: Option) -> tuple:
            return (value(option), *option.sort_key())

        # best_from[k]: the option with the lowest value (then the lowest sort key) in ordered[k:].
        self.best_from: list[Option | None] = [None] * (len(ordered) + 1)
        for k in range(len(ordered) - 1, -1, -1):
            later = self.best_from[k + 1]
            self.best_from[k] = ordered[k] if later is None or rank(ordered[k]) <= rank(later) else later

    def best_after(self, moment: datetime) -> Option | None:
        return self.best_from[bisect_right(self.times, moment)]


def _cheapest_pairing(
    outs: Sequence[Option],
    groups: dict[tuple, _Departures],
    same: SameAirports,
    value: Callable[[Option], int],
    return_day: date,
) -> Pairing | None:
    """Return the pair with the lowest total value. The return must leave after the outbound trip lands.

    ``groups`` has the return options of one date (``return_day``), in groups for the rule ``same``. ``outs`` must
    be in order of the value. Usually the first outbound option and the first return option agree, and
    the loop stops after one step. If the date ranges overlap, the loop finds the best pair that agrees.
    The rule ``same`` can also limit the nights at the destination. Then the loop ignores the outbound options
    that land on a different day.
    """
    lowest = min((g.lowest for g in groups.values()), default=0)
    best: Pairing | None = None
    best_total = 0
    for o in outs:
        if best is not None and value(o) + lowest >= best_total:
            break
        if not same.nights_ok(o, return_day):
            continue
        returns = groups.get(same.group_for(o))
        back = returns.best_after(o.arrive) if returns else None
        if back is not None and (best is None or value(o) + value(back) < best_total):
            best, best_total = Pairing(o, back), value(o) + value(back)
    return best


def date_matrix(
    outbound: Sequence[Option],
    inbound: Sequence[Option],
    same: SameAirports | None = None,
    value: Callable[[Option], int] | None = None,
) -> dict[tuple[date, date], Pairing]:
    """Return the round trip with the lowest value for each pair of outbound date and return date.

    The return trip must leave after the outbound trip lands. A pair of dates with no such trip is not in the result.
    By default, the return can use different airports (an open-jaw trip). ``same`` sets the ends
    of the trip that must use the same airport, and the nights at the destination. ``value`` ranks the options (default: the fare).
    The lists must be in order of the same value, lowest first (as ``build_options`` and ``costs.rank`` give them).
    """
    same = SameAirports() if same is None else same
    value = value or _fare
    out_by: dict[date, list[Option]] = defaultdict(list)
    for o in outbound:
        out_by[o.travel_date].append(o)
    in_by: dict[date, dict[tuple, list[Option]]] = defaultdict(lambda: defaultdict(list))
    for i in inbound:
        in_by[i.travel_date][same.return_group(i)].append(i)
    returns = {d_in: {g: _Departures(opts, value) for g, opts in groups.items()} for d_in, groups in in_by.items()}
    matrix = {}
    for d_out, outs in out_by.items():
        for d_in, groups in returns.items():
            if pairing := _cheapest_pairing(outs, groups, same, value, d_in):
                matrix[(d_out, d_in)] = pairing
    return matrix


def lowest_total(
    outbound: Sequence[Option],
    inbound: Sequence[Option],
    same: SameAirports | None = None,
    value: Callable[[Option], int] | None = None,
) -> int | None:
    """Return the lowest value of one outbound option plus one return option.

    The dates are not examined, but if ``same`` limits the nights at the destination, the result obeys the limit
    (and the return leaves after the outbound trip lands). ``value`` ranks the options (default: the fare).
    The options must be in order of the same value.
    """
    same = SameAirports() if same is None else same
    value = value or _fare
    if same.nights is not None:
        pairs = date_matrix(outbound, inbound, same, value).values()
        return min((value(p.outbound) + value(p.inbound) for p in pairs), default=None)
    key = (lambda o: (o.start, o.end)) if same else (lambda o: None)
    outs, ins = cheapest_by(outbound, key).values(), cheapest_by(inbound, key).values()
    totals = [value(o) + value(i) for o in outs for i in ins if same.allows(o, i)]
    return min(totals, default=None)


def _fare(option: Option) -> int:
    return option.price
