"""The estimated total cost (``--total-cost``). It is off by default, and then the output does not change."""

import csv
import io
import json
import math
import threading
import time
from dataclasses import replace
from datetime import date, timedelta
from pathlib import Path

import pytest
from golden import FIXTURE, on, outputs, sample_options, sample_outcome
from test_cli import FLIGHTS
from test_gui import FORM, _result, request

from bermuda import cli, service
from bermuda.combine import Rules, build_options
from bermuda.costs import CostError, CostSettings, estimate, load_costs, rank, save_costs
from bermuda.gui import App, default_form, make_server, params_from_json
from bermuda.models import Option
from bermuda.report import CSV_FIELDS
from bermuda.search import DirectionResult
from helpers import connection, leg
from test_search import FakeBackend

COSTS = {
    "currency": "GBP",
    "checked_bags": 1,
    "bag_fees": {"FR": 30, "U2": 35, "LH": 0, "A3": 0},
    "night_cost": 60,
    "airport_change_cost": 15,
    "airport_change_costs": {"MXP-BGY": 20},
    "hour_value": 0,
}

# An option with a higher fare, but no night at the hub and no bag fees: it is first by the estimated total.
MUC = [
    on(leg("LGW", "MUC", "2026-12-19 07:00", "2026-12-19 10:00", 140), "LH 2471", "Lufthansa"),
    on(leg("MUC", "SKG", "2026-12-19 13:30", "2026-12-19 16:45", 135), "A3 1503", "Aegean"),
]


# --------------------------------------------------------------------------- off: the output does not change


def test_output_without_total_cost_is_unchanged():
    """With total cost off, the report, the CSV file, the JSON file and the GUI result are the same as the fixture."""
    expected = json.loads(FIXTURE.read_text())
    assert outputs(sample_outcome()) == expected
    # Cost values without the switch have no effect.
    outcome = sample_outcome(total_cost=False, costs=CostSettings.from_dict(COSTS))
    assert outcome.costs is None and "total_cost" not in outcome.query_summary()
    assert outputs(outcome, costs=outcome.costs) == expected


def test_switch_is_off_by_default():
    assert service.SearchParams(depart=(date(2026, 12, 19),) * 2).total_cost is False
    assert default_form()["total_cost"] is False
    assert params_from_json(FORM).total_cost is False
    assert params_from_json({**FORM, "total_cost": True}).total_cost is True
    assert cli.build_parser().parse_args(["--to", "SKG", "--depart", "19 Dec"]).total_cost is False


# --------------------------------------------------------------------------- the cost file


def test_cost_file_round_trip(tmp_path):
    path = tmp_path / "sub" / "costs.json"
    missing = load_costs(path)
    assert not missing.found and missing.path == path and missing.checked_bags == 0 and missing.bag_fees == {}

    costs = CostSettings.from_dict({**COSTS, "_note": "ignored", "bag_fees": {"fr": 30, " u2 ": 35.5}})
    assert costs.bag_fees == {"FR": 30, "U2": 35.5}
    assert costs.airport_change_costs == {"BGY-MXP": 20}  # The order of the airports is not important.
    saved = save_costs(costs, path)
    assert saved.found and saved.path == path
    data = json.loads(path.read_text())
    assert data["bag_fees"] == {"FR": 30, "U2": 35.5} and data["other_bag_fee"] is None and "_note" not in data
    assert load_costs(path) == replace(costs, path=path)


@pytest.mark.parametrize(
    ("data", "message"),
    [
        ([], "must be a JSON object"),
        ({"bag_fee": {"FR": 30}}, "'bag_fee' is not a cost setting"),
        ({"checked_bags": 1.5}, "checked_bags: use a whole number"),
        ({"checked_bags": True}, "checked_bags: use a whole number"),
        ({"checked_bags": 21}, "checked_bags: use a whole number"),
        ({"night_cost": -1}, "night_cost: use a number from 0"),
        ({"night_cost": "60"}, "night_cost: use a number from 0"),
        ({"hour_value": math.nan}, "hour_value: use a number from 0"),
        ({"bag_fees": {"Ryanair": 30}}, "not an airline code"),
        ({"bag_fees": [30]}, "bag_fees: use a JSON object"),
        ({"bag_fees": {"FR": None}}, "bag_fees FR: use a number"),
        ({"airport_change_costs": {"BGY": 20}}, "not a pair of airports"),
        ({"airport_change_costs": {"BGY-BGY": 20}}, "not a pair of airports"),
        ({"currency": "pounds"}, "currency: use a 3-letter code"),
    ],
)
def test_cost_file_rejects_bad_values(data, message):
    with pytest.raises(CostError, match=message):
        CostSettings.from_dict(data)


