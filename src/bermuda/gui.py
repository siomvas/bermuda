"""A small local GUI. ``bermuda-gui`` serves one HTML page on 127.0.0.1 and opens it in the browser.

The GUI uses only the standard library (http.server and threads). Each search runs in a
background thread. The page asks ``/api/job/<id>`` for the progress at intervals, and it
receives the results as compact JSON.

``/api/job/<id>/trip.txt`` and ``trip.ics`` share one trip: as text, and as a calendar file (see the module share).

If a search in a different program (the CLI or the MCP server) has the search lock, the GUI does not
start a search that must send requests to Google. ``/api/search`` then replies with HTTP 409 and the
owner of the lock. See the module searchlock.
"""

from __future__ import annotations

import argparse
import io
import json
import re
import sys
import threading
import time
import traceback
import uuid
import webbrowser
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date
from datetime import time as dtime
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib import resources
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.parse import parse_qs, urlparse

from . import __version__
from .airlines import ticket_link
from .airports import (
    CITY_GROUPS,
    COUNTRY_NAMES,
    SCHENGEN_AIRPORTS,
    city_name,
    country_names,
    country_of,
    expand_airports,
    known_airports,
)
from .costs import CostError, CostSettings, default_costs_path, estimate, load_costs, save_costs
from .dates import DateRangeError, parse_time
from .direct import DirectFlights, write_direct_rows
from .estimate import estimate_search
from .google import CABINS, Cancelled, ConsentRequired, RateLimited
from .history import History, HistoryError
from .models import Itinerary, Option, passengers_text
from .report import json_document, write_csv
from .searchlock import SearchBusy, SearchLock, current_owner, set_program
from .service import (
    InvalidSearch,
    Plan,
    SearchOutcome,
    SearchParams,
    airport_list_note,
    make_backend,
    resolve,
    run_search,
    same_airports,
)
from .share import Trip, file_name, trip_ics, trip_text
from .zones import DEFAULT_ZONE, Zone, ZoneData, ZoneError, builtin, caution, load

if TYPE_CHECKING:
    from .watch import Watcher

MAX_BODY = 64 * 1024
KEEP_JOBS = 5
PREVIOUS_SEARCH_WAIT = 45.0
"""Seconds that a new search waits for the previous search of this program to stop. A request to Google stops after 30 s."""


# --------------------------------------------------------------------------- progress


