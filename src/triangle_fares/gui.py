"""Lightweight local GUI: ``triangle-fares-gui`` serves one HTML page on 127.0.0.1 and opens it.

Standard library only (http.server + threads). Searches run in a background thread;
the page polls ``/api/job/<id>`` for progress and gets the results as compact JSON.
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
from typing import Any
from urllib.parse import urlparse

from . import __version__
from .airports import CITY_GROUPS, COUNTRY_NAMES, HUB_AIRPORTS, SCHENGEN_AIRPORTS, city_name
from .dates import DateRangeError, parse_time
from .google import Cancelled, ConsentRequired, RateLimited
from .models import Itinerary, Option
from .report import json_document, write_csv
from .service import InvalidSearch, Plan, SearchOutcome, SearchParams, make_backend, resolve, run_search

MAX_BODY = 64 * 1024
KEEP_JOBS = 5


# --------------------------------------------------------------------------- progress


class JobReporter:
    """Collects progress from the fetcher threads for the page to poll."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.phases: list[dict[str, Any]] = []
        self.notes: list[str] = []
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

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return {"phases": [dict(p) for p in self.phases], "notes": list(self.notes[-5:])}


# --------------------------------------------------------------------------- jobs


@dataclass
class Job:
    id: str
    params: SearchParams
    plan: Plan
    backend: Any
    reporter: JobReporter = field(default_factory=JobReporter)
    state: str = "running"  # running | done | error | cancelled
    error: str | None = None
    outcome: SearchOutcome | None = None
    result: dict[str, Any] | None = None
    started: float = field(default_factory=time.time)
    finished: float | None = None

    def status(self) -> dict[str, Any]:
        body: dict[str, Any] = {
            "id": self.id,
            "state": self.state,
            "error": self.error,
            "elapsed": round((self.finished or time.time()) - self.started, 1),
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
    ) -> None:
        self.backend_factory = backend_factory
        self.cache_file = cache_file
        self.jobs: dict[str, Job] = {}
        self._lock = threading.Lock()

    def start(self, payload: dict[str, Any]) -> Job:
        params = params_from_json(payload)
        params.cache_file = self.cache_file
        plan = resolve(params)
        with self._lock:
            for job in self.jobs.values():  # one search at a time: a new one replaces the old
                if job.state == "running":
                    self._cancel(job)
            job = Job(id=uuid.uuid4().hex[:12], params=params, plan=plan, backend=self.backend_factory(params))
            self.jobs[job.id] = job
            for old in list(self.jobs)[:-KEEP_JOBS]:
                del self.jobs[old]
        threading.Thread(target=self._run, args=(job,), daemon=True).start()
        return job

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

    def _cancel(self, job: Job) -> None:
        if job.state == "running":
            cancel = getattr(job.backend, "cancel", None)
            if cancel is not None:
                cancel()
            job.state = "cancelled"
            job.finished = time.time()

    def _run(self, job: Job) -> None:
        try:
            outcome = run_search(job.params, job.reporter, backend=job.backend, plan=job.plan)
            if job.state == "running":
                job.outcome = outcome
                job.result = serialize(outcome)
                job.state = "done"
        except Cancelled:
            job.state = "cancelled"
        except (RateLimited, ConsentRequired) as exc:
            job.state, job.error = "error", str(exc)
        except Exception as exc:  # show it in the page instead of dying silently
            traceback.print_exc()
            job.state, job.error = "error", f"Unexpected error: {exc}"
        finally:
            job.finished = job.finished or time.time()


# --------------------------------------------------------------------------- input / output


def _date(value: Any, name: str, required: bool = False) -> date | None:
    if value in (None, ""):
        if required:
            raise InvalidSearch(f"{name} is required")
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
        raise InvalidSearch(f"{name}: not a time ({value!r}), use HH:MM") from None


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
        raise InvalidSearch(f"Use airport/country codes separated by commas, not {text!r}")
    return text


def _hub_picks(value: Any) -> str | None:
    """Hubs ticked in the GUI's any-hub checklist: a list of airport codes (empty = all)."""
    if value in (None, ""):
        return None
    if not isinstance(value, list) or len(value) > 500:
        raise InvalidSearch("Hub list: expected a list of airport codes")
    codes = []
    for item in value:
        if not isinstance(item, str) or not re.fullmatch(r"[A-Za-z]{3}", item):
            raise InvalidSearch(f"Hub list: {item!r} is not an airport code")
        codes.append(item.upper())
    return ",".join(codes) or None