def test_bad_cost_file_names_the_file(tmp_path):
    path = tmp_path / "costs.json"
    path.write_text('{"checked_bags": 1,\n "night_cost": }')
    with pytest.raises(CostError, match=r"costs\.json is not valid JSON \(line 2"):
        load_costs(path)
    path.write_text('{"night_cost": -5}')
    with pytest.raises(CostError, match=r"costs\.json: night_cost"):
        load_costs(path)


def test_example_cost_file_is_valid():
    costs = load_costs(Path(__file__).parent.parent / "docs" / "costs.example.json")
    assert costs.found and costs.checked_bags == 1 and costs.currency == "GBP"
    assert set(costs.bag_fees) == {"XX", "YY"}  # Not real airlines: Bermuda ships no airline fees.


# --------------------------------------------------------------------------- the estimate


def test_estimate_has_each_part_and_keeps_the_fare():
    costs = CostSettings.from_dict({**COSTS, "hour_value": 2})
    out, back = sample_options()
    by_hub = {o.hub: o for o in out}

    vie = estimate(by_hub["VIE"], costs)  # 2 tickets on FR, 1 night, 25h45.
    assert (vie.fare, vie.bags, vie.nights, vie.airport_change, vie.time) == (242, 60, 60, 0, 52)
    assert vie.total == 242 + 60 + 60 + 52 and vie.extras == 172 and vie.no_fee == ()
    assert by_hub["VIE"].price == 242  # The fare does not change.

    milan = estimate(by_hub["BGY/MXP"], costs)  # U2 + W6. W6 has no fee. BGY-MXP has its own value.
    assert (milan.bags, milan.airport_change, milan.no_fee) == (35, 20, ("W6",))
    assert estimate(by_hub["BGY/MXP"], replace(costs, other_bag_fee=50)).bags == 35 + 50
    assert estimate(by_hub["BGY/MXP"], replace(costs, airport_change_costs={})).airport_change == 15

    munich = estimate(by_hub["MUC"], costs)  # One ticket, two flights: one fee.
    assert munich.bags == 0 and munich.time == 16
    assert estimate(by_hub["MUC"], replace(costs, bag_fees={"LH": 45})).bags == 45

    two_bags = estimate(by_hub["VIE"], replace(costs, checked_bags=2))
    assert two_bags.bags == 2 * 2 * 30  # 2 bags on each of the 2 tickets.

    no_bags = estimate(back[-1], replace(costs, checked_bags=0, bag_fees={}))
    assert no_bags.bags == 0 and no_bags.no_fee == ()


def test_one_ticket_with_two_airlines_uses_the_higher_fee():
    ticket = connection(
        "LHR", "MUC", "SKG", ("2026-12-19 07:00", "2026-12-19 10:00", "2026-12-19 12:00", "2026-12-19 15:00")
    )
    segs = (ticket.segments[0], replace(ticket.segments[1], flight="A3 1503", airline="Aegean"))
    option = Option("outbound", (replace(ticket, segments=segs),))
    costs = CostSettings(checked_bags=1, bag_fees={"LH": 40, "A3": 25})
    assert estimate(option, costs).bags == 40
    unknown = estimate(option, CostSettings(checked_bags=1, bag_fees={"A3": 25}))
    assert unknown.bags == 25 and unknown.no_fee == ("LH",)


def test_amounts_are_rounded_to_whole_units():
    option = Option("outbound", (leg("STN", "VIE", "2026-12-19 08:00", "2026-12-19 09:30", 50),
                                 leg("VIE", "SKG", "2026-12-19 13:00", "2026-12-19 15:00", 50)))  # fmt: skip
    est = estimate(option, CostSettings(checked_bags=1, bag_fees={"FR": 12.25}, hour_value=7.5))
    assert est.bags == 25 and est.time == 53  # 24.5 -> 25 and 7h x 7.5 = 52.5 -> 53.


