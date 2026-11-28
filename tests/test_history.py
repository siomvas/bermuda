"""The saved searches (the Recent list of the GUI) and their price history. No test sends requests to Google."""

import json
import sqlite3
import threading
import time
from dataclasses import replace

import pytest
from test_cli import FLIGHTS
from test_gui import FORM, request

from bermuda import cli, history
from bermuda.gui import App, make_server, params_from_json, saved_form
from bermuda.history import History, HistoryError, default_history_path, search_key, settings_of, summarize
from bermuda.service import run_search
from test_search import FakeBackend


def outcome_for(form, tmp_path, flights=FLIGHTS):
    """Run the search of the form on the fake flights. Return the parameters and the outcome."""
    params = params_from_json(form)
    params.cache_file = tmp_path / "cache.sqlite3"
    backend = FakeBackend(flights)
    backend.requests_made = 0
    return params, run_search(params, backend=backend, lock=False)


# --------------------------------------------------------------------------- the same search


def test_the_same_settings_give_the_same_key():
    key = search_key(params_from_json(FORM))
    # The order of the codes, their case and the spaces do not change the search.
    assert search_key(params_from_json({**FORM, "via": "vie, BGY", "exclude": "IT"})) == search_key(
        params_from_json({**FORM, "via": "BGY,VIE", "exclude": " it "})
    )
    # These settings do not change the flights or their prices.
    same = params_from_json({**FORM, "total_cost": True, "refresh": True})
    same.workers, same.interval, same.language, same.cache_hours = 1, 3.0, "de", 1
    assert search_key(same) == key
    # The old form value schengen_only=False is the zone "any".
    assert search_key(params_from_json({**FORM, "schengen_only": False})) == search_key(
        params_from_json({**FORM, "zone": "any"})
    )


@pytest.mark.parametrize(
    "change",
    [
        {"depart_to": "2026-12-21"},
        {"return_from": "", "return_to": ""},
        {"stay_max": "3"},
        {"dest": "ATH"},
        {"zone": "any"},
        {"via": "VIE"},
        {"exclude": "IT"},
        {"same_dest_airport": True},
        {"one_ticket": False},
        {"airport_change_allowed": False},
        {"min_connection": "90"},
        {"max_price": "300"},
        {"cabin_bag": True},
        {"currency": "EUR"},
        {"adults": "2"},
        {"arrive_by": "2026-12-21"},
        {"out_leave_after": "07:00"},
    ],
)
def test_settings_that_change_the_results_give_a_different_key(change):
    assert search_key(params_from_json({**FORM, **change})) != search_key(params_from_json(FORM))


def test_the_settings_are_normalized():
    settings = settings_of(params_from_json({**FORM, "origin": "stn, lgw", "via": "VIE , MUC"}))
    assert settings["origin"] == ["LGW", "STN"] and settings["via"] == ["MUC", "VIE"]
    assert settings["depart"] == ["2026-12-18", "2026-12-20"] and settings["return"] == ["2027-01-08", "2027-01-10"]
    assert settings["stay"] == [0, 2] and settings["zone"] == "schengen" and settings["currency"] == "GBP"
    assert settings_of(params_from_json({**FORM, "via": ""}))["via"] is None


# --------------------------------------------------------------------------- the lowest prices of a run


def test_summary_of_a_round_trip(tmp_path):
    _, outcome = outcome_for(FORM, tmp_path)
    run = summarize(outcome)
    assert run["lowest"] == run["round_trip"] == 346  # The same round trip as the terminal and the JSON file.
    assert (run["outbound"], run["inbound"]) == (242, 104)
    assert (run["out_date"], run["back_date"]) == ("2026-12-19", "2027-01-09")
    assert run["options"] == 2 and run["currency"] == "GBP"


def test_summary_of_a_one_way_search(tmp_path):
    _, outcome = outcome_for({**FORM, "return_from": "", "return_to": ""}, tmp_path)
    run = summarize(outcome)
    assert run["lowest"] == run["outbound"] == 242 and run["round_trip"] is None and run["inbound"] is None
    assert run["out_date"] == "2026-12-19" and run["back_date"] is None


