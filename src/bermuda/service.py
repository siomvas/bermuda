"""One search, end to end: shared by the CLI and the GUI."""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date, time, timedelta
from pathlib import Path
from typing import Any

from .airports import country_of, expand_airports, non_schengen, resolve_hubs, unknown_hubs
from .cache import PageCache, default_cache_path, default_dump_dir
from .combine import Rules, build_options
from .google import GoogleFlights
from .models import Option, Segment, TimeLimits
from .search import LegFetcher, NullReporter, Reporter, SearchBackend, day_range, search_direction


class InvalidSearch(ValueError):
    """User input that can't be searched (message is shown as-is)."""


@dataclass
class SearchParams:
    depart: tuple[date, date]
    ret: tuple[date, date] | None = None
    origin: str = "LON"
    dest: str = "SKG"
    stay: tuple[int, int] = (0, 2)
    via: str | None = None  # hubs: airports and/or country codes; None = every Schengen airport
    exclude: str = ""
    exclude_airlines: str = ""  # comma-separated IATA codes and/or names, e.g. "FR, Wizz Air"
    any_hub: bool = False  # lift the Schengen restriction: hubs from both tables, or any --via code
    allow_dest_country: bool = False  # allow hubs in the destination's country (e.g. ATH for SKG)
    min_connection: int = 150  # minutes
    airport_change: int | None = 120  # extra minutes to switch airports in a city; None = never
    one_ticket: bool = True
    arrive_by: date | None = None
    back_by: date | None = None
    # Time of day (local), None = any: first take-off no earlier than, final landing no later than.
    out_leave_after: time | None = None
    out_land_by: time | None = None
    back_leave_after: time | None = None
    back_land_by: time | None = None
    max_price: int | None = None
    cabin_bag: bool = False  # only fares whose price includes a carry-on (cabin) bag
    currency: str = "GBP"
    language: str = "en-GB"
    adults: int = 1
    workers: int = 3
    interval: float = 0.7
    cache_hours: float = 6
    refresh: bool = False
    cache_file: Path | None = None
    debug_dir: Path | None = None


@dataclass
class Plan:
    """Params resolved into concrete airports and days."""

    origins: list[str]
    dests: list[str]
    hubs: list[str]
    excluded_countries: list[str]
    depart_days: list[date]
    return_days: list[date]
    notes: list[str] = field(default_factory=list)