# --------------------------------------------------------------------------- nights at the hub


def _two_tickets(land: str, leave: str) -> Option:
    return Option(
        "outbound", (leg("STN", "MLA", "2026-12-18 21:00", land, 35), leg("MLA", "SKG", leave, "2026-12-21 23:00", 45))
    )


@pytest.mark.parametrize(
    ("land", "leave", "nights"),
    [
        ("2026-12-19 01:40", "2026-12-19 16:00", 1),  # A landing at 01:40: the night before counts.
        ("2026-12-19 05:59", "2026-12-19 16:00", 1),
        ("2026-12-19 06:00", "2026-12-19 16:00", 0),  # 06:00 is not in the night.
        ("2026-12-18 23:30", "2026-12-19 10:00", 1),
        ("2026-12-19 02:30", "2026-12-20 10:00", 2),
    ],
)
def test_night_landing_at_the_hub_adds_a_night_cost(land, leave, nights):
    option = _two_tickets(land, leave)
    assert option.stay_days == nights
    assert estimate(option, CostSettings(night_cost=55)).nights == 55 * nights


def test_night_cost_follows_the_stay_rule_in_build_options():
    """The options from build_options (the real search path) get the night cost of the stay rule."""
    first = leg("STN", "MLA", "2026-12-18 22:30", "2026-12-19 01:40", 35, "FR 2")
    same_day = leg("MLA", "SKG", "2026-12-19 16:00", "2026-12-19 19:00", 45, "FR 3")
    overnight = connection(
        "LHR", "MUC", "SKG", ("2026-12-18 21:30", "2026-12-19 00:30", "2026-12-19 07:00", "2026-12-19 10:00")
    )
    result = DirectionResult("outbound", first_legs=[first], second_legs=[same_day], one_ticket=[overnight])
    rules = Rules(stay_min=0, stay_max=2, min_connection=timedelta(minutes=150), airport_change_buffer=None)
    options = build_options(result, [date(2026, 12, 18)], rules)
    assert [(o.hub, o.stay_days) for o in options] == [("MLA", 1), ("MUC", 1)]
    costs = CostSettings(night_cost=70)
    assert [estimate(o, costs).nights for o in options] == [70, 70]
    # With --stay 0-0 the options do not exist. Thus they never get a night cost of 0.
    rules0 = replace(rules, stay_max=0)
    assert build_options(result, [date(2026, 12, 18)], rules0) == []


# --------------------------------------------------------------------------- ranking


def test_rank_sorts_by_estimated_total():
    out, _ = sample_options()
    costs = CostSettings.from_dict(COSTS)
    ranked = rank(out, costs)
    totals = [estimate(o, costs).total for o in ranked]
    assert totals == sorted(totals)
    assert [o.price for o in out] == [80, 100, 210, 242]  # The input order does not change.
    assert [o.hub for o in ranked] == ["BGY/MXP", "MLA", "MUC", "VIE"]  # 155, 200, 210 and 362.
    assert rank(out, CostSettings()) == out  # No extra costs: the same order as the fare.


# --------------------------------------------------------------------------- CLI


@pytest.fixture(autouse=True)
def wide_terminal(monkeypatch):
    """Rich wraps the output at the width of the terminal. A wide terminal keeps each line of text on one line."""
    monkeypatch.setenv("COLUMNS", "250")


def _backend(monkeypatch, flights, made=None):
    backend = FakeBackend(flights)
    backend.on_wait = None
    backend.requests_made = 0
    monkeypatch.setattr(
        service, "GoogleFlights", lambda **kw: (made.append(kw) if made is not None else None) or backend
    )
    return backend


def _args(tmp_path, *extra):
    return ["--to", "SKG", "--depart", "2026-12-18..2026-12-20", "--return", "2027-01-08..2027-01-10",
            "--stay", "0-2", "--cache-file", str(tmp_path / "c.sqlite3"), *extra]  # fmt: skip