def test_summary_without_a_round_trip(tmp_path):
    no_return = [f for f in FLIGHTS if f.origin != "SKG"]
    _, outcome = outcome_for(FORM, tmp_path, no_return)
    run = summarize(outcome)
    assert run["lowest"] is None and run["round_trip"] is None and run["outbound"] == 242


def test_summary_uses_the_price_also_with_total_cost(tmp_path):
    _, outcome = outcome_for(FORM, tmp_path)
    reverse = replace(outcome, outbound=list(reversed(outcome.outbound)), inbound=list(reversed(outcome.inbound)))
    assert summarize(reverse)["round_trip"] == 346


# --------------------------------------------------------------------------- the file


def test_the_file_is_next_to_the_cache(monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path))
    assert default_history_path() == tmp_path / "bermuda" / "history.sqlite3"


def test_record_and_read_a_search(tmp_path):
    params, outcome = outcome_for(FORM, tmp_path)
    store = History(tmp_path / "history.sqlite3")
    store.record(params, outcome, {**FORM, "refresh": True}, now=1000.0)
    store.record(params, outcome, {**FORM, "total_cost": True}, now=2000.0)
    [saved] = store.searches()
    assert saved["key"] == search_key(params) and saved["runs"] == 2
    assert saved["origin"] == ["LON"] and saved["dest"] == ["SKG"] and saved["depart"] == ["2026-12-18", "2026-12-20"]
    assert saved["form"]["total_cost"] is True  # The form of the last run.
    assert saved["form"]["refresh"] is False  # A click in the list never asks Google for new prices.
    assert saved["points"] == [[1000.0, 346], [2000.0, 346]]
    assert saved["last"]["ran_at"] == 2000.0 and saved["previous"]["ran_at"] == 1000.0
    assert (saved["created"], saved["last_run"]) == (1000.0, 2000.0)
    assert saved["watch"] is None


def test_the_last_run_is_first_and_a_search_can_be_removed(tmp_path):
    store = History(tmp_path / "history.sqlite3")
    one_way = {**FORM, "return_from": "", "return_to": ""}
    for n, form in enumerate((FORM, one_way)):
        params, outcome = outcome_for(form, tmp_path)
        store.record(params, outcome, form, now=1000.0 + n)
    keys = [s["key"] for s in store.searches()]
    assert keys == [search_key(params_from_json(one_way)), search_key(params_from_json(FORM))]
    assert store.remove(keys[0]) and not store.remove(keys[0])
    assert [s["key"] for s in store.searches()] == keys[1:]
    db = sqlite3.connect(store.path)
    assert db.execute("SELECT COUNT(*) FROM runs").fetchone()[0] == 1  # The runs go with the search.
    assert store.clear() == 1 and store.searches() == []


def test_the_file_keeps_a_limited_number_of_runs_and_searches(tmp_path, monkeypatch):
    monkeypatch.setattr(history, "MAX_RUNS", 3)
    monkeypatch.setattr(history, "MAX_SEARCHES", 2)
    store = History(tmp_path / "history.sqlite3")
    params, outcome = outcome_for(FORM, tmp_path)
    for n in range(5):
        store.record(params, outcome, FORM, now=float(n))
    assert [p[0] for p in store.searches()[0]["points"]] == [2.0, 3.0, 4.0]
    for n, day in enumerate(("2026-12-19", "2026-12-20")):
        p, o = outcome_for({**FORM, "depart_from": day}, tmp_path)
        store.record(p, o, FORM, now=10.0 + n)
    assert len(store.searches()) == 2 and search_key(params) not in [s["key"] for s in store.searches()]


def test_the_file_has_a_schema_version(tmp_path):
    store = History(tmp_path / "history.sqlite3")
    assert store.searches() == []
    store.close()
    db = sqlite3.connect(tmp_path / "history.sqlite3")
    assert db.execute("PRAGMA user_version").fetchone()[0] == history.SCHEMA_VERSION == 1
    db.execute("PRAGMA user_version = 99")
    db.commit()
    db.close()
    with pytest.raises(HistoryError, match="newer version of Bermuda"):
        History(tmp_path / "history.sqlite3").searches()


def test_a_damaged_file_gives_a_clear_error(tmp_path):
    (tmp_path / "history.sqlite3").write_bytes(b"this is not a database" * 100)
    with pytest.raises(HistoryError, match="Move the file"):
        History(tmp_path / "history.sqlite3").searches()


