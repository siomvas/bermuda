"""Share one trip: a text for a message or an email, and a calendar file.

One person often searches, and a different person books or travels. The GUI gives the trip that it shows in two
forms. The page sends the positions of the two options in the lists of the result, thus the server uses the same
options as the page (see ``/api/job/<id>/trip.txt`` and ``trip.ics`` in the module gui).

* ``trip_text``: plain text for WhatsApp, Messages or an email. For each direction: each flight with its date, the
  local times, the airports, the flight number, the airline and the price; the stay at the hub; and for two tickets,
  the self-transfer. Then the links to book the tickets.
* ``trip_ics``: a calendar file (iCalendar, RFC 5545) with one event for each flight, and one event for each stay
  with nights at a hub.

Time zones in the calendar file. Google Flights gives local times without a time zone. Each event has the local
times with the IANA time zone of the airport (``DTSTART;TZID=Europe/London:20261220T223500``). The module timezones
finds the zone of each airport from a small table. As RFC 5545 requires, the file has a VTIMEZONE component for each
zone. Bermuda makes it from the rules in ``zoneinfo``: the UTC offset at the start of the trip, and each change of
the offset during the trip. Thus a calendar shows each flight at the correct time in all time zones, and an alarm
rings at the correct time. If Bermuda does not know the zone of an airport, the event of that flight uses "floating"
times: the calendar shows the times of the ticket in all time zones. The description of the event says this.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from . import __version__
from .airlines import ticket_link
from .airports import CITY_GROUPS, METRO_CODES, city_key, city_name
from .models import Itinerary, Option, Segment, hub_day
from .report import hhmm, money
from .timezones import airport_zone

DAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
LOCAL_TIMES = "All times are local times at the airports."
LINE_LIMIT = 75  # RFC 5545, 3.1: the maximum length of a line in octets, without the line break.


@dataclass(frozen=True)
class Trip:
    """The trip to share: the outbound option and, for a round trip, the return option.

    ``outbound_only``: the search had return dates, but there is no return option (for example, the return search
    stopped). Then the text says that the return is not in it.
    """

    out: Option
    back: Option | None
    currency: str
    adults: int = 1
    outbound_only: bool = False
    passengers: str = ""  # For example "2 adults and 1 child". Empty: the number of adults.

    @property
    def travellers(self) -> str:
        return self.passengers or _plural(self.adults, "adult")

    def directions(self) -> list[tuple[str, Option]]:
        return [("Out", self.out)] + ([("Back", self.back)] if self.back else [])

    @property
    def price(self) -> int:
        return self.out.price + (self.back.price if self.back else 0)


# --------------------------------------------------------------------------- words


def day(d: date) -> str:
    """Return a date as the page shows it: "Sun 20 Dec". The words do not change with the locale."""
    return f"{DAYS[d.weekday()]} {d.day} {MONTHS[d.month - 1]}"


def clock(t: datetime) -> str:
    return f"{t:%H:%M}"


def _city(code: str) -> str:
    """Return the city of an airport for the first line of the text: "London" for STN, "Milan" for BGY."""
    from .places import metro_names  # The module places imports the module airports.

    for metro, group in METRO_CODES.items():
        if code in group:
            return metro_names().get(metro, metro)
    key = city_key(code)
    return key if key in CITY_GROUPS else city_name(code)


def _place(code: str) -> str:
    """Return the name of the hub city, as the page shows it: "Milan" for BGY, "Vienna" for VIE."""
    key = city_key(code)
    return key if key in CITY_GROUPS else city_name(key)


def airport(code: str) -> str:
    """Return "STN London Stansted", or only the code if Bermuda has no name."""
    name = city_name(code)
    return f"{code} {name}" if name and name != code else code


def airport_label(code: str) -> str:
    """Return "London Stansted (STN)", or only the code if Bermuda has no name."""
    name = city_name(code)
    return f"{name} ({code})" if name and name != code else code


def _plural(n: int, word: str) -> str:
    return f"{n} {word}{'' if n == 1 else 's'}"


def _flights(option: Option) -> list[tuple[Segment, int]]:
    """Return each flight of a direction with the index of its ticket."""
    return [(seg, k) for k, leg in enumerate(option.legs) for seg in leg.segments]


def _nights(a: Segment, b: Segment) -> int:
    """Return the nights between two flights, with the rule of the stay at the hub (see ``models.hub_day``)."""
    return (b.depart.date() - hub_day(a.arrive)).days


def _stay(a: Segment, b: Segment) -> str:
    """Return "1 night in Milan, 13h40 between the flights" or "2h50 in Rome"."""
    nights, gap = _nights(a, b), hhmm(b.depart - a.arrive)
    if nights > 0:
        return f"{_plural(nights, 'night')} in {_place(a.destination)}, {gap} between the flights"
    return f"{gap} in {_place(a.destination)}"


def _transfer(a: Segment, b: Segment, self_transfer: bool) -> str:
    """Return the note about the tickets at a stop, and the change of airport."""
    if self_transfer:
        note = (
            f"Two tickets (self-transfer): in {_place(a.destination)}, you collect your bags and check in again. "
            "If you miss the connection, the airline does not help you."
        )
    else:
        note = "One ticket for the two flights."
    if a.destination != b.origin:
        note += f" You change airport: {a.destination} to {b.origin}."
    return note


def _link(leg: Itinerary, adults: int) -> tuple[str, str]:
    """Return the name of the website and the link to book a ticket: the airline, else Google Flights."""
    airline = ticket_link(leg, adults)
    return (airline.airline, airline.url) if airline else ("Google Flights", leg.link)


def _airport_notes(trip: Trip) -> list[str]:
    """Return the notes about a return that uses a different airport, as the page shows them."""
    if trip.back is None:
        return []
    out, back = trip.out, trip.back
    notes = []
    if out.end != back.start:
        notes.append(f"you land at {airport_label(out.end)}, and the return leaves from {airport_label(back.start)}.")
    if out.start != back.end:
        notes.append(f"you leave from {airport_label(out.start)}, and the return lands at {airport_label(back.end)}.")
    if not notes:
        return []
    text = " Also, ".join(notes)
    return [f"Different airports. {text[0].upper()}{text[1:]}"]


# --------------------------------------------------------------------------- text


def trip_text(trip: Trip) -> str:
    """Return the trip as plain text, for a message or an email. The lines are short for a phone."""
    out, back = trip.out, trip.back
    route = f"{_city(out.start)} to {_city(out.end)}"
    if back:
        lines = [f"Round trip: {route}", f"Out {day(out.travel_date)}, back {day(back.travel_date)}"]
    elif trip.outbound_only:
        lines = [f"Outbound trip: {route}", f"{day(out.travel_date)}. This text has no return trip."]
    else:
        lines = [f"One way: {route}", day(out.travel_date)]
    lines.append(f"Total: {money(trip.price, trip.currency)} for {trip.travellers} ({trip.currency})")
    for label, option in trip.directions():
        lines += ["", f"{label.upper()}: {money(option.price, trip.currency)}, {_plural(len(option.legs), 'ticket')}"]
        flights = _flights(option)
        for k, (seg, ticket) in enumerate(flights):
            leg = option.legs[ticket]
            price = f", {money(leg.price, trip.currency)}" if len(option.legs) > 1 and leg.price is not None else ""
            landing = "" if seg.arrive.date() == seg.depart.date() else f" ({day(seg.arrive.date())})"
            lines += [
                "",
                f"{day(seg.depart.date())}, {seg.flight} {seg.airline}{price}",
                f"{clock(seg.depart)} {airport(seg.origin)}",
                f"{clock(seg.arrive)} {airport(seg.destination)}{landing}",
            ]
            if k + 1 < len(flights):
                after, next_ticket = flights[k + 1]
                lines += ["", f"{_stay(seg, after)}.", _transfer(seg, after, next_ticket != ticket)]
    lines += ["", LOCAL_TIMES, *_airport_notes(trip), "", "Book the tickets:"]
    for _, option in trip.directions():
        for leg in option.legs:
            site, url = _link(leg, trip.adults)
            lines.append(f"{leg.flights} ({site}): {url}")
    lines += ["", "Prices from Google Flights, found with Bermuda. The prices can change before you book."]
    return "\n".join(lines) + "\n"


# --------------------------------------------------------------------------- calendar file (RFC 5545)


def escape(text: str) -> str:
    """Escape a TEXT value (RFC 5545, 3.3.11): the backslash, the semicolon, the comma and the line breaks."""
    text = text.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,")
    return text.replace("\r\n", "\\n").replace("\r", "\\n").replace("\n", "\\n")


def fold(line: str) -> str:
    """Fold a content line at 75 octets (RFC 5545, 3.1). A continuation line starts with one space.

    The limit counts the octets of UTF-8, thus a character with more than one octet does not break.
    """
    parts: list[str] = []
    current, size, room = [], 0, LINE_LIMIT
    for char in line:
        n = len(char.encode("utf-8"))
        if size + n > room:
            parts.append("".join(current))
            current, size, room = [], 0, LINE_LIMIT - 1  # The space at the start of the next line is one octet.
        current.append(char)
        size += n
    parts.append("".join(current))
    return "\r\n ".join(parts)


def _stamp(t: datetime) -> str:
    return f"{t:%Y%m%dT%H%M%S}"


def _utc_offset(delta: timedelta) -> str:
    """Return a UTC offset for TZOFFSETFROM and TZOFFSETTO: "+0100", "-0330" or "+053000" with seconds."""
    seconds = int(delta.total_seconds())
    sign = "-" if seconds < 0 else "+"
    hours, rest = divmod(abs(seconds), 3600)
    minutes, secs = divmod(rest, 60)
    return f"{sign}{hours:02d}{minutes:02d}" + (f"{secs:02d}" if secs else "")


def _offset(zone: ZoneInfo, utc: datetime) -> timedelta:
    return utc.astimezone(zone).utcoffset() or timedelta(0)


def offset_changes(zone: ZoneInfo, start: datetime, end: datetime) -> list[datetime]:
    """Return the UTC times from ``start`` to ``end`` (aware datetimes) at which the UTC offset of the zone changes.

    ``zoneinfo`` does not give the transitions. Thus examine each day, and find the minute of a change by bisection.
    """

    def at(minutes: int) -> datetime:
        return datetime.fromtimestamp(minutes * 60, timezone.utc)

    changes = []
    lo_day, last = int(start.timestamp()) // 60, int(end.timestamp()) // 60
    while lo_day < last:
        hi_day = min(lo_day + 24 * 60, last)
        if _offset(zone, at(lo_day)) != _offset(zone, at(hi_day)):
            lo, hi = lo_day, hi_day  # lo has the old offset, hi has the new offset.
            while hi - lo > 1:
                mid = (lo + hi) // 2
                lo, hi = (mid, hi) if _offset(zone, at(mid)) == _offset(zone, at(lo)) else (lo, mid)
            changes.append(at(hi))
        lo_day = hi_day
    return changes


def _observance(zone: ZoneInfo, onset: datetime, before: timedelta) -> list[str]:
    """Return one STANDARD or DAYLIGHT part: from ``onset`` (UTC), the offset changes from ``before``."""
    local = onset.astimezone(zone)
    after = local.utcoffset() or timedelta(0)
    kind = "DAYLIGHT" if (local.dst() or timedelta(0)) > timedelta(0) else "STANDARD"
    return [
        f"BEGIN:{kind}",
        f"DTSTART:{_stamp((onset + before).replace(tzinfo=None))}",  # The onset in the local time before the change.
        f"TZOFFSETFROM:{_utc_offset(before)}",
        f"TZOFFSETTO:{_utc_offset(after)}",
        f"TZNAME:{escape(local.tzname() or zone.key)}",
        f"END:{kind}",
    ]


def vtimezone(zone: ZoneInfo, start: datetime, end: datetime) -> list[str]:
    """Return the VTIMEZONE component of a zone for the period from ``start`` to ``end`` (aware datetimes).

    The first part gives the offset at the start. Each change of the offset in the period has one more part.
    The parts have no RRULE: the file uses the zone only for the dates of the trip.
    """
    start = start.astimezone(timezone.utc).replace(second=0, microsecond=0)
    lines = ["BEGIN:VTIMEZONE", f"TZID:{zone.key}", *_observance(zone, start, _offset(zone, start))]
    for change in offset_changes(zone, start, end):
        lines += _observance(zone, change, _offset(zone, change - timedelta(minutes=1)))
    return [*lines, "END:VTIMEZONE"]


@dataclass(frozen=True)
class _Event:
    uid: str
    start: datetime  # Local time, without tzinfo.
    end: datetime
    start_zone: ZoneInfo | None
    end_zone: ZoneInfo | None
    summary: str
    location: str
    description: list[str]
    url: str | None = None
    busy: bool = True

    def zoned(self) -> bool:
        """Return True if the event can use the time zones: both zones known, and the end after the start."""
        if self.start_zone is None or self.end_zone is None:
            return False
        return self.end.replace(tzinfo=self.end_zone) > self.start.replace(tzinfo=self.start_zone)

    def instants(self) -> list[datetime]:
        return [t.replace(tzinfo=z) for t, z in ((self.start, self.start_zone), (self.end, self.end_zone)) if z]

    def lines(self, dtstamp: str) -> list[str]:
        description = list(self.description)
        if self.start_zone and self.end_zone and self.zoned():
            when = [
                f"DTSTART;TZID={self.start_zone.key}:{_stamp(self.start)}",
                f"DTEND;TZID={self.end_zone.key}:{_stamp(self.end)}",
            ]
        else:  # Floating times (RFC 5545, 3.3.5, form 1). DTEND only if it is after DTSTART.
            when = [f"DTSTART:{_stamp(self.start)}"] + ([f"DTEND:{_stamp(self.end)}"] if self.end > self.start else [])
            description.append(
                "Bermuda does not know the time zone of an airport of this event. Thus the calendar shows the local "
                "times of the ticket in all time zones."
            )
        return [
            "BEGIN:VEVENT",
            f"UID:{self.uid}",
            f"DTSTAMP:{dtstamp}",
            *when,
            f"SUMMARY:{escape(self.summary)}",
            f"LOCATION:{escape(self.location)}",
            f"DESCRIPTION:{escape(chr(10).join(description))}",
            *([f"URL:{self.url}"] if self.url else []),
            f"TRANSP:{'OPAQUE' if self.busy else 'TRANSPARENT'}",
            "END:VEVENT",
        ]


def _uid(*parts: object) -> str:
    """Return a UID that stays the same for the same flight. Thus a second import changes the event, and adds none."""
    return hashlib.sha1("|".join(map(str, parts)).encode()).hexdigest()[:20] + "@bermuda"


def _stop_note(a: Segment, b: Segment, self_transfer: bool, when: str) -> str:
    return f"{when} this flight: {_stay(a, b)}. {_transfer(a, b, self_transfer)}"


def _events(trip: Trip) -> list[_Event]:
    events = []
    for label, option in trip.directions():
        flights = _flights(option)
        for k, (seg, ticket) in enumerate(flights):
            leg = option.legs[ticket]
            site, url = _link(leg, trip.adults)
            text = [
                f"{label}: {seg.airline} {seg.flight}, {airport_label(seg.origin)} to {airport_label(seg.destination)}.",
                f"Takeoff {day(seg.depart.date())} {clock(seg.depart)}, landing {day(seg.arrive.date())} "
                f"{clock(seg.arrive)}. {LOCAL_TIMES}",
            ]
            if len(option.legs) > 1:
                price = f", {money(leg.price, trip.currency)}" if leg.price is not None else ""
                text.append(f"Ticket {ticket + 1} of {len(option.legs)}{price}.")
            elif leg.price is not None:
                text.append(f"One ticket: {money(leg.price, trip.currency)} for {trip.travellers}.")
            if k > 0:
                before, before_ticket = flights[k - 1]
                text.append(_stop_note(before, seg, before_ticket != ticket, "Before"))
            if k + 1 < len(flights):
                after, after_ticket = flights[k + 1]
                text.append(_stop_note(seg, after, after_ticket != ticket, "After"))
            text.append(f"Book ({site}): {url}")
            events.append(
                _Event(
                    uid=_uid(seg.flight, seg.origin, seg.depart.isoformat()),
                    start=seg.depart,
                    end=seg.arrive,
                    start_zone=airport_zone(seg.origin),
                    end_zone=airport_zone(seg.destination),
                    summary=f"{seg.flight} {seg.origin} → {seg.destination}",
                    location=airport_label(seg.origin),
                    description=text,
                    url=url,
                )
            )
            if k + 1 < len(flights) and (nights := _nights(seg, flights[k + 1][0])) > 0:  # The stay with nights.
                after, after_ticket = flights[k + 1]
                events.append(
                    _Event(
                        uid=_uid(
                            "stay", seg.destination, seg.arrive.isoformat(), after.origin, after.depart.isoformat()
                        ),
                        start=seg.arrive,
                        end=after.depart,
                        start_zone=airport_zone(seg.destination),
                        end_zone=airport_zone(after.origin),
                        summary=f"{_plural(nights, 'night')} in {_place(seg.destination)}",
                        location=_place(seg.destination),
                        description=[
                            f"{hhmm(after.depart - seg.arrive)} between the flights: {seg.flight} lands at "
                            f"{seg.destination} at {clock(seg.arrive)}, and {after.flight} leaves from {after.origin} "
                            f"at {clock(after.depart)} on {day(after.depart.date())}. {LOCAL_TIMES}",
                            _transfer(seg, after, after_ticket != ticket),
                        ],
                        busy=False,  # The stay does not block the calendar: the user is free in the city.
                    )
                )
    return events


def trip_ics(trip: Trip, now: datetime | None = None) -> str:
    """Return the trip as an iCalendar file (RFC 5545): the lines end with CRLF, and long lines are folded."""
    now = now or datetime.now(timezone.utc)
    events = _events(trip)
    instants = [t for e in events if e.zoned() for t in e.instants()]
    zones = {z.key: z for e in events if e.zoned() for z in (e.start_zone, e.end_zone) if z is not None}
    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        f"PRODID:-//Bermuda//Bermuda {__version__}//EN",
        "CALSCALE:GREGORIAN",
        "METHOD:PUBLISH",
    ]
    if instants:  # One day of margin before the first takeoff and after the last landing.
        first, last = min(instants) - timedelta(days=1), max(instants) + timedelta(days=1)
        for key in sorted(zones):
            lines += vtimezone(zones[key], first, last)
    dtstamp = f"{now.astimezone(timezone.utc):%Y%m%dT%H%M%SZ}"
    for event in events:
        lines += event.lines(dtstamp)
    lines.append("END:VCALENDAR")
    return "".join(fold(line) + "\r\n" for line in lines)


def file_name(trip: Trip, extension: str) -> str:
    """Return a file name, for example "bermuda-trip-STN-SKG-2026-12-20.ics"."""
    return f"bermuda-trip-{trip.out.start}-{trip.out.end}-{trip.out.travel_date.isoformat()}.{extension}"
