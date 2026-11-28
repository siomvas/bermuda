"""The price watch. The tests use fake backends and a fake clock. No test sends requests to Google."""

import json
import threading
import time
from dataclasses import replace
from datetime import datetime
from types import SimpleNamespace

import pytest
from test_cli import FLIGHTS
from test_gui import FORM, request

from bermuda import desktop, watch
from bermuda.cache import ParsedPage
from bermuda.google import Cancelled, ConsentRequired, RateLimited
from bermuda.gui import App, make_server, params_from_json
from bermuda.history import History
from bermuda.searchlock import Owner, SearchLock
from bermuda.service import run_search
from bermuda.watch import Watcher, WatchError, next_midnight
from test_search import FakeBackend

SMALL = {**FORM, "via": "VIE,BGY,MXP", "has_return": True}  # A small search: 3 hubs, 3 + 3 days.
START = datetime(2026, 11, 2, 12, 0).timestamp()  # The fake time: before the dates of the search.


class Clock:
    def __init__(self, now=START):
        self.now = now

    def __call__(self):
        return self.now

    def add(self, hours):
        self.now += hours * 3600


class Fake(FakeBackend):
    """The fake flights. ``factor`` changes the prices. ``error`` is raised at the first request.
    ``block``: the first request waits until the search is cancelled."""

    def __init__(self, factor=1.0, error=None, block=False):
        super().__init__(FLIGHTS)
        self.factor, self.error, self.block = factor, error, block
        self.requests_made = 0
        self.on_wait = None
        self.stop = threading.Event()
        self.started = threading.Event()

    def cancel(self):
        self.stop.set()

    def search(self, day, origins, destinations, **kw):
        self.started.set()
        if self.block:
            self.stop.wait(10)
        if self.stop.is_set():
            raise Cancelled()
        if self.error:
            raise self.error
        with self._lock:
            self.requests_made += 1
        page = super().search(day, origins, destinations, **kw)
        return ParsedPage([replace(f, price=round(f.price * self.factor)) for f in page.itineraries], page.truncated)


class Factory:
    """Give the next backend of ``plan`` for each search, then normal backends. Keep all backends."""

    def __init__(self, *plan):
        self.plan = list(plan)
        self.made = []

    def __call__(self, params):
        backend = self.plan.pop(0) if self.plan else Fake()
        self.made.append(backend)
        return backend

    def requests(self):
        return sum(b.requests_made for b in self.made)


@pytest.fixture
def setup(tmp_path):
    """Return a function that makes an app, a watcher and one saved search of ``form``. Stop the watchers at the end."""
    watchers = []

    def make(form=SMALL, factory=None, notify=None):
        factory = factory or Factory()
        app = App(
            backend_factory=factory, cache_file=tmp_path / "cache.sqlite3", history=History(tmp_path / "h.sqlite3")
        )
        clock = Clock()
        notes = []
        watcher = Watcher(app, notify=notify or (lambda title, text: notes.append((title, text))), clock=clock)
        watchers.append(watcher)
        params = params_from_json(form)
        params.cache_file = tmp_path / "seed.sqlite3"  # Not the cache of the checks.
        outcome = run_search(params, backend=Fake(), lock=False)
        app.history.record(params, outcome, form, now=clock.now)
        key = app.history.searches()[0]["key"]
        return SimpleNamespace(app=app, watcher=watcher, clock=clock, key=key, factory=factory, notes=notes)

    yield make
    for w in watchers:
        w.stop()


# --------------------------------------------------------------------------- what can be watched


def test_a_small_search_can_be_watched_and_the_estimate_sends_no_requests(setup):
    s = setup()
    answer = s.watcher.watch(s.key, 300)
    assert answer["limit"] == watch.WATCH_LIMIT == 150 and 0 < answer["requests"] <= 150
    assert s.watcher.estimate(s.key)["ok"] is True
    [saved] = s.app.history.watched()
    assert saved["watch"]["target"] == 300 and saved["watch"]["since"] == s.clock.now
    assert s.factory.made and s.factory.requests() == 0


