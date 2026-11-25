import csv
import json

from helpers import leg
from test_search import FakeBackend
from triangle_fares import cli, service

FLIGHTS = [
    leg("STN", "VIE", "2026-12-19 19:40", "2026-12-19 22:50", 123, "FR 730"),
    leg("VIE", "SKG", "2026-12-20 18:35", "2026-12-20 21:25", 119, "FR 180"),
    leg("SKG", "BGY", "2027-01-09 11:30", "2027-01-09 12:40", 88, "FR 412"),
    leg("MXP", "STN", "2027-01-09 17:55", "2027-01-09 19:00", 16, "FR 8317"),
    leg("BGY", "SKG", "2026-12-21 09:00", "2026-12-21 12:00", 15, "FR 1"),  # BGY reachable, but no London->BGY
]


def test_cli_end_to_end(monkeypatch, tmp_path, capsys):
    backend = FakeBackend(FLIGHTS)
    backend.on_wait = None
    backend.requests_made = 0
    monkeypatch.setattr(service, "GoogleFlights", lambda **kw: backend)
    out_csv, out_json = tmp_path / "t.csv", tmp_path / "t.json"
    code = cli.main([
        "--to", "SKG", "--depart", "2026-12-18..2026-12-20", "--return", "2027-01-08..2027-01-10",
        "--stay", "0-2", "--cache-file", str(tmp_path / "c.sqlite3"),
        "--csv", str(out_csv), "--json", str(out_json),
    ])  # fmt: skip
    assert code == 0
    printed = capsys.readouterr().out
    assert "Cheapest round trip: £346" in printed

    rows = list(csv.DictReader(out_csv.open()))
    assert {(r["direction"], r["total"], r["hub"]) for r in rows} == {
        ("outbound", "242", "VIE"),
        ("return", "104", "BGY/MXP"),
    }
    doc = json.loads(out_json.read_text())
    assert doc["cheapest_round_trip"]["total"] == 346
    assert "ATH" not in doc["query"]["hubs"]

    # Second run is served entirely from the cache.
    backend.queries.clear()
    assert (
        cli.main(["--to", "SKG", "--depart", "2026-12-18..2026-12-20", "--cache-file", str(tmp_path / "c.sqlite3")])
        == 0
    )
    assert backend.queries == []


def test_cli_rejects_bad_dates(capsys):
    assert cli.main(["--to", "SKG", "--depart", "someday"]) == 2
    assert cli.main(["--to", "SKG", "--depart", "2026-12-20", "--return", "2026-12-01"]) == 2


def test_cli_time_limits(monkeypatch, tmp_path, capsys):
    backend = FakeBackend(FLIGHTS)
    backend.on_wait = None
    backend.requests_made = 0
    monkeypatch.setattr(service, "GoogleFlights", lambda **kw: backend)
    base = [
        "--to", "SKG", "--depart", "2026-12-18..2026-12-20", "--return", "2027-01-08..2027-01-10",
        "--stay", "0-2", "--cache-file", str(tmp_path / "c.sqlite3"),
    ]  # fmt: skip

    # STN 19:40 is after 19:00 and SKG 21:25 is before 22:00; MXP->STN lands 19:00.
    assert cli.main([*base, "--out-leave-after", "19:00", "--out-land-by", "22:00", "--back-land-by", "7pm"]) == 0
    printed = capsys.readouterr().out
    assert "times out: leave after 19:00, land by 22:00 · back: land by 19:00" in printed
    assert "Cheapest round trip: £346" in printed

    assert cli.main([*base, "--out-leave-after", "20:00", "--back-land-by", "18:30"]) == 0
    printed = capsys.readouterr().out
    assert "No outbound options found" in printed and "No return options found" in printed


def test_cli_rejects_bad_times(capsys):
    assert cli.main(["--to", "SKG", "--depart", "2026-12-20", "--out-leave-after", "25:00"]) == 2
    assert cli.main(["--to", "SKG", "--depart", "2026-12-20", "--back-land-by", "soon"]) == 2
