"""Plain data types shared by the fetcher, the combiner and the report."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any

from .airports import city_key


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
        return (self._out.depart.date() - self._in.arrive.date()).days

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