def test_a_large_search_cannot_be_watched(setup, monkeypatch):
    s = setup()
    monkeypatch.setattr(watch, "WATCH_LIMIT", 3)
    with pytest.raises(WatchError, match=r"can need up to \d+ requests to Google, and a watched search can need 3"):
        s.watcher.watch(s.key, 300)
    answer = s.watcher.estimate(s.key)
    assert answer["ok"] is False and "fewer dates, fewer hubs" in answer["reason"]
    assert s.app.history.watched() == [] and s.factory.requests() == 0


@pytest.mark.parametrize("target", ["300", 0, 100_001, True, None, 12.5])
def test_the_target_must_be_a_whole_number(setup, target):
    s = setup()
    with pytest.raises(WatchError, match="whole number"):
        s.watcher.watch(s.key, target)


def test_past_dates_and_unknown_searches_cannot_be_watched(setup):
    s = setup()
    s.clock.now = datetime(2026, 12, 21).timestamp()  # After the last date to leave home.
    with pytest.raises(WatchError, match="dates of this search are past"):
        s.watcher.watch(s.key, 300)
    with pytest.raises(WatchError, match="cannot find"):
        s.watcher.watch("nope", 300)


def test_the_number_of_watched_searches_has_a_limit(setup, monkeypatch, tmp_path):
    monkeypatch.setattr(watch, "WATCH_MAX", 1)
    s = setup()
    s.watcher.watch(s.key, 300)
    s.watcher.watch(s.key, 250)  # A change of the target is not a new watch.
    other = {**SMALL, "depart_to": "2026-12-19"}
    params = params_from_json(other)
    params.cache_file = tmp_path / "seed.sqlite3"
    s.app.history.record(params, run_search(params, backend=Fake(), lock=False), other)
    second = next(x["key"] for x in s.app.history.searches() if x["key"] != s.key)
    with pytest.raises(WatchError, match="1 searches at most"):
        s.watcher.watch(second, 300)
    assert s.watcher.unwatch(s.key)
    s.watcher.watch(second, 300)


# --------------------------------------------------------------------------- the schedule


@pytest.mark.parametrize(("per_day", "early", "due"), [(1, 23.4, 23.6), (2, 11.4, 11.6)])
def test_the_checks_follow_the_schedule(setup, per_day, early, due):
    s = setup()
    s.watcher.set_checks_per_day(per_day)
    s.watcher.watch(s.key, 300)
    assert s.watcher.run_once() is None  # The search ran just now.
    s.clock.add(early)
    assert s.watcher.run_once() is None
    s.clock.add(due - early)
    result = s.watcher.run_once()
    assert result.status == "done" and result.run["source"] == "watch" and result.run["lowest"] == 346
    saved = s.app.history.get(s.key)
    assert saved["runs"] == 2 and saved["watch"]["last_check"] == s.clock.now and saved["last"]["source"] == "watch"
    assert s.watcher.run_once() is None  # The next check is a day (or half a day) later.


def test_the_setting_accepts_once_or_twice_a_day(setup):
    s = setup()
    assert s.watcher.checks_per_day() == watch.DEFAULT_CHECKS == 1
    for bad in (0, 3, "2", True):
        with pytest.raises(WatchError):
            s.watcher.set_checks_per_day(bad)
    s.watcher.set_checks_per_day(2)
    assert Watcher(s.app, clock=s.clock).checks_per_day() == 2  # The setting is in the history file.


def test_check_now_checks_each_watched_search_and_reuses_the_cache(setup):
    s = setup()
    with pytest.raises(WatchError, match="No search is watched"):
        s.watcher.check_now()
    s.watcher.watch(s.key, 300)
    assert s.watcher.check_now() == 1 and s.watcher.status()["waiting"] == 1
    first = s.watcher.run_once()
    assert first.status == "done" and s.factory.made[-1].requests_made > 0
    assert s.watcher.run_once() is None  # Check now checked each search one time.
    s.watcher.check_now()
    second = s.watcher.run_once()
    assert second.status == "done" and second.run["requests"] == 0  # The cache has all pages of the first check.
    assert s.watcher.status()["finished"] == 2


