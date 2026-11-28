"""The price watch: Bermuda checks some saved searches automatically, and tells you when the price is low.

In the Recent list of the GUI, you can watch a saved search with a target price ("tell me at £100 or less").
While the Mac app or ``bermuda-gui`` runs, Bermuda checks each watched search once or twice a day (a
setting), and when you push **Check now**. A check is a normal search: it adds a run to the price history
(see the module history). When the lowest price is at the target or below it, Bermuda shows a notification.
It also shows one when the price falls by a clear amount (15 %, and at least 10) since the run before.
The Recent item of the toolbar then has a mark.

Each check sends real requests to Google. Thus the rules are strict:

* Only a small search can be watched: the estimate without the cache must be ``WATCH_LIMIT`` requests or
  fewer. The checks are hours apart, thus the cache usually does not have the pages.
* A check reuses the cache. It takes the search lock (see the module searchlock). If a different search
  has the lock, the check tries again later.
* A check never starts during a search of the user. If the user starts a search during a check, the
  check stops at once, and it tries again later.
* After a rate limit or a consent page from Google, the price watch stops until the next day.
* Bermuda watches ``WATCH_MAX`` searches at most. It checks one search at a time, with a pause between
  two checks.

The notification on macOS comes from ``osascript`` (``display notification``). This works from the Mac app,
which has only an ad-hoc signature, and from ``bermuda-gui`` in a terminal. The notifications of the
UserNotifications framework need an app with a real signature, and they do not work outside an app. The
first notification can come from "Script Editor": macOS can ask you to allow its notifications. On Linux,
Bermuda uses ``notify-send`` if it is installed. Without a notification program, only the mark in the page shows.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
import threading
import time
import traceback
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from datetime import time as dtime
from typing import Any

from .estimate import Estimate, estimate_search
from .google import Cancelled, ConsentRequired, RateLimited
from .gui import App, params_from_json
from .history import History
from .report import money
from .searchlock import SearchBusy, SearchLock, current_owner
from .service import InvalidSearch, Plan, SearchParams, resolve, run_search

WATCH_LIMIT = 150
"""A watched search can need this number of requests to Google at most (the maximum estimate, without the cache)."""

WATCH_MAX = 5
"""The number of searches that Bermuda can watch at the same time."""

CHECKS_PER_DAY = (1, 2)
DEFAULT_CHECKS = 1

EARLY = 30 * 60
"""A check can start this number of seconds before its time. Thus a daily check does not move later each day."""

TICK = 60.0
"""The watch examines the schedule at this interval (seconds)."""

GAP = 30.0
"""The pause between two checks (seconds)."""

BUSY_RETRY = 15 * 60
ERROR_RETRY = 60 * 60
DAY = 24 * 3600

DROP_SHARE, DROP_MIN = 0.15, 10
"""A fall of the price of 15 % or more, and of 10 or more, since the run before gives a notification."""

TITLE = "Bermuda"
CHECK_THREAD = "bermuda-watch-check"


class WatchError(Exception):
    """Bermuda cannot watch or check the search. The message tells the user why."""


@dataclass
class CheckResult:
    key: str
    status: str  # "done", "busy", "stopped", "limited", "invalid" or "error".
    run: dict[str, Any] | None = None
    note: str | None = None
    notified: str | None = None  # The text of the notification, if there was one.


class _NoCache:
    """A cache without pages. The estimate of a check uses it, because the checks are hours apart."""

    def get(self, url: str) -> None:
        return None

    def put(self, url: str, page: Any) -> None:
        pass

    def close(self) -> None:
        pass


def check_params(app: App, form: dict[str, Any]) -> SearchParams:
    """Return the parameters of a check: the saved form, with the cache and without the cost ranking."""
    params = params_from_json(form)
    params.cache_file = app.cache_file
    params.total_cost = False  # The price does not need the cost values.
    params.refresh = False  # A check reuses the cache.
    return params


def budget(app: App, form: dict[str, Any], now: float) -> tuple[SearchParams, Plan, Estimate]:
    """Return the parameters, the plan and the estimate of a check. The estimate does not use the cache.

    Raise WatchError if Bermuda cannot watch the search: the settings are not valid, the dates are
    past, or the search can need more than WATCH_LIMIT requests. The function sends no requests.
    """
    try:
        params = check_params(app, form)
        plan = resolve(params)
    except InvalidSearch as exc:
        raise WatchError(f"Bermuda cannot check this search: {exc}") from None
    if params.depart[1] < date.fromtimestamp(now):
        raise WatchError("The dates of this search are past. Bermuda does not check it.")
    est = estimate_search(params, app.backend_factory(params), plan=plan, cache=_NoCache())  # type: ignore[arg-type]
    if est.requests_max > WATCH_LIMIT:
        raise WatchError(
            f"Bermuda cannot watch this search. A check can need up to {est.requests_max} requests to Google, "
            f"and a watched search can need {WATCH_LIMIT} at most. Use fewer dates, fewer hubs or fewer days "
            "at the hub, and do the search again."
        )
    return params, plan, est


def _day(iso: str) -> str:
    d = date.fromisoformat(iso)
    return f"{d:%a} {d.day} {d:%b}"  # "Sat 9 Jan", as in the page.


def next_midnight(now: float) -> float:
    """Return the start of the next day, in local time."""
    return datetime.combine(datetime.fromtimestamp(now).date() + timedelta(days=1), dtime()).timestamp()


# --------------------------------------------------------------------------- notifications


def notify_macos(title: str, text: str) -> None:
    """Show a macOS notification. The texts go to osascript as arguments, not in the script."""
    script = ["on run argv", "display notification (item 2 of argv) with title (item 1 of argv)", "end run"]
    command = ["osascript", *(part for line in script for part in ("-e", line)), "--", title, text]
    subprocess.run(command, check=False, capture_output=True, timeout=15)


def notify_linux(title: str, text: str) -> None:
    subprocess.run(
        ["notify-send", "--app-name=Bermuda", "--", title, text], check=False, capture_output=True, timeout=15
    )


def system_notifier() -> Callable[[str, str], None] | None:
    """Return the notification function of this computer, or None if there is none."""
    if sys.platform == "darwin" and shutil.which("osascript"):
        return notify_macos
    if sys.platform.startswith("linux") and shutil.which("notify-send"):
        return notify_linux
    return None


# --------------------------------------------------------------------------- the watch


class Watcher:
    """The price watch of one program (the Mac app or bermuda-gui). It runs in a background thread.

    ``host`` is "app" or "gui": the page tells when the watch runs. ``notify(title, text)`` shows a notification.
    """

    def __init__(
        self,
        app: App,
        notify: Callable[[str, str], Any] | None = None,
        host: str = "gui",
        clock: Callable[[], float] = time.time,
        tick: float = TICK,
        gap: float = GAP,
    ) -> None:
        self.app = app
        self.history: History = app.history
        self.notify = notify
        self.host = host
        self.clock = clock
        self.tick = tick
        self.gap = gap
        self.current: str | None = None  # The key of the search that a check examines now.
        self.finished = 0  # The number of checks that ended. The page loads the list again when it changes.
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._lock = threading.Lock()
        self._forced: list[str] = []  # Check now: the searches to check, in order.
        self._check: threading.Thread | None = None
        self._backend: Any = None
        self._gave_way = False  # A search of the user started during the check.
        self._thread: threading.Thread | None = None
        app.watcher = self

    # ------------------------------------------------------------------ start and stop

    def start(self) -> Watcher:
        self._thread = threading.Thread(target=self._loop, name="bermuda-watch", daemon=True)
        self._thread.start()
        return self

    def stop(self, wait: float = 5.0) -> None:
        """Stop the watch, and the check that runs."""
        self._stop.set()
        self._wake.set()
        for thread in self.give_way():
            thread.join(wait)
        if self._thread is not None and self._thread is not threading.current_thread():
            self._thread.join(wait)

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                ran = self.run_once()
            except Exception:  # The watch continues. The next check tries again.
                traceback.print_exc()
                ran = None
            if ran is not None:
                self._stop.wait(self.gap)
            else:
                self._wake.wait(self.tick)
                self._wake.clear()

    def give_way(self) -> list[threading.Thread]:
        """A search of the user starts: stop the check that runs. Return its thread: the search waits for it."""
        with self._lock:
            self._gave_way = True
            if self._backend is not None and (cancel := getattr(self._backend, "cancel", None)):
                cancel()
            check = self._check
        return [check] if check is not None and check.is_alive() else []

    # ------------------------------------------------------------------ settings and state

    def checks_per_day(self) -> int:
        value = self.history.get_meta("checks_per_day")
        return int(value) if value in ("1", "2") else DEFAULT_CHECKS

    def set_checks_per_day(self, value: Any) -> None:
        if value not in CHECKS_PER_DAY or isinstance(value, bool):
            raise WatchError("Bermuda can check the watched searches once or twice a day (1 or 2).")
        self.history.set_meta("checks_per_day", str(value))

    def paused(self) -> str | None:
        """Return the reason if the watch stopped until tomorrow, else None."""
        until = self.history.get_meta("paused_until")
        if until is not None and self.clock() < float(until):
            return self.history.get_meta("paused_reason") or "The price watch stopped until tomorrow."
        return None

    def pause(self, cause: str) -> None:
        """Stop all checks until the next day. ``cause`` is a short sentence about Google."""
        self.history.set_meta("paused_until", str(next_midnight(self.clock())))
        self.history.set_meta("paused_reason", f"{cause} The price watch stops until tomorrow.")
        with self._lock:
            self._forced.clear()

    def blocked(self) -> str | None:
        """Return the reason if no check can start now, else None."""
        if self._stop.is_set():
            return "The price watch stopped."
        if reason := self.paused():
            return reason
        if self.app.searching():
            return "A search runs. Bermuda checks the watched searches after it."
        return None

    def status(self) -> dict[str, Any]:
        """Return the state of the watch for the page."""
        with self._lock:
            current, waiting, finished = self.current, len(self._forced), self.finished
        return {
            "on": True,
            "host": self.host,
            "checks_per_day": self.checks_per_day(),
            "paused": self.paused(),
            "checking": current,
            "waiting": waiting,
            "finished": finished,
            "alerts": self.history.alerts(),
            "limit": WATCH_LIMIT,
            "max": WATCH_MAX,
        }

    # ------------------------------------------------------------------ the watched searches

    def watch(self, key: str, target: Any) -> dict[str, Any]:
        """Watch the search with this target price. Raise WatchError if Bermuda cannot watch it."""
        if not isinstance(target, int) or isinstance(target, bool) or not 1 <= target <= 100_000:
            raise WatchError("The target price must be a whole number from 1 to 100000.")
        search = self.history.get(key)
        if search is None:
            raise WatchError("Bermuda cannot find this saved search.")
        if search["watch"] is None and len(self.history.watched()) >= WATCH_MAX:
            raise WatchError(f"Bermuda can watch {WATCH_MAX} searches at most. Stop a different watch first.")
        _, _, est = budget(self.app, search["form"], self.clock())
        self.history.set_watch(key, target, now=self.clock())
        return {"requests": est.requests_max, "limit": WATCH_LIMIT}

    def unwatch(self, key: str) -> bool:
        with self._lock:
            if key in self._forced:
                self._forced.remove(key)
        return self.history.set_watch(key, None)

    def estimate(self, key: str) -> dict[str, Any]:
        """Tell if Bermuda can watch the search, and why not. Send no requests."""
        search = self.history.get(key)
        if search is None:
            raise WatchError("Bermuda cannot find this saved search.")
        try:
            _, _, est = budget(self.app, search["form"], self.clock())
        except WatchError as exc:
            return {"ok": False, "reason": str(exc), "limit": WATCH_LIMIT}
        return {"ok": True, "requests": est.requests_max, "limit": WATCH_LIMIT}

    def check_now(self) -> int:
        """Check all watched searches now, one at a time. Return their number. Raise WatchError if a check cannot start."""
        if reason := self.blocked():
            raise WatchError(reason)
        keys = [s["key"] for s in self.history.watched()]
        if not keys:
            raise WatchError("No search is watched. Select Watch the price on a saved search first.")
        with self._lock:
            self._forced = keys
        self._wake.set()
        return len(keys)

    def next_due(self) -> dict[str, Any] | None:
        """Return the next search to check, or None. Check now first, then the schedule."""
        now = self.clock()
        watched = self.history.watched()
        by_key = {s["key"]: s for s in watched}
        with self._lock:
            self._forced = [k for k in self._forced if k in by_key]
            if self._forced:
                return by_key[self._forced[0]]
        interval = DAY / self.checks_per_day()
        for search in watched:
            retry = search["watch"]["retry_at"]
            if (now >= retry) if retry is not None else (now >= search["last_run"] + interval - EARLY):
                return search
        return None

    def run_once(self) -> CheckResult | None:
        """Check the next search that is due. Return the result, or None if no check ran."""
        if self.blocked():
            return None
        search = self.next_due()
        if search is None:
            return None
        box: list[CheckResult] = []
        thread = threading.Thread(target=lambda: box.append(self.check(search)), name=CHECK_THREAD, daemon=True)
        with self._lock:
            if search["key"] in self._forced:
                self._forced.remove(search["key"])
            self._gave_way = False
            self._check = thread
        thread.start()
        thread.join()
        with self._lock:
            self._check = None
            self.finished += 1
        return box[0] if box else None

    def check(self, search: dict[str, Any]) -> CheckResult:
        """Search again with the saved settings, add the run to the history, and notify if the price is low."""
        key, form = search["key"], search["form"]
        now = self.clock()
        try:
            params, plan, _ = budget(self.app, form, now)
        except WatchError as exc:
            self.history.check_later(key, now + DAY, str(exc))
            return CheckResult(key, "invalid", note=str(exc))
        lock = SearchLock()
        if (owner := current_owner(lock.path)) is not None:
            note = f"A different search sent requests to Google: {owner.describe()}. Bermuda tries again later."
            self.history.check_later(key, now + BUSY_RETRY, note)
            return CheckResult(key, "busy", note=note)
        backend = self.app.backend_factory(params)
        with self._lock:
            if self._stop.is_set() or self._gave_way or self.app.searching():
                return CheckResult(key, "stopped")
            self._backend, self.current = backend, key
        try:
            outcome = run_search(params, backend=backend, plan=plan, lock=lock)
            with self._lock:
                stopped = self._gave_way or self._stop.is_set()
            if stopped:
                raise Cancelled()
        except Cancelled:
            note = "Your search started during the check. Bermuda tries again later."
            self.history.check_later(key, self.clock() + BUSY_RETRY, note)
            return CheckResult(key, "stopped", note=note)
        except SearchBusy as exc:
            self.history.check_later(key, self.clock() + BUSY_RETRY, str(exc))
            return CheckResult(key, "busy", note=str(exc))
        except (RateLimited, ConsentRequired) as exc:
            cause = (
                "Google showed a consent page."
                if isinstance(exc, ConsentRequired)
                else "Google limited the requests from this computer."
            )
            self.pause(cause)
            self.history.check_later(key, None, cause)
            return CheckResult(key, "limited", note=cause)
        except Exception as exc:  # The watch continues with the other searches.
            traceback.print_exc()
            note = f"The check failed: {exc}"
            self.history.check_later(key, self.clock() + ERROR_RETRY, note)
            return CheckResult(key, "error", note=note)
        finally:
            with self._lock:
                self._backend, self.current = None, None
        run = self.history.record(params, outcome, form, source="watch", now=self.clock())
        self.history.check_done(key, self.clock())
        return CheckResult(key, "done", run=run, notified=self._tell(search, run))

    def _tell(self, search: dict[str, Any], run: dict[str, Any]) -> str | None:
        """Notify if the price is at the target or below it, or if it fell by a clear amount. Return the text."""
        price, target, key = run["lowest"], search["watch"]["target"], search["key"]
        if price is None:
            return None
        cur = run["currency"]
        route = f"{', '.join(search['origin'])} → {', '.join(search['dest'])}"
        days = [_day(d) for d in (run["out_date"], run["back_date"]) if d]
        trip = f"the round trip ({' to '.join(days)})" if search["return"] else f"one way ({' '.join(days)})"
        notified = self.history.notified_price(key)
        text = None
        if price <= target:
            if notified is None or price < notified:
                text = f"{route}: {money(price, cur)} for {trip}. Your target is {money(target, cur)}."
                self.history.set_notified(key, price, alert=text)
        else:
            if notified is not None:  # The price is above the target again. A new fall notifies again.
                self.history.set_notified(key, None)
            before = (search.get("last") or {}).get("lowest")
            if before is not None and before - price >= max(DROP_MIN, before * DROP_SHARE):
                text = f"{route}: the price fell from {money(before, cur)} to {money(price, cur)} for {trip}."
                self.history.set_notified(key, None, alert=text)
        if text and self.notify is not None:
            try:
                self.notify(TITLE, text)
            except Exception:  # The mark in the page still shows.
                traceback.print_exc()
        return text
