"""Start the Bermuda GUI with a fake backend, for work on the page. Bermuda sends no requests to Google.

Usage::

    uv run python scripts/dev_gui.py [--port 8766] [--delay 0.12]

The script uses temporary folders for the cache, the search lock and the cost file. Thus it does not
touch your cache in ~/.cache/bermuda or the search lock of a real search. The script deletes these
folders when it stops. The cost file has example values, for the ranking by estimated total cost.

The flights are not real. They go from the London airports to Thessaloniki through some hubs, from
1 December to 31 January. The prices are from about £20 to £220 for each leg. Two flights land after
midnight (STN to BGY and VIE to STN), thus the page shows the mark for a landing on the next day.
Some nonstop flights go from London to SKG and back, for the Direct view. They usually cost more than
the trips through a hub, but on some dates a direct flight is the lowest price.

The destination airport (the To field) selects the state of the search:

- SKG: the results (one-ticket and two-ticket options, different home airports and direct flights).
- CFU: no return flights, thus no round trip.
- RHO: Google refuses the requests of the return search (the rate limit).
- HER: an error in the return search.
- JTR: a different program has the search lock (HTTP 409).

Each request waits for ``--delay`` seconds, thus the progress shows. A second search with the same
settings reads the cache and is immediate. Select "Read new prices from Google" to wait again.

For the Recent list (the saved searches):

- ``--demo-history`` adds three saved searches with runs over the last two weeks. Thus the charts have points.
- ``--drift`` changes the prices a little for each new search that does not read the cache.

The price watch runs as in bermuda-gui, with the fake flights. The notifications go to the terminal. With
``--notify``, they are real notifications of the system. ``--app`` opens the page in the window of the Mac app
(this needs ``uv run --extra app``), with a price watch as in the app.
"""

from __future__ import annotations

import argparse
import itertools
import os
import random
import shutil
import sys
import tempfile
import threading
import time
from dataclasses import replace
from datetime import date, datetime, timedelta
from pathlib import Path

TEMP = Path(tempfile.mkdtemp(prefix="bermuda-dev-"))
os.environ["XDG_CACHE_HOME"] = str(TEMP / "cache")  # Set these before the import of bermuda.
os.environ["XDG_CONFIG_HOME"] = str(TEMP / "config")

from bermuda import gui  # noqa: E402
from bermuda.cache import ParsedPage  # noqa: E402
from bermuda.costs import CostSettings, save_costs  # noqa: E402
from bermuda.google import Cancelled, RateLimited  # noqa: E402
from bermuda.models import Itinerary, Segment  # noqa: E402
from bermuda.searchlock import Owner, SearchBusy  # noqa: E402
from bermuda.service import run_search  # noqa: E402
from bermuda.watch import Watcher, system_notifier  # noqa: E402

NAMES = {
    "FR": "Ryanair", "U2": "easyJet", "W6": "Wizz Air", "BA": "British Airways", "A3": "Aegean Airlines",
    "AZ": "ITA Airways", "LH": "Lufthansa", "OS": "Austrian", "VY": "Vueling", "KM": "KM Malta Airlines",
    "EW": "Eurowings",
}  # fmt: skip