# --------------------------------------------------------------------------- rate limit, lock and the searches of the user


@pytest.mark.parametrize(
    ("error", "text"),
    [(RateLimited("too many"), "limited the requests"), (ConsentRequired("consent"), "consent page")],
)
def test_a_rate_limit_or_a_consent_page_stops_the_watch_until_tomorrow(setup, error, text):
    # watch(), then the estimate and the search of the check.
    s = setup(factory=Factory(Fake(), Fake(), Fake(error=error)))
    s.watcher.set_checks_per_day(2)
    s.watcher.watch(s.key, 300)
    s.watcher.check_now()
    result = s.watcher.run_once()
    assert result.status == "limited" and text in result.note
    assert text in s.watcher.paused() and "until tomorrow" in s.watcher.paused()
    assert s.watcher.status()["waiting"] == 0 and s.watcher.status()["paused"]
    with pytest.raises(WatchError, match="until tomorrow"):
        s.watcher.check_now()
    s.clock.add(11.75)  # 23:45: the next check is due, but the watch stopped until tomorrow.
    assert s.watcher.run_once() is None
    s.clock.now = next_midnight(START) + 60  # 00:01 on the next day.
    assert s.watcher.paused() is None
    assert s.watcher.run_once().status == "done"


def test_a_rate_limit_in_a_search_of_the_user_also_stops_the_watch(setup):
    s = setup(factory=Factory(Fake(error=RateLimited("too many"))))
    job = s.app.start(SMALL)
    job.thread.join(10)
    assert job.state == "error"
    assert "limited the requests" in s.watcher.paused()


def test_next_midnight_is_the_start_of_the_next_local_day():
    assert datetime.fromtimestamp(next_midnight(START)) == datetime(2026, 11, 3)


def test_a_check_does_not_run_while_a_different_search_has_the_lock(setup):
    s = setup()
    s.watcher.watch(s.key, 300)
    s.watcher.check_now()
    with SearchLock():  # A search (here: in this process) sends requests to Google.
        result = s.watcher.run_once()
    assert result.status == "busy" and "tries again later" in result.note
    saved = s.app.history.get(s.key)
    assert saved["runs"] == 1 and saved["watch"]["retry_at"] == s.clock.now + watch.BUSY_RETRY
    assert s.factory.requests() == 0
    s.clock.add(0.2)
    assert s.watcher.run_once() is None  # Not before the time of the retry.
    s.clock.add(0.1)
    assert s.watcher.run_once().status == "done"
    assert s.app.history.get(s.key)["watch"]["retry_at"] is None


def test_a_check_waits_for_a_different_program(setup, monkeypatch):
    s = setup()
    s.watcher.watch(s.key, 300)
    monkeypatch.setattr(watch, "current_owner", lambda path=None: Owner("bermuda", 4242, time.time()))
    s.watcher.check_now()
    result = s.watcher.run_once()
    assert result.status == "busy" and "process 4242" in result.note and s.factory.requests() == 0


def test_no_check_during_a_search_of_the_user(setup):
    s = setup()
    s.watcher.watch(s.key, 300)
    s.app.jobs["user"] = SimpleNamespace(state="running", thread=None)
    with pytest.raises(WatchError, match="A search runs"):
        s.watcher.check_now()
    s.clock.add(30)
    assert s.watcher.run_once() is None
    del s.app.jobs["user"]
    assert s.watcher.run_once().status == "done"