def test_cli_total_cost(monkeypatch, tmp_path, capsys):
    _backend(monkeypatch, [*FLIGHTS, *MUC])
    costs = save_costs(CostSettings.from_dict(COSTS), tmp_path / "costs.json").path
    out_csv, out_json = tmp_path / "t.csv", tmp_path / "t.json"

    assert cli.main(_args(tmp_path, "--csv", str(out_csv), "--json", str(out_json))) == 0
    printed = capsys.readouterr().out
    assert "Est. total" not in printed and "Estimated totals" not in printed and "total cost:" not in printed
    assert next(csv.reader(out_csv.open())) == CSV_FIELDS
    doc = json.loads(out_json.read_text())
    assert [o["price"] for o in doc["outbound"]] == [242, 275] and "estimate" not in doc["outbound"][0]
    assert "total_cost" not in doc["query"] and "lowest_estimated_round_trip" not in doc

    args = _args(tmp_path, "--total-cost", "--costs", str(costs), "--csv", str(out_csv), "--json", str(out_json))
    assert cli.main(args) == 0
    printed = capsys.readouterr().out
    assert "total cost: 1 checked bag (4 airline fees) · £60 a night · £15 an airport change · £0 an hour" in printed
    assert "Est. total" in printed and "Extra costs" in printed
    assert "Estimated totals: The estimated totals are not prices." in printed
    assert "the website of the airline before you book" in printed.replace("\n", " ")
    # MUC (fare 275, no extras) is first. VIE: 242 + 2 x 30 bags + 60 for 1 night = 362.
    assert "Lowest estimated total for a round trip: £459 (fare £379 + extra costs £80)" in printed

    rows = list(csv.DictReader(out_csv.open()))
    assert [(r["direction"], r["hub"], r["total"], r["estimated_total"]) for r in rows] == [
        ("outbound", "MUC", "275", "275"),
        ("outbound", "VIE", "242", "362"),
        ("return", "BGY/MXP", "104", "184"),  # 104 + 2 x 30 bags + 20 for BGY-MXP.
    ]
    assert (rows[1]["bags_cost"], rows[1]["nights_cost"], rows[2]["airport_change_cost"]) == ("60", "60", "20")
    doc = json.loads(out_json.read_text())
    assert [o["price"] for o in doc["outbound"]] == [275, 242]  # The fare, in order of the estimated total.
    assert doc["outbound"][1]["estimate"] == {"fare": 242, "bags": 60, "nights": 60, "airport_change": 0, "time": 0,
                                              "total": 362, "no_bag_fee": []}  # fmt: skip
    assert doc["cheapest_round_trip"]["total"] == 346  # The lowest fare: the same as without --total-cost.
    assert doc["lowest_estimated_round_trip"]["estimated_total"] == 275 + 184
    assert doc["query"]["total_cost"]["checked_bags"] == 1 and "not prices" in doc["query"]["total_cost"]["disclaimer"]

    # --checked-bags replaces the value in the file.
    assert cli.main([*args, "--checked-bags", "0"]) == 0
    rows = list(csv.DictReader(out_csv.open()))
    assert [r["bags_cost"] for r in rows] == ["0", "0", "0"]


