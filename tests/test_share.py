"""Tests for "Share a trip": the text, the calendar file (RFC 5545) and the time zones of the airports."""

from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo, available_timezones

import pytest

from bermuda.airports import known_airports
from bermuda.models import Itinerary, Option, Segment
from bermuda.places import airports
from bermuda.share import Trip, escape, file_name, fold, offset_changes, trip_ics, trip_text, vtimezone
from bermuda.timezones import AIRPORT_ZONES, COUNTRY_ZONES, airport_zone, zone_name

NOW = datetime(2026, 11, 28, 12, tzinfo=timezone.utc)
needs_tzdata = pytest.mark.skipif(not available_timezones(), reason="no time-zone data")


def seg(o, d, dep, arr, flight="FR 1", airline="Ryanair"):
    return Segment(o, d, datetime.fromisoformat(dep), datetime.fromisoformat(arr), flight, airline)


def ticket(*segments, price=50):
    return Itinerary(tuple(segments), price, segments[0].airline, "https://www.google.com/travel/flights?x=1")


OUT = Option(
    "outbound",
    (
        ticket(seg("STN", "BGY", "2026-12-20 22:35", "2026-12-21 01:30", "FR 2289"), price=14),
        ticket(seg("MXP", "SKG", "2026-12-22 15:10", "2026-12-22 18:20", "U2 6418", "easyJet"), price=82),
    ),
)
BACK = Option(
    "return",
    (
        ticket(
            seg("SKG", "FCO", "2027-01-10 06:15", "2027-01-10 07:05", "AZ 715", "ITA Airways"),
            seg("FCO", "LHR", "2027-01-10 09:55", "2027-01-10 11:35", "AZ 204", "ITA Airways"),
            price=140,
        ),
    ),
)
TRIP = Trip(OUT, BACK, "GBP", 2)


def test_text_has_the_flights_the_stay_the_tickets_and_the_links():
    text = trip_text(TRIP)
    assert text.startswith("Round trip: London to Thessaloniki\nOut Sun 20 Dec, back Sun 10 Jan\n")
    assert "Total: £236 for 2 adults (GBP)" in text
    assert "Sun 20 Dec, FR 2289 Ryanair, £14\n22:35 STN London Stansted\n01:30 BGY Milan Bergamo (Mon 21 Dec)" in text
    assert "2 nights in Milan, 37h40 between the flights." in text
    assert "you collect your bags and check in again" in text and "You change airport: BGY to MXP." in text
    assert "2h50 in Rome.\nOne ticket for the two flights." in text
    assert (
        "Different airports. You leave from London Stansted (STN), and the return lands at London Heathrow (LHR)."
        in text
    )
    assert "FR 2289 (Ryanair): https://www.ryanair.com/" in text and "adults=2" in text
    assert "AZ 715 + AZ 204 (ITA Airways): https://" in text
    one_way = trip_text(Trip(OUT, None, "EUR"))
    assert one_way.startswith("One way: London to Thessaloniki\nSun 20 Dec\nTotal: €96 for 1 adult (EUR)")
    assert "BACK" not in one_way
    assert trip_text(Trip(OUT, None, "GBP", outbound_only=True)).startswith("Outbound trip:")


def test_escape_and_fold_follow_rfc_5545():
    assert escape("a,b;c\\d\ne") == "a\\,b\\;c\\\\d\\ne"
    line = "DESCRIPTION:" + "é→" * 40
    folded = fold(line)
    parts = folded.split("\r\n")
    assert all(len(p.encode()) <= 75 for p in parts) and all(p.startswith(" ") for p in parts[1:])
    assert "".join(p[1:] if i else p for i, p in enumerate(parts)) == line  # Unfold gives the same line.
    assert fold("SHORT:x") == "SHORT:x"