class JobReporter:
    """Keep the progress from the fetcher threads. The page reads it at intervals."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.phases: list[dict[str, Any]] = []
        self.notes: list[str] = []
        self.early: list[Option] | None = None  # The outbound options, before the return search ends.
        self._current: int | None = None

    def start(self, label: str, total: int) -> None:
        with self._lock:
            self.phases.append({"label": label, "done": 0, "total": total})
            self._current = len(self.phases) - 1

    def advance(self, n: int = 1) -> None:
        with self._lock:
            if self._current is not None:
                self.phases[self._current]["done"] += n

    def add_total(self, n: int) -> None:
        with self._lock:
            if self._current is not None:
                self.phases[self._current]["total"] += n

    def finish(self) -> None:
        with self._lock:
            self._current = None

    def note(self, message: str) -> None:
        with self._lock:
            self.notes.append(message)

    def partial(self, direction: str, options: list[Option]) -> None:
        if direction == "outbound":
            with self._lock:
                self.early = options

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return {"phases": [dict(p) for p in self.phases], "notes": list(self.notes[-5:])}


# --------------------------------------------------------------------------- jobs


SEARCH_THREAD_PREFIX = "bermuda-search-"
"""The start of the name of each search thread. The tests use it to find the searches that continue."""


@dataclass
class Job:
    id: str
    params: SearchParams
    plan: Plan
    backend: Any
    reporter: JobReporter = field(default_factory=JobReporter)
    state: str = "running"  # running, done, error or cancelled.
    error: str | None = None
    busy: bool = False  # True if the search stopped because a different program has the search lock.
    outcome: SearchOutcome | None = None
    result: dict[str, Any] | None = None
    started: float = field(default_factory=time.time)
    finished: float | None = None
    thread: threading.Thread | None = field(default=None, repr=False)
    # The search lock. start_params makes it, thus its file is the lock file at the start of the search.
    lock: SearchLock | None = field(default=None, repr=False)
    # The form values of a search from the page. A search with form values goes into the history (Recent).
    form: dict[str, Any] | None = field(default=None, repr=False)

    def status(self) -> dict[str, Any]:
        body: dict[str, Any] = {
            "id": self.id,
            "state": self.state,
            "error": self.error,
            "elapsed": round((self.finished or time.time()) - self.started, 1),
            # "outbound": the page can read the outbound options at /api/job/<id>/partial during the search.
            "partial": "outbound" if self.reporter.early is not None else None,
            **self.reporter.snapshot(),
        }
        if self.state == "done":
            body["result"] = self.result
        return body


class App:
    def __init__(
        self,
        backend_factory: Callable[[SearchParams], Any] = make_backend,
        cache_file: Path | None = None,
        costs_file: Path | None = None,
        history: History | None = None,
    ) -> None:
        self.backend_factory = backend_factory
        self.cache_file = cache_file
        self.costs_file = costs_file  # None: the default file (costs.default_costs_path).
        self.history = history or History()  # The saved searches (Recent). The file opens at the first use.
        self.watcher: Watcher | None = None  # The price watch (see the module watch). Watcher() sets it.
        self.jobs: dict[str, Job] = {}
        self._lock = threading.Lock()

    def start(self, payload: dict[str, Any]) -> Job:
        return self.start_params(params_from_json(payload), form=saved_form(payload))

    def start_params(self, params: SearchParams, form: dict[str, Any] | None = None) -> Job:
        """Start the search in a background thread. The MCP server also uses this function.

        ``form``: the form values of the page. Then the search goes into the history when it ends.
        Raise SearchBusy if a different program has the search lock, and the search must send requests to Google.
        """
        params.cache_file = self.cache_file
        if params.total_cost:
            try:
                params.costs = load_costs(self.costs_file)
            except CostError as exc:
                raise InvalidSearch(str(exc)) from None
        plan = resolve(params)
        # Find the lock file in this thread, now. The search thread can start later, after a change of the
        # environment (for example XDG_CACHE_HOME in the tests). Then it must use the same file.
        search_lock = SearchLock()
        self._check_lock(params, plan, search_lock)
        with self._lock:
            for job in self.jobs.values():  # One search at a time: a new search replaces the old search.
                if job.state == "running":
                    self._cancel(job)
            # A cancelled search keeps the search lock until its threads stop. The new search waits for them.
            previous = [j.thread for j in self.jobs.values() if j.thread is not None and j.thread.is_alive()]
            if self.watcher is not None:  # A check of the price watch stops for the search of the user.
                previous += self.watcher.give_way()
            job = Job(id=uuid.uuid4().hex[:12], params=params, plan=plan, backend=self.backend_factory(params))
            job.lock = search_lock
            job.form = form
            job.thread = threading.Thread(
                target=self._run, args=(job, previous), daemon=True, name=f"{SEARCH_THREAD_PREFIX}{job.id}"
            )
            self.jobs[job.id] = job
            for old in list(self.jobs)[:-KEEP_JOBS]:
                del self.jobs[old]
        job.thread.start()
        return job

    def _check_lock(self, params: SearchParams, plan: Plan, search_lock: SearchLock) -> None:
        """Raise SearchBusy if a different program has the search lock, and this search must send requests to Google.

        A search that reads only the cache does not need the lock. The estimate tells if the cache has all pages.
        """
        owner = current_owner(search_lock.path)
        if owner is None or owner.this_process:
            return
        if estimate_search(params, self.backend_factory(params), plan=plan).requests_max == 0:
            return
        raise SearchBusy(owner)

    def estimate(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Return the estimate for a search: the requests, the pages in the cache and the time. Send no requests."""
        params = params_from_json(payload)
        params.cache_file = self.cache_file
        plan = resolve(params)
        return {**estimate_search(params, self.backend_factory(params), plan=plan).to_dict(), "hubs": len(plan.hubs)}

    def get(self, job_id: str) -> Job | None:
        with self._lock:
            return self.jobs.get(job_id)

    def cancel(self, job_id: str) -> bool:
        job = self.get(job_id)
        if job is None:
            return False
        self._cancel(job)
        return True

    def cancel_all(self) -> None:
        for job in list(self.jobs.values()):
            self._cancel(job)
        if self.watcher is not None:
            self.watcher.stop()

    def searching(self) -> bool:
        """Return True if a search runs."""
        return any(job.state == "running" for job in list(self.jobs.values()))

    def partial(self, job: Job) -> dict[str, Any] | None:
        """Return the outbound options of a search that continues, in the format of the result. "return" is None."""
        early = job.reporter.early
        if early is None:
            return None
        outcome = SearchOutcome(job.params, job.plan, early, None, [], getattr(job.backend, "requests_made", 0), 0)
        return {**serialize(outcome), "partial": True}

    def _cancel(self, job: Job) -> None:
        if job.state == "running":
            cancel = getattr(job.backend, "cancel", None)
            if cancel is not None:
                cancel()
            job.state = "cancelled"
            job.finished = time.time()

    def _run(self, job: Job, previous: list[threading.Thread] | None = None) -> None:
        try:
            if waits := [t for t in previous or [] if t.is_alive()]:
                job.reporter.note("Bermuda waits for the previous search to stop.")
                for thread in waits:
                    thread.join(PREVIOUS_SEARCH_WAIT)
            if job.state != "running":
                return
            lock = job.lock if job.lock is not None else True
            outcome = run_search(job.params, job.reporter, backend=job.backend, plan=job.plan, lock=lock)
            if job.state == "running":
                job.outcome = outcome
                job.result = serialize(outcome)
                job.state = "done"
                self._remember(job)
        except Cancelled:
            job.state = "cancelled"
        except (RateLimited, ConsentRequired) as exc:
            job.state, job.error = "error", str(exc)
            if self.watcher is not None:  # The price watch also stops until tomorrow.
                self.watcher.pause(
                    "Google showed a consent page."
                    if isinstance(exc, ConsentRequired)
                    else "Google limited the requests from this computer."
                )
        except SearchBusy as exc:  # A different program took the lock after the check in start_params.
            job.state, job.error, job.busy = "error", str(exc), True
        except Exception as exc:  # Show the error in the page. Do not stop without a message.
            traceback.print_exc()
            job.state, job.error = "error", f"An error occurred: {exc}"
        finally:
            job.finished = job.finished or time.time()

    def _remember(self, job: Job) -> None:
        """Add the search to the history. An error of the history file does not stop the search."""
        if job.form is None or job.outcome is None:
            return
        try:
            self.history.record(job.params, job.outcome, job.form)
        except (HistoryError, OSError, ValueError) as exc:
            job.reporter.note(f"Bermuda cannot keep this search in the Recent list: {exc}")


