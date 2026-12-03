"""Run one full search. The CLI, the GUI and the MCP server use this module."""

from __future__ import annotations

import math
import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date, time, timedelta
from pathlib import Path
from typing import Any

from .airports import country_of, expand_airports, not_in_zone, resolve_hubs
from .cache import PageCache, default_cache_path, default_dump_dir
from .combine import Rules, SameAirports, build_options
from .costs import CostError, CostSettings, check_currency, cost_warnings, rank
from .direct import DirectFlights, fetch_direct
from .google import CABINS, MAX_AIRPORTS_PER_SIDE, GoogleFlights, RateLimited
from .models import Itinerary, Option, Segment, TimeLimits, passengers_text
from .search import LegFetcher, NullReporter, Reporter, SearchBackend, day_range, search_direction
from .searchlock import SearchLock
from .zones import DEFAULT_MIN_CONNECTION, DEFAULT_ZONE, ZoneError, get_zone


class InvalidSearch(ValueError):
    """The search input is not valid. Bermuda shows the message to the user without changes."""


@dataclass
class SearchParams:
    depart: tuple[date, date]
    ret: tuple[date, date] | None = None
    origin: str = "LON"  # Airports, metropolitan-area codes and 2-letter country codes, as for dest.
    dest: str = "SKG"  # Airports, metropolitan-area codes and 2-letter country codes.
    same_dest_airport: bool = False  # The return leaves from the airport where the outbound trip landed.
    same_home_airport: bool = False  # The return lands at the airport where the outbound trip started.
    stay: tuple[int, int] = (0, 2)
    nights: tuple[int, int] | None = None  # The nights at the destination for a round trip. None: no limit.
    via: str | None = None  # Hubs: airport codes and country codes. None: all hubs of the zone.
    exclude: str = ""
    exclude_airlines: str = ""  # IATA codes and names, with commas between them. For example: "FR, Wizz Air".
    zone: str = DEFAULT_ZONE  # The hub zone: the hubs and the rules. See the module zones.
    any_hub: bool = False  # The old name for zone="any". It applies only if zone is the default zone.
    allow_dest_country: bool = False  # Use hubs in the country of the destination (for example, ATH for SKG).
    min_connection: int | None = None  # In minutes. None: the default of the zone.
    max_connection: int | None = None  # In minutes, for a connection on the same day. None: no limit.
    airport_change: int | None = (
        120  # Extra minutes to go to a different airport in the city. None: do not change airports.
    )
    one_ticket: bool = True
    arrive_by: date | None = None
    back_by: date | None = None
    # Local time of day. None: no limit. The first takeoff is not earlier, and the last landing is not later.
    out_leave_after: time | None = None
    out_land_by: time | None = None
    back_leave_after: time | None = None
    back_land_by: time | None = None
    max_price: int | None = None
    cabin_bag: bool = False  # Only fares with a cabin bag in the price.
    total_cost: bool = False  # Rank the options by the estimated total cost (see costs.py). Off by default.
    costs: CostSettings | None = None  # The cost values for total_cost. None: no extra costs.
    direct: bool = False  # Also read the nonstop flights from home to the destination and back (see the module direct).
    currency: str = "GBP"
    language: str = "en-GB"
    adults: int = 1
    children: int = 0  # 2 to 11 years.
    infants_in_seat: int = 0  # Under 2 years, in their own seat.
    infants_on_lap: int = 0  # Under 2 years, on the lap of an adult.
    cabin: str = "economy"  # economy, premium, business or first (see google.CABINS).
    workers: int = 3
    interval: float = 0.7
    cache_hours: float = 6
    refresh: bool = False
    cache_file: Path | None = None
    debug_dir: Path | None = None


@dataclass
class Plan:
    """The search parameters, changed into airports and days."""

    origins: list[str]
    dests: list[str]
    hubs: list[str]
    excluded_countries: list[str]
    depart_days: list[date]
    return_days: list[date]
    notes: list[str] = field(default_factory=list)
    zone: str = DEFAULT_ZONE
    min_connection: int = DEFAULT_MIN_CONNECTION  # In minutes: the value of the search, or the default of the zone.


