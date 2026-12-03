"""An MCP server. With it, AI agents (Claude, ChatGPT, Cursor, VS Code and more) can use Bermuda.

``bermuda-mcp`` gives five tools: ``find_airports``, ``estimate_search``, ``start_search``,
``get_search`` and ``cancel_search``. A search takes some minutes. Thus ``start_search`` returns a
search ID immediately, and the agent asks ``get_search`` for the progress and the results.
``estimate_search`` gives the number of requests and the time before a search. It sends no requests.
The searches use the job functions of the GUI (``gui.App``).

The default transport is stdio. ``--http`` serves Streamable HTTP on 127.0.0.1, for tests and tunnels.
Guardrails keep the load on Google low: one search at a time, a maximum number of requests for
each search, a pause after Google limits the request rate, the default interval between
requests, and the page cache. The agent cannot change the interval or ignore the cache.
The search lock (see the module searchlock) also stops a search while the GUI or the CLI on this
computer sends requests to Google.

This module needs the MCP Python SDK (``pip install 'bermuda[mcp]'``). Do not name a module
``mcp.py``, because that name hides the SDK.
"""

import argparse
import logging
import os
import re
import sys
import threading
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Annotated, Any, Literal

try:
    import anyio
    from mcp.server.mcpserver import Context, MCPServer
    from mcp.server.transport_security import TransportSecuritySettings
    from mcp_types import CallToolResult, TextContent, ToolAnnotations
    from pydantic import BaseModel, ConfigDict, Field
except ModuleNotFoundError as exc:  # The base install of Bermuda does not include the SDK.
    raise ModuleNotFoundError(
        "The Bermuda MCP server needs the MCP Python SDK. Install Bermuda with the mcp extra: "
        "pip install 'bermuda[mcp]'",
        name=exc.name,
    ) from exc

from . import __version__
from .airlines import ticket_link
from .airports import CITY_GROUPS, city_name, nearby_distance
from .combine import Pairing, cheapest_by, date_matrix, distinct
from .costs import DISCLAIMER, CostError, CostSettings, cost_warnings, load_costs, rank
from .costs import estimate as estimate_cost
from .estimate import Estimate, estimate_search
from .google import Cancelled, ConsentRequired, RateLimited
from .gui import App, Job
from .models import Itinerary, Option, Segment
from .places import countries, find_places, is_known
from .report import at_hub, different_airports, extra_lines, money, short_day, total_text, value_of
from .searchlock import SearchBusy, set_program
from .service import (
    InvalidSearch,
    Plan,
    SearchParams,
    airport_list_note,
    make_backend,
    resolve,
    same_airports,
)
from .zones import DEFAULT_ZONE, Zone, ZoneData, ZoneError, builtin, caution, get_zone
from .zones import load as load_zones

DEFAULT_MAX_REQUESTS = 500
"""The default limit of requests to Google for each search.

A full search for Christmas (8 outbound days, 9 return days, all London airports) needs approximately 400.
"""
HIGHEST_MAX_REQUESTS = 3000
LOWEST_MAX_REQUESTS = 10
RATE_LIMIT_PAUSE = timedelta(minutes=10)
"""After Google limits the request rate, Bermuda refuses new searches for this time."""
BUSY_WAIT_MINUTES = 2
"""If a different Bermuda program has the search lock, the agent waits this time before it tries again."""
WAIT_DEFAULT = 20  # Seconds that get_search waits for the end of a search.
WAIT_MAX = 50  # Many clients stop a tool call after 60 seconds.
TOP_DEFAULT = 5
FURTHEST_DAYS = 330  # Google Flights shows flights for approximately 11 months.
MAX_DATE_PAIRS = 500

INSTRUCTIONS = """\
Bermuda finds low-cost flights from A to B through a hub airport, for example London → Vienna → Thessaloniki.
The prices come from Google Flights. Bermuda does not book flights.

Use the tools in this sequence:
1. Get the origin, the destination and the travel dates from the user. If the user did not give the dates,
   ask for them. Do not guess the dates. A range of dates (for example, leave on 15–22 Dec and return on
   7–15 Jan) usually finds lower prices than one date.
2. If the user gives the name of a city, an airport or a country, call find_airports to get the code.
   For a city with more than one airport, use the city code (for example, LON for all London airports).
   For "anywhere in Greece", use the country code GR in origin or destination. A country code can
   give many airports, and the search is then large.
3. For a large search (wide date ranges, many airports or a country code), call estimate_search first.
   It sends no requests to Google. Tell the user the time, and ask for smaller ranges if the search is
   more than the request limit. Then call start_search. It returns a search_id immediately. Tell the user
   that the search takes some minutes. Tell the user the notes of the result.
4. Call get_search with the search_id. Each call waits for a maximum of 20 seconds. Call get_search again
   until the status is "done", "failed" or "cancelled". Do not call start_search again for the same trip.
5. When the status is "done", show the options with the lowest price. For each option, give the price,
   the date, the times, the hub, the number of tickets and the links. Each ticket has airline_link (the
   website of the airline that sells the ticket, where the user books it) and google_flights_url. If the
   dates of the user are flexible, also show the lowest price for some pairs of dates (date_pairs).
6. Tell the user these warnings:
   - 2 tickets is a self-transfer. If the first flight is late and the user misses the second flight,
     the airline does not help.
   - The prices come from Google Flights, and they can change. Before the user books, the user must
     make sure that the price is correct on the website of the airline.
   - If a round trip has different_airports true, say it clearly, with the airport_notes. For example:
     "You land at SKG, but the return leaves from ATH."

Search settings (use them only if the user asks, or if the trip needs them):
- Different airports: with more than one airport at one end (LON, SKG,ATH or GR), the return can leave
  from a different destination airport, or land at a different home airport. If the user wants the same
  airport, set same_dest_airport (the destination end) or same_home_airport (the home end) to true.
- Zones: the default zone is schengen (hubs in the Schengen area). For a long trip from Europe to Asia,
  Africa or Oceania, use the zone gulf. A different zone makes the search slower. Tell the user its caution.
- Trip length: if the user wants a number of nights at the destination ("one week in March"), give wide
  date ranges and set min_nights and max_nights (for example 7 and 7). This sends no more requests.
- Nearby airports: "SKG+150" gives SKG and the large and medium airports in 150 km. Use it if the user can
  fly to or from a different airport near the city.
- Passengers and cabin: set children, infants_in_seat, infants_on_lap and cabin if the user gives them. The
  prices are for all passengers. The airline links fill in only the adults: tell the user to add the others.
- Long waits: max_connection_minutes removes the connections on the same day with a longer wait at the hub.
- Total cost: if the user asks to include checked bags, nights at the hub or the value of time, set
  total_cost to true. Bermuda then uses the cost file of the user. The estimated totals are not prices.
  Tell the user the disclaimer, and give the Google price of each option too.

Rules:
- Only one search can run at a time. Each search has a maximum number of requests to Google.
- Only one search on this computer can send requests to Google at a time. The Bermuda GUI and the bermuda
  command also count. If start_search tells you that a different search sends requests, wait, and then
  call start_search again.
- If a tool tells you to wait, do not start a search before that time.
- Each result has a next_step field. It tells you what to do next.
"""

STANDARD_WARNINGS = (
    "2 tickets (self_transfer: true) is a self-transfer with two separate bookings. If the first flight is late "
    "and you miss the second flight, the airline does not help you. Use a long connection, or stay one night at the hub.",
    "1 ticket is usually one booking with a protected connection. Sometimes Google joins airlines that sell "
    "separate tickets. Make sure that the booking page shows one booking.",
    "The prices come from Google Flights at the time of the search, and they can change. Before you book, "
    "make sure that the price is correct on the website of the airline.",
    "Each google_flights_url opens the Google Flights results for one day and route. Find the flight number on that page. "
    "Each airline_link opens the website of the airline that sells the ticket. If its search is false, enter the "
    "route and the date on that website.",
)
ROUND_TRIP_WARNING = "The outbound trip and the return trip are separate bookings. The total of a round trip is the sum of the two prices."
BAG_WARNING = "The prices include only the bags of the lowest fare (usually one small bag). Checked bags cost more."
CABIN_BAG_WARNING = "The prices include one cabin suitcase for each passenger. Checked bags cost more."
DIFFERENT_AIRPORTS_WARNING = (
    "Some round trips use different airports (different_airports: true): the return leaves from a different "
    "airport at the destination, or it lands at a different airport at home. Make sure that this is correct "
    "for you, for example if you leave a car at the airport. If you want the same airports, ask for a new search."
)
LONG_HAUL_WARNING = (
    "The zone {zone} has long flights. With 2 tickets, you usually go through passport control at the hub. "
    "Make sure that you can enter that country."
)


def zone_data() -> ZoneData:
    """Return the zones. If the user zone file is not valid, return only the built-in zones."""
    try:
        return load_zones()
    except ZoneError:
        return builtin()


def _zone(name: str) -> Zone | None:
    try:
        return get_zone(name)
    except ZoneError:
        return None


class ToolProblem(Exception):
    """A problem that the model can correct. The message tells the model what to do next."""