# --------------------------------------------------------------------------- input / output


def _date(value: Any, name: str, required: bool = False) -> date | None:
    if value in (None, ""):
        if required:
            raise InvalidSearch(f"{name}: a value is necessary")
        return None
    try:
        return date.fromisoformat(str(value))
    except ValueError:
        raise InvalidSearch(f"{name}: not a date ({value!r})") from None


def _time(value: Any, name: str) -> dtime | None:
    if value in (None, ""):
        return None
    try:
        return parse_time(str(value))
    except DateRangeError:
        raise InvalidSearch(f"{name}: not a time ({value!r}). Use HH:MM.") from None


def _int(value: Any, name: str, default: int | None, lo: int = 0, hi: int = 10_000) -> int | None:
    if value in (None, ""):
        return default
    try:
        number = int(value)
    except (TypeError, ValueError):
        raise InvalidSearch(f"{name}: not a whole number ({value!r})") from None
    if not lo <= number <= hi:
        raise InvalidSearch(f"{name}: must be between {lo} and {hi}")
    return number


def _text(value: Any, default: str = "") -> str:
    text = str(value or default).strip()
    if not re.fullmatch(r"[A-Za-z, ]*", text):
        raise InvalidSearch(f"Use airport codes or country codes with commas between them, not {text!r}")
    return text


def _route(value: Any, default: str = "") -> str:
    """Return the text of the From field or the To field. It can also have nearby codes, for example SKG+150."""
    text = str(value or default).strip()
    if not re.fullmatch(r"[A-Za-z0-9+, ]*", text):
        raise InvalidSearch(
            f"Use airport codes or country codes with commas between them (or SKG+150 for nearby airports), not {text!r}"
        )
    return text


def _hub_picks(value: Any) -> str | None:
    """Return the hubs selected in the hub list of the GUI: a list of airport codes. An empty list means all hubs."""
    if value in (None, ""):
        return None
    if not isinstance(value, list) or len(value) > 500:
        raise InvalidSearch("Hub list: the value must be a list of airport codes")
    codes = []
    for item in value:
        if not isinstance(item, str) or not re.fullmatch(r"[A-Za-z]{3}", item):
            raise InvalidSearch(f"Hub list: {item!r} is not an airport code")
        codes.append(item.upper())
    return ",".join(codes) or None


def _zone(d: dict[str, Any]) -> str:
    """Return the name of the hub zone. A form of version 1.2 sends schengen_only (true or false), and no zone."""
    value = d.get("zone")
    if value in (None, ""):
        return DEFAULT_ZONE if d.get("schengen_only", True) else "any"
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z][A-Za-z0-9-]{0,31}", value):
        raise InvalidSearch(f"Zone: {value!r} is not a zone name")
    return value.lower()


def _nights(d: dict[str, Any]) -> tuple[int, int] | None:
    """Return the range of nights at the destination. Empty fields: no limit. One field alone is the minimum or the maximum."""
    lo = _int(d.get("nights_min"), "Nights at the destination (minimum)", None, 0, 365)
    hi = _int(d.get("nights_max"), "Nights at the destination (maximum)", None, 0, 365)
    if lo is None and hi is None:
        return None
    return (lo or 0, 365 if hi is None else hi)


def _cabin(value: Any) -> str:
    if value in (None, ""):
        return "economy"
    if value not in CABINS:
        raise InvalidSearch(f"Cabin: use {', '.join(CABINS)}")
    return value