@dataclass
class SearchOutcome:
    params: SearchParams
    plan: Plan
    outbound: list[Option]
    inbound: list[Option] | None
    warnings: list[str]
    requests: int
    cache_hits: int
    direct: DirectFlights | None = None  # The nonstop flights (params.direct). None: the search did not read them.

    @property
    def passengers(self) -> str:
        """Return the passengers as text, for example "2 adults and 1 child"."""
        p = self.params
        return passengers_text(p.adults, p.children, p.infants_in_seat, p.infants_on_lap)

    @property
    def costs(self) -> CostSettings | None:
        """Return the cost values if total_cost is on. Otherwise return None."""
        return (self.params.costs or CostSettings()) if self.params.total_cost else None

    def query_summary(self) -> dict[str, Any]:
        p, plan = self.params, self.plan
        return {
            "from": plan.origins,
            "to": plan.dests,
            "same_dest_airport": p.same_dest_airport,
            "same_home_airport": p.same_home_airport,
            "hubs": plan.hubs,
            "excluded_countries": plan.excluded_countries,
            "excluded_airlines": airline_tokens(p.exclude_airlines),
            "schengen_only": plan.zone == DEFAULT_ZONE,
            "zone": plan.zone,
            "min_connection": plan.min_connection,
            "depart": [p.depart[0].isoformat(), p.depart[1].isoformat()],
            "return": [d.isoformat() for d in p.ret] if p.ret else None,
            "stay": list(p.stay),
            "nights": list(p.nights) if p.nights else None,
            "max_connection": p.max_connection,
            # The filters that change the prices in the date grid. None or False: not in use.
            "times": {
                name: t.strftime("%H:%M") if (t := getattr(p, name)) else None
                for name in ("out_leave_after", "out_land_by", "back_leave_after", "back_land_by")
            },
            "arrive_by": p.arrive_by.isoformat() if p.arrive_by else None,
            "back_by": p.back_by.isoformat() if p.back_by else None,
            "max_price": p.max_price,
            "one_ticket": p.one_ticket,
            "currency": p.currency.upper(),
            "adults": p.adults,
            "children": p.children,
            "infants_in_seat": p.infants_in_seat,
            "infants_on_lap": p.infants_on_lap,
            "passengers": self.passengers,
            "cabin": p.cabin,
            "cabin_bag": p.cabin_bag,
            "fetched": date.today().isoformat(),
            **({"total_cost": self.costs.summary()} if self.costs else {}),
        }


def _split_exclusions(spec: str) -> tuple[set[str], set[str]]:
    countries, airports = set(), set()
    for token in (t.strip().upper() for t in spec.replace(" ", ",").split(",")):
        if len(token) == 2:
            countries.add(token)
        elif token:
            airports.add(token)
    return countries, airports


def airline_tokens(spec: str) -> list[str]:
    """Divide ``"FR, Wizz Air"`` into ``["FR", "Wizz Air"]``. Only commas divide, because names can contain spaces."""
    return [t.strip() for t in spec.split(",") if t.strip()]


def _words(text: str) -> str:
    return " " + " ".join(re.sub(r"[^\w]+", " ", text.casefold()).split()) + " "


def flies(segment: Segment, token: str) -> bool:
    """Return True if this flight is on the airline ``token``: its IATA code (``FR``) or full words of its name (``wizz``)."""
    if segment.flight.split(" ", 1)[0].upper() == token.strip().upper():
        return True
    words = _words(token)
    return words.strip() != "" and words in _words(segment.airline)


def drop_airlines(options: Sequence[Option], tokens: Sequence[str], matched: set[str] | None = None) -> list[Option]:
    """Return the options with no flight on the airlines in ``tokens``. Add each token that matches a flight to ``matched``."""
    kept = []
    for option in options:
        hits = {t for t in tokens for s in option.segments if flies(s, t)}
        if matched is not None:
            matched |= hits
        if not hits:
            kept.append(option)
    return kept


def zone_of(params: SearchParams) -> str:
    """Return the name of the zone for the search. any_hub is the old name for the zone "any"."""
    return "any" if params.any_hub and params.zone == DEFAULT_ZONE else params.zone