def test_no_file_until_the_first_use(tmp_path):
    store = History(tmp_path / "history.sqlite3")
    App(history=store)
    assert not store.path.exists()


# --------------------------------------------------------------------------- the GUI


@pytest.fixture
def server(tmp_path):
    backend = FakeBackend(FLIGHTS)
    backend.on_wait = None
    backend.requests_made = 0
    app = App(backend_factory=lambda params: backend, cache_file=tmp_path / "cache.sqlite3")
    srv = make_server(app, port=0)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield srv
    srv.shutdown()
    srv.server_close()


def wait(app, job):
    job.thread.join(10)
    assert job.state == "done", job.error


def test_a_search_from_the_page_goes_into_the_list(server):
    status, _, body = request(server, "POST", "/api/search", {**FORM, "has_return": True, "other": 1})
    assert status == 200
    app = server.RequestHandlerClass.app
    wait(app, app.get(json.loads(body)["job"]))
    status, _, body = request(server, "GET", "/api/history")
    [saved] = json.loads(body)["searches"]
    assert status == 200 and saved["last"]["lowest"] == 346
    assert saved["form"]["has_return"] is True and "other" not in saved["form"]  # Only the fields of the form.
    status, _, body = request(server, "POST", "/api/history/remove", {"key": saved["key"]})
    assert status == 200 and json.loads(body) == {"ok": True}
    assert json.loads(request(server, "GET", "/api/history")[2])["searches"] == []
    assert request(server, "POST", "/api/history/remove", {})[0] == 400


def test_a_search_without_form_values_is_not_saved(tmp_path):
    # The MCP server starts its searches with start_params. They do not go into the Recent list.
    backend = FakeBackend(FLIGHTS)
    app = App(backend_factory=lambda p: backend, cache_file=tmp_path / "c.sqlite3")
    wait(app, app.start_params(params_from_json(FORM)))
    assert app.history.searches() == []
    wait(app, app.start({**FORM, "has_return": True}))
    assert len(app.history.searches()) == 1


def test_a_failed_search_is_not_saved(tmp_path):
    class Broken(FakeBackend):
        def search(self, *a, **kw):
            raise RuntimeError("broken page")

    app = App(backend_factory=lambda p: Broken(FLIGHTS), cache_file=tmp_path / "c.sqlite3")
    job = app.start(FORM)
    job.thread.join(10)
    assert job.state == "error" and app.history.searches() == []


def test_a_history_error_does_not_stop_the_search(tmp_path):
    (tmp_path / "history.sqlite3").write_bytes(b"not a database" * 100)
    app = App(
        backend_factory=lambda p: FakeBackend(FLIGHTS),
        cache_file=tmp_path / "c.sqlite3",
        history=History(tmp_path / "history.sqlite3"),
    )
    job = app.start(FORM)
    wait(app, job)
    assert any("Recent list" in n for n in job.reporter.notes)


def test_saved_form_keeps_only_the_fields_of_the_form():
    assert saved_form({"origin": "LON", "has_return": False, "job": "x", "hub_picks": ["VIE"]}) == {
        "origin": "LON",
        "has_return": False,
        "hub_picks": ["VIE"],
    }


def test_the_page_has_the_recent_list():
    from bermuda.gui import _index_html

    page = _index_html().decode()
    assert 'id="tb-recent"' in page and 'id="recent"' in page and "/api/history" in page
    # The Recent item does not open the search sheet: only the search items (.tok) do that.
    assert 'class="tok" id="tb-recent"' not in page


# --------------------------------------------------------------------------- bermuda history


def test_bermuda_history_lists_and_clears(tmp_path, capsys):
    params, outcome = outcome_for(FORM, tmp_path)
    History().record(params, outcome, FORM, now=time.time())
    assert cli.main(["history"]) == 0
    printed = capsys.readouterr().out
    assert "LON → SKG" in printed and "£346" in printed and "Sat 19 Dec" in printed
    assert cli.main(["history", "--clear"]) == 0
    assert "removed 1 saved search." in capsys.readouterr().out
    assert cli.main(["history"]) == 0
    assert "no saved searches" in capsys.readouterr().out
