"""Plain data types shared by the fetcher, the combiner and the report."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import Any

from .airports import city_key

NIGHT_ENDS = time(6)
"""Landing before this (local time) counts as part of the night before."""


def hub_day(arrive: datetime) -> date:
    """The date a stay at the hub counts from.

    Landing between 00:00 and 05:59 counts as arriving the evening before, so that
    night counts as a night at the hub: land Thu 01:40, leave Fri = 2 nights.
    """
    day = arrive.date()
    return day - timedelta(days=1) if arrive.time() < NIGHT_ENDS else day


def _evening_minutes(t: time) -> int:
    """Minutes since midnight, with 00:00-05:59 placed after 23:59 (late at night)."""
    minutes = t.hour * 60 + t.minute
    return minutes + 24 * 60 if t < NIGHT_ENDS else minutes


@dataclass(frozen=True)
class TimeLimits:
    """Optional time-of-day limits for one direction, in each airport's local time.

    ``leave_after``: the first flight takes off no earlier than this.
    ``land_by``: the last flight lands no later than this. Landing between 00:00 and 05:59
    counts as later than 23:59, so ``land_by=23:00`` also rules out landing at 01:30,
    and ``land_by=01:00`` allows 23:30 and 00:45 but not 02:00.
    """

    leave_after: time | None = None
    land_by: time | None = None

    def leaves_ok(self, depart: datetime) -> bool:
        return self.leave_after is None or depart.time() >= self.leave_after

    def lands_ok(self, arrive: datetime) -> bool:
        return self.land_by is None or _evening_minutes(arrive.time()) <= _evening_minutes(self.land_by)

    def __bool__(self) -> bool:
        return self.leave_after is not None or self.land_by is not None

    def __str__(self) -> str:
        parts = []
        if self.leave_after is not None:
            parts.append(f"leave after {self.leave_after:%H:%M}")
        if self.land_by is not None:
            parts.append(f"land by {self.land_by:%H:%M}")
        return ", ".join(parts)


@dataclass(frozen=True)
class Segment:
    """One flight (takeoff to landing). Times are local to each airport."""

    origin: str
    destination: str
    depart: datetime
    arrive: datetime
    flight: str  # e.g. "FR 1234"
    airline: str  # e.g. "Ryanair"

    def to_dict(self) -> dict[str, Any]:
        return {
            "origin": self.origin,
            "destination": self.destination,
            "depart": self.depart.isoformat(),
            "arrive": self.arrive.isoformat(),
            "flight": self.flight,
            "airline": self.airline,
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> Segment:
        return cls(
            origin=d["origin"],
            destination=d["destination"],
            depart=datetime.fromisoformat(d["depart"]),
            arrive=datetime.fromisoformat(d["arrive"]),
            flight=d["flight"],
            airline=d["airline"],
        )


@dataclass(frozen=True)
class Itinerary:
    """One priced result from Google Flights: one ticket, one or more segments."""

    segments: tuple[Segment, ...]
    price: int | None  # whole units of the search currency
    airline: str
    link: str  # Google Flights page that lists this itinerary

    @property
    def origin(self) -> str:
        return self.segments[0].origin

    @property
    def destination(self) -> str:
        return self.segments[-1].destination

    @property
    def depart(self) -> datetime:
        return self.segments[0].depart

    @property
    def arrive(self) -> datetime:
        return self.segments[-1].arrive

    @property
    def stops(self) -> int:
        return len(self.segments) - 1

    @property
    def via(self) -> tuple[str, ...]:
        return tuple(s.destination for s in self.segments[:-1])

    @property
    def flights(self) -> str:
        return " + ".join(s.flight for s in self.segments)

    def identity(self) -> tuple[Any, ...]:
        return tuple((s.flight, s.origin, s.depart) for s in self.segments)

    def to_dict(self) -> dict[str, Any]:
        return {
            "segments": [s.to_dict() for s in self.segments],
            "price": self.price,
            "airline": self.airline,
            "link": self.link,
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> Itinerary:
        return cls(
            segments=tuple(Segment.from_dict(s) for s in d["segments"]),
            price=d["price"],
            airline=d["airline"],
            link=d["link"],
        )


@dataclass(frozen=True)
class Option:
    """One way of getting from A to B through a Schengen hub.

    Either two separate tickets (``legs`` has 2 items, you self-transfer at the hub,
    possibly staying a few nights) or one ticket with a single connection at the hub.
    """

    direction: str  # "outbound" | "return"
    legs: tuple[Itinerary, ...]

    @property
    def one_ticket(self) -> bool:
        return len(self.legs) == 1

    @property
    def price(self) -> int:
        return sum(leg.price or 0 for leg in self.legs)

    @property
    def travel_date(self) -> date:
        return self.legs[0].depart.date()

    @property
    def segments(self) -> tuple[Segment, ...]:
        return tuple(s for leg in self.legs for s in leg.segments)

    @property
    def _in(self) -> Segment:
        """Segment arriving at the hub."""
        return self.segments[0]

    @property
    def _out(self) -> Segment:
        """Segment leaving the hub."""
        return self.segments[1]

    @property
    def hub(self) -> str:
        a, b = self._in.destination, self._out.origin
        return a if a == b else f"{a}/{b}"

    @property
    def hub_city(self) -> str:
        return city_key(self._in.destination)

    @property
    def changes_airport(self) -> bool:
        return self._in.destination != self._out.origin

    @property
    def stay_days(self) -> int:
        """Nights at the hub by calendar date; a landing at 00:00-05:59 adds one (see ``hub_day``)."""
        return (self._out.depart.date() - hub_day(self._in.arrive)).days

    @property
    def connection(self) -> timedelta:
        return self._out.depart - self._in.arrive

    @property
    def arrive(self) -> datetime:
        return self.legs[-1].arrive

    @property
    def duration(self) -> timedelta:
        """Door-to-door time, departure to final arrival (ignores time zones)."""
        return self.arrive - self.legs[0].depart

    def sort_key(self) -> tuple:
        return (self.price, self.duration, self.legs[0].depart)

    def to_dict(self, currency: str) -> dict[str, Any]:
        return {
            "direction": self.direction,
            "price": self.price,
            "currency": currency,
            "travel_date": self.travel_date.isoformat(),
            "tickets": len(self.legs),
            "hub": self.hub,
            "stay_days": self.stay_days,
            "connection_minutes": int(self.connection.total_seconds() // 60),
            "legs": [leg.to_dict() for leg in self.legs],
        }