def test_cli_total_cost_with_cabin_bag(monkeypatch, tmp_path, capsys):
    """With --cabin-bag, the fare from Google includes the cabin bag. The estimate adds only the checked bags."""

    class CabinBagBackend(FakeBackend):
        # Like Google with the Bags filter: Ryanair adds the fee to the fare, and easyJet has no price with a bag.
        # The URL is different, thus the cache has separate pages (as with Google).
        def url_for(self, *a, **kw):
            return super().url_for(*a, **kw) + "|cabin-bag"

        def search(self, *a, **kw):
            page = super().search(*a, **kw)
            itins = [replace(i, price=i.price + 36) if i.airline == "Ryanair" else i for i in page.itineraries]
            return replace(page, itineraries=[i for i in itins if i.airline != "easyJet"])

    easyjet = [on(leg("LGW", "GVA", "2026-12-20 06:00", "2026-12-20 08:30", 30), "U2 8461", "easyJet"),
               on(leg("GVA", "SKG", "2026-12-20 12:00", "2026-12-20 14:50", 40), "U2 8463", "easyJet")]  # fmt: skip
    plain = FakeBackend([*FLIGHTS, *MUC, *easyjet])
    bagged = CabinBagBackend([*FLIGHTS, *MUC, *easyjet])
    made = []
    for b in (plain, bagged):
        b.on_wait, b.requests_made = None, 0
    monkeypatch.setattr(
        service, "GoogleFlights", lambda **kw: made.append(kw) or (bagged if kw["cabin_bag"] else plain)
    )
    costs = save_costs(CostSettings.from_dict(COSTS), tmp_path / "costs.json").path
    out_json = tmp_path / "t.json"
    base = _args(tmp_path, "--total-cost", "--costs", str(costs), "--json", str(out_json))

    def outbound():
        return [(o["hub"], o["price"], o["estimate"]["bags"], o["estimate"]["total"])
                for o in json.loads(out_json.read_text())["outbound"]]  # fmt: skip

    assert cli.main(base) == 0
    assert made[-1]["cabin_bag"] is False
    # easyJet (2 x 35 for bags) is first. VIE with Ryanair: 242 + 2 x 30 for bags + 60 for 1 night.
    assert outbound() == [("GVA", 70, 70, 140), ("MUC", 275, 0, 275), ("VIE", 242, 60, 362)]

    assert cli.main([*base, "--cabin-bag"]) == 0
    assert made[-1]["cabin_bag"] is True
    doc = json.loads(out_json.read_text())
    assert doc["query"]["cabin_bag"] is True and doc["query"]["total_cost"]["checked_bags"] == 1
    # The easyJet option is not there. The Ryanair fare includes the cabin bag (+36 on each ticket).
    # The estimate adds the checked-bag fee only: there is no second cabin-bag fee.
    assert outbound() == [("MUC", 275, 0, 275), ("VIE", 242 + 72, 60, 242 + 72 + 60 + 60)]
    printed = capsys.readouterr().out
    assert "with cabin bag" in printed and "Est. total" in printed


def test_cli_cost_errors(monkeypatch, tmp_path, capsys):
    _backend(monkeypatch, FLIGHTS)
    costs = tmp_path / "costs.json"
    assert cli.main(_args(tmp_path, "--costs", str(costs))) == 2
    assert "only with --total-cost" in capsys.readouterr().out
    assert cli.main(_args(tmp_path, "--checked-bags", "1")) == 2

    costs.write_text('{"bag_fees": {"Ryanair": 30}}')
    assert cli.main(_args(tmp_path, "--total-cost", "--costs", str(costs))) == 2
    assert "not an airline code" in capsys.readouterr().out

    save_costs(CostSettings.from_dict({**COSTS, "currency": "EUR"}), costs)
    assert cli.main(_args(tmp_path, "--total-cost", "--costs", str(costs))) == 2
    assert "Bermuda does not convert currencies" in capsys.readouterr().out
    assert cli.main(_args(tmp_path, "--total-cost", "--costs", str(costs), "--currency", "EUR")) == 0
    capsys.readouterr()

    save_costs(CostSettings.from_dict(COSTS), costs)
    assert cli.main(_args(tmp_path, "--total-cost", "--costs", str(costs), "--checked-bags", "21")) == 2

    # No file: the search runs. All extra costs are 0, and a warning tells the user.
    assert cli.main(_args(tmp_path, "--total-cost", "--costs", str(tmp_path / "none.json"))) == 0
    printed = capsys.readouterr().out.replace("\n", " ")
    assert "found no cost file" in printed and "Est. total" in printed


def test_cli_warns_about_airlines_without_a_fee(monkeypatch, tmp_path, capsys):
    _backend(monkeypatch, [*FLIGHTS, *MUC])
    costs = save_costs(CostSettings.from_dict({**COSTS, "bag_fees": {"FR": 30}}), tmp_path / "costs.json").path
    out_json = tmp_path / "t.json"
    assert cli.main(_args(tmp_path, "--total-cost", "--costs", str(costs), "--json", str(out_json))) == 0
    printed = capsys.readouterr().out.replace("\n", " ")
    assert "no checked-bag fee for these airlines: A3 (Aegean), LH (Lufthansa)" in printed
    muc = next(o for o in json.loads(out_json.read_text())["outbound"] if o["hub"] == "MUC")
    assert muc["estimate"]["no_bag_fee"] == ["LH", "A3"] and muc["estimate"]["bags"] == 0


# --------------------------------------------------------------------------- GUI