@dataclass
class SearchOutcome:
    params: SearchParams
    plan: Plan
    outbound: list[Option]
    inbound: list[Option] | None
    warnings: list[str]
    requests: int
    cache_hits: int

    def query_summary(self) -> dict[str, Any]:
        p, plan = self.params, self.plan
        return {
            "from": plan.origins,
            "to": plan.dests,
            "hubs": plan.hubs,
            "excluded_countries": plan.excluded_countries,
            "excluded_airlines": airline_tokens(p.exclude_airlines),
            "schengen_only": not p.any_hub,
            "depart": [p.depart[0].isoformat(), p.depart[1].isoformat()],
            "return": [d.isoformat() for d in p.ret] if p.ret else None,
            "stay": list(p.stay),
            "currency": p.currency.upper(),
            "adults": p.adults,
            "cabin_bag": p.cabin_bag,
            "fetched": date.today().isoformat(),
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
    """``"FR, Wizz Air"`` -> ``["FR", "Wizz Air"]`` (commas only: names can contain spaces)."""
    return [t.strip() for t in spec.split(",") if t.strip()]


def _words(text: str) -> str:
    return " " + " ".join(re.sub(r"[^\w]+", " ", text.casefold()).split()) + " "


def flies(segment: Segment, token: str) -> bool:
    """Is this flight on the airline ``token``: its IATA code (``FR``) or whole words of its name (``wizz``)."""
    if segment.flight.split(" ", 1)[0].upper() == token.strip().upper():
        return True
    words = _words(token)
    return words.strip() != "" and words in _words(segment.airline)


def drop_airlines(options: Sequence[Option], tokens: Sequence[str], matched: set[str] | None = None) -> list[Option]:
    """Options with no flight on any of ``tokens``; tokens that hit something are added to ``matched``."""
    kept = []
    for option in options:
        hits = {t for t in tokens for s in option.segments if flies(s, t)}
        if matched is not None:
            matched |= hits
        if not hits:
            kept.append(option)
    return kept


def resolve(params: SearchParams) -> Plan:
    first, last = params.depart
    if last < first:
        raise InvalidSearch("Outbound range ends before it starts")
    if params.ret:
        if params.ret[1] < params.ret[0]:
            raise InvalidSearch("Return range ends before it starts")
        if params.ret[0] <= first:
            raise InvalidSearch("Return dates must be after the outbound dates")
    lo, hi = params.stay
    if lo < 0 or hi < lo:
        raise InvalidSearch("Days at hub: minimum must be 0 or more and not above the maximum")
    if hi > 14:
        raise InvalidSearch("Days at hub: at most 14")

    origins = expand_airports(params.origin)
    dests = expand_airports(params.dest)
    if not origins or not dests:
        raise InvalidSearch("Enter origin and destination airports")
    ex_countries, ex_airports = _split_exclusions(params.exclude)
    if not params.allow_dest_country:
        ex_countries |= {c for c in (country_of(d) for d in dests) if c}
    ex_airports |= set(origins) | set(dests)
    try:
        hubs = resolve_hubs(params.via or None, ex_countries, ex_airports, any_hub=params.any_hub)
    except ValueError as exc:
        raise InvalidSearch(str(exc)) from None
    if not hubs:
        raise InvalidSearch("No hub airports left after exclusions")
    notes = []
    if params.any_hub:
        if odd := unknown_hubs(hubs):
            notes.append(f"Not in the hub table (used anyway): {', '.join(odd)}")
    elif odd := non_schengen(hubs):
        notes.append(f"Not in the Schengen table (used anyway): {', '.join(odd)}")
    return Plan(
        origins=origins,
        dests=dests,
        hubs=hubs,
        excluded_countries=sorted(ex_countries),
        depart_days=day_range(first, last),
        return_days=day_range(*params.ret) if params.ret else [],
        notes=notes,
    )


def time_limits(params: SearchParams) -> tuple[TimeLimits, TimeLimits]:
    """(outbound, return) time-of-day limits."""
    return (
        TimeLimits(params.out_leave_after, params.out_land_by),
        TimeLimits(params.back_leave_after, params.back_land_by),
    )


def make_backend(params: SearchParams) -> GoogleFlights:
    return GoogleFlights(
        currency=params.currency.upper(),
        language=params.language,
        adults=params.adults,
        cabin_bag=params.cabin_bag,
        min_interval=params.interval,
        debug_dir=params.debug_dir or default_dump_dir(),
    )


def run_search(
    params: SearchParams,
    reporter: Reporter | None = None,
    backend: SearchBackend | GoogleFlights | None = None,
    plan: Plan | None = None,
) -> SearchOutcome:
    """Fetch (or reuse cached) flights and build options. Raises RateLimited/ConsentRequired/Cancelled."""
    plan = plan or resolve(params)
    reporter = reporter or NullReporter()
    backend = backend or make_backend(params)
    if hasattr(backend, "on_wait") and getattr(backend, "on_wait", None) is None:
        backend.on_wait = reporter.note
    cache = PageCache(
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
    fetcher = LegFetcher(backend, cache, workers=params.workers, reporter=reporter)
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
    finally:
        cache.close()

    rules = Rules(
        stay_min=params.stay[0],
        stay_max=params.stay[1],
        min_connection=timedelta(minutes=params.min_connection),
        airport_change_buffer=None if params.airport_change is None else timedelta(minutes=params.airport_change),
        max_price=params.max_price,
    )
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
            warnings.append(f"Excluded airline matched no results (check the spelling): {', '.join(missing)}")
    return SearchOutcome(
        params=params,
        plan=plan,
        outbound=outbound,
        inbound=inbound,
        warnings=warnings,
        requests=getattr(backend, "requests_made", 0),
        cache_hits=cache.hits,
    )