def resolve(params: SearchParams) -> Plan:
    first, last = params.depart
    if last < first:
        raise InvalidSearch("The outbound date range ends before it starts")
    if params.ret:
        if params.ret[1] < params.ret[0]:
            raise InvalidSearch("The return date range ends before it starts")
        if params.ret[0] <= first:
            raise InvalidSearch("Return dates must be after the outbound dates")
    lo, hi = params.stay
    if lo < 0 or hi < lo:
        raise InvalidSearch("Days at the hub: the minimum must be 0 or more, and not more than the maximum")
    if hi > 14:
        raise InvalidSearch("Days at the hub: the maximum is 14")
    check_trip_rules(params)
    if params.total_cost and params.costs:
        try:
            check_currency(params.costs, params.currency)
        except CostError as exc:
            raise InvalidSearch(str(exc)) from None

    try:
        origins = expand_airports(params.origin)
        dests = expand_airports(params.dest)
    except ValueError as exc:
        raise InvalidSearch(str(exc)) from None
    if not origins or not dests:
        raise InvalidSearch("Enter the origin airport and the destination airport")
    try:
        zone = get_zone(zone_of(params))
    except ZoneError as exc:
        raise InvalidSearch(str(exc)) from None
    min_connection = zone.min_connection if params.min_connection is None else params.min_connection
    if params.max_connection is not None and params.max_connection < min_connection:
        raise InvalidSearch(
            f"Maximum connection: the value must not be less than the minimum connection ({min_connection} minutes)"
        )
    ex_countries, ex_airports = _split_exclusions(params.exclude)
    if zone.no_dest_country and not params.allow_dest_country:
        ex_countries |= {c for c in (country_of(d) for d in dests) if c}
    ex_airports |= set(origins) | set(dests)
    try:
        hubs = resolve_hubs(params.via or None, ex_countries, ex_airports, zone=zone)
    except ValueError as exc:
        raise InvalidSearch(str(exc)) from None
    if not hubs:
        raise InvalidSearch("After the exclusions, there are no hub airports")
    notes = []
    if odd := not_in_zone(zone, hubs):
        table = "the hub table" if zone.open_via else f"the zone {zone.name}"
        notes.append(f"Not in {table} (Bermuda uses them): {', '.join(odd)}")
    return Plan(
        origins=origins,
        dests=dests,
        hubs=hubs,
        excluded_countries=sorted(ex_countries),
        depart_days=day_range(first, last),
        return_days=day_range(*params.ret) if params.ret else [],
        notes=notes,
        zone=zone.name,
        min_connection=min_connection,
    )


MAX_PASSENGERS = 9
"""Google Flights accepts a maximum of 9 passengers in one search."""


def check_trip_rules(params: SearchParams) -> None:
    """Raise InvalidSearch if the nights, the connection limits, the passengers or the cabin are not valid."""
    if params.nights is not None:
        lo, hi = params.nights
        if lo < 0 or hi < lo:
            raise InvalidSearch(
                "Nights at the destination: the minimum must be 0 or more, and not more than the maximum"
            )
        if params.ret is None:
            raise InvalidSearch("Nights at the destination: this limit is only for a return trip")
    if params.max_connection is not None and params.max_connection <= 0:
        raise InvalidSearch("Maximum connection: use a number of minutes that is more than 0")
    counts = (params.adults, params.children, params.infants_in_seat, params.infants_on_lap)
    if params.adults < 1 or min(counts) < 0:
        raise InvalidSearch("Passengers: a search must have 1 adult or more, and no number can be less than 0")
    if sum(counts) > MAX_PASSENGERS:
        raise InvalidSearch(f"Passengers: Google Flights accepts a maximum of {MAX_PASSENGERS} passengers")
    if params.infants_on_lap > params.adults:
        raise InvalidSearch("Passengers: each infant on a lap must have one adult")
    if params.cabin not in CABINS:
        raise InvalidSearch(f"Cabin: use {', '.join(CABINS)}, not {params.cabin!r}")