# (from, to, airline, number, local time of the takeoff, minutes in the air, time-zone hours to add, price)
OUT_1 = [
    ("SEN", "MLA", "U2", 5727, "07:15", 185, 1, 19), ("STN", "MLA", "FR", 2902, "06:20", 190, 1, 31),
    ("LGW", "MLA", "KM", 101, "10:40", 185, 1, 89), ("STN", "BGY", "FR", 2283, "06:05", 115, 1, 24),
    ("LGW", "MXP", "U2", 8461, "06:00", 110, 1, 41), ("LHR", "FCO", "BA", 548, "07:45", 150, 1, 96),
    ("STN", "CIA", "FR", 3002, "16:55", 150, 1, 27), ("LTN", "BUD", "W6", 2202, "06:10", 145, 1, 33),
    ("LTN", "VIE", "W6", 4501, "08:30", 125, 1, 36), ("STN", "VIE", "FR", 1238, "12:15", 125, 1, 34),
    ("LHR", "MUC", "LH", 2479, "09:05", 105, 1, 112), ("LGW", "BCN", "VY", 7821, "14:20", 120, 1, 46),
    ("LGW", "NAP", "U2", 8341, "07:00", 155, 1, 52), ("STN", "BER", "FR", 146, "18:40", 110, 1, 29),
    ("LCY", "FCO", "CJ", 8320, "11:25", 150, 1, 134), ("STN", "BGY", "FR", 2289, "22:35", 115, 1, 14),
]  # fmt: skip
OUT_2 = [
    ("MLA", "SKG", "FR", 7131, "06:35", 160, 0, 24), ("BGY", "SKG", "FR", 6418, "15:10", 130, 1, 41),
    ("MXP", "SKG", "U2", 4723, "13:25", 130, 1, 48), ("FCO", "SKG", "A3", 651, "18:50", 110, 1, 79),
    ("CIA", "SKG", "FR", 4087, "09:30", 110, 1, 34), ("BUD", "SKG", "W6", 4317, "10:05", 95, 1, 29),
    ("VIE", "SKG", "OS", 811, "11:50", 105, 1, 88), ("VIE", "SKG", "FR", 1715, "19:20", 105, 1, 38),
    ("MUC", "SKG", "LH", 1774, "12:40", 125, 1, 104), ("BCN", "SKG", "VY", 6224, "17:05", 175, 1, 64),
    ("NAP", "SKG", "FR", 5431, "08:15", 95, 1, 33), ("BER", "SKG", "A3", 7303, "09:20", 135, 1, 71),
]  # fmt: skip
RET_1 = [
    ("SKG", "MLA", "FR", 7130, "10:05", 165, -1, 42), ("SKG", "BGY", "FR", 6419, "18:10", 135, -1, 50),
    ("SKG", "MXP", "U2", 4724, "16:35", 135, -1, 46), ("SKG", "FCO", "A3", 550, "18:10", 110, -1, 88),
    ("SKG", "CIA", "FR", 4088, "12:20", 110, -1, 44), ("SKG", "BUD", "W6", 4318, "12:55", 95, -1, 40),
    ("SKG", "VIE", "OS", 812, "14:20", 110, -1, 92), ("SKG", "VIE", "FR", 1716, "21:45", 110, -1, 37),
    ("SKG", "MUC", "LH", 1775, "15:25", 130, -1, 99), ("SKG", "NAP", "FR", 5432, "10:50", 95, -1, 44),
    ("SKG", "BER", "A3", 7304, "12:40", 140, -1, 66),
]  # fmt: skip
RET_2 = [
    ("MLA", "STN", "FR", 2903, "10:30", 200, -1, 35), ("MLA", "SEN", "U2", 5728, "12:05", 195, -1, 44),
    ("BGY", "STN", "FR", 2284, "09:40", 125, -1, 38), ("MXP", "LGW", "U2", 8462, "10:20", 120, -1, 43),
    ("FCO", "LHR", "AZ", 202, "07:50", 160, -1, 118), ("CIA", "STN", "FR", 3003, "20:05", 160, -1, 41),
    ("BUD", "LTN", "W6", 2201, "20:15", 155, -1, 38), ("VIE", "LTN", "W6", 4502, "11:45", 140, -1, 35),
    ("VIE", "STN", "FR", 1239, "15:35", 140, -1, 36), ("MUC", "LHR", "LH", 2480, "11:30", 115, -1, 121),
    ("NAP", "LGW", "U2", 8342, "10:40", 165, -1, 55), ("BER", "STN", "FR", 147, "07:10", 120, -1, 39),
    ("VIE", "STN", "FR", 1241, "22:50", 140, -1, 21),
]  # fmt: skip
# One ticket: two flights of the same airline (or of one group), with one price.
ONE_TICKET = [
    (("LHR", "MUC", "LH", 2473, "06:50", 105, 1), ("MUC", "SKG", "LH", 1774, "12:40", 125, 1), 189),
    (("SKG", "FCO", "AZ", 715, "06:15", 110, -1), ("FCO", "LHR", "AZ", 204, "09:55", 160, -1), 66),
    (("SKG", "VIE", "OS", 810, "06:00", 110, -1), ("VIE", "LHR", "OS", 451, "09:15", 140, -1), 176),
]  # fmt: skip
# Nonstop flights London <-> SKG, for the Direct view. Only SKG has them. Greece is 2 hours later than London in winter.
DIRECT = [
    ("LGW", "SKG", "U2", 8233, "06:40", 215, 2, 74), ("STN", "SKG", "FR", 2652, "15:25", 220, 2, 58),
    ("LHR", "SKG", "A3", 607, "11:50", 210, 2, 139), ("LTN", "SKG", "W6", 5421, "09:10", 220, 2, 66),
    ("LGW", "SKG", "BA", 2554, "17:35", 215, 2, 118),
    ("SKG", "LGW", "U2", 8234, "10:45", 230, -2, 71), ("SKG", "STN", "FR", 2653, "19:50", 235, -2, 55),
    ("SKG", "LHR", "A3", 606, "07:45", 230, -2, 132), ("SKG", "LTN", "W6", 5422, "13:00", 235, -2, 63),
    ("SKG", "LGW", "BA", 2555, "21:20", 230, -2, 112),
]  # fmt: skip
DESTINATIONS = ["SKG", "CFU", "RHO", "HER", "JTR"]
FAIL_AFTER = 12  # RHO and HER: the number of return requests before the error.
FIRST, LAST = date(2026, 12, 1), date(2027, 1, 31)


