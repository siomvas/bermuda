"""The links to the websites of the airlines (bermuda.airlines)."""

import csv
import io
import json
import string
from dataclasses import replace
from datetime import date
from urllib.parse import parse_qs, urlsplit

import pytest
from golden import on, sample_outcome

from bermuda.airlines import AIRLINES, MAX_ADULTS, SOLD_BY, airline_link, carrier, ticket_link
from bermuda.gui import serialize
from bermuda.models import Option
from bermuda.report import CSV_FIELDS, json_document, write_csv
from helpers import connection, leg

DAY = date(2026, 12, 8)


def query(url: str) -> dict[str, str]:
    return {k: v[0] for k, v in parse_qs(urlsplit(url).query, keep_blank_values=True).items()}


def test_ryanair_link_has_the_route_the_date_and_the_adults():
    link = airline_link("FR", "STN", "VIE", DAY, adults=3)
    assert (link.code, link.airline, link.search) == ("FR", "Ryanair", True)
    q = query(link.url)
    assert link.url.startswith("https://www.ryanair.com/gb/en/trip/flights/select?")
    assert (q["originIata"], q["destinationIata"], q["dateOut"], q["adults"]) == ("STN", "VIE", "2026-12-08", "3")
    assert (q["tpOriginIata"], q["tpDestinationIata"], q["tpStartDate"], q["tpAdults"]) == (
        "STN",
        "VIE",
        "2026-12-08",
        "3",
    )
    assert q["isReturn"] == "false" and q["dateIn"] == ""


@pytest.mark.parametrize(
    ("code", "expected"),
    [
        ("W6", "https://wizzair.com/en-gb/booking/select-flight/LTN/BUD/2026-12-08/null/2/0/0/null"),
        ("BA", "onds=LTN-BUD_2026-12-08&ad=2&"),
        ("KL", "pax=2:0:0:0:0:0:0:0&cabinClass=ECONOMY&activeConnection=0&connections=LTN:A:20261208%3EBUD:A&"),
        ("AF", "https://wwws.airfrance.co.uk/search/offers?pax=2:0:0:0:0:0:0:0&"),
        ("D8", "D_City=LTN&A_City=BUD&TripType=1&D_Day=8&D_Month=202612&IncludeTransit=true&AdultCount=2&"),
        ("EW", "origin=LTN&destination=BUD&fromdate=2026-12-08&isOneWay=true&adults=2&"),
        ("PC", "adultCount=2&departurePort=LTN&arrivalPort=BUD&currency=EUR&dateOption=1&departureDate=2026-12-08"),
    ],
)
def test_date_formats_of_each_search_link(code, expected):
    """Each airline has its own date format: 2026-12-08, 20261208, or the day 8 and the month 202612."""
    link = airline_link(code, "LTN", "BUD", DAY, adults=2)
    assert link.search and expected in link.url


def test_day_and_month_with_one_or_two_digits():
    q = query(airline_link("D8", "LGW", "ARN", date(2027, 1, 18)).url)
    assert (q["D_Day"], q["D_Month"]) == ("18", "202701")
    assert query(airline_link("FR", "STN", "VIE", date(2027, 1, 2)).url)["dateOut"] == "2027-01-02"


def test_airport_codes_are_upper_case_and_three_letters():
    assert airline_link("FR", " stn", "vie ", DAY).url == airline_link("FR", "STN", "VIE", DAY).url
    for bad in ("LONDON", "ST", "ST1", "", "VIE&x=1"):  # Never put a bad value into the address.
        link = airline_link("FR", bad, "VIE", DAY)
        assert (link.url, link.search) == ("https://www.ryanair.com/gb/en", False)


def test_adults_must_be_1_to_9():
    assert query(airline_link("FR", "STN", "VIE", DAY).url)["adults"] == "1"
    assert query(airline_link("FR", "STN", "VIE", DAY, adults=MAX_ADULTS).url)["adults"] == "9"
    for adults in (0, -1, MAX_ADULTS + 1):
        with pytest.raises(ValueError, match="adults"):
            airline_link("FR", "STN", "VIE", DAY, adults=adults)


def test_unknown_airline_has_no_link():
    assert airline_link("ZZ", "STN", "VIE", DAY) is None
    assert airline_link("", "STN", "VIE", DAY) is None
    assert ticket_link(on(leg("STN", "VIE", "2026-12-19 08:00", "2026-12-19 11:00"), "ZZ 1", "Nowhere Air")) is None


def test_airline_with_no_search_link_opens_its_booking_page():
    link = airline_link("U2", "LGW", "AMS", DAY)
    assert (link.airline, link.url, link.search) == ("easyJet", "https://www.easyjet.com/en/", False)


def test_airlines_of_a_group_use_the_website_that_sells_their_tickets():
    assert airline_link("rk", "STN", "BER", DAY).airline == "Ryanair"  # Ryanair UK
    assert airline_link("W9", "LTN", "BCN", DAY).url.startswith(
        "https://wizzair.com/en-gb/booking/select-flight/LTN/BCN/"
    )
    assert airline_link("VL", "LHR", "MUC", DAY).airline == "Lufthansa"  # Lufthansa City Airlines
    assert airline_link("TO", "ORY", "SKG", DAY).airline == "Transavia"
    assert all(target in AIRLINES for target in SOLD_BY.values())
    assert not set(SOLD_BY) & set(AIRLINES)


