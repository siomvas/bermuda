"""Links to the websites of the airlines, for one ticket.

Bermuda reads the prices from Google Flights, but you book on the website of the airline. For each ticket,
Bermuda makes a link to the airline that sells the ticket. For some airlines, the link opens the search of the
airline with the route, the date and the number of adults. For the other airlines, the link opens the booking page,
and you enter the search there. For an airline that is not in the table, Bermuda makes no link.

The search links were examined on the website of each airline in November 2026. Airlines change their websites.
If a search link stops working, remove its ``search`` pattern. Then the link opens the booking page.

What the examination showed:

* Ryanair, Wizz Air, British Airways, KLM, Norwegian and Pegasus: the link opens the flights for the route and date.
* Air France and Eurowings: the link fills in the search form. On the first visit, Air France and KLM show the
  form first, after the cookie question.
* easyJet, Vueling, the Lufthansa group (Lufthansa, Austrian, SWISS, Brussels Airlines), SAS: the search is not in
  the address, or a security check stops the link. These links open the booking page.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from .models import Itinerary

MAX_ADULTS = 9  # The websites of the airlines accept a maximum of 9 passengers in one booking.
_AIRPORT = re.compile(r"[A-Z]{3}")


@dataclass(frozen=True)
class Airline:
    """One airline. ``search`` is a pattern for ``str.format``, or None if Bermuda has no search link.

    The pattern can use ``{origin}`` and ``{destination}`` (airport codes), ``{adults}``, and ``{day}``,
    the date of the flight (a ``datetime.date``), for example ``{day:%Y-%m-%d}`` or ``{day.day}``.
    """

    name: str
    home: str  # The booking page.
    search: str | None = None


@dataclass(frozen=True)
class AirlineLink:
    """A link to the website of the airline that sells one ticket."""

    code: str  # The airline code in the table, for example "FR".
    airline: str
    url: str
    search: bool  # True: the link opens the search for the route and the date. False: it opens the booking page.

    def to_dict(self) -> dict[str, Any]:
        return {"airline": self.airline, "url": self.url, "search": self.search}


_KLM_AF = (
    "/search/offers?pax={adults}:0:0:0:0:0:0:0&cabinClass=ECONOMY&activeConnection=0"
    "&connections={origin}:A:{day:%Y%m%d}%3E{destination}:A&bookingFlow=LEISURE"
)

AIRLINES: dict[str, Airline] = {
    "FR": Airline(
        "Ryanair",
        "https://www.ryanair.com/gb/en",
        "https://www.ryanair.com/gb/en/trip/flights/select?adults={adults}&teens=0&children=0&infants=0"
        "&dateOut={day:%Y-%m-%d}&dateIn=&isConnectedFlight=false&discount=0&promoCode=&isReturn=false"
        "&originIata={origin}&destinationIata={destination}&tpAdults={adults}&tpTeens=0&tpChildren=0&tpInfants=0"
        "&tpStartDate={day:%Y-%m-%d}&tpEndDate=&tpDiscount=0&tpPromoCode=&tpOriginIata={origin}"
        "&tpDestinationIata={destination}",
    ),
    "W6": Airline(
        "Wizz Air",
        "https://wizzair.com/en-gb",
        "https://wizzair.com/en-gb/booking/select-flight/{origin}/{destination}/{day:%Y-%m-%d}/null/{adults}/0/0/null",
    ),
    "BA": Airline(
        "British Airways",
        "https://www.britishairways.com/",
        "https://www.britishairways.com/travel/book/public/en_gb/flightList?onds={origin}-{destination}_{day:%Y-%m-%d}"
        "&ad={adults}&yad=0&ch=0&inf=0&cabin=M&flex=LOWEST",
    ),
    "KL": Airline("KLM", "https://www.klm.com/", "https://www.klm.com" + _KLM_AF),
    "AF": Airline("Air France", "https://wwws.airfrance.co.uk/", "https://wwws.airfrance.co.uk" + _KLM_AF),
    "D8": Airline(
        "Norwegian",
        "https://www.norwegian.com/uk/",
        "https://www.norwegian.com/uk/ipc/availability/avaday?D_City={origin}&A_City={destination}&TripType=1"
        "&D_Day={day.day}&D_Month={day:%Y%m}&IncludeTransit=true&AdultCount={adults}&ChildCount=0&InfantCount=0",
    ),
    "EW": Airline(
        "Eurowings",
        "https://www.eurowings.com/en.html",
        "https://www.eurowings.com/en/booking/flights/flight-search.html?origin={origin}&destination={destination}"
        "&fromdate={day:%Y-%m-%d}&isOneWay=true&adults={adults}&childs=0&infants=0",
    ),
    "PC": Airline(
        "Pegasus",
        "https://www.flypgs.com/en",
        "https://web.flypgs.com/booking?language=en&adultCount={adults}&departurePort={origin}"
        "&arrivalPort={destination}&currency=EUR&dateOption=1&departureDate={day:%Y-%m-%d}",
    ),
    # Only the booking page: the search is not in the address, a security check stops the link, or Bermuda
    # did not examine a search link.
    "U2": Airline("easyJet", "https://www.easyjet.com/en/"),
    "VY": Airline("Vueling", "https://www.vueling.com/en"),
    "V7": Airline("Volotea", "https://www.volotea.com/en/"),
    "HV": Airline("Transavia", "https://www.transavia.com/"),
    "LS": Airline("Jet2", "https://www.jet2.com/"),
    "A3": Airline("Aegean", "https://en.aegeanair.com/"),
    "GQ": Airline("SKY express", "https://www.skyexpress.gr/en"),
    "LH": Airline("Lufthansa", "https://www.lufthansa.com/gb/en/homepage"),
    "OS": Airline("Austrian", "https://www.austrian.com/"),
    "LX": Airline("SWISS", "https://www.swiss.com/"),
    "SN": Airline("Brussels Airlines", "https://www.brusselsairlines.com/"),
    "EN": Airline("Air Dolomiti", "https://www.airdolomiti.eu/"),
    "AZ": Airline("ITA Airways", "https://www.ita-airways.com/"),
    "TK": Airline("Turkish Airlines", "https://www.turkishairlines.com/"),
    "SK": Airline("SAS", "https://www.flysas.com/en"),
    "KM": Airline("KM Malta Airlines", "https://kmmaltairlines.com/"),
    "DE": Airline("Condor", "https://www.condor.com/"),
    "QS": Airline("Smartwings", "https://www.smartwings.com/"),
    "BY": Airline("TUI", "https://www.tui.co.uk/"),
    "A2": Airline("AnimaWings", "https://www.animawings.com/en"),
    "IB": Airline("Iberia", "https://www.iberia.com/"),
    "I2": Airline("Iberia Express", "https://www.iberiaexpress.com/en"),
    "UX": Airline("Air Europa", "https://www.aireuropa.com/gb/en/home"),
    "TP": Airline("TAP Air Portugal", "https://www.flytap.com/en-gb"),
    "LO": Airline("LOT", "https://www.lot.com/gb/en"),
    "JU": Airline("Air Serbia", "https://www.airserbia.com/"),
    "OU": Airline("Croatia Airlines", "https://www.croatiaairlines.com/"),
    "BT": Airline("airBaltic", "https://www.airbaltic.com/en"),
    "AY": Airline("Finnair", "https://www.finnair.com/"),
    "EI": Airline("Aer Lingus", "https://www.aerlingus.com/"),
    "LG": Airline("Luxair", "https://www.luxair.lu/en"),
    "XQ": Airline("SunExpress", "https://www.sunexpress.com/"),
    "WK": Airline("Edelweiss", "https://www.flyedelweiss.com/"),
    "FB": Airline("Bulgaria Air", "https://www.air-bulgaria.com/"),
    "RO": Airline("TAROM", "https://www.tarom.ro/en"),
    "FI": Airline("Icelandair", "https://www.icelandair.com/"),
    "QR": Airline("Qatar Airways", "https://www.qatarairways.com/"),
    "EK": Airline("Emirates", "https://www.emirates.com/"),
    "EY": Airline("Etihad", "https://www.etihad.com/"),
    "TG": Airline("THAI", "https://www.thaiairways.com/"),
    "BR": Airline("EVA Air", "https://www.evaair.com/"),
}

SOLD_BY: dict[str, str] = {
    "RK": "FR",  # Ryanair UK
    "AL": "FR",  # Malta Air
    "RR": "FR",  # Buzz
    "EC": "U2",  # easyJet Europe
    "DS": "U2",  # easyJet Switzerland
    "W4": "W6",  # Wizz Air Malta
    "W9": "W6",  # Wizz Air UK
    "TO": "HV",  # Transavia France
    "DY": "D8",  # Norwegian Air Shuttle
    "DI": "D8",  # Norwegian Air UK
    "CJ": "BA",  # BA CityFlyer
    "VL": "LH",  # Lufthansa City Airlines
    "CL": "LH",  # Lufthansa CityLine
    "4Y": "LH",  # Discover Airlines
    "4U": "EW",  # Germanwings
    "OA": "A3",  # Olympic Air
}
"""The airlines that sell their tickets on the website of a different airline of the same group."""


def carrier(flight: str) -> str:
    """Return the airline code of a flight number: "FR 730" -> "FR"."""
    return flight.split(" ", 1)[0].strip().upper()


def airline_for(code: str) -> tuple[str, Airline] | None:
    """Return the code in the table and the airline for an airline code, or None if Bermuda does not know it."""
    code = code.strip().upper()
    code = SOLD_BY.get(code, code)
    airline = AIRLINES.get(code)
    return (code, airline) if airline else None


def airline_link(code: str, origin: str, destination: str, day: date, adults: int = 1) -> AirlineLink | None:
    """Return the link to the website of an airline for one route and date. None: the airline is not in the table.

    If the airline has no search pattern, or an airport code is not 3 letters, the link opens the booking page.
    Raises ValueError if ``adults`` is not 1 to 9.
    """
    if not 1 <= adults <= MAX_ADULTS:
        raise ValueError(f"adults must be 1 to {MAX_ADULTS}, not {adults}")
    found = airline_for(code)
    if found is None:
        return None
    code, airline = found
    origin, destination = origin.strip().upper(), destination.strip().upper()
    if airline.search is None or not (_AIRPORT.fullmatch(origin) and _AIRPORT.fullmatch(destination)):
        return AirlineLink(code, airline.name, airline.home, search=False)
    url = airline.search.format(origin=origin, destination=destination, day=day, adults=adults)
    return AirlineLink(code, airline.name, url, search=True)


def ticket_link(itin: Itinerary, adults: int = 1) -> AirlineLink | None:
    """Return the link to the airline that sells one ticket, for the full route and the date of the first takeoff.

    A ticket with a connection is usually sold by the airline of the first flight. If Bermuda does not know that
    airline, it uses the next airline of the ticket that it knows. None: Bermuda knows no airline of the ticket.
    """
    for seg in itin.segments:
        link = airline_link(carrier(seg.flight), itin.origin, itin.destination, itin.depart.date(), adults)
        if link is not None:
            return link
    return None