def params_from_json(d: dict[str, Any]) -> SearchParams:
    depart = (_date(d.get("depart_from"), "Outbound from", True), _date(d.get("depart_to"), "Outbound to", True))
    ret = None
    if d.get("return_from") or d.get("return_to"):
        ret = (_date(d.get("return_from"), "Return from", True), _date(d.get("return_to"), "Return to", True))
    currency = _text(d.get("currency"), "GBP").upper()
    if not re.fullmatch(r"[A-Z]{3}", currency):
        raise InvalidSearch("Currency: use a 3-letter code, for example GBP or EUR")
    allow_change = d.get("airport_change_allowed", True)
    # The default zone (schengen): the "Only these hubs" text limits the hubs. The other zones: the hub
    # list limits the hubs. If no hub is selected in the list, Bermuda uses all hubs of the zone.
    zone = _zone(d)
    hub_list = zone != DEFAULT_ZONE
    return SearchParams(
        depart=depart,  # type: ignore[arg-type]
        ret=ret,  # type: ignore[arg-type]
        origin=_route(d.get("origin"), "LON") or "LON",
        dest=_route(d.get("dest"), "SKG") or "SKG",
        same_dest_airport=bool(d.get("same_dest_airport", False)),
        same_home_airport=bool(d.get("same_home_airport", False)),
        stay=(
            _int(d.get("stay_min"), "Days at the hub (minimum)", 0, 0, 14),
            _int(d.get("stay_max"), "Days at the hub (maximum)", 2, 0, 14),
        ),  # type: ignore[arg-type]
        nights=_nights(d) if ret else None,
        via=_hub_picks(d.get("hub_picks")) if hub_list else (_text(d.get("via")) or None),
        exclude=_text(d.get("exclude")),
        zone=zone,
        allow_dest_country=bool(d.get("allow_dest_country", False)),
        min_connection=_int(d.get("min_connection"), "Minimum connection", None, 0, 24 * 60),
        max_connection=_int(d.get("max_connection"), "Maximum connection", None, 1, 24 * 60),
        airport_change=_int(d.get("airport_change"), "Airport change", 120, 0, 24 * 60) if allow_change else None,
        one_ticket=bool(d.get("one_ticket", True)),
        arrive_by=_date(d.get("arrive_by"), "Land at destination by"),
        back_by=_date(d.get("back_by"), "Back home by"),
        # The page does not send the four times: it filters the flight times of the results itself. Thus the
        # search keeps all flights. Other clients of /api/search can still send the times.
        out_leave_after=_time(d.get("out_leave_after"), "Outbound: leave after"),
        out_land_by=_time(d.get("out_land_by"), "Outbound: land by"),
        back_leave_after=_time(d.get("back_leave_after"), "Return: leave after"),
        back_land_by=_time(d.get("back_land_by"), "Return: land by"),
        max_price=_int(d.get("max_price"), "Maximum price", None, 1, 100_000),
        cabin_bag=bool(d.get("cabin_bag", False)),
        total_cost=bool(d.get("total_cost", False)),
        direct=bool(d.get("direct", False)),  # The page sends this value. The default of its form is True.
        currency=currency,
        adults=_int(d.get("adults"), "Adults", 1, 1, 9),  # type: ignore[arg-type]
        children=_int(d.get("children"), "Children", 0, 0, 8),  # type: ignore[arg-type]
        infants_in_seat=_int(d.get("infants_in_seat"), "Infants in a seat", 0, 0, 8),  # type: ignore[arg-type]
        infants_on_lap=_int(d.get("infants_on_lap"), "Infants on a lap", 0, 0, 8),  # type: ignore[arg-type]
        cabin=_cabin(d.get("cabin")),
        refresh=bool(d.get("refresh", False)),
    )


def _place(key: str) -> str:
    return key if key in CITY_GROUPS else city_name(key)