@needs_tzdata
def test_calendar_file_has_one_event_for_each_flight_and_stay_with_time_zones():
    ics = trip_ics(TRIP, now=NOW)
    assert ics.startswith("BEGIN:VCALENDAR\r\nVERSION:2.0\r\n") and ics.endswith("END:VCALENDAR\r\n")
    lines = ics.split("\r\n")
    assert all(len(x.encode()) <= 75 for x in lines)
    assert "\n" not in ics.replace("\r\n", "")
    assert ics.count("BEGIN:VEVENT") == 5  # 4 flights and the 2 nights in Milan.
    assert "DTSTART;TZID=Europe/London:20261220T223500" in lines
    assert "DTEND;TZID=Europe/Rome:20261221T013000" in lines
    assert "DTSTART;TZID=Europe/Athens:20270110T061500" in lines
    assert "SUMMARY:FR 2289 STN → BGY" in lines and "SUMMARY:2 nights in Milan" in lines
    assert "TRANSP:TRANSPARENT" in lines and "DTSTAMP:20261128T120000Z" in lines
    for zone in ("Europe/London", "Europe/Rome", "Europe/Athens"):  # A VTIMEZONE for each TZID.
        assert f"TZID:{zone}" in lines
    assert file_name(TRIP, "ics") == "bermuda-trip-STN-SKG-2026-12-20.ics"
    assert trip_ics(TRIP, now=NOW) == ics  # The same trip gives the same UIDs.


@needs_tzdata
def test_vtimezone_has_the_change_to_summer_time():
    london = ZoneInfo("Europe/London")
    start, end = datetime(2027, 3, 20, tzinfo=timezone.utc), datetime(2027, 4, 2, tzinfo=timezone.utc)
    assert offset_changes(london, start, end) == [datetime(2027, 3, 28, 1, tzinfo=timezone.utc)]
    lines = vtimezone(london, start, end)
    assert lines[:2] == ["BEGIN:VTIMEZONE", "TZID:Europe/London"]
    assert lines.index("BEGIN:DAYLIGHT") > lines.index("BEGIN:STANDARD")
    daylight = lines[lines.index("BEGIN:DAYLIGHT") :]
    assert daylight[1:5] == ["DTSTART:20270328T010000", "TZOFFSETFROM:+0000", "TZOFFSETTO:+0100", "TZNAME:BST"]


def test_unknown_time_zone_gives_floating_times():
    option = Option("outbound", (ticket(seg("STN", "BZN", "2026-12-20 10:00", "2026-12-20 14:00")),))
    ics = trip_ics(Trip(option, None, "GBP"), now=NOW)
    assert zone_name("BZN") is None
    assert "DTSTART:20261220T100000" in ics and "DTEND:20261220T140000" in ics and "TZID" not in ics
    assert "Bermuda does not know the time zone" in ics.replace("\r\n ", "")


@needs_tzdata
def test_time_zone_table():
    assert zone_name("MAD") == "Europe/Madrid" and zone_name("LPA") == "Atlantic/Canary"
    assert zone_name("LIS") == "Europe/Lisbon" and zone_name("PDL") == "Atlantic/Azores"
    assert zone_name("FNC") == "Atlantic/Madeira" and zone_name("JFK") == "America/New_York"
    assert zone_name("SKG") == "Europe/Athens" and airport_zone("BGY") == ZoneInfo("Europe/Rome")
    names = available_timezones()
    assert set(COUNTRY_ZONES.values()) | set(AIRPORT_ZONES.values()) <= names
    assert set(AIRPORT_ZONES) <= set(airports())
    assert all(zone_name(code) for code in known_airports())  # All hubs and known airports have a zone.
    zone_tab = Path("/usr/share/zoneinfo/zone.tab")
    if zone_tab.exists():  # Each zone is a zone of the country of the airport.
        country = {}
        for row in zone_tab.read_text().splitlines():
            if not row.startswith("#"):
                cc, _, tz = row.split("\t")[:3]
                country[tz] = cc
        for code, tz in AIRPORT_ZONES.items():
            assert country.get(tz, airports()[code].country) == airports()[code].country, code
