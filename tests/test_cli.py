import csv
import json
from dataclasses import replace

import pytest

from bermuda import cli, service
from bermuda.models import Option
from helpers import connection, leg
from test_search import FakeBackend

FLIGHTS = [
    leg("STN", "VIE", "2026-12-19 19:40", "2026-12-19 22:50", 123, "FR 730"),
    leg("VIE", "SKG", "2026-12-20 18:35", "2026-12-20 21:25", 119, "FR 180"),
    leg("SKG", "BGY", "2027-01-09 11:30", "2027-01-09 12:40", 88, "FR 412"),
    leg("MXP", "STN", "2027-01-09 17:55", "2027-01-09 19:00", 16, "FR 8317"),
    leg(
        "BGY", "SKG", "2026-12-21 09:00", "2026-12-21 12:00", 15, "FR 1"
    ),  # A flight from BGY, but no flight London->BGY.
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
    assert "Lowest-price round trip: £346" in printed

    rows = list(csv.DictReader(out_csv.open()))
    assert {(r["direction"], r["total"], r["hub"]) for r in rows} == {
        ("outbound", "242", "VIE"),
        ("return", "104", "BGY/MXP"),
    }
    doc = json.loads(out_json.read_text())
    assert doc["cheapest_round_trip"]["total"] == 346
    assert "ATH" not in doc["query"]["hubs"]

    # The second search uses only the cache.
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
    assert "with cabin bag" in printed and "with a cabin bag; checked bags cost more" in printed
    assert json.loads(out_json.read_text())["query"]["cabin_bag"] is True
    assert cli.main(args) == 0
    assert made[-1]["cabin_bag"] is False


def test_cli_rejects_bad_dates(capsys):
    assert cli.main(["--to", "SKG", "--depart", "someday"]) == 2
    assert cli.main(["--to", "SKG", "--depart", "2026-12-20", "--return", "2026-12-01"]) == 2


def _on(itin, flight, airline):
    """Return the same itinerary on a different airline."""
    segs = tuple(replace(s, flight=flight, airline=airline) for s in itin.segments)
    return replace(itin, segments=segs, airline=airline)


def test_drop_airlines_matches_codes_and_names():
    fr = leg("STN", "VIE", "2026-12-19 08:00", "2026-12-19 11:00", 50, "FR 1")
    u2 = _on(leg("LGW", "VIE", "2026-12-19 09:00", "2026-12-19 12:00", 60), "U2 8461", "easyJet")
    w6 = _on(leg("VIE", "SKG", "2026-12-19 18:00", "2026-12-19 21:00", 40), "W6 4301", "Wizz Air Malta")
    a, b = Option("outbound", (fr, w6)), Option("outbound", (u2, w6))
    lh = Option("outbound", (connection("LHR", "MUC", "SKG", ("2026-12-19 07:00", "2026-12-19 10:00",
                                                              "2026-12-19 12:00", "2026-12-19 15:00")),))  # fmt: skip
    options = [a, b, lh]
    assert service.drop_airlines(options, ["FR"]) == [b, lh]
    assert service.drop_airlines(options, ["easyjet"]) == [a, lh]
    assert service.drop_airlines(options, ["Wizz"]) == [lh]  # Full words of the name.
    assert service.drop_airlines(options, ["izz"]) == options  # ...not parts of words.
    assert service.drop_airlines(options, ["lh", "Ryanair"]) == [b]
    matched: set[str] = set()
    assert service.drop_airlines(options, ["Aegean", "u2"], matched) == [a, lh] and matched == {"u2"}
    assert service.airline_tokens(" FR, Wizz Air ,,") == ["FR", "Wizz Air"]


def test_cli_exclude_airline(monkeypatch, tmp_path, capsys):
    flights = [
        *FLIGHTS,
        _on(leg("LGW", "VIE", "2026-12-19 07:00", "2026-12-19 10:10", 140), "U2 8461", "easyJet"),
        _on(leg("VIE", "SKG", "2026-12-19 16:00", "2026-12-19 18:50", 150), "OS 801", "Austrian"),
    ]
    backend = FakeBackend(flights)
    backend.on_wait = None
    backend.requests_made = 0
    monkeypatch.setattr(service, "GoogleFlights", lambda **kw: backend)
    args = ["--to", "SKG", "--depart", "2026-12-18..2026-12-20", "--stay", "0-2",
            "--cache-file", str(tmp_path / "c.sqlite3")]  # fmt: skip

    out_json = tmp_path / "all.json"
    assert cli.main([*args, "--json", str(out_json)]) == 0
    assert {o["price"] for o in json.loads(out_json.read_text())["outbound"]} == {242, 259, 290}

    out_json = tmp_path / "no-fr.json"
    assert (
        cli.main([*args, "--exclude-airline", "FR", "--exclude-airline", "Nowhere Air", "--json", str(out_json)]) == 0
    )
    doc = json.loads(out_json.read_text())
    assert [(o["price"], o["hub"]) for o in doc["outbound"]] == [(290, "VIE")]
    assert doc["query"]["excluded_airlines"] == ["FR", "Nowhere Air"]
    printed = capsys.readouterr().out
    assert "no FR, Nowhere Air" in printed
    assert "are not in the results" in printed and "Nowhere Air" in printed

    assert cli.main([*args, "--exclude-airline", "ryanair,easyJet", "--json", str(out_json)]) == 0
    assert json.loads(out_json.read_text())["outbound"] == []


def test_cli_time_limits(monkeypatch, tmp_path, capsys):
    backend = FakeBackend(FLIGHTS)
    backend.on_wait = None
    backend.requests_made = 0
    monkeypatch.setattr(service, "GoogleFlights", lambda **kw: backend)
    base = [
        "--to", "SKG", "--depart", "2026-12-18..2026-12-20", "--return", "2027-01-08..2027-01-10",
        "--stay", "0-2", "--cache-file", str(tmp_path / "c.sqlite3"),
    ]  # fmt: skip

    # STN 19:40 is after 19:00, and SKG 21:25 is before 22:00. MXP->STN lands at 19:00.
    assert cli.main([*base, "--out-leave-after", "19:00", "--out-land-by", "22:00", "--back-land-by", "7pm"]) == 0
    printed = capsys.readouterr().out
    assert "times out: leave after 19:00, land by 22:00 · back: land by 19:00" in printed
    assert "Lowest-price round trip: £346" in printed

    assert cli.main([*base, "--out-leave-after", "20:00", "--back-land-by", "18:30"]) == 0
    printed = capsys.readouterr().out
    assert "found no outbound options" in printed and "found no return options" in printed


def test_cli_rejects_bad_times(capsys):
    assert cli.main(["--to", "SKG", "--depart", "2026-12-20", "--out-leave-after", "25:00"]) == 2
    assert cli.main(["--to", "SKG", "--depart", "2026-12-20", "--back-land-by", "soon"]) == 2


def test_cli_any_hub_list(capsys):
    assert cli.main(["--to", "SKG", "--depart", "2026-12-19", "--any-hub", "--via", "TR,BEG", "--list-hubs"]) == 0
    assert "IST Istanbul, SAW Istanbul Sabiha Gokcen, BEG Belgrade" in capsys.readouterr().out
    assert cli.main(["--to", "SKG", "--depart", "2026-12-19", "--via", "TR", "--list-hubs"]) == 2
    greek = ["--to", "SKG", "--depart", "2026-12-19", "--allow-dest-country", "--via", "GR", "--list-hubs"]
    assert cli.main(greek) == 0
    assert "ATH Athens" in capsys.readouterr().out


def test_cli_zones(monkeypatch, tmp_path, capsys):
    # --list-zones does not need --to and --depart.
    with pytest.raises(SystemExit) as stop:
        cli.main(["--list-zones"])
    assert stop.value.code == 0
    printed = capsys.readouterr().out
    for line in ("schengen (default): Schengen area", "gulf: Istanbul and the Gulf", "Hubs: IST SAW DOH DXB"):
        assert line in printed
    assert "User zone file:" in printed and "not found" in printed

    trip = ["--to", "BKK", "--depart", "2026-12-19", "--list-hubs"]
    assert cli.main([*trip, "--zone", "Gulf"]) == 0
    assert "13 hubs in the zone gulf" in capsys.readouterr().out
    # --any-hub is the old name for --zone any.
    assert cli.main([*trip, "--any-hub"]) == 0
    old = capsys.readouterr().out
    assert cli.main([*trip, "--zone", "any"]) == 0
    assert capsys.readouterr().out == old and "158 hubs in the zone any" in old
    assert cli.main([*trip, "--zone", "nowhere"]) == 2
    assert "knows no zone 'nowhere'" in capsys.readouterr().out

    # The caution shows only for zones other than schengen.
    backend = FakeBackend(FLIGHTS)
    backend.on_wait, backend.requests_made = None, 0
    monkeypatch.setattr(service, "GoogleFlights", lambda **kw: backend)
    args = ["--to", "SKG", "--depart", "2026-12-18..2026-12-20", "--cache-file", str(tmp_path / "c.sqlite3")]
    assert cli.main(args) == 0
    printed = capsys.readouterr().out
    assert "hubs in the zone schengen" in printed and "caution" not in printed
    assert cli.main([*args, "--zone", "gulf", "--json", str(tmp_path / "t.json")]) == 0
    printed = " ".join(capsys.readouterr().out.split())
    assert "13 hubs in the zone gulf" in printed and "caution: With this zone" in printed and "240 minutes" in printed
    query = json.loads((tmp_path / "t.json").read_text())["query"]
    assert (query["zone"], query["min_connection"], query["schengen_only"]) == ("gulf", 240, False)


def test_cli_list_zones_with_a_bad_user_file(monkeypatch, tmp_path, capsys):
    path = tmp_path / "zones.json"
    path.write_text('{"zones": {"x": {"hubs": []}}}')
    monkeypatch.setenv("BERMUDA_ZONES", str(path))
    with pytest.raises(SystemExit) as stop:
        cli.main(["--list-zones"])
    assert stop.value.code == 2 and "the zone has no hubs" in " ".join(capsys.readouterr().out.split())
    assert cli.main(["--to", "SKG", "--depart", "2026-12-19", "--list-hubs"]) == 2
