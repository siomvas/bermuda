"""Data types for the search, the combination of legs and the report."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import Any

from .airlines import ticket_link
from .airports import city_key

NIGHT_ENDS = time(6)
"""A landing before this local time counts as part of the night before."""


def hub_day(arrive: datetime) -> date:
    """Return the date from which Bermuda counts the stay at the hub.

    A landing between 00:00 and 05:59 counts as an arrival on the evening before.
    Thus that night counts as a night at the hub.
    Example: land on Thursday at 01:40 and leave on Friday. This is 2 nights.
    """
    day = arrive.date()
    return day - timedelta(days=1) if arrive.time() < NIGHT_ENDS else day


def passengers_text(adults: int = 1, children: int = 0, infants_in_seat: int = 0, infants_on_lap: int = 0) -> str:
    """Return the passengers as text, for example "2 adults", "2 adults and 1 child" or "1 adult, 1 child and 1 infant".

    The infants in a seat and the infants on a lap are together in one number.
    """
    parts = []
    for n, one, many in (
        (adults, "adult", "adults"),
        (children, "child", "children"),
        (infants_in_seat + infants_on_lap, "infant", "infants"),
    ):
        if n:
            parts.append(f"{n} {one if n == 1 else many}")
    return ", ".join(parts[:-1]) + " and " + parts[-1] if len(parts) > 1 else (parts[0] if parts else "")


def _evening_minutes(t: time) -> int:
    """Return the minutes after midnight. The times from 00:00 to 05:59 come after 23:59."""
    minutes = t.hour * 60 + t.minute
    return minutes + 24 * 60 if t < NIGHT_ENDS else minutes


@dataclass(frozen=True)
class TimeLimits:
    """Optional limits for the time of day in one direction. The times are local to each airport.

    ``leave_after``: the first flight must not take off before this time.
    ``land_by``: the last flight must not land after this time.
    A landing between 00:00 and 05:59 counts as later than 23:59.
    Thus ``land_by=23:00`` also removes a landing at 01:30.
    ``land_by=01:00`` accepts 23:30 and 00:45, but not 02:00.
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
    """One flight, from the takeoff to the landing. The times are local to each airport."""

    origin: str
    destination: str
    depart: datetime
    arrive: datetime
    flight: str  # For example, "FR 1234".
    airline: str  # For example, "Ryanair".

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
    """One result with a price from Google Flights: one ticket with one or more segments."""

    segments: tuple[Segment, ...]
    price: int | None  # In whole units of the currency of the search.
    airline: str
    link: str  # The Google Flights page that shows this itinerary.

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
    """One route from A to B through a hub.

    An option has two separate tickets or one ticket:
    - Two tickets: ``legs`` has 2 items. You do a self-transfer at the hub. You can stay some nights there.
    - One ticket: ``legs`` has 1 item, with one connection at the hub.
    """

    direction: str  # "outbound" or "return".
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
    def start(self) -> str:
        """Return the first departure airport: home for the outbound trip, the destination for the return."""
        return self.segments[0].origin

    @property
    def end(self) -> str:
        """Return the last arrival airport: the destination for the outbound trip, home for the return."""
        return self.segments[-1].destination

    @property
    def _in(self) -> Segment:
        """Return the segment that lands at the hub."""
        return self.segments[0]

    @property
    def _out(self) -> Segment:
        """Return the segment that leaves the hub."""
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
        """Return the nights at the hub, by calendar date. A landing at 00:00-05:59 adds one night (see ``hub_day``)."""
        return (self._out.depart.date() - hub_day(self._in.arrive)).days

    @property
    def connection(self) -> timedelta:
        return self._out.depart - self._in.arrive

    @property
    def arrive(self) -> datetime:
        return self.legs[-1].arrive

    @property
    def duration(self) -> timedelta:
        """Return the time from the first departure to the last arrival. This time ignores time zones."""
        return self.arrive - self.legs[0].depart

    def sort_key(self) -> tuple:
        return (self.price, self.duration, self.legs[0].depart)

    def to_dict(self, currency: str, adults: int = 1) -> dict[str, Any]:
        """Return the option for the JSON file. Each leg has the link to the airline that sells it (or null)."""

        def leg_dict(leg: Itinerary) -> dict[str, Any]:
            link = ticket_link(leg, adults)
            return {**leg.to_dict(), "airline_link": link.to_dict() if link else None}

        return {
            "direction": self.direction,
            "from": self.start,
            "to": self.end,
            "price": self.price,
            "currency": currency,
            "travel_date": self.travel_date.isoformat(),
            "tickets": len(self.legs),
            "hub": self.hub,
            "stay_days": self.stay_days,
            "connection_minutes": int(self.connection.total_seconds() // 60),
            "legs": [leg_dict(leg) for leg in self.legs],
        }