def serialize(outcome: SearchOutcome) -> dict[str, Any]:
    """Return a compact result: one table of legs, and options that refer to the legs by index.

    Each leg has "link" (the Google Flights search) and "airline_link" (the website of the airline that sells the
    ticket, or None if Bermuda does not know the airline).
    """
    legs: list[dict[str, Any]] = []
    index: dict[tuple, int] = {}
    adults = outcome.params.adults

    def leg_ref(itin: Itinerary) -> int:
        key = (itin.identity(), itin.price)
        if key not in index:
            index[key] = len(legs)
            airline = ticket_link(itin, adults)
            legs.append({
                "segs": [
                    [s.origin, s.destination, s.depart.isoformat(timespec="minutes"),
                     s.arrive.isoformat(timespec="minutes"), s.flight, s.airline]
                    for s in itin.segments
                ],
                "price": itin.price,
                "link": itin.link,
                "airline_link": airline.to_dict() if airline else None,
            })  # fmt: skip
        return index[key]

    places: dict[str, str] = {}
    costs = outcome.costs

    def option(o: Option) -> dict[str, Any]:
        places.setdefault(o.hub_city, _place(o.hub_city))
        return {
            "p": o.price,
            "d": o.travel_date.isoformat(),
            "h": o.hub,
            "hc": o.hub_city,
            "s": o.stay_days,
            "m": int(o.connection.total_seconds() // 60),
            "t": len(o.legs),
            "l": [leg_ref(leg) for leg in o.legs],
            "a": o.arrive.isoformat(timespec="minutes"),
            "u": int(o.duration.total_seconds() // 60),
            **(_estimate_fields(o, costs) if costs else {}),
        }

    outbound = [option(o) for o in outcome.outbound]
    inbound = [option(o) for o in outcome.inbound] if outcome.inbound is not None else None
    direct = {"direct": direct_json(outcome.direct, leg_ref, costs)} if outcome.direct is not None else {}
    known = known_airports()
    airports = {
        code: known[code][0] for leg in legs for seg in leg["segs"] for code in (seg[0], seg[1]) if code in known
    }
    return {
        "query": outcome.query_summary(),
        "currency": outcome.params.currency.upper(),
        "outbound": outbound,
        "return": inbound,
        "legs": legs,
        "places": places,
        "groups": {k: "/".join(CITY_GROUPS[k]) for k in places if k in CITY_GROUPS},
        "airports": airports,
        "warnings": outcome.warnings,
        "requests": outcome.requests,
        "cache_hits": outcome.cache_hits,
        **direct,
    }


def direct_json(
    direct: DirectFlights, leg_ref: Callable[[Itinerary], int], costs: CostSettings | None
) -> dict[str, Any]:
    """Return the direct flights for the page, in the compact format of the options (see ``serialize``).

    Each flight has "p" (the price), "d" (the date), "l" (one index in the table of legs), "a" (the landing) and
    "u" (the minutes from the takeoff to the landing, in local times). With total cost, also "e", "c" and "q".
    "problem" is the reason if Bermuda could not read the direct flights, else None.
    """

    def flight(o: Any) -> dict[str, Any]:
        return {
            "p": o.price,
            "d": o.travel_date.isoformat(),
            "l": [leg_ref(o.flight)],
            "a": o.arrive.isoformat(timespec="minutes"),
            "u": int(o.duration.total_seconds() // 60),
            **(_estimate_fields(o, costs) if costs else {}),
        }

    return {
        "outbound": [flight(o) for o in direct.outbound],
        "return": [flight(o) for o in direct.inbound] if direct.inbound is not None else None,
        "problem": direct.problem,
    }


def _position(query: dict[str, list[str]], name: str, size: int) -> int:
    """Return the position of an option in a list of the result, from the query of a share link."""
    value = (query.get(name) or [""])[0]
    if not re.fullmatch(r"\d{1,6}", value):
        raise InvalidSearch(f"{name}: not a position in the list ({value!r})")
    if int(value) >= size:
        raise InvalidSearch(f"{name}: the list has no option {value}")
    return int(value)


def trip_of(job: Job, query: dict[str, list[str]]) -> Trip:
    """Return the trip that the page shares. ``out`` and ``back`` are the positions of the two options in the lists
    of the result, thus the server uses the options that the page shows, after the filters of the page.

    If the return search stopped, the page has only the outbound options of /api/job/<id>/partial. Then ``back`` is
    not in the query. Raise LookupError if the job has no options.
    """
    if job.outcome is not None:
        outbound, inbound = job.outcome.outbound, job.outcome.inbound
    elif job.reporter.early is not None:
        outbound, inbound = job.reporter.early, None
    else:
        raise LookupError("There are no results at this time")
    out = outbound[_position(query, "out", len(outbound))]
    back = inbound[_position(query, "back", len(inbound))] if "back" in query and inbound is not None else None
    if "back" in query and back is None:
        raise InvalidSearch("back: this search has no return options")
    p = job.params
    passengers = passengers_text(p.adults, p.children, p.infants_in_seat, p.infants_on_lap)
    return Trip(out, back, p.currency.upper(), p.adults, back is None and p.ret is not None, passengers)


def airport_list(spec: str, name: str) -> dict[str, Any]:
    """Return the airports for the From field or the To field, with their countries and a warning.

    ``name`` is "home" or "destination".
    """
    try:
        airports = expand_airports(_route(spec))
    except ValueError as exc:
        raise InvalidSearch(str(exc)) from None
    countries = sorted({c for c in map(country_of, airports) if c})
    known, names = known_airports(), country_names()
    return {
        "airports": airports,
        "names": {a: city_name(a) for a in airports if a in known},
        "countries": {c: names.get(c, c) for c in countries},
        "warning": airport_list_note(name, airports),
    }


def _estimate_fields(o: Option, costs: CostSettings) -> dict[str, Any]:
    """Return the estimated total "e", its parts "c" (bags, nights, airport change, time) and "q": the airlines with no bag fee."""
    est = estimate(o, costs)
    return {"e": est.total, "c": [est.bags, est.nights, est.airport_change, est.time], "q": list(est.no_fee)}


def default_form(today: date | None = None) -> dict[str, Any]:
    """Return the default values for the form: the dates of the next Christmas trip (leave on 15-22 Dec, return on
    7-15 Jan). The route is empty: the user enters it. After a search, the page keeps the values of the user."""
    today = today or date.today()
    year = today.year if today <= date(today.year, 12, 15) else today.year + 1
    return {
        "origin": "",
        "dest": "",
        "same_dest_airport": False,
        "same_home_airport": False,
        "depart_from": date(year, 12, 15).isoformat(),
        "depart_to": date(year, 12, 22).isoformat(),
        "return_from": date(year + 1, 1, 7).isoformat(),
        "return_to": date(year + 1, 1, 15).isoformat(),
        "stay_min": 0,
        "stay_max": 2,
        "nights_min": "",  # Empty: no limit.
        "nights_max": "",
        "via": "",
        "exclude": "",
        "zone": DEFAULT_ZONE,
        "allow_dest_country": False,
        "hub_picks": [],
        "min_connection": "",  # Empty: the default of the zone.
        "max_connection": "",  # Empty: no limit.
        "airport_change_allowed": True,
        "airport_change": 120,
        "one_ticket": True,
        "arrive_by": "",
        "back_by": "",
        "max_price": "",
        "cabin_bag": False,
        "total_cost": False,
        "direct": True,
        "currency": "GBP",
        "adults": 1,
        "children": 0,
        "infants_in_seat": 0,
        "infants_on_lap": 0,
        "cabin": "economy",
        "refresh": False,
    }


def zone_json(zone: Zone) -> dict[str, Any]:
    """Return a zone for the page. Each section of the hub list is a title and a list of airport codes."""
    return {
        "name": zone.name,
        "title": zone.title,
        "description": zone.description,
        "hubs": len(zone.hubs),
        "sections": [{"title": title, "hubs": list(codes)} for title, codes in zone.sections],
        "min_connection": zone.min_connection,
        "no_dest_country": zone.no_dest_country,
        "caution": caution(zone),
    }


def defaults_json() -> dict[str, Any]:
    """Return the data for /api/defaults. If the user zone file is not valid, use the built-in zones and give the error."""
    error = None
    try:
        data: ZoneData = load()
    except ZoneError as exc:
        data, error = builtin(), str(exc)
    hubs = [
        {"code": c, "city": city, "country": cc, "schengen": c in SCHENGEN_AIRPORTS}
        for c, (city, cc) in data.hubs.items()
    ]
    return {
        "form": default_form(),
        "hubs": hubs,
        "countries": {**COUNTRY_NAMES, **data.countries},
        "zones": [zone_json(z) for z in data.zones.values()],
        "default_zone": DEFAULT_ZONE,
        "zone_error": error,
        "version": __version__,
    }


# --------------------------------------------------------------------------- saved searches (Recent)


def saved_form(payload: dict[str, Any]) -> dict[str, Any]:
    """Return the form values of a search from the page, for the history: the fields of the form only."""
    keys = {*default_form(), "has_return"}
    return {k: v for k, v in payload.items() if k in keys}


def recent_api(app: App, method: str, path: str, payload: Any) -> tuple[int, Any]:
    """Reply to the requests of the Recent list. Return the HTTP status and the JSON body.

    GET /api/history: the saved searches and the state of the price watch. POST /api/history/remove {"key"}: remove
    one saved search. The price watch (see the module watch): GET /api/watch gives its state. POST /api/watch/estimate
    {"key"}, /api/watch/set {"key", "target"}, /api/watch/stop {"key"}, /api/watch/check, /api/watch/settings
    {"checks_per_day"} and /api/watch/seen (the page showed the notifications).
    """
    from .watch import WatchError

    watcher = app.watcher
    body = payload if isinstance(payload, dict) else {}
    key = body.get("key")
    try:
        if method == "GET" and path == "/api/history":
            return HTTPStatus.OK, {"searches": app.history.searches(), "watch": watch_status(app)}
        if method == "GET" and path == "/api/watch":
            return HTTPStatus.OK, watch_status(app)
        if method != "POST":
            return HTTPStatus.NOT_FOUND, {"error": "not found"}
        needs_key = path in ("/api/history/remove", "/api/watch/estimate", "/api/watch/set", "/api/watch/stop")
        if needs_key and not isinstance(key, str):
            return HTTPStatus.BAD_REQUEST, {"error": "Give the key of the saved search"}
        if path == "/api/history/remove":
            if watcher is not None:
                watcher.unwatch(key)
            return HTTPStatus.OK, {"ok": app.history.remove(key)}
        if watcher is None:
            if path.startswith("/api/watch/"):
                return HTTPStatus.CONFLICT, {"error": "The price watch is off in this program."}
            return HTTPStatus.NOT_FOUND, {"error": "not found"}
        if path == "/api/watch/estimate":
            return HTTPStatus.OK, watcher.estimate(key)
        if path == "/api/watch/set":
            return HTTPStatus.OK, {"ok": True, **watcher.watch(key, body.get("target"))}
        if path == "/api/watch/stop":
            return HTTPStatus.OK, {"ok": watcher.unwatch(key)}
        if path == "/api/watch/check":
            return HTTPStatus.OK, {"ok": True, "searches": watcher.check_now()}
        if path == "/api/watch/settings":
            watcher.set_checks_per_day(body.get("checks_per_day"))
            return HTTPStatus.OK, watch_status(app)
        if path == "/api/watch/seen":
            app.history.seen()
            return HTTPStatus.OK, {"ok": True}
    except WatchError as exc:
        return HTTPStatus.CONFLICT if path == "/api/watch/check" else HTTPStatus.BAD_REQUEST, {"error": str(exc)}
    except HistoryError as exc:
        return HTTPStatus.INTERNAL_SERVER_ERROR, {"error": str(exc)}
    return HTTPStatus.NOT_FOUND, {"error": "not found"}


def watch_status(app: App) -> dict[str, Any]:
    """Return the state of the price watch for the page. {"on": false} if this program does not watch prices."""
    return app.watcher.status() if app.watcher is not None else {"on": False}


# --------------------------------------------------------------------------- HTTP


def _index_html() -> bytes:
    return resources.files("bermuda").joinpath("static/index.html").read_bytes()


class Handler(BaseHTTPRequestHandler):
    app: App  # make_server sets this on the subclass that it makes.
    server_version = f"bermuda/{__version__}"

    def log_message(self, format: str, *args: Any) -> None:  # Do not write each request to the terminal.
        pass

    # Reply only to requests for localhost. This stops DNS-rebinding attacks.
    def _host_ok(self) -> bool:
        host = (self.headers.get("Host") or "").rsplit(":", 1)[0].strip("[]")
        return host in ("127.0.0.1", "localhost", "::1")

    def _send(self, status: int, body: bytes, content_type: str, extra: dict[str, str] | None = None) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _json(self, status: int, data: Any) -> None:
        self._send(status, json.dumps(data).encode(), "application/json")

    def _job_or_404(self, job_id: str) -> Job | None:
        job = self.app.get(job_id)
        if job is None:
            self._json(
                HTTPStatus.NOT_FOUND, {"error": "Bermuda cannot find this search. Possibly the GUI started again."}
            )
        return job

    def do_GET(self) -> None:
        if not self._host_ok():
            return self._json(HTTPStatus.FORBIDDEN, {"error": "forbidden"})
        path = urlparse(self.path).path
        if path in ("/", "/index.html"):
            return self._send(HTTPStatus.OK, _index_html(), "text/html; charset=utf-8")
        if path == "/api/defaults":
            return self._json(HTTPStatus.OK, defaults_json())
        if path == "/api/airports":  # ?from=LON or ?to=GR: the airports for one field of the Route.
            query = parse_qs(urlparse(self.path).query)
            name = "home" if "from" in query else "destination"
            try:
                return self._json(HTTPStatus.OK, airport_list((query.get("from") or query.get("to") or [""])[0], name))
            except InvalidSearch as exc:
                return self._json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
        if path == "/api/costs":
            file = self.app.costs_file or default_costs_path()
            try:
                costs = load_costs(file)
            except CostError as exc:  # The page shows the error. A save writes a correct file.
                body = {"costs": CostSettings().to_dict(), "path": str(file), "found": True, "error": str(exc)}
                return self._json(HTTPStatus.OK, body)
            return self._json(HTTPStatus.OK, {"costs": costs.to_dict(), "path": str(file), "found": costs.found})
        if path.startswith(("/api/history", "/api/watch")):
            return self._json(*recent_api(self.app, "GET", path, None))
        if m := re.fullmatch(r"/api/job/([0-9a-f]+)", path):
            if job := self._job_or_404(m.group(1)):
                self._json(HTTPStatus.OK, job.status())
            return None
        if m := re.fullmatch(r"/api/job/([0-9a-f]+)/partial", path):
            if job := self._job_or_404(m.group(1)):
                partial = self.app.partial(job)
                if partial is None:
                    return self._json(HTTPStatus.CONFLICT, {"error": "The outbound options are not ready"})
                self._json(HTTPStatus.OK, partial)
            return None
        if m := re.fullmatch(r"/api/job/([0-9a-f]+)/trips\.(csv|json)", path):
            job = self._job_or_404(m.group(1))
            if job is None:
                return None
            if job.outcome is None:
                return self._json(HTTPStatus.CONFLICT, {"error": "There are no results at this time"})
            o = job.outcome
            options = [*o.outbound, *(o.inbound or [])]
            dests = "-".join(o.plan.dests) if len(o.plan.dests) <= 3 else f"{len(o.plan.dests)}-airports"
            name = f"trips-{dests}-{date.today().isoformat()}.{m.group(2)}"
            disposition = {"Content-Disposition": f'attachment; filename="{name}"'}
            if m.group(2) == "csv":
                buf = io.StringIO()
                write_csv(buf, options, o.params.currency, o.costs, o.params.adults)
                if o.direct is not None:  # The direct flights come after the options, with an empty hub.
                    write_direct_rows(buf, o.direct.all, o.params.currency, o.costs, o.params.adults)
                return self._send(HTTPStatus.OK, buf.getvalue().encode(), "text/csv; charset=utf-8", disposition)
            doc = json_document(
                o.query_summary(), o.outbound, o.inbound or [], o.params.currency, same_airports(o.params), o.costs
            )
            if o.direct is not None:
                doc["direct"] = o.direct.to_dict(o.params.currency, o.params.adults, same_airports(o.params), o.costs)
            return self._send(HTTPStatus.OK, json.dumps(doc, indent=2).encode(), "application/json", disposition)
        if m := re.fullmatch(r"/api/job/([0-9a-f]+)/trip\.(txt|ics)", path):  # Share one trip: see the module share.
            if (job := self._job_or_404(m.group(1))) is None:
                return None
            try:
                trip = trip_of(job, parse_qs(urlparse(self.path).query))
            except LookupError as exc:
                return self._json(HTTPStatus.CONFLICT, {"error": str(exc)})
            except InvalidSearch as exc:
                return self._json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
            if m.group(2) == "txt":
                return self._send(HTTPStatus.OK, trip_text(trip).encode(), "text/plain; charset=utf-8")
            disposition = {"Content-Disposition": f'attachment; filename="{file_name(trip, "ics")}"'}
            return self._send(HTTPStatus.OK, trip_ics(trip).encode(), "text/calendar; charset=utf-8", disposition)
        return self._json(HTTPStatus.NOT_FOUND, {"error": "not found"})

    def do_POST(self) -> None:
        if not self._host_ok():
            return self._json(HTTPStatus.FORBIDDEN, {"error": "forbidden"})
        # The API accepts only JSON. A form on a different site cannot send this content type without a CORS preflight.
        if (self.headers.get("Content-Type") or "").split(";")[0].strip() != "application/json":
            return self._json(HTTPStatus.UNSUPPORTED_MEDIA_TYPE, {"error": "the content type must be application/json"})
        length = int(self.headers.get("Content-Length") or 0)
        if length > MAX_BODY:
            return self._json(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, {"error": "request too large"})
        try:
            payload = json.loads(self.rfile.read(length) or b"{}")
        except json.JSONDecodeError:
            return self._json(HTTPStatus.BAD_REQUEST, {"error": "invalid JSON"})
        path = urlparse(self.path).path
        if path in ("/api/search", "/api/estimate"):
            if not isinstance(payload, dict):
                return self._json(HTTPStatus.BAD_REQUEST, {"error": "the JSON must be an object"})
            try:
                if path == "/api/estimate":
                    return self._json(HTTPStatus.OK, self.app.estimate(payload))
                job = self.app.start(payload)
            except InvalidSearch as exc:
                return self._json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
            except SearchBusy as exc:  # The page shows the error. The search does not start.
                return self._json(HTTPStatus.CONFLICT, {"error": str(exc), "busy": True})
            return self._json(HTTPStatus.OK, {"job": job.id, "hubs": len(job.plan.hubs)})
        if path == "/api/costs":
            try:
                costs = save_costs(CostSettings.from_dict(payload), self.app.costs_file)
            except CostError as exc:
                return self._json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
            except OSError as exc:
                return self._json(
                    HTTPStatus.INTERNAL_SERVER_ERROR, {"error": f"Bermuda cannot write the cost file: {exc}"}
                )
            return self._json(HTTPStatus.OK, {"costs": costs.to_dict(), "path": str(costs.path), "found": True})
        if path.startswith(("/api/history", "/api/watch")):
            return self._json(*recent_api(self.app, "POST", path, payload))
        if m := re.fullmatch(r"/api/job/([0-9a-f]+)/cancel", path):
            found = self.app.cancel(m.group(1))
            return self._json(HTTPStatus.OK if found else HTTPStatus.NOT_FOUND, {"ok": found})
        return self._json(HTTPStatus.NOT_FOUND, {"error": "not found"})


def make_server(app: App, port: int = 8765) -> ThreadingHTTPServer:
    handler = type("BoundHandler", (Handler,), {"app": app})
    try:
        return ThreadingHTTPServer(("127.0.0.1", port), handler)
    except OSError:
        if port == 0:
            raise
        return ThreadingHTTPServer(("127.0.0.1", 0), handler)  # The port is in use. Use a free port.


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="bermuda-gui", description="Open the Bermuda GUI in your browser.")
    parser.add_argument(
        "--port",
        type=int,
        default=8765,
        help="the local port (default: 8765). If this port is in use, the GUI uses a free port",
    )
    parser.add_argument("--no-browser", action="store_true", help="do not open a browser window")
    parser.add_argument("--cache-file", type=Path, help="the location of the page cache (default: ~/.cache/bermuda)")
    parser.add_argument(
        "--costs",
        type=Path,
        metavar="FILE",
        help="the cost file for the estimated total cost (default: ~/.config/bermuda/costs.json)",
    )
    args = parser.parse_args(argv)

    set_program("bermuda-gui")
    app = App(cache_file=args.cache_file, costs_file=args.costs)
    server = make_server(app, args.port)
    from .watch import Watcher, system_notifier

    Watcher(app, notify=system_notifier(), host="gui").start()  # It checks the watched searches while the GUI runs.
    url = f"http://127.0.0.1:{server.server_address[1]}/"
    print(f"The Bermuda GUI runs at {url}. Push Ctrl-C to stop it.")
    if not args.no_browser:
        threading.Timer(0.3, webbrowser.open, args=(url,)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nThe GUI stops.")
    finally:
        app.cancel_all()
        server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
