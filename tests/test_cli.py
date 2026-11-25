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


def test_cli_cabin_bag_flag(monkeypatch, tmp_path, capsys):
    backend = FakeBackend(FLIGHTS)
    backend.on_wait = None
    backend.requests_made = 0
    made = []
    monkeypatch.setattr(service, "GoogleFlights", lambda **kw: made.append(kw) or backend)
    out_json = tmp_path / "t.json"
    args = ["--to", "SKG", "--depart", "2026-12-18..2026-12-20", "--cache-file", str(tmp_path / "c.sqlite3")]
    assert cli.main([*args, "--cabin-bag", "--json", str(out_json)]) == 0
    assert made[-1]["cabin_bag"] is True
    printed = capsys.readouterr().out
    assert "with cabin bag" in printed and "including a cabin bag" in printed
    assert json.loads(out_json.read_text())["query"]["cabin_bag"] is True
    assert cli.main(args) == 0
    assert made[-1]["cabin_bag"] is False


def test_cli_rejects_bad_dates(capsys):
    assert cli.main(["--to", "SKG", "--depart", "someday"]) == 2
    assert cli.main(["--to", "SKG", "--depart", "2026-12-20", "--return", "2026-12-01"]) == 2