def test_a_search_of_the_user_stops_the_check(setup):
    blocking = Fake(block=True)
    s = setup(factory=Factory(Fake(), Fake(), blocking))  # watch(), then the estimate and the search of the check.
    s.watcher.watch(s.key, 300)
    s.watcher.check_now()
    results = []
    thread = threading.Thread(target=lambda: results.append(s.watcher.run_once()))
    thread.start()
    assert blocking.started.wait(5)
    job = s.app.start(SMALL)  # The search of the user cancels the check, and waits for it.
    job.thread.join(10)
    thread.join(10)
    assert job.state == "done", job.error
    assert blocking.stop.is_set() and results[0].status == "stopped"
    saved = s.app.history.get(s.key)
    assert saved["watch"]["retry_at"] == s.clock.now + watch.BUSY_RETRY
    assert [r[0] for r in saved["points"]].count(s.clock.now) == 1  # The run of the user, not of the check.
    assert saved["last"]["source"] == "search"


def test_the_watch_thread_checks_and_stops(setup):
    s = setup()
    s.watcher.tick = s.watcher.gap = 0.05
    s.watcher.watch(s.key, 300)
    s.watcher.check_now()
    s.watcher.start()
    for _ in range(100):
        if s.watcher.status()["finished"]:
            break
        time.sleep(0.05)
    assert s.watcher.status()["finished"] == 1
    s.app.cancel_all()  # The server stops: the watch stops too.
    assert not s.watcher._thread.is_alive()


# --------------------------------------------------------------------------- notifications


def recheck(s, factor, tmp_path, n):
    """Check again with new prices. A new cache file: the old pages have the old prices."""
    s.app.cache_file = tmp_path / f"cache-{n}.sqlite3"
    s.factory.plan = [Fake(), Fake(factor)]
    s.watcher.check_now()
    return s.watcher.run_once()


def test_a_price_at_the_target_notifies_one_time(setup, tmp_path):
    s = setup()
    s.watcher.watch(s.key, 346)
    result = recheck(s, 1.0, tmp_path, 1)
    assert result.notified == "LON → SKG: £346 for the round trip (Sat 19 Dec to Sat 9 Jan). Your target is £346."
    assert s.notes == [("Bermuda", result.notified)]
    assert s.app.history.alerts() == 1 and s.watcher.status()["alerts"] == 1
    assert s.app.history.get(s.key)["watch"]["alert"] == result.notified
    s.app.history.seen()
    assert s.app.history.alerts() == 0
    assert recheck(s, 1.0, tmp_path, 2).notified is None  # The same price: no new notification.
    lower = recheck(s, 0.9, tmp_path, 3)
    assert "£311 for the round trip" in lower.notified  # A lower price notifies again.
    assert recheck(s, 1.5, tmp_path, 4).notified is None  # Above the target.
    assert s.app.history.notified_price(s.key) is None
    assert "£346" in recheck(s, 1.0, tmp_path, 5).notified  # At the target again: a new notification.
    assert len(s.notes) == 3


def test_a_clear_fall_of_the_price_notifies(setup, tmp_path):
    s = setup()
    s.watcher.watch(s.key, 100)
    assert recheck(s, 0.95, tmp_path, 1).notified is None  # 5 % lower: not a clear fall.
    fall = recheck(s, 0.8, tmp_path, 2)
    assert fall.notified == "LON → SKG: the price fell from £329 to £276 for the round trip (Sat 19 Dec to Sat 9 Jan)."
    assert s.app.history.alerts() == 1


def test_an_error_of_the_notification_does_not_stop_the_check(setup, tmp_path):
    def broken(title, text):
        raise OSError("no osascript")

    s = setup(notify=broken)
    s.watcher.watch(s.key, 400)
    result = recheck(s, 1.0, tmp_path, 1)
    assert result.status == "done" and result.notified and s.app.history.alerts() == 1