def params_from_json(d: dict[str, Any]) -> SearchParams:
    depart = (_date(d.get("depart_from"), "Outbound from", True), _date(d.get("depart_to"), "Outbound to", True))
    ret = None
    if d.get("return_from") or d.get("return_to"):
        ret = (_date(d.get("return_from"), "Return from", True), _date(d.get("return_to"), "Return to", True))
    currency = _text(d.get("currency"), "GBP").upper()
    if not re.fullmatch(r"[A-Z]{3}", currency):
        raise InvalidSearch("Currency: use a 3-letter code like GBP or EUR")
    allow_change = d.get("airport_change_allowed", True)
    # Ticked (default) = Schengen hubs, narrowed by the "Only these hubs" text. Unticked = any hub,
    # chosen from the checklist; nothing ticked there means every hub in the table.
    any_hub = not d.get("schengen_only", True)
    return SearchParams(
        depart=depart,  # type: ignore[arg-type]
        ret=ret,  # type: ignore[arg-type]
        origin=_text(d.get("origin"), "LON") or "LON",
        dest=_text(d.get("dest"), "SKG") or "SKG",
        stay=(
            _int(d.get("stay_min"), "Days at hub (min)", 0, 0, 14),
            _int(d.get("stay_max"), "Days at hub (max)", 2, 0, 14),
        ),  # type: ignore[arg-type]
        via=_hub_picks(d.get("hub_picks")) if any_hub else (_text(d.get("via")) or None),
        exclude=_text(d.get("exclude")),
        any_hub=any_hub,
        allow_dest_country=bool(d.get("allow_dest_country", False)),
        min_connection=_int(d.get("min_connection"), "Minimum connection", 150, 0, 24 * 60),  # type: ignore[arg-type]
        airport_change=_int(d.get("airport_change"), "Airport change", 120, 0, 24 * 60) if allow_change else None,
        one_ticket=bool(d.get("one_ticket", True)),
        arrive_by=_date(d.get("arrive_by"), "Land at destination by"),
        back_by=_date(d.get("back_by"), "Back home by"),
        out_leave_after=_time(d.get("out_leave_after"), "Outbound: leave after"),
        out_land_by=_time(d.get("out_land_by"), "Outbound: land by"),
        back_leave_after=_time(d.get("back_leave_after"), "Return: leave after"),
        back_land_by=_time(d.get("back_land_by"), "Return: land by"),
        max_price=_int(d.get("max_price"), "Max price", None, 1, 100_000),
        cabin_bag=bool(d.get("cabin_bag", False)),
        currency=currency,
        adults=_int(d.get("adults"), "Adults", 1, 1, 9),  # type: ignore[arg-type]
        refresh=bool(d.get("refresh", False)),
    )


def _place(key: str) -> str:
    return key if key in CITY_GROUPS else city_name(key)


def serialize(outcome: SearchOutcome) -> dict[str, Any]:
    """Compact result: shared leg table + options that reference legs by index."""
    legs: list[dict[str, Any]] = []
    index: dict[tuple, int] = {}

    def leg_ref(itin: Itinerary) -> int:
        key = (itin.identity(), itin.price)
        if key not in index:
            index[key] = len(legs)
            legs.append({
                "segs": [
                    [s.origin, s.destination, s.depart.isoformat(timespec="minutes"),
                     s.arrive.isoformat(timespec="minutes"), s.flight, s.airline]
                    for s in itin.segments
                ],
                "price": itin.price,
                "link": itin.link,
            })  # fmt: skip
        return index[key]

    places: dict[str, str] = {}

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
        }

    outbound = [option(o) for o in outcome.outbound]
    inbound = [option(o) for o in outcome.inbound] if outcome.inbound is not None else None
    airports = {
        code: HUB_AIRPORTS[code][0]
        for leg in legs
        for seg in leg["segs"]
        for code in (seg[0], seg[1])
        if code in HUB_AIRPORTS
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
    }


def default_form(today: date | None = None) -> dict[str, Any]:
    """Prefill: the next Christmas trip (leave 15-22 Dec, come back 7-15 Jan)."""
    today = today or date.today()
    year = today.year if today <= date(today.year, 12, 15) else today.year + 1
    return {
        "origin": "LON",
        "dest": "SKG",
        "depart_from": date(year, 12, 15).isoformat(),
        "depart_to": date(year, 12, 22).isoformat(),
        "return_from": date(year + 1, 1, 7).isoformat(),
        "return_to": date(year + 1, 1, 15).isoformat(),
        "stay_min": 0,
        "stay_max": 2,
        "via": "",
        "exclude": "",
        "schengen_only": True,
        "allow_dest_country": False,
        "hub_picks": [],
        "min_connection": 150,
        "airport_change_allowed": True,
        "airport_change": 120,
        "one_ticket": True,
        "arrive_by": "",
        "back_by": "",
        "out_leave_after": "",
        "out_land_by": "",
        "back_leave_after": "",
        "back_land_by": "",
        "max_price": "",
        "cabin_bag": False,
        "currency": "GBP",
        "adults": 1,
        "refresh": False,
    }