@pytest.fixture
def gui(tmp_path):
    backend = FakeBackend([*FLIGHTS, *MUC])
    backend.on_wait = None
    backend.requests_made = 0
    app = App(backend_factory=lambda p: backend, cache_file=tmp_path / "c.sqlite3", costs_file=tmp_path / "costs.json")
    srv = make_server(app, port=0)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield srv
    srv.shutdown()
    srv.server_close()


def test_gui_cost_editor_api(gui, tmp_path):
    status, _, body = request(gui, "GET", "/api/costs")
    data = json.loads(body)
    assert status == 200 and data["found"] is False and data["path"] == str(tmp_path / "costs.json")
    assert data["costs"]["checked_bags"] == 0 and data["costs"]["bag_fees"] == {}

    status, _, body = request(gui, "POST", "/api/costs", {**COSTS, "bag_fees": {"fr": 30}})
    assert status == 200 and json.loads(body)["costs"]["bag_fees"] == {"FR": 30}
    assert json.loads((tmp_path / "costs.json").read_text())["airport_change_costs"] == {"BGY-MXP": 20}
    data = json.loads(request(gui, "GET", "/api/costs")[2])
    assert data["found"] is True and data["costs"]["night_cost"] == 60

    status, _, body = request(gui, "POST", "/api/costs", {**COSTS, "night_cost": -1})
    assert status == 400 and "night_cost" in json.loads(body)["error"]
    assert json.loads((tmp_path / "costs.json").read_text())["night_cost"] == 60  # The file does not change.

    (tmp_path / "costs.json").write_text("{not json")
    data = json.loads(request(gui, "GET", "/api/costs")[2])
    assert "not valid JSON" in data["error"] and data["costs"]["checked_bags"] == 0
    status, _, body = request(gui, "POST", "/api/search", {**FORM, "total_cost": True})
    assert status == 400 and "not valid JSON" in json.loads(body)["error"]


def test_gui_search_with_total_cost(gui, tmp_path):
    plain = _result(gui, FORM)
    assert all(set(o) == {"p", "d", "h", "hc", "s", "m", "t", "l", "a", "u"} for o in plain["outbound"])
    assert "total_cost" not in plain["query"]

    request(gui, "POST", "/api/costs", COSTS)
    result = _result(gui, {**FORM, "total_cost": True})
    assert [(o["h"], o["p"], o["e"]) for o in result["outbound"]] == [("MUC", 275, 275), ("VIE", 242, 362)]
    vie = result["outbound"][1]
    assert vie["c"] == [60, 60, 0, 0] and vie["q"] == []
    tc = result["query"]["total_cost"]
    assert tc["file"] == str(tmp_path / "costs.json") and tc["found"] and "not prices" in tc["disclaimer"]

    status, _, body = request(gui, "POST", "/api/search", {**FORM, "total_cost": True, "currency": "EUR"})
    assert status == 400 and "does not convert currencies" in json.loads(body)["error"]


def test_gui_downloads_with_total_cost(gui):
    request(gui, "POST", "/api/costs", COSTS)
    job = json.loads(request(gui, "POST", "/api/search", {**FORM, "total_cost": True})[2])["job"]
    for _ in range(100):
        if json.loads(request(gui, "GET", f"/api/job/{job}")[2])["state"] != "running":
            break
        time.sleep(0.05)
    rows = list(csv.DictReader(io.StringIO(request(gui, "GET", f"/api/job/{job}/trips.csv")[2].decode())))
    assert [(r["hub"], r["total"], r["estimated_total"]) for r in rows] == [
        ("MUC", "275", "275"),
        ("VIE", "242", "362"),
        ("BGY/MXP", "104", "184"),
    ]
    doc = json.loads(request(gui, "GET", f"/api/job/{job}/trips.json")[2])
    assert doc["outbound"][0]["estimate"]["total"] == 275 and doc["cheapest_round_trip"]["total"] == 346


def test_page_has_the_switch_and_the_cost_editor(gui):
    page = request(gui, "GET", "/")[2].decode()
    assert 'name="total_cost"' in page and '<form id="cost-form" hidden></form>' in page
    for key in ("currency", "checked_bags", "other_bag_fee", "night_cost", "airport_change_cost", "hour_value"):
        assert f'data-cost="{key}" form="cost-form"' in page  # Not in the search form: the file keeps these values.
    assert "Examine the fees on the website of the airline before you book." in page