def _error(message: str) -> CallToolResult:
    return CallToolResult(content=[TextContent(type="text", text=message)], is_error=True)


def _clock_time(seconds: float) -> str:
    return datetime.fromtimestamp(seconds).strftime("%H:%M")


def busy_next_step() -> str:
    """Return the next step for the model when a different Bermuda program has the search lock."""
    return (
        "Do not start the search again now. Tell the user that a different Bermuda search on this computer "
        f"(for example, in the Bermuda GUI or in a terminal) sends requests to Google. Wait {BUSY_WAIT_MINUTES} "
        "minutes, and then call start_search again with the same inputs. If the other search continues, wait again. "
        "estimate_search does not need the lock. You can call it now."
    )


# --------------------------------------------------------------------------- guardrails


class RequestBudget:
    """Wrap a search backend. Stop the search when it reaches its limit of requests to Google.

    A page from the cache is not a request, because the fetcher reads the cache before it calls ``search``.
    The wrapper also records a rate limit from Google, and a cookie-consent page.
    """

    def __init__(self, backend: Any, limit: int, on_rate_limit: Callable[[], None] | None = None) -> None:
        self.backend = backend
        self.limit = limit
        self.queries = 0
        self.limit_reached = False
        self.rate_limited = False
        self.consent_required = False
        self.on_rate_limit = on_rate_limit
        self._lock = threading.Lock()

    @property
    def on_wait(self) -> Callable[[str], None] | None:  # run_search sets this to show the pauses.
        return getattr(self.backend, "on_wait", None)

    @on_wait.setter
    def on_wait(self, value: Callable[[str], None] | None) -> None:
        if hasattr(self.backend, "on_wait"):
            self.backend.on_wait = value

    @property
    def requests_made(self) -> int:
        """Return the requests to Google. A query can need more than one request, if Google refuses it."""
        return max(self.queries, getattr(self.backend, "requests_made", 0) or 0)

    def url_for(self, *args: Any, **kwargs: Any) -> str:
        return self.backend.url_for(*args, **kwargs)

    def search(self, *args: Any, **kwargs: Any) -> Any:
        with self._lock:
            allowed = self.queries < self.limit
            if allowed:
                self.queries += 1
            else:
                self.limit_reached = True
        if not allowed:
            self.cancel()  # Wake the other threads. Thus the search stops quickly.
            raise Cancelled()
        try:
            return self.backend.search(*args, **kwargs)
        except RateLimited:
            self.rate_limited = True
            if self.on_rate_limit is not None:
                self.on_rate_limit()
            raise
        except ConsentRequired:
            self.consent_required = True
            raise

    def cancel(self) -> None:
        cancel = getattr(self.backend, "cancel", None)
        if cancel is not None:
            cancel()


@dataclass
class ServerSettings:
    """The settings of the server. The user sets them (Claude Desktop: the settings of the extension)."""

    max_requests: int = DEFAULT_MAX_REQUESTS
    currency: str = "GBP"
    cache_file: Path | None = None
    costs_file: Path | None = None  # The cost file for total_cost. None: ~/.config/bermuda/costs.json.


class Searches:
    """The searches of the agent tools. Only one search runs at a time."""

    def __init__(
        self,
        settings: ServerSettings | None = None,
        backend_factory: Callable[[SearchParams], Any] = make_backend,
        clock: Callable[[], float] = time.time,
        today: Callable[[], date] = date.today,
    ) -> None:
        self.settings = settings or ServerSettings()
        self.clock = clock
        self.today = today
        self.rate_limited_at: float | None = None
        self.cancelled_by_agent: set[str] = set()
        self._backend_factory = backend_factory
        self._limit = self.settings.max_requests
        self._lock = threading.Lock()
        self.app = App(
            backend_factory=self._make_backend,
            cache_file=self.settings.cache_file,
            costs_file=self.settings.costs_file,
        )

    def _make_backend(self, params: SearchParams) -> RequestBudget:
        return RequestBudget(self._backend_factory(params), self._limit, on_rate_limit=self._rate_limited)

    def _rate_limited(self) -> None:
        self.rate_limited_at = self.clock()

    def pause_until(self) -> float | None:
        """Return the time at which a new search can start, or None if no pause is necessary."""
        if self.rate_limited_at is None:
            return None
        until = self.rate_limited_at + RATE_LIMIT_PAUSE.total_seconds()
        return until if until > self.clock() else None

    def running(self) -> Job | None:
        return next((job for job in list(self.app.jobs.values()) if job.state == "running"), None)

    def start(self, params: SearchParams, max_requests: int | None = None) -> Job:
        with self._lock:
            if (job := self.running()) is not None:
                raise ToolProblem(
                    f'The search "{job.id}" is running. Only one search can run at a time. '
                    f'Call get_search with search_id "{job.id}" to get its progress and results. '
                    "To start a different search, call cancel_search first."
                )
            if (until := self.pause_until()) is not None:
                minutes = max(1, round((until - self.clock()) / 60))
                raise ToolProblem(
                    f"Google limited the request rate at {_clock_time(self.rate_limited_at or 0)}. "
                    f"Wait {minutes} minutes (until {_clock_time(until)}). Do not start the search again now. "
                    "Tell the user to ask again later."
                )
            self._limit = min(max_requests or self.settings.max_requests, self.settings.max_requests)
            try:
                return self.app.start_params(params)
            except InvalidSearch as exc:
                raise ToolProblem(f"{exc}. Correct the input, and then call start_search again.") from None
            except SearchBusy as exc:
                raise ToolProblem(f"Bermuda did not start the search. {exc}\n{busy_next_step()}") from None

    def estimate(self, params: SearchParams) -> tuple[Plan, Estimate]:
        """Return the plan and the estimate of a search. Send no requests to Google."""
        params.cache_file = self.settings.cache_file
        try:
            if params.total_cost:  # As App.start_params: read the cost file, and examine its currency.
                try:
                    params.costs = load_costs(self.settings.costs_file)
                except CostError as exc:
                    raise InvalidSearch(str(exc)) from None
            plan = resolve(params)
        except InvalidSearch as exc:
            raise ToolProblem(f"{exc}. Correct the input, and then call estimate_search again.") from None
        return plan, estimate_search(params, self._backend_factory(params), plan=plan)

    def get(self, search_id: str) -> Job:
        job = self.app.get(search_id.strip())
        if job is None:
            raise ToolProblem(
                f'Bermuda does not know the search_id "{search_id}". Bermuda keeps only the last 5 searches, '
                "and it forgets them when it starts again. Call start_search to do the search again. "
                "The cache keeps the pages from Google. Thus the search is quicker."
            )
        return job

    def cancel(self, search_id: str) -> Job:
        job = self.get(search_id)
        if job.state == "running":
            self.cancelled_by_agent.add(job.id)
            self.app.cancel(job.id)
        return job

    def cancel_all(self) -> None:
        self.app.cancel_all()


# --------------------------------------------------------------------------- input checks


def _split(text: str) -> list[str]:
    return [t.strip() for t in re.split(r"[,;/]+", text) if t.strip()]


def _suggest(token: str) -> str:
    matches = find_places(token, 4)
    if not matches:
        return f'"{token}" (no suggestions)'
    names = ", ".join(
        f"{p.code} = {p.name} (country)" if p.kind == "country" else f"{p.code} = {p.city or p.name}, {p.country}"
        for p in matches
    )
    return f'"{token}" (possible codes: {names})'


def airport_codes(text: str, field_name: str) -> str:
    """Return the airport codes, city codes and country codes of the text, with commas between them.

    ``service.resolve`` changes a country code into the airports of the country. Raise ToolProblem for unknown codes.
    """
    known_countries = countries()

    def known(word: str) -> bool:
        if "+" in word:  # A nearby code, for example SKG+150. service.resolve finds the airports.
            try:
                near = nearby_distance(word)
            except ValueError:
                return False
            return near is not None and is_known(near[0])
        if len(word) == 2:
            return word in known_countries
        return len(word) == 3 and word.isalpha() and is_known(word)

    codes: list[str] = []
    unknown: list[str] = []
    for token in _split(text):
        words = token.upper().split()
        if words and all(known(w) for w in words):
            codes += [w for w in words if w not in codes]
        else:
            unknown.append(token)
    if unknown:
        raise ToolProblem(
            f"{field_name}: Bermuda does not know {'; '.join(_suggest(t) for t in unknown)}. "
            "Use airport codes, city codes or 2-letter country codes. Call find_airports with the name of the "
            "city or the country, and then call start_search again with the codes."
        )
    if not codes:
        raise ToolProblem(f"{field_name}: give one or more airport codes, for example LON or SKG.")
    return ",".join(codes)


def hub_codes(text: str | None, field_name: str) -> str:
    """Return the airport codes and 2-letter country codes for the hubs and exclude inputs."""
    if not text or not text.strip():
        return ""
    codes, unknown = [], []
    for token in (t.upper() for t in _split(text.replace(" ", ","))):
        if (len(token) == 2 and token in countries()) or (len(token) == 3 and token.isalpha() and is_known(token)):
            codes.append(token)
        else:
            unknown.append(token)
    if unknown:
        raise ToolProblem(
            f"{field_name}: Bermuda does not know {', '.join(unknown)}. Use airport codes (MUC) or 2-letter "
            "country codes (DE). Call find_airports to get the codes."
        )
    return ",".join(codes)