def airport_list_note(name: str, airports: Sequence[str]) -> str | None:
    """Return a warning if a list of airports makes the search large. Else, return None.

    ``name`` is "home" or "destination".
    """
    if len(airports) <= MAX_AIRPORTS_PER_SIDE:
        return None
    groups = math.ceil(len(airports) / MAX_AIRPORTS_PER_SIDE)
    return (
        f"The {name} list has {len(airports)} airports. A query to Google can have a maximum of "
        f"{MAX_AIRPORTS_PER_SIDE} airports on each side. Thus the search sends approximately {groups} times "
        f"the requests for one {name} airport. To make the search smaller, use fewer airports."
    )


def same_airports(params: SearchParams) -> SameAirports:
    """Return the ends of the round trip that must use the same airport in the two directions."""
    return SameAirports(dest=params.same_dest_airport, home=params.same_home_airport, nights=params.nights)


def time_limits(params: SearchParams) -> tuple[TimeLimits, TimeLimits]:
    """Return the limits for the time of day: (outbound, return)."""
    return (
        TimeLimits(params.out_leave_after, params.out_land_by),
        TimeLimits(params.back_leave_after, params.back_land_by),
    )


def search_rules(params: SearchParams, plan: Plan) -> Rules:
    """Return the rules that join the legs into options. The minimum connection comes from the plan (the zone)."""
    return Rules(
        stay_min=params.stay[0],
        stay_max=params.stay[1],
        min_connection=timedelta(minutes=plan.min_connection),
        airport_change_buffer=None if params.airport_change is None else timedelta(minutes=params.airport_change),
        max_price=params.max_price,
        max_connection=None if params.max_connection is None else timedelta(minutes=params.max_connection),
    )


def make_backend(params: SearchParams) -> GoogleFlights:
    return GoogleFlights(
        currency=params.currency.upper(),
        language=params.language,
        adults=params.adults,
        children=params.children,
        infants_in_seat=params.infants_in_seat,
        infants_on_lap=params.infants_on_lap,
        cabin=params.cabin,
        cabin_bag=params.cabin_bag,
        min_interval=params.interval,
        debug_dir=params.debug_dir or default_dump_dir(),
    )


