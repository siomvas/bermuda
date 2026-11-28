"""The search lock: only one search on this computer sends requests to Google at a time.

The tests use fake backends, and a second process (a small Python program) that holds the lock.
The fixture private_cache_dir (conftest.py) gives each test its own lock file.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date
from pathlib import Path
from types import SimpleNamespace

import pytest
from test_cli import FLIGHTS
from test_gui import FORM, request

from bermuda import cli, gui, searchlock, service
from bermuda.estimate import estimate_search
from bermuda.google import Cancelled
from bermuda.gui import App, make_server
from bermuda.searchlock import Owner, SearchBusy, SearchLock, current_owner, default_lock_path
from bermuda.service import SearchParams, run_search
from test_search import FakeBackend

TRIP = dict(depart=(date(2026, 12, 18), date(2026, 12, 20)), ret=(date(2027, 1, 8), date(2027, 1, 10)))
CLI_TRIP = ["--to", "SKG", "--depart", "2026-12-18..2026-12-20", "--return", "2027-01-08..2027-01-10"]

HOLDER = """
import sys
from pathlib import Path

from bermuda.searchlock import SearchLock, set_program

set_program(sys.argv[2])
lock = SearchLock(Path(sys.argv[1]))
lock.acquire()
print("locked", flush=True)
sys.stdin.readline()  # Keep the lock until the test closes stdin.
lock.release()
"""


def fake() -> FakeBackend:
    backend = FakeBackend(FLIGHTS)
    backend.on_wait, backend.requests_made = None, 0
    return backend


@contextmanager
def other_process(program: str = "bermuda-gui", path: Path | None = None) -> Iterator[subprocess.Popen]:
    """Start a different process that holds the search lock. Release the lock at the end of the block."""
    child = subprocess.Popen(
        [sys.executable, "-c", HOLDER, str(path or default_lock_path()), program],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    )
    try:
        assert child.stdout is not None and child.stdout.readline().strip() == "locked"
        yield child
    finally:
        if child.poll() is None:
            assert child.stdin is not None
            child.stdin.close()
        child.wait(10)


class Hold(FakeBackend):
    """Stop in the first request until the test lets the search continue."""

    def __init__(self):
        super().__init__(FLIGHTS)
        self.on_wait, self.requests_made = None, 0
        self.inside, self.go = threading.Event(), threading.Event()

    def search(self, *args, **kwargs):
        self.inside.set()
        assert self.go.wait(10)
        return super().search(*args, **kwargs)


# --------------------------------------------------------------------------- the lock


def test_two_threads_only_one_search_sends_requests(tmp_path):
    first, second = Hold(), fake()
    results: list = []
    thread = threading.Thread(
        target=lambda: results.append(
            run_search(SearchParams(**TRIP, cache_file=tmp_path / "a.sqlite3"), backend=first)
        )
    )
    thread.start()
    assert first.inside.wait(10)  # The first search has the lock, and it waits in its first request.

    with pytest.raises(SearchBusy) as busy:
        run_search(SearchParams(**TRIP, cache_file=tmp_path / "b.sqlite3"), backend=second)
    assert busy.value.owner.this_process and "did not stop yet" in str(busy.value)
    assert second.queries == []  # The second search sent no requests.

    first.go.set()
    thread.join(10)
    assert results and results[0].outbound
    assert current_owner() is None  # The first search released the lock at its end.
    assert run_search(SearchParams(**TRIP, cache_file=tmp_path / "b.sqlite3"), backend=second).outbound


def test_two_processes_only_one_search_sends_requests(tmp_path):
    backend = fake()
    before = time.time()
    with other_process("bermuda-gui") as child:
        owner = current_owner()
        assert owner is not None and (owner.program, owner.pid) == ("bermuda-gui", child.pid)
        assert owner.started is not None and before - 1 <= owner.started <= time.time()
        assert not owner.this_process
        with pytest.raises(SearchBusy) as busy:
            run_search(SearchParams(**TRIP, cache_file=tmp_path / "c.sqlite3"), backend=backend)
        message = str(busy.value)
        assert f"bermuda-gui (process {child.pid}), started at" in message and "Wait until that search ends" in message
        assert backend.queries == []
    assert current_owner() is None
    assert run_search(SearchParams(**TRIP, cache_file=tmp_path / "c.sqlite3"), backend=backend).outbound
    assert default_lock_path().read_text() == ""  # A search removes its owner from the file at the end.


def test_the_lock_of_a_stopped_process_does_not_block(tmp_path):
    with other_process("bermuda-mcp") as child:
        child.kill()  # The process stops without a release (as after a crash or kill -9).
        child.wait(10)
    stale = json.loads(default_lock_path().read_text())
    assert stale["program"] == "bermuda-mcp" and stale["pid"] == child.pid  # The file still names the process.

    assert current_owner() is None
    backend = fake()
    assert run_search(SearchParams(**TRIP, cache_file=tmp_path / "c.sqlite3"), backend=backend).outbound
    assert backend.queries
    with SearchLock() as lock:
        assert lock.held and json.loads(default_lock_path().read_text())["pid"] == os.getpid()
    assert not lock.held


def test_a_search_that_reads_only_the_cache_needs_no_lock(tmp_path):
    params = SearchParams(**TRIP, cache_file=tmp_path / "c.sqlite3")
    backend = fake()
    first = run_search(params, backend=backend)
    sent = len(backend.queries)
    with other_process():
        again = run_search(params, backend=backend)
        assert len(backend.queries) == sent and again.cache_hits == sent
        assert [o.price for o in again.outbound] == [o.price for o in first.outbound]
        # The estimate never takes the lock, also for a search that is not in the cache.
        assert estimate_search(params, backend).requests_max == 0
        other = SearchParams(**TRIP, cache_file=tmp_path / "other.sqlite3")
        assert estimate_search(other, backend).requests_max > 0
        assert len(backend.queries) == sent


def test_owner_text_that_is_not_complete():
    assert Owner.from_json("") == Owner("an unknown program", None, None)
    assert Owner.from_json('{"program": "bermuda", "pid": "x", "started": true}') == Owner("bermuda", None, None)
    assert "an unknown program" in str(SearchBusy(Owner.from_json("{")))


def wait_in_searchlock(monkeypatch, during_the_wait) -> None:
    """Replace time.sleep in searchlock only. The other modules and threads keep the real time module."""
    fake = SimpleNamespace(sleep=lambda seconds: during_the_wait(), monotonic=time.monotonic, time=time.time)
    monkeypatch.setattr(searchlock, "time", fake)


def test_a_lock_that_is_released_during_the_check_has_no_owner(monkeypatch):
    # release() first removes the owner from the file, and then it unlocks the file. A check between
    # these two steps finds a lock without an owner. Before the fix, it told that "an unknown program"
    # had the lock, and a new search of the same program did not start (CI, Python 3.13).
    holder = SearchLock()
    holder.acquire()
    os.ftruncate(holder._fd, 0)  # The first step of release().
    wait_in_searchlock(monkeypatch, holder.release)  # The second step comes during the wait of the check.
    assert current_owner() is None


def test_a_lock_without_an_owner_after_the_wait_has_an_unknown_owner(monkeypatch):
    holder = SearchLock()
    holder.acquire()
    os.ftruncate(holder._fd, 0)
    waits = []
    wait_in_searchlock(monkeypatch, lambda: waits.append(1))
    try:
        assert current_owner() == Owner("an unknown program", None, None)
        assert len(waits) == 2  # Three examinations of the lock, with a wait between them.
    finally:
        holder.release()


# --------------------------------------------------------------------------- the GUI


@contextmanager
def gui_server(app: App):
    srv = make_server(app, port=0)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        yield srv
    finally:
        srv.shutdown()
        srv.server_close()


def wait_for(job, seconds: float = 10):
    deadline = time.monotonic() + seconds
    while job.state == "running" and time.monotonic() < deadline:
        time.sleep(0.02)
    if job.thread is not None:
        job.thread.join(seconds)
    return job


def test_gui_does_not_start_a_search_while_a_different_program_searches(tmp_path):
    backend = fake()
    app = App(backend_factory=lambda params: backend, cache_file=tmp_path / "c.sqlite3")
    with gui_server(app) as srv, other_process("bermuda") as child:
        status, _, body = request(srv, "POST", "/api/search", FORM)
        assert status == 409
        reply = json.loads(body)
        assert reply["busy"] is True and f"bermuda (process {child.pid})" in reply["error"]
        assert app.jobs == {} and backend.queries == []
        # The estimate does not need the lock.
        status, _, body = request(srv, "POST", "/api/estimate", FORM)
        assert status == 200 and json.loads(body)["requests_max"] > 0

    with gui_server(app) as srv:  # Fill the cache.
        status, _, body = request(srv, "POST", "/api/search", FORM)
        assert status == 200 and wait_for(app.get(json.loads(body)["job"])).state == "done"
    sent = len(backend.queries)
    with gui_server(app) as srv, other_process("bermuda"):  # A search from the cache starts.
        status, _, body = request(srv, "POST", "/api/search", FORM)
        assert status == 200
        job = wait_for(app.get(json.loads(body)["job"]))
        assert job.state == "done" and len(backend.queries) == sent


def test_gui_search_stops_if_a_different_program_takes_the_lock_after_the_check(tmp_path, monkeypatch):
    # The check sees no owner. Then the other program starts.
    monkeypatch.setattr(gui, "current_owner", lambda path=None: None)
    backend = fake()
    app = App(backend_factory=lambda params: backend, cache_file=tmp_path / "c.sqlite3")
    with other_process("bermuda-mcp") as child:
        job = wait_for(app.start(FORM))
    assert job.state == "error" and job.busy and f"bermuda-mcp (process {child.pid})" in (job.error or "")
    assert backend.queries == []


def test_gui_new_search_waits_for_the_cancelled_search_of_the_same_program(tmp_path):
    class SlowStop(FakeBackend):
        """After the cancel, the request continues for some time, as a request to Google does."""

        def __init__(self):
            super().__init__(FLIGHTS)
            self.on_wait, self.requests_made = None, 0
            self.inside, self.stop = threading.Event(), threading.Event()

        def cancel(self):
            self.stop.set()

        def search(self, *args, **kwargs):
            self.inside.set()
            self.stop.wait(10)
            time.sleep(0.5)
            raise Cancelled()

    slow, quick = SlowStop(), fake()
    backends = iter([slow, quick])
    app = App(backend_factory=lambda params: next(backends), cache_file=tmp_path / "c.sqlite3")
    first = app.start(FORM)
    assert slow.inside.wait(10)
    second = app.start(FORM)  # This cancels the first search. Its threads keep the lock for 0.5 s more.
    assert first.state == "cancelled"
    assert wait_for(second).state == "done", second.error
    assert "Bermuda waits for the previous search to stop." in second.reporter.notes
    assert current_owner() is None


def test_gui_search_uses_the_lock_file_from_the_start_of_the_search(tmp_path, monkeypatch):
    """The search thread can start after a change of the environment. It must use the lock file of the start.

    Before this fix, the thread found the lock file at its first request. In the tests, a search that
    continued into the next test then took the lock of that test, and the search of that test was "busy".
    """
    start_lock = Path(os.environ["XDG_CACHE_HOME"]) / "bermuda" / "search.lock"
    backend = Hold()
    held, go_on = threading.Event(), threading.Event()
    real_run_search = gui.run_search

    def late_run_search(*args, **kwargs):  # The thread starts the search after the change below.
        held.set()
        assert go_on.wait(10)
        return real_run_search(*args, **kwargs)

    monkeypatch.setattr(gui, "run_search", late_run_search)
    app = App(backend_factory=lambda params: backend, cache_file=tmp_path / "c.sqlite3")
    job = app.start(FORM)
    assert held.wait(10)
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "a-different-cache"))
    go_on.set()
    try:
        assert backend.inside.wait(10)  # The search takes the lock before its first request.
        owner = current_owner(start_lock)
        assert owner is not None and owner.this_process
        assert not default_lock_path().exists()  # Nothing in the new directory.
    finally:
        backend.go.set()
        wait_for(job)
    assert job.state == "done", job.error
    assert current_owner(start_lock) is None


# --------------------------------------------------------------------------- the MCP server


def test_mcp_start_search_tells_the_agent_to_wait(tmp_path, monkeypatch):
    pytest.importorskip("mcp")
    from test_mcp_server import TRIP as MCP_TRIP
    from test_mcp_server import finish, make, run, text

    backend = fake()
    searches, server = make(tmp_path, backend)

    async def refused(client):
        return (
            await client.call_tool("start_search", MCP_TRIP),
            await client.call_tool("estimate_search", MCP_TRIP),
        )

    with other_process("bermuda-gui") as child:
        started, estimated = run(server, refused)
    message = text(started)
    assert started.is_error and f"bermuda-gui (process {child.pid})" in message
    assert "Wait 2 minutes" in message and "call start_search again" in message
    assert not estimated.is_error  # The estimate does not need the lock.
    assert searches.app.jobs == {} and backend.queries == []

    # The other program takes the lock after the check: the search stops, and get_search tells the agent to wait.
    monkeypatch.setattr(gui, "current_owner", lambda path=None: None)

    async def stopped(client):
        started = await client.call_tool("start_search", MCP_TRIP)
        return await finish(client, started.structured_content["search_id"])

    with other_process("bermuda"):
        status = run(server, stopped).structured_content
    assert status["status"] == "failed" and status["error"]["code"] == "busy"
    assert "bermuda (process" in status["error"]["message"] and "Wait 2 minutes" in status["next_step"]
    assert status["requests_sent"] == 0


# --------------------------------------------------------------------------- the command line


def test_cli_stops_with_exit_code_75_while_a_different_program_searches(tmp_path, monkeypatch, capsys):
    backend = fake()
    monkeypatch.setattr(service, "GoogleFlights", lambda **kw: backend)
    cache = ["--cache-file", str(tmp_path / "c.sqlite3")]
    with other_process("bermuda-gui") as child:
        assert cli.main([*CLI_TRIP, *cache, "--plan"]) == 0  # --plan does not need the lock.
        assert cli.main([*CLI_TRIP, *cache]) == cli.EXIT_BUSY == 75
        printed = capsys.readouterr().out
        assert f"bermuda-gui (process {child.pid})" in " ".join(printed.split())
        assert backend.queries == []

        # The other program takes the lock after the check: run_search stops at the first request.
        monkeypatch.setattr(cli, "current_owner", lambda: None)
        assert cli.main([*CLI_TRIP, *cache]) == 75
        assert "The cache keeps the pages" in " ".join(capsys.readouterr().out.split())
        assert backend.queries == []

    assert cli.main([*CLI_TRIP, *cache]) == 0  # The lock is free again.
    sent = len(backend.queries)
    with other_process("bermuda-gui"):
        assert cli.main([*CLI_TRIP, *cache]) == 0  # A search from the cache needs no lock.
    assert len(backend.queries) == sent