def check_dates(
    depart: tuple[date, date], ret: tuple[date, date] | None, today: date
) -> None:  # resolve() makes the other checks.
    if depart[0] < today:
        raise ToolProblem(
            f"The outbound date {depart[0]} is in the past (today is {today}). Ask the user for future dates."
        )
    last = max(depart[1], ret[1] if ret else depart[1])
    if last > today + timedelta(days=FURTHEST_DAYS):
        raise ToolProblem(
            f"Google Flights shows flights for approximately {FURTHEST_DAYS} days after today. "
            f"The date {last} is too far in the future. Ask the user for nearer dates."
        )


# --------------------------------------------------------------------------- output types


class Flight(BaseModel):
    origin: str = Field(description="The airport code of the takeoff.")
    destination: str = Field(description="The airport code of the landing.")
    depart: str = Field(description="The local date and time of the takeoff (ISO 8601).")
    arrive: str = Field(description="The local date and time of the landing (ISO 8601).")
    flight: str = Field(description='The flight number, for example "FR 730".')
    airline: str


class AirlineSite(BaseModel):
    """The website of the airline that sells one ticket."""

    airline: str = Field(description="The airline that sells the ticket, for example Ryanair.")
    url: str = Field(description="The link to the website of the airline. Give it to the user.")
    search: bool = Field(
        description="True: the link opens the search of the airline for this route, date and number of adults. "
        "False: the link opens the booking page of the airline. The user must enter the route and the date."
    )


class Ticket(BaseModel):
    price: int | None = Field(description="The price of this ticket. Null if Google shows no price.")
    google_flights_url: str = Field(
        description="The Google Flights results that show this flight. Give it to the user."
    )
    airline_link: AirlineSite | None = Field(
        description="The website of the airline that sells this ticket, where the user books it. "
        "Null if Bermuda does not know the airline. Then use google_flights_url."
    )
    flights: list[Flight]


class CostEstimate(BaseModel):
    """The estimated total cost of one option (only with total_cost). It is not a price."""

    fare: int = Field(description="The Google fare (the price).")
    bags: int = Field(description="The checked bags, from the fees in the cost file.")
    nights: int = Field(description="The nights at the hub.")
    airport_change: int = Field(description="A change to a different airport in the hub city.")
    time: int = Field(description="The value of the travel time.")
    total: int = Field(description="The fare plus the extra costs. It is an estimate, not a price.")
    total_text: str = Field(description='For example "£302". A "?" at the end: some bag fees are not known.')
    no_bag_fee: list[str] = Field(
        description="The airlines with no bag fee in the cost file. Their bags are not in the total."
    )


class TripOption(BaseModel):
    direction: Literal["outbound", "return"]
    date: str = Field(description="The date of the first takeoff (ISO 8601).")
    price: int = Field(description="The total price of the tickets, in whole units of the currency.")
    price_text: str = Field(description='The price with the currency, for example "£242".')
    ticket_count: int = Field(description="1: one booking with a connection at the hub. 2: two separate bookings.")
    self_transfer: bool = Field(
        description="True for 2 tickets. The airline does not help if you miss the second flight."
    )
    route: str = Field(description='For example "STN → VIE → SKG".')
    hub: str = Field(description='The hub airport. "BGY/MXP" means: land at BGY, then leave from MXP.')
    hub_city: str
    nights_at_hub: int = Field(description="0 is a connection on the same day.")
    connection_minutes: int = Field(description="The time from the landing at the hub to the next takeoff.")
    changes_airport: bool = Field(
        description="True if the next flight leaves from a different airport in the same city."
    )
    depart: str = Field(description="The local date and time of the first takeoff.")
    arrive: str = Field(description="The local date and time of the last landing.")
    duration_minutes: int = Field(description="From the first takeoff to the last landing. This ignores time zones.")
    tickets: list[Ticket]
    estimate: CostEstimate | None = Field(
        description="Only with total_cost: the estimated total cost. Null without it."
    )


class TripAirports(BaseModel):
    leave_home: str = Field(description="The outbound trip leaves from this airport.")
    land_at: str = Field(description="The outbound trip lands at this airport.")
    return_from: str = Field(description="The return leaves from this airport.")
    land_back_at: str = Field(description="The return lands at this airport.")