def run_search(
    params: SearchParams,
    reporter: Reporter | None = None,
    backend: SearchBackend | GoogleFlights | None = None,
    plan: Plan | None = None,
    cache: PageCache | None = None,
    lock: bool | SearchLock = True,
) -> SearchOutcome:
    """Read the flights from Google or from the cache, and make the options.

    ``cache``: use this cache, and do not close it. The estimate uses this to read the cache without a change.
    ``lock``: take the search lock before the first request to Google, and keep it until the requests end
    (see the module searchlock). A search that reads only the cache does not take the lock. The estimate
    sets False, because it sends no requests to Google. True makes a ``SearchLock`` for the default lock
    file. A program that starts the search in a different thread gives its own ``SearchLock``, made when
    the search starts. Then the lock file does not change if the environment changes before the first request.
    Raises RateLimited, ConsentRequired, Cancelled or SearchBusy.
    """
    plan = plan or resolve(params)
    reporter = reporter or NullReporter()
    backend = backend or make_backend(params)
    if hasattr(backend, "on_wait") and getattr(backend, "on_wait", None) is None:
        backend.on_wait = reporter.note
    own_cache = cache is None
    cache = cache or PageCache(
        params.cache_file or default_cache_path(),
        ttl_seconds=0 if params.refresh else params.cache_hours * 3600,
    )
    common = dict(
        hubs=plan.hubs,
        stay_min=params.stay[0],
        stay_max=params.stay[1],
        one_ticket=params.one_ticket,
        airport_change=params.airport_change is not None,
    )
    out_times, back_times = time_limits(params)
    rules = search_rules(params, plan)
    search_lock = lock if isinstance(lock, SearchLock) else SearchLock() if lock else None
    fetcher = LegFetcher(
        backend,
        cache,
        workers=params.workers,
        reporter=reporter,
        before_request=search_lock.acquire if search_lock else None,
    )
    try:
        outbound_result = search_direction(
            fetcher,
            direction="outbound",
            starts=plan.origins,
            ends=plan.dests,
            travel_days=plan.depart_days,
            times=out_times,
            **common,
        )
        if plan.return_days and (partial := getattr(reporter, "partial", None)):
            # Give the outbound options before the return search starts. The GUI shows them during the search.
            # Make them as below: the same rules, the same excluded airlines and the same order.
            early = build_options(outbound_result, plan.depart_days, rules, arrive_by=params.arrive_by, times=out_times)
            early = drop_airlines(early, airline_tokens(params.exclude_airlines))
            if params.total_cost:
                early = rank(early, params.costs or CostSettings())
            partial("outbound", early)
        inbound_result = (
            search_direction(
                fetcher,
                direction="return",
                starts=plan.dests,
                ends=plan.origins,
                travel_days=plan.return_days,
                times=back_times,
                **common,
            )
            if plan.return_days
            else None
        )
        direct = direct_phase(fetcher, params, plan) if params.direct else None
    finally:
        if search_lock is not None:
            search_lock.release()
        if own_cache:
            cache.close()

    outbound = build_options(outbound_result, plan.depart_days, rules, arrive_by=params.arrive_by, times=out_times)
    inbound = (
        build_options(inbound_result, plan.return_days, rules, arrive_by=params.back_by, times=back_times)
        if inbound_result
        else None
    )
    warnings = plan.notes + fetcher.warnings
    if airlines := airline_tokens(params.exclude_airlines):
        matched: set[str] = set()
        outbound = drop_airlines(outbound, airlines, matched)
        inbound = drop_airlines(inbound, airlines, matched) if inbound is not None else None
        if missing := [t for t in airlines if t not in matched]:
            warnings.append(
                f"These excluded airlines are not in the results (make sure that the spelling is correct): {', '.join(missing)}"
            )
    if params.total_cost:
        costs = params.costs or CostSettings()
        outbound = rank(outbound, costs)
        inbound = rank(inbound, costs) if inbound is not None else None
        warnings += cost_warnings(costs, [*outbound, *(inbound or [])])
    return SearchOutcome(
        params=params,
        plan=plan,
        outbound=outbound,
        inbound=inbound,
        warnings=warnings,
        requests=getattr(backend, "requests_made", 0),
        cache_hits=cache.hits,
        direct=direct,
    )


def search_direct(fetcher: LegFetcher, params: SearchParams, plan: Plan) -> DirectFlights:
    """Read the nonstop flights from home to the destination and back, with the limits of the search.

    See the module direct. The estimate also uses this function, with a backend that only counts the requests.
    """
    out_times, back_times = time_limits(params)
    airlines = airline_tokens(params.exclude_airlines)

    def excluded(itin: Itinerary) -> bool:
        return any(flies(s, t) for s in itin.segments for t in airlines)

    limits = dict(max_price=params.max_price, excluded=excluded)
    outbound = fetch_direct(
        fetcher,
        direction="outbound",
        starts=plan.origins,
        ends=plan.dests,
        days=plan.depart_days,
        times=out_times,
        last_day=params.arrive_by,
        **limits,
    )
    inbound = None
    if plan.return_days:
        inbound = fetch_direct(
            fetcher,
            direction="return",
            starts=plan.dests,
            ends=plan.origins,
            days=plan.return_days,
            times=back_times,
            last_day=params.back_by,
            **limits,
        )
    return DirectFlights.ordered(outbound, inbound, (params.costs or CostSettings()) if params.total_cost else None)


def direct_phase(fetcher: LegFetcher, params: SearchParams, plan: Plan) -> DirectFlights:
    """Read the direct flights after the trips through a hub. A rate limit in this phase does not stop the search."""
    try:
        return search_direct(fetcher, params, plan)
    except RateLimited:
        problem = (
            "Google refused the requests for the direct flights again and again. The trips through a hub are complete. "
            "To compare them with the direct flights, wait some minutes and do the search again."
        )
        fetcher.warnings.append(problem)
        return DirectFlights([], [] if plan.return_days else None, problem)
