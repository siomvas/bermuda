"""The outbound options during the search: the GUI shows them while the return search continues."""

import json
import threading
import time
from datetime import date

from test_cli import FLIGHTS
from test_gui import FORM, request

from bermuda.gui import App, make_server
from bermuda.search import NullReporter
from bermuda.service import SearchParams, run_search
from test_search import FakeBackend

ROUND_TRIP = dict(depart=(date(2026, 12, 18), date(2026, 12, 20)), ret=(date(2027, 1, 8), date(2027, 1, 10)))


class Recorder(NullReporter):
    """Keep the order of the phases and of the outbound options."""

    def __init__(self):
        self.events: list[tuple[str, object]] = []

    def start(self, label, total):
        self.events.append(("start", label))

    def partial(self, direction, options):
        self.events.append(("partial", (direction, [o.price for o in options])))


def fake() -> FakeBackend:
    backend = FakeBackend(FLIGHTS)
    backend.on_wait, backend.requests_made = None, 0
    return backend


def test_run_search_gives_the_outbound_options_before_the_return_search(tmp_path):
    recorder = Recorder()
    outcome = run_search(SearchParams(**ROUND_TRIP, cache_file=tmp_path / "c.sqlite3"), recorder, backend=fake())
    kinds = [kind if kind == "partial" else value.split(":")[0] for kind, value in recorder.events]
    first_return = kinds.index("return")
    assert kinds.count("partial") == 1 and kinds.index("partial") == first_return - 1
    assert all(k == "outbound" for k in kinds[: first_return - 1])
    assert recorder.events[first_return - 1][1] == ("outbound", [o.price for o in outcome.outbound])


def test_partial_options_obey_the_airline_filter_and_one_way_has_none(tmp_path):
    recorder = Recorder()
    params = SearchParams(**ROUND_TRIP, cache_file=tmp_path / "c.sqlite3", exclude_airlines="Ryanair")
    run_search(params, recorder, backend=fake())
    assert ("partial", ("outbound", [])) in recorder.events  # All flights in FLIGHTS are Ryanair flights.
    recorder = Recorder()
    run_search(SearchParams(depart=ROUND_TRIP["depart"], cache_file=tmp_path / "c.sqlite3"), recorder, backend=fake())
    assert not [e for e in recorder.events if e[0] == "partial"]  # One way: the result comes at the end.


class HoldReturn(FakeBackend):
    """Stop the first query of the return search (from SKG) until the test lets it continue."""

    def __init__(self):
        super().__init__(FLIGHTS)
        self.on_wait, self.requests_made = None, 0
        self.go = threading.Event()

    def search(self, day, origins, destinations, **kw):
        if tuple(origins) == ("SKG",):
            self.go.wait(10)
        return super().search(day, origins, destinations, **kw)


def wait_for(srv, job, check, seconds=10):
    end = time.time() + seconds
    while time.time() < end:
        data = json.loads(request(srv, "GET", f"/api/job/{job}")[2])
        if check(data):
            return data
        time.sleep(0.05)
    raise AssertionError(f"no change: {data}")


def test_gui_shows_the_outbound_options_during_the_search(tmp_path):
    backend = HoldReturn()
    app = App(backend_factory=lambda params: backend, cache_file=tmp_path / "c.sqlite3")
    srv = make_server(app, port=0)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        job = json.loads(request(srv, "POST", "/api/search", FORM)[2])["job"]
        data = wait_for(srv, job, lambda d: d["partial"] == "outbound")
        assert data["state"] == "running" and "result" not in data
        status, _, body = request(srv, "GET", f"/api/job/{job}/partial")
        early = json.loads(body)
        assert status == 200 and early["partial"] is True and early["return"] is None
        assert [o["p"] for o in early["outbound"]] == [242]
        assert early["query"]["return"] == ["2027-01-08", "2027-01-10"]  # The page knows that it is a round trip.
        status, _, _ = request(srv, "GET", f"/api/job/{job}/trips.csv")
        assert status == 409  # The downloads come at the end.

        backend.go.set()
        data = wait_for(srv, job, lambda d: d["state"] != "running")
        assert data["state"] == "done" and [o["p"] for o in data["result"]["return"]] == [104]
        assert "partial" not in data["result"]
    finally:
        backend.go.set()
        srv.shutdown()
        srv.server_close()


def test_partial_is_not_ready_before_the_outbound_search_ends(tmp_path):
    started, go = threading.Event(), threading.Event()

    class Hold(FakeBackend):
        def search(self, *a, **kw):
            started.set()
            go.wait(10)
            return super().search(*a, **kw)

    backend = Hold(FLIGHTS)
    backend.on_wait, backend.requests_made = None, 0
    app = App(backend_factory=lambda params: backend, cache_file=tmp_path / "c.sqlite3")
    srv = make_server(app, port=0)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        job = json.loads(request(srv, "POST", "/api/search", FORM)[2])["job"]
        assert started.wait(5)
        assert json.loads(request(srv, "GET", f"/api/job/{job}")[2])["partial"] is None
        status, _, body = request(srv, "GET", f"/api/job/{job}/partial")
        assert status == 409 and "not ready" in json.loads(body)["error"]
    finally:
        go.set()
        app.cancel_all()
        srv.shutdown()
        srv.server_close()