class RoundTrip(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    total: int = Field(description="The outbound price plus the return price.")
    total_text: str
    estimated_total: int | None = Field(
        description="Only with total_cost: the estimated total of the two directions. It is not a price."
    )
    estimated_total_text: str | None
    airports: TripAirports
    different_airports: bool = Field(
        description="True if the return leaves from a different destination airport, or lands at a different "
        "home airport. Tell the user."
    )
    airport_notes: list[str] = Field(
        description="One sentence for each end that uses two different airports. Empty if the airports are the same."
    )
    outbound: TripOption
    return_: TripOption = Field(alias="return")


class DatePair(BaseModel):
    depart_date: str
    return_date: str
    total: int = Field(
        description="The price of the best round trip with these dates: the outbound price plus the return price."
    )
    estimated_total: int | None = Field(description="Only with total_cost: the estimated total. It is not a price.")
    outbound_price: int
    return_price: int
    different_airports: bool = Field(description="True if this round trip uses different airports. Tell the user.")
    airport_notes: list[str] = Field(description="One sentence for each end that uses two different airports.")


class DayPrice(BaseModel):
    date: str
    price: int
    hub: str


class SearchResult(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    currency: str
    ranked_by: Literal["price", "estimated_total"] = Field(
        description='"estimated_total" only with total_cost. Then the lists start with the lowest estimated total.'
    )
    lowest_round_trip: RoundTrip | None = Field(
        description="The round trip with the lowest total (with total_cost: the lowest estimated total). "
        "Null for a one-way search."
    )
    outbound: list[TripOption] = Field(description="The outbound options with the lowest price, lowest first.")
    return_: list[TripOption] | None = Field(
        alias="return", description="The return options. Null for a one-way search."
    )
    outbound_count: int = Field(description="The number of outbound options that Bermuda found.")
    return_count: int | None
    date_pairs: list[DatePair] = Field(
        description="The best round trip for each pair of dates, lowest total first. It obeys same_dest_airport "
        "and same_home_airport."
    )
    date_pair_count: int
    outbound_by_date: list[DayPrice] = Field(description="The lowest outbound price on each date.")
    return_by_date: list[DayPrice] | None
    warnings: list[str] = Field(description="Tell the user these warnings.")
    requests: int = Field(description="The requests to Google for this search.")
    cache_hits: int = Field(description="The pages that came from the cache, not from Google.")
    query: dict[str, Any] = Field(description="The airports, hubs, dates and settings of the search.")


class Step(BaseModel):
    label: str
    done: int
    total: int


class SearchError(BaseModel):
    code: Literal["request_limit", "rate_limited", "consent_required", "busy", "failed"]
    message: str


class SearchStatus(BaseModel):
    search_id: str
    status: Literal["running", "done", "failed", "cancelled"]
    elapsed_seconds: float
    requests_sent: int = Field(description="The requests to Google until now. Pages from the cache are not requests.")
    request_limit: int = Field(description="Bermuda stops the search at this number of requests.")
    steps: list[Step] = Field(description="The steps of the search until now. A return trip usually has 6 steps.")
    notes: list[str] = Field(description="The latest messages, for example a pause because of the rate limit.")
    error: SearchError | None
    next_step: str
    result: SearchResult | None = Field(description="The results, when the status is done.")


class SearchStarted(BaseModel):
    search_id: str
    status: Literal["running"]
    origin_airports: list[str]
    destination_airports: list[str]
    hub_count: int = Field(description="The number of possible hub airports.")
    depart_dates: list[str]
    return_dates: list[str]
    zone: str = Field(description="The hub zone of the search.")
    request_limit: int
    notes: list[str] = Field(description="Tell the user these notes, for example the caution of a zone.")
    next_step: str


class SearchEstimate(BaseModel):
    origin_airports: list[str]
    destination_airports: list[str]
    hub_count: int = Field(description="The number of possible hub airports.")
    depart_dates: list[str]
    return_dates: list[str]
    requests_min: int = Field(description="The minimum number of requests to Google.")
    requests_max: int = Field(description="The maximum number of requests to Google.")
    pages_in_cache: int = Field(description="The pages that come from the cache. They are not requests.")
    minutes_min: int
    minutes_max: int
    request_limit: int = Field(description="The maximum number of requests that start_search can send.")
    within_limit: bool = Field(description="True if the maximum number of requests is not more than the limit.")
    zone: str = Field(description="The hub zone of the search.")
    notes: list[str] = Field(description="Tell the user these notes, for example the caution of a zone.")
    next_step: str


def plan_notes(params: SearchParams, plan: Plan) -> list[str]:
    """Return the notes for start_search and estimate_search: the plan notes, the zone caution,
    the warnings for long airport lists, the airport rules of a round trip, and the cost file."""
    notes = list(plan.notes)
    if (zone := _zone(plan.zone)) is not None and (text := caution(zone)):
        notes.append(f"Caution for the zone {zone.name}: {text}")
    for name, airports, same, field_name in (
        ("home", plan.origins, params.same_home_airport, "same_home_airport"),
        ("destination", plan.dests, params.same_dest_airport, "same_dest_airport"),
    ):
        if note := airport_list_note(name, airports):
            notes.append(note)
        if params.ret and len(airports) > 1:
            if same:
                notes.append(f"The {name} end must use the same airport in the two directions ({field_name}).")
            else:
                notes.append(
                    f"There are {len(airports)} {name} airports. The return can use a different {name} airport "
                    f"(an open-jaw trip). To stop this, set {field_name} to true."
                )
    if params.total_cost:
        costs = params.costs or CostSettings(found=False)
        if costs.found:
            notes.append(f"Bermuda ranks the options by the estimated total cost, with the cost file {costs.path}.")
        notes += cost_warnings(costs, [])
    return notes


def search_estimate(params: SearchParams, plan: Plan, est: Estimate, limit: int) -> SearchEstimate:
    if est.requests_max == 0:
        next_step = "The cache has all pages. If the user agrees, call start_search with the same inputs. It is quick."
    elif est.requests_min > limit:
        next_step = (
            f"The search needs more than the limit of {limit} requests. It stops before the end. Ask the user "
            "for fewer dates, fewer airports or fewer hubs. Then call estimate_search again."
        )
    elif est.requests_max > limit:
        next_step = (
            f"The search can need more than the limit of {limit} requests. Then it stops before the end. "
            "Suggest fewer dates, fewer airports or fewer hubs to the user. If the user agrees to the search "
            "as it is, call start_search with the same inputs."
        )
    else:
        next_step = "Tell the user the time. If the user agrees, call start_search with the same inputs."
    return SearchEstimate(
        origin_airports=plan.origins,
        destination_airports=plan.dests,
        hub_count=len(plan.hubs),
        depart_dates=[d.isoformat() for d in plan.depart_days],
        return_dates=[d.isoformat() for d in plan.return_days],
        requests_min=est.requests_min,
        requests_max=est.requests_max,
        pages_in_cache=est.cached,
        minutes_min=round(est.seconds_min / 60),
        minutes_max=max(1, round(est.seconds_max / 60)) if est.requests_max else 0,
        request_limit=limit,
        within_limit=est.requests_max <= limit,
        zone=plan.zone,
        notes=plan_notes(params, plan),
        next_step=next_step,
    )


class Match(BaseModel):
    code: str = Field(description="Use this code in start_search.")
    kind: Literal["airport", "metro", "country"] = Field(
        description="metro: a city code for all the airports of a city. country: a 2-letter country code. "
        "In origin or destination, a country code gives all the airports of the country that Bermuda knows. "
        "In hubs and exclude, it gives the hub airports of the country."
    )
    name: str
    city: str
    country_code: str
    country: str
    airports: list[str] = Field(
        description="metro: its airports. country: its hub airports (in origin or destination, Bermuda can use more)."
    )
    hub: bool = Field(description="Bermuda can use this place as a hub.")
    schengen: bool = Field(
        description="The place is in the Schengen area. The default zone (schengen) uses only Schengen hubs."
    )
    size: str = Field(description='Airports: "large", "medium", "small" or "other".')


class AirportMatches(BaseModel):
    query: str
    matches: list[Match]
    next_step: str


# --------------------------------------------------------------------------- conversion


def _flight(s: Segment) -> Flight:
    return Flight(
        origin=s.origin,
        destination=s.destination,
        depart=s.depart.isoformat(timespec="minutes"),
        arrive=s.arrive.isoformat(timespec="minutes"),
        flight=s.flight,
        airline=s.airline,
    )


def _ticket(itin: Itinerary, adults: int = 1) -> Ticket:
    link = ticket_link(itin, adults)
    return Ticket(
        price=itin.price,
        google_flights_url=itin.link,
        airline_link=AirlineSite(**link.to_dict()) if link else None,
        flights=[_flight(s) for s in itin.segments],
    )


def cost_estimate(o: Option, costs: CostSettings, currency: str) -> CostEstimate:
    est = estimate_cost(o, costs)
    return CostEstimate(
        fare=est.fare,
        bags=est.bags,
        nights=est.nights,
        airport_change=est.airport_change,
        time=est.time,
        total=est.total,
        total_text=total_text(est, currency),
        no_bag_fee=list(est.no_fee),
    )


def trip_option(o: Option, currency: str, costs: CostSettings | None = None, adults: int = 1) -> TripOption:
    segs = o.segments
    return TripOption(
        direction="outbound" if o.direction == "outbound" else "return",
        date=o.travel_date.isoformat(),
        price=o.price,
        price_text=money(o.price, currency),
        ticket_count=len(o.legs),
        self_transfer=not o.one_ticket,
        route=f"{segs[0].origin} → {o.hub} → {segs[-1].destination}",
        hub=o.hub,
        hub_city=o.hub_city if o.hub_city in CITY_GROUPS else city_name(o.hub_city),
        nights_at_hub=o.stay_days,
        connection_minutes=int(o.connection.total_seconds() // 60),
        changes_airport=o.changes_airport,
        depart=o.legs[0].depart.isoformat(timespec="minutes"),
        arrive=o.arrive.isoformat(timespec="minutes"),
        duration_minutes=int(o.duration.total_seconds() // 60),
        tickets=[_ticket(leg, adults) for leg in o.legs],
        estimate=cost_estimate(o, costs, currency) if costs is not None else None,
    )


def ranked(options: Sequence[Option], costs: CostSettings | None) -> list[Option]:
    """Return the options in the order of the results: the lowest price first, or the lowest estimated total."""
    return rank(options, costs) if costs is not None else sorted(options, key=Option.sort_key)


def _by_date(options: Sequence[Option]) -> list[DayPrice]:
    best = cheapest_by(sorted(options, key=Option.sort_key), lambda o: o.travel_date)
    return [DayPrice(date=d.isoformat(), price=o.price, hub=o.hub) for d, o in sorted(best.items())]


def date_pairs(job: Job) -> list[tuple[tuple[date, date], Pairing]]:
    """Return the best round trip for each pair of dates, the lowest first. Obey the same-airport rules of the search."""
    outcome = job.outcome
    assert outcome is not None
    if outcome.inbound is None:
        return []
    costs = outcome.costs
    value = value_of(costs)
    matrix = date_matrix(
        ranked(outcome.outbound, costs), ranked(outcome.inbound, costs), same_airports(outcome.params), value
    )
    return sorted(matrix.items(), key=lambda item: (value(item[1].outbound) + value(item[1].inbound), item[0]))


def _estimated_total(p: Pairing, costs: CostSettings | None) -> int | None:
    return estimate_cost(p.outbound, costs).total + estimate_cost(p.inbound, costs).total if costs else None


def round_trip(p: Pairing, currency: str, costs: CostSettings | None, adults: int = 1) -> RoundTrip:
    est, est_text = None, None
    if costs is not None:
        out, back = estimate_cost(p.outbound, costs), estimate_cost(p.inbound, costs)
        est = out.total + back.total
        est_text = money(est, currency) + ("?" if out.no_fee or back.no_fee else "")  # As report.total_text.
    return RoundTrip(
        total=p.price,
        total_text=money(p.price, currency),
        estimated_total=est,
        estimated_total_text=est_text,
        airports=TripAirports(**p.airports),
        different_airports=p.open_jaw,
        airport_notes=different_airports(p),
        outbound=trip_option(p.outbound, currency, costs, adults),
        return_=trip_option(p.inbound, currency, costs, adults),
    )


def search_result(job: Job, top: int) -> SearchResult:
    outcome = job.outcome
    assert outcome is not None
    params, costs = outcome.params, outcome.costs
    currency = params.currency.upper()
    outbound = ranked(outcome.outbound, costs)
    inbound = ranked(outcome.inbound, costs) if outcome.inbound is not None else None
    pairs = date_pairs(job)
    best = pairs[0][1] if pairs else None
    warnings = [*outcome.warnings, *STANDARD_WARNINGS]
    if inbound is not None:
        warnings.append(ROUND_TRIP_WARNING)
    if any(p.open_jaw for _, p in pairs):
        warnings.append(DIFFERENT_AIRPORTS_WARNING)
    if (zone := _zone(outcome.plan.zone)) is not None and zone.long_haul:
        warnings.append(LONG_HAUL_WARNING.format(zone=zone.name))
    warnings.append(CABIN_BAG_WARNING if params.cabin_bag else BAG_WARNING)
    if costs is not None:
        warnings.append(DISCLAIMER)
    return SearchResult(
        currency=currency,
        ranked_by="estimated_total" if costs is not None else "price",
        lowest_round_trip=round_trip(best, currency, costs, params.adults) if best else None,
        outbound=[trip_option(o, currency, costs, params.adults) for o in distinct(outbound)[:top]],
        return_=(
            [trip_option(o, currency, costs, params.adults) for o in distinct(inbound)[:top]]
            if inbound is not None
            else None
        ),
        outbound_count=len(outbound),
        return_count=len(inbound) if inbound is not None else None,
        date_pairs=[
            DatePair(
                depart_date=d_out.isoformat(),
                return_date=d_in.isoformat(),
                total=p.price,
                estimated_total=_estimated_total(p, costs),
                outbound_price=p.outbound.price,
                return_price=p.inbound.price,
                different_airports=p.open_jaw,
                airport_notes=different_airports(p),
            )
            for (d_out, d_in), p in pairs[:MAX_DATE_PAIRS]
        ],
        date_pair_count=len(pairs),
        outbound_by_date=_by_date(outbound),
        return_by_date=_by_date(inbound) if inbound is not None else None,
        warnings=warnings,
        requests=outcome.requests,
        cache_hits=outcome.cache_hits,
        query=outcome.query_summary(),
    )


def search_status(searches: Searches, job: Job, top: int = TOP_DEFAULT) -> SearchStatus:
    budget = job.backend if isinstance(job.backend, RequestBudget) else None
    limit = budget.limit if budget else searches.settings.max_requests
    snapshot = job.reporter.snapshot()
    error: SearchError | None = None
    result: SearchResult | None = None
    if job.state == "running":
        status = "running"
        next_step = f'Call get_search again with search_id "{job.id}". The search continues in the background.'
    elif job.state == "done":
        status = "done"
        result = search_result(job, top)
        if result.ranked_by == "estimated_total":
            next_step = (
                "Show the user the options with the lowest estimated total. For each option, also give the price "
                "and the links (airline_link and google_flights_url). Tell the user that the estimated totals are not "
                "prices. "
            )
        else:
            next_step = (
                "Show the user the options with the lowest price, with their links (airline_link and "
                "google_flights_url). "
            )
        if result.lowest_round_trip is not None and result.lowest_round_trip.different_airports:
            next_step += "The lowest round trip uses different airports: tell the user clearly (airport_notes). "
        next_step += (
            "Tell the user the warnings. To change the search, call start_search with the new inputs. "
            "The cache makes it quicker."
        )
    elif budget is not None and budget.limit_reached and job.id not in searches.cancelled_by_agent:
        status = "failed"
        error = SearchError(
            code="request_limit",
            message=f"The search needed more than {limit} requests to Google, which is the limit for each search. "
            "Bermuda stopped the search.",
        )
        next_step = (
            "Make the date ranges shorter, or give fewer hubs (the hubs input), and then call start_search again. "
            "The cache keeps the pages that Bermuda received. Thus the next search continues from that point. "
            "The user can increase the limit of requests in the settings of Bermuda."
        )
    elif job.state == "cancelled":
        status = "cancelled"
        next_step = "The search stopped. To search again, call start_search."
    elif budget is not None and budget.rate_limited:
        status = "failed"
        error = SearchError(code="rate_limited", message=job.error or "Google limits the request rate.")
        next_step = (
            f"Google limits the request rate. Wait {round(RATE_LIMIT_PAUSE.total_seconds() / 60)} minutes. "
            "Do not start the search again now. Tell the user. The cache keeps the pages that Bermuda received. "
            "Thus the next search continues from that point."
        )
    elif budget is not None and budget.consent_required:
        status = "failed"
        error = SearchError(code="consent_required", message=job.error or "Google sent its cookie-consent page.")
        next_step = "Tell the user this error message. Do not start the search again."
    elif job.busy:
        status = "failed"
        error = SearchError(code="busy", message=job.error or "A different Bermuda search sends requests to Google.")
        next_step = busy_next_step()
    else:
        status = "failed"
        error = SearchError(code="failed", message=job.error or "An error occurred.")
        next_step = (
            "Tell the user the error message. You can call start_search again one time. "
            "If the error occurs again, stop and tell the user."
        )
    return SearchStatus(
        search_id=job.id,
        status=status,  # type: ignore[arg-type]
        elapsed_seconds=round((job.finished or time.time()) - job.started, 1),
        requests_sent=budget.requests_made if budget else 0,
        request_limit=limit,
        steps=[Step(**p) for p in snapshot["phases"]],
        notes=snapshot["notes"],
        error=error,
        next_step=next_step,
        result=result,
    )


# --------------------------------------------------------------------------- text for the model


def _day(iso: str) -> str:
    return short_day(date.fromisoformat(iso))


def _duration(seconds: float) -> str:
    minutes, secs = divmod(int(seconds), 60)
    return f"{minutes} min {secs} s" if minutes else f"{secs} s"


def option_line(o: Option, currency: str, costs: CostSettings | None = None) -> str:
    """Return one line for an option: the price, the flights, the stay at the hub and the links.

    With ``costs`` (total_cost), the line starts with the estimated total and its parts.
    """
    hub = at_hub(o).replace("\n", ", ")
    flights = []
    for seg in o.segments:
        day = f" ({short_day(seg.arrive.date())})" if seg.arrive.date() != o.travel_date else ""
        flights.append(f"{seg.origin} {seg.depart:%H:%M} → {seg.destination} {seg.arrive:%H:%M}{day} {seg.flight}")
    route = f"{flights[0]}, {hub}, " + ", ".join(flights[1:])
    if o.one_ticket:
        tickets = f"1 ticket: {o.legs[0].link}"
    else:
        tickets = "2 tickets (self-transfer): " + "; ".join(
            f"{money(leg.price or 0, currency)} {leg.link}" for leg in o.legs
        )
    amount = money(o.price, currency)
    if costs is not None:
        est = estimate_cost(o, costs)
        parts = "".join(f", {line}" for line in extra_lines(est, o, currency))
        amount = f"estimated total {total_text(est, currency)} (price {amount}{parts})"
    return f"{amount}, {short_day(o.travel_date)}: {route}. {tickets}"


def _airport_text(notes: Sequence[str]) -> str:
    return f" Different airports: {'; '.join(notes)}." if notes else ""


def status_text(status: SearchStatus, job: Job, top: int) -> str:
    head = f'Search "{status.search_id}": {status.status} after {_duration(status.elapsed_seconds)}.'
    lines = [head]
    if status.status == "running":
        if status.steps:
            step = status.steps[-1]
            lines.append(f"Step {len(status.steps)}: {step.label} ({step.done} of {step.total} queries).")
        lines.append(f"{status.requests_sent} requests to Google (limit: {status.request_limit}).")
        lines += [f"Note: {n}" for n in status.notes[-2:]]
    elif status.error is not None:
        lines.append(f"Error ({status.error.code}): {status.error.message}")
    if status.result is not None and job.outcome is not None:
        r, outcome = status.result, job.outcome
        currency, costs = r.currency, outcome.costs
        measure = "estimated total" if costs is not None else "price"
        lines.append(f"Bermuda sent {r.requests} requests to Google and read {r.cache_hits} pages from the cache.")
        if r.lowest_round_trip is not None:
            rt = r.lowest_round_trip
            dates = f"outbound on {_day(rt.outbound.date)} + return on {_day(rt.return_.date)}"
            if rt.estimated_total_text is not None:
                lines.append(
                    f"Lowest estimated total for a round trip: {rt.estimated_total_text} "
                    f"(price {rt.total_text}): {dates}."
                )
            else:
                lines.append(
                    f"Lowest round trip: {rt.total_text} = outbound {rt.outbound.price_text} on "
                    f"{_day(rt.outbound.date)} + return {rt.return_.price_text} on {_day(rt.return_.date)}."
                )
            lines += [f"Different airports: {note}." for note in rt.airport_notes]
        for title, options, count in (
            ("Outbound", outcome.outbound, r.outbound_count),
            ("Return", outcome.inbound, r.return_count),
        ):
            if options is None:
                continue
            shown = distinct(ranked(options, costs))[:top]
            lines.append(f"\n{title} options with the lowest {measure} ({len(shown)} of {count}):")
            lines += [f"{i}. {option_line(o, currency, costs)}" for i, o in enumerate(shown, 1)]
            if not shown:
                lines.append("None. Try more dates, more days at the hub, or more hubs.")
        if r.date_pairs:
            shown_pairs = r.date_pairs[:5]
            lines.append(
                f"\nLowest {measure} for each pair of dates ({len(shown_pairs)} of {r.date_pair_count}, lowest first):"
            )
            for p in shown_pairs:
                amount = money(p.total, currency)
                if p.estimated_total is not None:
                    amount = f"estimated total {money(p.estimated_total, currency)} (price {amount})"
                lines.append(
                    f"- out {_day(p.depart_date)}, back {_day(p.return_date)}: {amount}.{_airport_text(p.airport_notes)}"
                )
        lines.append("\nWarnings:")
        lines += [f"- {w}" for w in r.warnings]
    lines.append(f"\nNext step: {status.next_step}")
    return "\n".join(lines)


def _result(model: BaseModel, text: str) -> CallToolResult:
    return CallToolResult(
        content=[TextContent(type="text", text=text)],
        structured_content=model.model_dump(mode="json", by_alias=True),
    )


# --------------------------------------------------------------------------- the server

READS_GOOGLE = ToolAnnotations(read_only_hint=True, open_world_hint=True)
READS_LOCAL = ToolAnnotations(read_only_hint=True, open_world_hint=False, idempotent_hint=True)
STOPS_SEARCH = ToolAnnotations(
    read_only_hint=False, destructive_hint=False, idempotent_hint=True, open_world_hint=False
)

SearchId = Annotated[str, Field(description="The search_id from start_search.", min_length=1, max_length=64)]


def build_server(searches: Searches | None = None) -> MCPServer:
    """Return the MCP server with the five tools. Tests give a ``Searches`` object with a fake backend."""
    searches = searches or Searches()
    settings = searches.settings
    server = MCPServer(
        name="bermuda",
        title="Bermuda",
        description="Find low-cost return flights from A to B through a hub airport, with prices from Google Flights.",
        instructions=INSTRUCTIONS,
        website_url="https://github.com/siomvas/bermuda",
        version=__version__,
    )

    @server.tool(title="Find airport codes", annotations=READS_LOCAL)
    def find_airports(
        query: Annotated[
            str,
            Field(
                description='The name of a city, an airport or a country, or a code. For example "Thessaloniki", '
                '"London", "Gatwick", "Greece" or "SKG".',
                min_length=1,
                max_length=100,
            ),
        ],
        limit: Annotated[int, Field(description="The maximum number of matches.", ge=1, le=50)] = 10,
    ) -> Annotated[CallToolResult, AirportMatches]:
        """Find the airport codes for a city, an airport or a country. This tool does not use the network.

        Use the codes in start_search. For a city with more than one airport, the result also has a
        city code (kind "metro", for example LON for all London airports). For a country, the result
        has a 2-letter country code (kind "country", for example GR).
        """
        places = find_places(query, limit)
        matches = [
            Match(
                code=p.code,
                kind=p.kind,  # type: ignore[arg-type]
                name=p.name,
                city=p.city,
                country_code=p.country_code,
                country=p.country,
                airports=list(p.airports),
                hub=p.hub,
                schengen=p.schengen,
                size=p.size,
            )
            for p in places
        ]
        if matches:
            next_step = (
                "Use an airport code, a metro code or a country code in the origin or destination input of "
                "start_search. A country code gives all the airports of the country that Bermuda knows. This can be "
                "many airports: call estimate_search first. In the hubs and exclude inputs, a country code gives the "
                "hub airports of the country. If more than one place agrees, ask the user."
            )
        else:
            next_step = (
                f'Bermuda found no airport for "{query}". Ask the user for the nearest city with an airport, '
                "or for the airport code."
            )
        found = AirportMatches(query=query, matches=matches, next_step=next_step)
        lines = [
            f"{m.code} ({m.kind}): {m.name}"
            + (f", {m.city}" if m.city and m.city not in m.name else "")
            + (f", {m.country}" if m.kind != "country" else f", hub airports: {', '.join(m.airports) or 'none'}")
            for m in matches
        ]
        return _result(found, "\n".join([*lines, f"Next step: {next_step}"]))

    # The inputs of start_search and estimate_search. The two tools have the same inputs.
    # The list of zones comes from the zone files when the server starts.
    zones = zone_data().zones
    OriginInput = Annotated[
        str,
        Field(
            description="Where the trip starts: airport codes, city codes or 2-letter country codes, with commas "
            'between them. For example "LON" (all London airports), "LGW,STN" or "GB" (all UK airports that '
            "Bermuda knows). Use find_airports to get the codes.",
            min_length=2,
            max_length=100,
        ),
    ]
    DestinationInput = Annotated[
        str,
        Field(
            description='The destination: airport codes, city codes or 2-letter country codes. For example "SKG", '
            '"SKG,ATH" or "GR" (all Greek airports that Bermuda knows). A country code can give many airports. '
            'An airport code, "+" and a distance gives the airport and the large and medium airports in that '
            'distance: "SKG+150" (km) or "SKG+90mi". This also works for the origin.',
            min_length=2,
            max_length=100,
        ),
    ]
    SameDestAirportInput = Annotated[
        bool,
        Field(
            description="Round trip: the return must leave from the airport where the outbound trip landed. "
            "Default false: the return can leave from a different airport of the destination list (an open-jaw trip)."
        ),
    ]
    SameHomeAirportInput = Annotated[
        bool,
        Field(
            description="Round trip: the return must land at the airport where the outbound trip started. "
            "Default false: the return can land at a different airport of the origin list, for example at LGW "
            "and not STN. Use it if the user must come back to the same airport, for example for a car."
        ),
    ]
    DepartFromInput = Annotated[date, Field(description="The first possible date of the outbound flight (YYYY-MM-DD).")]
    DepartToInput = Annotated[
        date | None, Field(description="The last possible date of the outbound flight. Default: depart_from.")
    ]
    ReturnFromInput = Annotated[
        date | None,
        Field(description="The first possible date of the return flight. Omit return_from and return_to for one way."),
    ]
    ReturnToInput = Annotated[
        date | None, Field(description="The last possible date of the return flight. Default: return_from.")
    ]
    MinDaysAtHubInput = Annotated[
        int, Field(description="The minimum nights at the hub. 0 is a connection on the same day.", ge=0, le=14)
    ]
    MaxDaysAtHubInput = Annotated[
        int,
        Field(description="The maximum nights at the hub (default 2). More nights find more options.", ge=0, le=14),
    ]
    CabinBagInput = Annotated[
        bool, Field(description="Include one cabin suitcase (a large cabin bag) for each passenger in the prices.")
    ]
    CurrencyInput = Annotated[
        str | None,
        Field(
            description=f"A 3-letter currency code, for example GBP or EUR. Default: {settings.currency}.",
            pattern=r"^[A-Za-z]{3}$",
        ),
    ]
    AdultsInput = Annotated[int, Field(description="The number of adult passengers.", ge=1, le=9)]
    ChildrenInput = Annotated[int, Field(description="The number of children (2 to 11 years).", ge=0, le=8)]
    InfantsInSeatInput = Annotated[
        int, Field(description="The number of infants (under 2 years) in their own seat.", ge=0, le=8)
    ]
    InfantsOnLapInput = Annotated[
        int,
        Field(
            description="The number of infants (under 2 years) on the lap of an adult. Each infant on a lap must "
            "have one adult. The maximum is 9 passengers in all.",
            ge=0,
            le=8,
        ),
    ]
    CabinInput = Annotated[
        Literal["economy", "premium", "business", "first"],
        Field(description="The cabin class (default economy). premium is premium economy."),
    ]
    MinNightsInput = Annotated[
        int | None,
        Field(
            description="Round trip: the minimum nights at the destination, from the outbound landing to the date "
            "that the return leaves. For a trip of one week, use 7 and 7. Default: no limit. The limit sends no "
            "more requests: give wide date ranges, and Bermuda pairs only the dates with this number of nights.",
            ge=0,
            le=365,
        ),
    ]
    MaxNightsInput = Annotated[
        int | None,
        Field(description="Round trip: the maximum nights at the destination. Default: no limit.", ge=0, le=365),
    ]
    MaxConnectionMinutesInput = Annotated[
        int | None,
        Field(
            description="The maximum time between the two flights of a connection on the same day (0 nights at "
            "the hub), for example 360 for 6 hours. It does not apply to connections with nights. Default: no limit.",
            ge=1,
            le=1440,
        ),
    ]
    OneTicketInput = Annotated[
        bool, Field(description="Also find one-ticket connections through a hub (default true).")
    ]
    MaxPriceInput = Annotated[
        int | None, Field(description="Remove the options that cost more than this, for each direction.", ge=1)
    ]
    ZoneInput = Annotated[
        Literal[tuple(zones)],  # type: ignore[valid-type]
        Field(
            description="The hub zone: the possible hubs and the rules of the search. The zones: "
            + "; ".join(f"{z.name}: {z.title}" for z in zones.values())
            + f". Default: {DEFAULT_ZONE}. A different zone makes the search slower. Use gulf only for long trips "
            "from Europe, for example to Asia.",
        ),
    ]
    HubsInput = Annotated[
        str | None,
        Field(
            description="Use only these hubs: airport codes or 2-letter country codes, with commas between them. "
            'For example "VIE,MUC" or "AT,DE". Default: all hubs of the zone.',
            max_length=300,
        ),
    ]
    ExcludeInput = Annotated[
        str | None,
        Field(
            description='Do not use these hubs: airport codes or country codes. For example "DE,BGY".',
            max_length=300,
        ),
    ]
    ExcludeAirlinesInput = Annotated[
        str | None,
        Field(
            description='Remove flights on these airlines: codes or names, with commas. For example "FR, Wizz Air".',
            max_length=200,
        ),
    ]
    AnyHubInput = Annotated[
        bool,
        Field(
            description='The old name for zone "any": also use hubs out of the Schengen area, for example Istanbul, '
            "Belgrade or Dublin. It applies only if zone is schengen. Use the zone input."
        ),
    ]
    AllowDestCountryInput = Annotated[
        bool, Field(description="Also use hubs in the country of the destination (for example, ATH for SKG).")
    ]
    MinConnectionMinutesInput = Annotated[
        int | None,
        Field(
            description="The minimum time between two separate tickets on the same day. Default: the default of "
            "the zone (" + ", ".join(f"{z.name}: {z.min_connection} minutes" for z in zones.values()) + ").",
            ge=0,
            le=1440,
        ),
    ]
    TotalCostInput = Annotated[
        bool,
        Field(
            description="Rank the options by the estimated total cost, not by the price. Bermuda adds the costs in "
            "the cost file of the user (checked bags, nights at the hub, airport changes, the value of time) to "
            "the Google price. Use it only if the user asks for it. The estimated totals are not prices."
        ),
    ]
    MaxRequestsInput = Annotated[
        int | None,
        Field(
            description="The maximum number of requests to Google for this search. "
            f"It cannot be more than the limit in the settings ({settings.max_requests}).",
            ge=LOWEST_MAX_REQUESTS,
            le=HIGHEST_MAX_REQUESTS,
        ),
    ]

    def nights_range(low: int | None, high: int | None) -> tuple[int, int] | None:
        """Return the range of nights at the destination. One value alone is the minimum or the maximum."""
        if low is None and high is None:
            return None
        return (low or 0, high if high is not None else 365)

    def trip_params(
        origin: OriginInput,
        destination: DestinationInput,
        depart_from: DepartFromInput,
        depart_to: DepartToInput = None,
        return_from: ReturnFromInput = None,
        return_to: ReturnToInput = None,
        same_dest_airport: SameDestAirportInput = False,
        same_home_airport: SameHomeAirportInput = False,
        min_days_at_hub: MinDaysAtHubInput = 0,
        max_days_at_hub: MaxDaysAtHubInput = 2,
        cabin_bag: CabinBagInput = False,
        currency: CurrencyInput = None,
        adults: AdultsInput = 1,
        one_ticket: OneTicketInput = True,
        max_price: MaxPriceInput = None,
        zone: ZoneInput = DEFAULT_ZONE,
        hubs: HubsInput = None,
        exclude: ExcludeInput = None,
        exclude_airlines: ExcludeAirlinesInput = None,
        any_hub: AnyHubInput = False,
        allow_dest_country: AllowDestCountryInput = False,
        min_connection_minutes: MinConnectionMinutesInput = None,
        total_cost: TotalCostInput = False,
        children: ChildrenInput = 0,
        infants_in_seat: InfantsInSeatInput = 0,
        infants_on_lap: InfantsOnLapInput = 0,
        cabin: CabinInput = "economy",
        min_nights: MinNightsInput = None,
        max_nights: MaxNightsInput = None,
        max_connection_minutes: MaxConnectionMinutesInput = None,
    ) -> SearchParams:
        """Check the inputs, and return the search settings. Raise ToolProblem with the correction to make."""
        ret_from = return_from or return_to
        ret = (ret_from, return_to or ret_from) if ret_from else None
        depart = (depart_from, depart_to or depart_from)
        check_dates(depart, ret, searches.today())  # type: ignore[arg-type]
        return SearchParams(
            depart=depart,
            ret=ret,  # type: ignore[arg-type]
            origin=airport_codes(origin, "origin"),
            dest=airport_codes(destination, "destination"),
            same_dest_airport=same_dest_airport,
            same_home_airport=same_home_airport,
            stay=(min_days_at_hub, max_days_at_hub),
            via=hub_codes(hubs, "hubs") or None,
            exclude=hub_codes(exclude, "exclude"),
            exclude_airlines=(exclude_airlines or "").strip(),
            zone=zone,
            any_hub=any_hub,  # The old name. service.zone_of applies it only if zone is the default zone.
            allow_dest_country=allow_dest_country,
            min_connection=min_connection_minutes,
            one_ticket=one_ticket,
            max_price=max_price,
            cabin_bag=cabin_bag,
            total_cost=total_cost,
            currency=(currency or settings.currency).upper(),
            adults=adults,
            children=children,
            infants_in_seat=infants_in_seat,
            infants_on_lap=infants_on_lap,
            cabin=cabin,
            nights=nights_range(min_nights, max_nights),
            max_connection=max_connection_minutes,
        )

    @server.tool(title="Estimate a flight search", annotations=READS_LOCAL)
    def estimate_search(
        origin: OriginInput,
        destination: DestinationInput,
        depart_from: DepartFromInput,
        depart_to: DepartToInput = None,
        return_from: ReturnFromInput = None,
        return_to: ReturnToInput = None,
        same_dest_airport: SameDestAirportInput = False,
        same_home_airport: SameHomeAirportInput = False,
        min_days_at_hub: MinDaysAtHubInput = 0,
        max_days_at_hub: MaxDaysAtHubInput = 2,
        cabin_bag: CabinBagInput = False,
        currency: CurrencyInput = None,
        adults: AdultsInput = 1,
        one_ticket: OneTicketInput = True,
        max_price: MaxPriceInput = None,
        zone: ZoneInput = DEFAULT_ZONE,
        hubs: HubsInput = None,
        exclude: ExcludeInput = None,
        exclude_airlines: ExcludeAirlinesInput = None,
        any_hub: AnyHubInput = False,
        allow_dest_country: AllowDestCountryInput = False,
        min_connection_minutes: MinConnectionMinutesInput = None,
        total_cost: TotalCostInput = False,
        children: ChildrenInput = 0,
        infants_in_seat: InfantsInSeatInput = 0,
        infants_on_lap: InfantsOnLapInput = 0,
        cabin: CabinInput = "economy",
        min_nights: MinNightsInput = None,
        max_nights: MaxNightsInput = None,
        max_connection_minutes: MaxConnectionMinutesInput = None,
        max_requests: MaxRequestsInput = None,
    ) -> Annotated[CallToolResult, SearchEstimate]:
        """Estimate a search before you start it: the number of requests to Google and the time.

        This tool sends no requests to Google. It reads only the page cache on this computer. It has the
        same inputs as start_search. Use it for a large search (wide date ranges or many airports), or if
        the user asks how long a search takes. Then call start_search with the same inputs.
        """
        try:
            params = trip_params(
                origin=origin,
                destination=destination,
                depart_from=depart_from,
                depart_to=depart_to,
                return_from=return_from,
                return_to=return_to,
                same_dest_airport=same_dest_airport,
                same_home_airport=same_home_airport,
                min_days_at_hub=min_days_at_hub,
                max_days_at_hub=max_days_at_hub,
                cabin_bag=cabin_bag,
                currency=currency,
                adults=adults,
                one_ticket=one_ticket,
                max_price=max_price,
                zone=zone,
                hubs=hubs,
                exclude=exclude,
                exclude_airlines=exclude_airlines,
                any_hub=any_hub,
                allow_dest_country=allow_dest_country,
                min_connection_minutes=min_connection_minutes,
                total_cost=total_cost,
                children=children,
                infants_in_seat=infants_in_seat,
                infants_on_lap=infants_on_lap,
                cabin=cabin,
                min_nights=min_nights,
                max_nights=max_nights,
                max_connection_minutes=max_connection_minutes,
            )
            plan, est = searches.estimate(params)
        except ToolProblem as problem:
            return _error(str(problem))
        limit = min(max_requests or settings.max_requests, settings.max_requests)
        found = search_estimate(params, plan, est, limit)
        text = (
            f"{','.join(found.origin_airports)} → {','.join(found.destination_airports)}, "
            f"dates: {len(found.depart_dates)} outbound, {len(found.return_dates)} return; "
            f"{found.hub_count} possible hubs in the zone {found.zone}. {est.describe()}\n"
            + "".join(f"Note: {n}\n" for n in found.notes)
            + f"Next step: {found.next_step}"
        )
        return _result(found, text)

    @server.tool(title="Start a flight search", annotations=READS_GOOGLE)
    def start_search(
        origin: OriginInput,
        destination: DestinationInput,
        depart_from: DepartFromInput,
        depart_to: DepartToInput = None,
        return_from: ReturnFromInput = None,
        return_to: ReturnToInput = None,
        same_dest_airport: SameDestAirportInput = False,
        same_home_airport: SameHomeAirportInput = False,
        min_days_at_hub: MinDaysAtHubInput = 0,
        max_days_at_hub: MaxDaysAtHubInput = 2,
        cabin_bag: CabinBagInput = False,
        currency: CurrencyInput = None,
        adults: AdultsInput = 1,
        one_ticket: OneTicketInput = True,
        max_price: MaxPriceInput = None,
        zone: ZoneInput = DEFAULT_ZONE,
        hubs: HubsInput = None,
        exclude: ExcludeInput = None,
        exclude_airlines: ExcludeAirlinesInput = None,
        any_hub: AnyHubInput = False,
        allow_dest_country: AllowDestCountryInput = False,
        min_connection_minutes: MinConnectionMinutesInput = None,
        total_cost: TotalCostInput = False,
        children: ChildrenInput = 0,
        infants_in_seat: InfantsInSeatInput = 0,
        infants_on_lap: InfantsOnLapInput = 0,
        cabin: CabinInput = "economy",
        min_nights: MinNightsInput = None,
        max_nights: MaxNightsInput = None,
        max_connection_minutes: MaxConnectionMinutesInput = None,
        max_requests: MaxRequestsInput = None,
    ) -> Annotated[CallToolResult, SearchStarted]:
        """Start a search for low-cost flights from the origin to the destination through a hub airport.

        This tool returns a search_id immediately. The search continues in the background and takes
        some minutes. Then call get_search with the search_id for the progress and the results.
        Bermuda finds two types of trip: two separate tickets with a stop at a hub (0 or more nights),
        and one ticket with a connection at a hub. Give date ranges, not only one date, if the user is flexible.
        With more than one airport at one end, the return can use a different airport at that end,
        unless same_dest_airport or same_home_airport is true.
        """
        try:
            params = trip_params(
                origin=origin,
                destination=destination,
                depart_from=depart_from,
                depart_to=depart_to,
                return_from=return_from,
                return_to=return_to,
                same_dest_airport=same_dest_airport,
                same_home_airport=same_home_airport,
                min_days_at_hub=min_days_at_hub,
                max_days_at_hub=max_days_at_hub,
                cabin_bag=cabin_bag,
                currency=currency,
                adults=adults,
                one_ticket=one_ticket,
                max_price=max_price,
                zone=zone,
                hubs=hubs,
                exclude=exclude,
                exclude_airlines=exclude_airlines,
                any_hub=any_hub,
                allow_dest_country=allow_dest_country,
                min_connection_minutes=min_connection_minutes,
                total_cost=total_cost,
                children=children,
                infants_in_seat=infants_in_seat,
                infants_on_lap=infants_on_lap,
                cabin=cabin,
                min_nights=min_nights,
                max_nights=max_nights,
                max_connection_minutes=max_connection_minutes,
            )
            job = searches.start(params, max_requests)
        except ToolProblem as problem:
            return _error(str(problem))
        budget = job.backend
        started = SearchStarted(
            search_id=job.id,
            status="running",
            origin_airports=job.plan.origins,
            destination_airports=job.plan.dests,
            hub_count=len(job.plan.hubs),
            depart_dates=[d.isoformat() for d in job.plan.depart_days],
            return_dates=[d.isoformat() for d in job.plan.return_days],
            zone=job.plan.zone,
            request_limit=budget.limit if isinstance(budget, RequestBudget) else settings.max_requests,
            notes=plan_notes(job.params, job.plan),
            next_step=(
                "Tell the user that the search takes some minutes, and tell the user the notes. "
                f'Then call get_search with search_id "{job.id}".'
            ),
        )
        text = (
            f'Search "{job.id}" started: {",".join(started.origin_airports)} → {",".join(started.destination_airports)}, '
            f"dates: {len(started.depart_dates)} outbound, {len(started.return_dates)} return; "
            f"{started.hub_count} possible hubs in the zone {started.zone}, "
            f"limit of {started.request_limit} requests to Google.\n"
            + "".join(f"Note: {n}\n" for n in started.notes)
            + f"Next step: {started.next_step}"
        )
        return _result(started, text)

    @server.tool(title="Get the progress and the results of a search", annotations=READS_LOCAL)
    async def get_search(
        search_id: SearchId,
        ctx: Context,
        wait_seconds: Annotated[
            int,
            Field(
                description="Wait for a maximum of this number of seconds for the end of the search.", ge=0, le=WAIT_MAX
            ),
        ] = WAIT_DEFAULT,
        top: Annotated[
            int, Field(description="The number of options to show for each direction.", ge=1, le=20)
        ] = TOP_DEFAULT,
    ) -> Annotated[CallToolResult, SearchStatus]:
        """Get the status of a search. When the status is "done", get the results.

        The results have the options with the lowest price, the airline and Google Flights links, the lowest total
        for each pair of dates, and the warnings. Each round trip tells if it uses different airports
        (different_airports, airport_notes). While the search runs, this tool waits for some
        seconds, and then it gives the progress. Call it again until the status is not "running".
        """
        try:
            job = searches.get(search_id)
        except ToolProblem as problem:
            return _error(str(problem))
        deadline = time.monotonic() + wait_seconds
        reported: tuple[int, int] | None = None
        while job.state == "running" and time.monotonic() < deadline:
            phases = job.reporter.snapshot()["phases"]
            done, total = sum(p["done"] for p in phases), sum(p["total"] for p in phases)
            if phases and (done, total) != reported:
                reported = (done, total)
                await ctx.report_progress(done, total, phases[-1]["label"])
            await anyio.sleep(0.25)
        status = search_status(searches, job, top)
        return _result(status, status_text(status, job, top))

    @server.tool(title="Stop a search", annotations=STOPS_SEARCH)
    def cancel_search(search_id: SearchId) -> Annotated[CallToolResult, SearchStatus]:
        """Stop a search that runs. Use it when the user changes the trip, before you start a different search."""
        try:
            job = searches.cancel(search_id)
        except ToolProblem as problem:
            return _error(str(problem))
        status = search_status(searches, job)
        return _result(status, status_text(status, job, TOP_DEFAULT))

    return server


# --------------------------------------------------------------------------- command line


def _env_int(name: str, default: int) -> int:
    value = os.environ.get(name, "").strip()
    try:
        return int(float(value)) if value else default
    except ValueError:
        print(f"bermuda-mcp: {name}={value!r} is not a number. Bermuda uses {default}.", file=sys.stderr)
        return default


def http_security(host: str, port: int, allowed: Sequence[str]) -> TransportSecuritySettings | None:
    """Return the Host and Origin checks for HTTP. Without extra names, the SDK uses its checks for 127.0.0.1."""
    if not allowed:
        return None
    hosts = ["127.0.0.1:*", "localhost:*", "[::1]:*"]
    origins = ["http://127.0.0.1:*", "http://localhost:*", "http://[::1]:*"]
    for name in allowed:
        hosts += [name, f"{name}:*"]
        origins += [f"https://{name}", f"http://{name}:{port}"]
    return TransportSecuritySettings(enable_dns_rebinding_protection=True, allowed_hosts=hosts, allowed_origins=origins)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="bermuda-mcp",
        description="Serve the Bermuda tools to AI agents with the Model Context Protocol (MCP). "
        "The default transport is stdio.",
    )
    parser.add_argument(
        "--http", action="store_true", help="serve Streamable HTTP, not stdio. The URL is http://HOST:PORT/mcp"
    )
    parser.add_argument("--host", default="127.0.0.1", help="the HTTP address (default: 127.0.0.1, this computer only)")
    parser.add_argument("--port", type=int, default=8000, help="the HTTP port (default: 8000)")
    parser.add_argument(
        "--allow-host",
        action="append",
        default=[],
        metavar="NAME",
        help="also accept HTTP requests for this host name, for example the name of a tunnel. "
        "Bermuda has no authentication: each person with the URL can use your server",
    )
    parser.add_argument(
        "--max-requests",
        type=int,
        default=_env_int("BERMUDA_MAX_REQUESTS", DEFAULT_MAX_REQUESTS),
        help=f"the maximum number of requests to Google for each search (default: {DEFAULT_MAX_REQUESTS}, "
        "or BERMUDA_MAX_REQUESTS)",
    )
    parser.add_argument(
        "--currency",
        default=os.environ.get("BERMUDA_CURRENCY", "").strip() or "GBP",
        help="the default currency (default: GBP, or BERMUDA_CURRENCY)",
    )
    parser.add_argument("--cache-file", type=Path, help="the location of the page cache (default: ~/.cache/bermuda)")
    parser.add_argument(
        "--costs",
        type=Path,
        metavar="FILE",
        help="the cost file for total_cost (default: ~/.config/bermuda/costs.json). Edit it in bermuda-gui",
    )
    args = parser.parse_args(argv)

    currency = args.currency.strip().upper()
    if not re.fullmatch(r"[A-Z]{3}", currency):
        parser.error(f"--currency: use a 3-letter code, for example GBP or EUR, not {args.currency!r}")
    settings = ServerSettings(
        max_requests=min(max(args.max_requests, LOWEST_MAX_REQUESTS), HIGHEST_MAX_REQUESTS),
        currency=currency,
        cache_file=args.cache_file,
        costs_file=args.costs,
    )
    logging.getLogger("primp").setLevel(logging.WARNING)  # Do not write a log line for each request to Google.
    set_program("bermuda-mcp")
    searches = Searches(settings)
    server = build_server(searches)
    try:
        if args.http:
            if args.host not in ("127.0.0.1", "localhost", "::1"):
                print(
                    "bermuda-mcp: CAUTION: the server accepts requests from other computers. "
                    "Bermuda has no authentication.",
                    file=sys.stderr,
                )
            print(f"bermuda-mcp: the MCP endpoint is http://{args.host}:{args.port}/mcp", file=sys.stderr)
            server.run(
                "streamable-http",
                host=args.host,
                port=args.port,
                transport_security=http_security(args.host, args.port, args.allow_host),
            )
        else:
            server.run("stdio")
    except KeyboardInterrupt:
        pass
    finally:
        searches.cancel_all()
    return 0


if __name__ == "__main__":
    sys.exit(main())
