"""Functions that make fake Google payloads and itineraries for the tests."""

from __future__ import annotations

import json
from datetime import datetime

from bermuda.models import Itinerary, Segment


def raw_segment(origin: str, dest: str, dep: datetime, arr: datetime, carrier: str = "FR", number: str = "1") -> list:
    """Return a segment with the layout of the Google ds:1 payload. Only the indices that Bermuda reads have values."""
    seg: list = [None] * 30
    seg[3], seg[4] = origin, f"{origin} Airport"
    seg[5], seg[6] = f"{dest} Airport", dest
    seg[8] = [dep.hour or None, dep.minute] if dep.minute else ([dep.hour] if dep.hour else None)
    seg[10] = [arr.hour or None, arr.minute] if arr.minute else ([arr.hour] if arr.hour else None)
    seg[11] = int((arr - dep).total_seconds() // 60)
    seg[20] = [dep.year, dep.month, dep.day]
    seg[21] = [arr.year, arr.month, arr.day]
    seg[22] = [carrier, number, None, {"FR": "Ryanair", "U2": "easyJet", "LH": "Lufthansa"}.get(carrier, carrier)]
    return seg


def raw_item(segments: list[list], price: int | None, carrier: str = "FR") -> list:
    flight = [carrier, ["Ryanair"], segments]
    return [flight, [[None, price]] if price is not None else []]


def payload(best: list[list] | None = None, other: list[list] | None = None) -> list:
    return [None, None, [best] if best else None, [other] if other else None, None, None, None, None]


def html_for(data: list | str, error: bool = False) -> str:
    body = data if isinstance(data, str) else json.dumps(data)
    tail = "errorHasStatus: true," if error else " sideChannel: {}"
    return (
        "<html><head></head><body>"
        f"<script class=\"ds:1\" nonce=\"x\">AF_initDataCallback({{key: 'ds:1', hash: '1', data:{body},{tail}}});</script>"
        "</body></html>"
    )


def leg(origin: str, dest: str, dep: str, arr: str, price: int | None = 50, flight: str = "FR 1") -> Itinerary:
    """Return a nonstop itinerary. ``dep`` and ``arr`` have the format ``"2026-12-19 08:15"``."""
    return Itinerary(
        segments=(Segment(origin, dest, datetime.fromisoformat(dep), datetime.fromisoformat(arr), flight, "Ryanair"),),
        price=price,
        airline="Ryanair",
        link=f"https://example.test/{origin}{dest}{dep}",
    )


def connection(origin: str, via: str, dest: str, times: tuple[str, str, str, str], price: int = 200) -> Itinerary:
    """Return a one-ticket itinerary with one stop."""
    d1, a1, d2, a2 = (datetime.fromisoformat(t) for t in times)
    return Itinerary(
        segments=(
            Segment(origin, via, d1, a1, "LH 1", "Lufthansa"),
            Segment(via, dest, d2, a2, "LH 2", "Lufthansa"),
        ),
        price=price,
        airline="Lufthansa",
        link="https://example.test/conn",
    )