def test_the_macos_notification_gives_the_texts_as_arguments(monkeypatch):
    calls = []
    monkeypatch.setattr(watch.subprocess, "run", lambda command, **kw: calls.append((command, kw)))
    watch.notify_macos("Bermuda", 'LON → SKG: "£99" -e do shell script')
    [(command, kw)] = calls
    assert command == [
        "osascript",
        "-e", "on run argv",
        "-e", "display notification (item 2 of argv) with title (item 1 of argv)",
        "-e", "end run",
        "--", "Bermuda", 'LON → SKG: "£99" -e do shell script',
    ]  # fmt: skip
    assert kw["check"] is False and kw["timeout"] > 0


def test_the_notifier_of_the_system(monkeypatch):
    monkeypatch.setattr(watch.shutil, "which", lambda name: f"/usr/bin/{name}")
    monkeypatch.setattr(watch.sys, "platform", "darwin")
    assert watch.system_notifier() is watch.notify_macos
    monkeypatch.setattr(watch.sys, "platform", "linux")
    assert watch.system_notifier() is watch.notify_linux
    monkeypatch.setattr(watch.shutil, "which", lambda name: None)
    assert watch.system_notifier() is None


# --------------------------------------------------------------------------- the API and the app


@pytest.fixture
def served(setup):
    s = setup()
    srv = make_server(s.app, port=0)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    s.srv = srv
    yield s
    srv.shutdown()
    srv.server_close()


def call(s, path, body=None):
    status, _, data = request(s.srv, "POST" if body is not None else "GET", path, body)
    return status, json.loads(data)


def test_the_watch_api(served, monkeypatch):
    s = served
    status, body = call(s, "/api/watch")
    assert status == 200 and body["on"] and body["host"] == "gui" and body["limit"] == 150 and body["alerts"] == 0
    assert call(s, "/api/watch/estimate", {"key": s.key})[1]["ok"] is True
    assert call(s, "/api/watch/set", {"key": s.key, "target": 300})[0] == 200
    history = call(s, "/api/history")[1]
    assert history["searches"][0]["watch"]["target"] == 300 and history["watch"]["on"]
    assert call(s, "/api/watch/set", {"key": s.key, "target": "x"})[0] == 400
    assert call(s, "/api/watch/set", {"target": 3})[0] == 400
    assert call(s, "/api/watch/settings", {"checks_per_day": 2})[1]["checks_per_day"] == 2
    assert call(s, "/api/watch/settings", {"checks_per_day": 5})[0] == 400
    assert call(s, "/api/watch/check", {}) == (200, {"ok": True, "searches": 1})
    s.watcher.pause("Google limited the requests from this computer.")
    status, body = call(s, "/api/watch/check", {})
    assert status == 409 and "until tomorrow" in body["error"]
    assert call(s, "/api/watch/seen", {}) == (200, {"ok": True})
    assert call(s, "/api/watch/stop", {"key": s.key}) == (200, {"ok": True})
    assert call(s, "/api/history")[1]["searches"][0]["watch"] is None
    monkeypatch.setattr(watch, "WATCH_LIMIT", 2)
    status, body = call(s, "/api/watch/set", {"key": s.key, "target": 300})
    assert status == 400 and "cannot watch this search" in body["error"]


def test_without_a_watch_the_page_hides_it(served):
    s = served
    s.app.watcher = None
    assert call(s, "/api/watch") == (200, {"on": False})
    assert call(s, "/api/history")[1]["watch"] == {"on": False}
    status, body = call(s, "/api/watch/set", {"key": s.key, "target": 300})
    assert status == 409 and "off in this program" in body["error"]


def test_the_app_starts_the_watch(tmp_path):
    app, server, _ = desktop.start_server(port=0, cache_file=tmp_path / "cache.sqlite3")
    watcher = desktop.start_watch(app, notify=lambda title, text: None)
    assert app.watcher is watcher and watcher.host == "app" and watcher._thread.is_alive()
    desktop.stop_server(app, server)
    assert not watcher._thread.is_alive()


def test_the_page_has_the_watch():
    from bermuda.gui import _index_html

    page = _index_html().decode()
    for text in ("/api/watch/set", "/api/watch/check", "Check now", 'id="tok-recent"', "Watch the price"):
        assert text in page