# --------------------------------------------------------------------------- HTTP


def _index_html() -> bytes:
    return resources.files("triangle_fares").joinpath("static/index.html").read_bytes()


class Handler(BaseHTTPRequestHandler):
    app: App  # set on the subclass created by make_server
    server_version = f"triangle-fares/{__version__}"

    def log_message(self, format: str, *args: Any) -> None:  # keep the terminal quiet
        pass

    # Only answer requests addressed to localhost (blocks DNS-rebinding tricks).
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
            self._json(HTTPStatus.NOT_FOUND, {"error": "Search not found (the app may have restarted)"})
        return job

    def do_GET(self) -> None:
        if not self._host_ok():
            return self._json(HTTPStatus.FORBIDDEN, {"error": "forbidden"})
        path = urlparse(self.path).path
        if path in ("/", "/index.html"):
            return self._send(HTTPStatus.OK, _index_html(), "text/html; charset=utf-8")
        if path == "/api/defaults":
            hubs = [
                {"code": c, "city": city, "country": cc, "schengen": c in SCHENGEN_AIRPORTS}
                for c, (city, cc) in HUB_AIRPORTS.items()
            ]
            return self._json(
                HTTPStatus.OK,
                {"form": default_form(), "hubs": hubs, "countries": COUNTRY_NAMES, "version": __version__},
            )
        if m := re.fullmatch(r"/api/job/([0-9a-f]+)", path):
            if job := self._job_or_404(m.group(1)):
                self._json(HTTPStatus.OK, job.status())
            return None
        if m := re.fullmatch(r"/api/job/([0-9a-f]+)/trips\.(csv|json)", path):
            job = self._job_or_404(m.group(1))
            if job is None:
                return None
            if job.outcome is None:
                return self._json(HTTPStatus.CONFLICT, {"error": "No results yet"})
            o = job.outcome
            options = [*o.outbound, *(o.inbound or [])]
            name = f"trips-{'-'.join(o.plan.dests)}-{date.today().isoformat()}.{m.group(2)}"
            disposition = {"Content-Disposition": f'attachment; filename="{name}"'}
            if m.group(2) == "csv":
                buf = io.StringIO()
                write_csv(buf, options, o.params.currency)
                return self._send(HTTPStatus.OK, buf.getvalue().encode(), "text/csv; charset=utf-8", disposition)
            doc = json_document(o.query_summary(), o.outbound, o.inbound or [], o.params.currency)
            return self._send(HTTPStatus.OK, json.dumps(doc, indent=2).encode(), "application/json", disposition)
        return self._json(HTTPStatus.NOT_FOUND, {"error": "not found"})

    def do_POST(self) -> None:
        if not self._host_ok():
            return self._json(HTTPStatus.FORBIDDEN, {"error": "forbidden"})
        # JSON-only API: a cross-site form post can't send this content type without a CORS preflight.
        if (self.headers.get("Content-Type") or "").split(";")[0].strip() != "application/json":
            return self._json(HTTPStatus.UNSUPPORTED_MEDIA_TYPE, {"error": "expected application/json"})
        length = int(self.headers.get("Content-Length") or 0)
        if length > MAX_BODY:
            return self._json(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, {"error": "request too large"})
        try:
            payload = json.loads(self.rfile.read(length) or b"{}")
        except json.JSONDecodeError:
            return self._json(HTTPStatus.BAD_REQUEST, {"error": "invalid JSON"})
        path = urlparse(self.path).path
        if path == "/api/search":
            if not isinstance(payload, dict):
                return self._json(HTTPStatus.BAD_REQUEST, {"error": "expected an object"})
            try:
                job = self.app.start(payload)
            except InvalidSearch as exc:
                return self._json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
            return self._json(HTTPStatus.OK, {"job": job.id, "hubs": len(job.plan.hubs)})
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
        return ThreadingHTTPServer(("127.0.0.1", 0), handler)  # port busy: take any free one


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="triangle-fares-gui", description="Open the triangle-fares GUI in your browser."
    )
    parser.add_argument("--port", type=int, default=8765, help="local port (default 8765; any free port if busy)")
    parser.add_argument("--no-browser", action="store_true", help="don't open a browser window")
    parser.add_argument("--cache-file", type=Path, help="page cache location (default: ~/.cache/triangle-fares)")
    args = parser.parse_args(argv)

    app = App(cache_file=args.cache_file)
    server = make_server(app, args.port)
    url = f"http://127.0.0.1:{server.server_address[1]}/"
    print(f"triangle-fares GUI running at {url}  (Ctrl-C to stop)")
    if not args.no_browser:
        threading.Timer(0.3, webbrowser.open, args=(url,)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopping.")
    finally:
        app.cancel_all()
        server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