def test_every_pattern_makes_a_complete_https_link():
    for code, airline in AIRLINES.items():
        assert airline.home.startswith("https://"), code
        link = airline_link(code, "AAA", "BBB", DAY, adults=2)
        assert link.url.startswith("https://") and link.search == (airline.search is not None), code
        assert not set("{} ") & set(link.url), code
        if airline.search:
            assert "AAA" in link.url and "BBB" in link.url and "2" in link.url, code
            fields = {f for _, f, _, _ in string.Formatter().parse(airline.search) if f}
            assert {f.split(".")[0] for f in fields} <= {"origin", "destination", "day", "adults"}, code


def test_carrier_of_a_flight_number():
    assert (carrier("FR 730"), carrier("w6 4301"), carrier(""), carrier("LH")) == ("FR", "W6", "", "LH")


def test_one_ticket_connection_uses_the_airline_that_sells_the_ticket():
    """The full route and the date of the first takeoff, on the website of the first airline."""
    itin = connection(
        "LHR", "MUC", "SKG", ("2026-12-19 07:00", "2026-12-19 10:00", "2026-12-19 12:00", "2026-12-19 15:00")
    )
    link = ticket_link(itin, adults=2)
    assert (link.airline, link.search) == ("Lufthansa", False)
    first = replace(itin.segments[0], flight="BA 950", airline="British Airways")
    link = ticket_link(replace(itin, segments=(first, itin.segments[1])), adults=2)
    assert link.airline == "British Airways" and "onds=LHR-SKG_2026-12-19&ad=2&" in link.url


def test_one_ticket_uses_the_next_airline_if_the_first_is_not_known():
    itin = connection(
        "LHR", "MUC", "SKG", ("2026-12-19 07:00", "2026-12-19 10:00", "2026-12-19 12:00", "2026-12-19 15:00")
    )
    first = replace(itin.segments[0], flight="ZZ 1", airline="Nowhere Air")
    link = ticket_link(replace(itin, segments=(first, itin.segments[1])))
    assert link.airline == "Lufthansa"


def test_two_tickets_have_two_airline_links():
    option = Option(
        "outbound",
        (
            on(leg("LGW", "BGY", "2026-12-19 06:00", "2026-12-19 09:10"), "U2 8461", "easyJet"),
            on(leg("MXP", "SKG", "2026-12-19 14:30", "2026-12-19 17:40"), "W6 4301", "Wizz Air"),
        ),
    )
    legs = option.to_dict("GBP", adults=2)["legs"]
    assert [x["airline_link"]["airline"] for x in legs] == ["easyJet", "Wizz Air"]
    assert legs[1]["airline_link"] == {
        "airline": "Wizz Air",
        "url": "https://wizzair.com/en-gb/booking/select-flight/MXP/SKG/2026-12-19/null/2/0/0/null",
        "search": True,
    }
    assert legs[0]["link"].startswith("https://example.test/")  # The Google Flights link stays.


def test_exports_and_gui_have_the_airline_links():
    outcome = sample_outcome(adults=2)
    k, out = next((k, o) for k, o in enumerate(outcome.outbound) if o.segments[0].flight == "FR 730")
    assert [s.flight for s in out.segments] == ["FR 730", "FR 180"]  # 2 tickets: STN -> VIE, VIE -> SKG.

    doc = json_document(outcome.query_summary(), outcome.outbound, outcome.inbound, "GBP")
    first = doc["outbound"][k]["legs"][0]
    assert first["airline_link"]["airline"] == "Ryanair" and query(first["airline_link"]["url"])["adults"] == "2"
    assert query(first["airline_link"]["url"])["originIata"] == "STN"
    cheapest = doc["cheapest_round_trip"]["outbound"]["legs"][0]
    assert (
        cheapest["airline_link"]["url"]
        == airline_link(
            "FR",
            cheapest["segments"][0]["origin"],
            cheapest["segments"][0]["destination"],
            date.fromisoformat(cheapest["segments"][0]["depart"][:10]),
            2,
        ).url
    )

    buf = io.StringIO()
    write_csv(buf, [out], "GBP", adults=2)
    row = next(csv.DictReader(io.StringIO(buf.getvalue())))
    assert {"leg1_airline_link", "leg2_airline_link"} <= set(CSV_FIELDS)
    assert query(row["leg1_airline_link"])["originIata"] == "STN"
    assert query(row["leg2_airline_link"])["originIata"] == "VIE" and query(row["leg2_airline_link"])["adults"] == "2"

    gui = json.loads(json.dumps(serialize(outcome)))
    links = [gui["legs"][i]["airline_link"] for i in gui["outbound"][k]["l"]]
    assert [x["airline"] for x in links] == ["Ryanair", "Ryanair"]
    assert query(links[1]["url"])["dateOut"] == "2026-12-20" and query(links[1]["url"])["adults"] == "2"


def test_csv_with_an_unknown_airline_has_an_empty_link():
    option = Option("outbound", (on(leg("STN", "VIE", "2026-12-19 08:00", "2026-12-19 11:00"), "ZZ 1", "Nowhere"),
                                 leg("VIE", "SKG", "2026-12-20 08:00", "2026-12-20 11:00")))  # fmt: skip
    buf = io.StringIO()
    write_csv(buf, [option], "GBP")
    row = next(csv.DictReader(io.StringIO(buf.getvalue())))
    assert row["leg1_airline_link"] == "" and row["leg2_airline_link"].startswith("https://www.ryanair.com/")