def busy_season(day: date) -> float:
    """Return a factor for the price: high before Christmas and after the New Year."""
    peaks = [date(2026, 12, 20), date(2027, 1, 3)]
    return 1 + 0.6 * max(0.0, 1 - min(abs((day - p).days) for p in peaks) / 6)


def segment(route: tuple, day: date, dest: str) -> Segment:
    origin, to, airline, number, leave, minutes, zone = route[:7]
    origin, to = (dest if x == "SKG" else x for x in (origin, to))
    depart = datetime.combine(day, datetime.strptime(leave, "%H:%M").time())
    arrive = depart + timedelta(minutes=minutes, hours=zone)
    name = NAMES.get(airline, "British Airways" if airline == "CJ" else airline)
    return Segment(origin, to, depart, arrive, f"{airline} {number}", name)


def price(route: tuple, base: float, day: date) -> int | None:
    """Return the price on this day, or None if the route has no flight on this day."""
    rng = random.Random(f"{route}|{day}")
    if rng.random() < 0.18:
        return None
    return max(15, round(base * busy_season(day) * rng.uniform(0.75, 1.4)))


def flights() -> list[Itinerary]:
    """Return the fake flights of all days: the London legs one time, and the legs at each destination."""
    out: list[Itinerary] = []

    def add(segs: tuple[Segment, ...], p: int | None) -> None:
        if p is not None:
            out.append(
                Itinerary(segs, p, segs[0].airline, f"https://example.test/{segs[0].flight}/{segs[0].depart:%F}")
            )

    day = FIRST
    while day <= LAST:
        for route in OUT_1 + RET_2:
            add((segment(route, day, "SKG"),), price(route, route[7], day))
        for dest in DESTINATIONS:
            for route in OUT_2 + ([] if dest == "CFU" else RET_1):  # CFU: no return flights.
                add((segment(route, day, dest),), price((*route, dest), route[7], day))
        for first, second, base in ONE_TICKET:
            add((segment(first, day, "SKG"), segment(second, day, "SKG")), price((first, second), base, day))
        for route in DIRECT:
            add((segment(route, day, "SKG"),), price(route, route[7], day))
        day += timedelta(days=1)
    return out


class DevBackend:
    """Return the fake flights like Google does. Each request waits for ``delay`` seconds."""

    def __init__(self, data: list[Itinerary], delay: float, shift: float = 1.0):
        self.data = data
        self.delay = delay
        self.shift = shift  # A factor for all prices (--drift and --demo-history).
        self.on_wait = None
        self.requests_made = 0
        self.failing = 0  # Requests of the return search for RHO and HER.
        self._stop = threading.Event()
        self._lock = threading.Lock()

    def url_for(self, day, origins, destinations, *, max_stops=0, connecting=()):
        return f"dev|{day}|{','.join(origins)}|{','.join(destinations)}|{max_stops}|{','.join(connecting)}"

    def cancel(self) -> None:
        self._stop.set()

    def search(self, day, origins, destinations, *, max_stops=0, connecting=()):
        if self._stop.wait(self.delay):
            raise Cancelled()
        with self._lock:
            self.requests_made += 1
            if {"RHO", "HER"} & set(origins):
                self.failing += 1
        # The errors come after some requests of the return search. Thus the page shows the outbound options first.
        if "RHO" in origins and self.failing > FAIL_AFTER:
            raise RateLimited(
                "Google refused the requests again and again. The cache keeps the results that Bermuda received. "
                "Wait some minutes and do the search again. You can also decrease --workers or increase --interval."
            )
        if "HER" in origins and self.failing > FAIL_AFTER:
            raise RuntimeError("Bermuda cannot read the page from Google (a test error of the dev server)")
        hits = [
            f for f in self.data
            if f.origin in origins and f.destination in destinations and f.depart.date() == day
            and (max_stops is None or f.stops <= max_stops)
            and (not connecting or all(v in connecting for v in f.via))
        ]  # fmt: skip
        if self.shift != 1:
            hits = [replace(f, price=max(9, round(f.price * self.shift))) for f in hits]
        return ParsedPage(hits, False)


# The saved searches of --demo-history: the form values, as the page sends them.
DEMO_FORMS = [
    {"origin": "LON", "dest": "SKG", "depart_from": "2026-12-18", "depart_to": "2026-12-19",
     "return_from": "2027-01-08", "return_to": "2027-01-09", "has_return": True, "via": "MLA, BGY, VIE, BUD"},
    {"origin": "LON", "dest": "SKG", "depart_from": "2026-12-15", "depart_to": "2026-12-22",
     "return_from": "2027-01-07", "return_to": "2027-01-15", "has_return": True},
    {"origin": "STN", "dest": "CFU", "depart_from": "2026-12-05", "depart_to": "2026-12-07",
     "return_from": "", "return_to": "", "has_return": False},
]  # fmt: skip
DEMO_RUNS = [(15, 1.16), (12, 1.09), (10, 1.13), (7, 1.03), (5, 1.07), (3, 0.98), (1.5, 1.01), (0.1, 0.94)]


def seed_history(app: gui.App, data: list[Itinerary]) -> None:
    """Add the saved searches of --demo-history, with runs from 15 days ago to now."""
    now = time.time()
    for n, values in enumerate(DEMO_FORMS):
        form = {**gui.default_form(), **values}
        for days, shift in DEMO_RUNS[n:]:
            params = gui.params_from_json(form)
            params.cache_file, params.refresh = TEMP / "demo-cache.sqlite3", True
            outcome = run_search(params, backend=DevBackend(data, 0, shift), lock=False)
            app.history.record(params, outcome, gui.saved_form(form), now=now - days * 86400)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--port", type=int, default=8766)
    parser.add_argument("--delay", type=float, default=0.12, help="seconds for each request (default 0.12)")
    parser.add_argument("--drift", action="store_true", help="change the prices a little for each new search")
    parser.add_argument("--demo-history", action="store_true", help="add saved searches with runs to the Recent list")
    parser.add_argument("--notify", action="store_true", help="show real notifications for the price watch")
    parser.add_argument("--app", action="store_true", help="open the page in the window of the Mac app")
    args = parser.parse_args()
    data = flights()
    costs = TEMP / "config" / "bermuda" / "costs.json"
    save_costs(
        CostSettings(
            checked_bags=2, bag_fees={"FR": 45, "U2": 38, "W6": 42, "BA": 0}, night_cost=55,
            airport_change_cost=30, hour_value=6,
        ),
        costs,
    )  # fmt: skip
    real_defaults = gui.default_form  # The fake flights go from London to SKG. Thus the form starts with this route.
    gui.default_form = lambda today=None: {**real_defaults(today), "origin": "LON", "dest": "SKG"}
    shifts = itertools.cycle([0.96, 1.04, 0.9, 1.08, 1.0, 0.93]) if args.drift else itertools.repeat(1.0)
    app = gui.App(
        backend_factory=lambda params: DevBackend(data, args.delay, next(shifts)), cache_file=TEMP / "cache.sqlite3"
    )
    if args.demo_history:
        seed_history(app, data)
    real_check = app._check_lock

    def check_lock(params, plan, search_lock):
        if "JTR" in plan.dests:
            raise SearchBusy(Owner("bermuda (the command line)", 4242, time.time() - 95))
        real_check(params, plan, search_lock)

    app._check_lock = check_lock
    server = gui.make_server(app, port=args.port)

    def tell(title: str, text: str) -> None:
        print(f"Notification: {title}: {text}", flush=True)

    notify = system_notifier() if args.notify else tell
    Watcher(app, notify=notify, host="app" if args.app else "gui").start()
    print(f"Bermuda dev server: http://127.0.0.1:{args.port}/ ({len(data)} fake flights, data in {TEMP})", flush=True)
    try:
        if args.app:
            from bermuda import desktop

            threading.Thread(target=server.serve_forever, daemon=True).start()
            desktop.run_window(app, f"http://127.0.0.1:{server.server_address[1]}/")
            return 0
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        app.cancel_all()
        server.server_close()
        shutil.rmtree(TEMP, ignore_errors=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
