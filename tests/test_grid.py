"""The date grid: the lowest price for each pair of dates, in the JSON file and in the terminal."""

import json
from datetime import date, datetime, timedelta

from rich.console import Console

from bermuda.combine import date_matrix
from bermuda.models import Option
from bermuda.report import date_grid, grid_days, json_document, price_bins, print_report
from helpers import leg


def trip(direction: str, depart: str, land: str, price: int, hub: str = "VIE") -> Option:
    """Return a two-ticket option. ``depart`` and ``land`` have the format ``"2026-12-19 08:15"``."""
    home, end = ("STN", "SKG") if direction == "outbound" else ("SKG", "STN")
    start, finish = datetime.fromisoformat(depart), datetime.fromisoformat(land)
    at_hub, onward = start + timedelta(hours=1), finish - timedelta(hours=1)
    first = leg(home, hub, f"{start:%Y-%m-%d %H:%M}", f"{at_hub:%Y-%m-%d %H:%M}", price // 2, flight=f"FR {price}")
    second = leg(hub, end, f"{onward:%Y-%m-%d %H:%M}", f"{finish:%Y-%m-%d %H:%M}", price - price // 2)
    return Option(direction, (first, second))


def ordered(options):
    return sorted(options, key=Option.sort_key)


D = date


def test_date_matrix_finds_a_valid_pair_when_the_cheapest_options_do_not_agree():
    # The date ranges overlap. The cheapest outbound option lands on 21 Dec, after the return leaves on 20 Dec.
    late = trip("outbound", "2026-12-19 08:00", "2026-12-21 09:00", 100)
    early = trip("outbound", "2026-12-19 07:00", "2026-12-19 22:00", 150)
    back_20 = trip("return", "2026-12-20 10:00", "2026-12-20 20:00", 50)
    back_22 = trip("return", "2026-12-22 10:00", "2026-12-22 20:00", 60)
    matrix = date_matrix(ordered([late, early]), ordered([back_20, back_22]))
    assert matrix[(D(2026, 12, 19), D(2026, 12, 20))].outbound is early
    assert matrix[(D(2026, 12, 19), D(2026, 12, 20))].price == 200
    assert matrix[(D(2026, 12, 19), D(2026, 12, 22))].outbound is late
    assert matrix[(D(2026, 12, 19), D(2026, 12, 22))].price == 160
    # No outbound option lands before this return leaves: no cell.
    assert date_matrix([late], [trip("return", "2026-12-19 06:00", "2026-12-19 12:00", 10)]) == {}


def test_date_matrix_keeps_the_cheapest_pair_for_each_cell():
    outs = ordered([trip("outbound", f"2026-12-{d} 08:00", f"2026-12-{d} 20:00", p) for d, p in ((18, 90), (19, 70))])
    backs = ordered(
        [trip("return", f"2027-01-{d:02d} 08:00", f"2027-01-{d:02d} 20:00", p) for d, p in ((8, 40), (9, 30))]
    )
    backs.append(trip("return", "2027-01-09 12:00", "2027-01-09 22:00", 35))  # Not the cheapest on 9 Jan.
    matrix = date_matrix(outs, ordered(backs))
    assert {k: v.price for k, v in matrix.items()} == {
        (D(2026, 12, 18), D(2027, 1, 8)): 130,
        (D(2026, 12, 18), D(2027, 1, 9)): 120,
        (D(2026, 12, 19), D(2027, 1, 8)): 110,
        (D(2026, 12, 19), D(2027, 1, 9)): 100,
    }


def big_search(days: int = 14, gap: int = 4):
    """Return options for ``days`` outbound dates and ``days`` return dates. No option on the dates in the gap."""
    out_days = [D(2026, 12, 10) + timedelta(days=i) for i in range(days)]
    ret_days = [D(2027, 1, 3) + timedelta(days=i) for i in range(days)]
    outs = [trip("outbound", f"{d} 08:00", f"{d} 21:00", 60 + 7 * i) for i, d in enumerate(out_days) if i != gap]
    backs = [trip("return", f"{d} 08:00", f"{d} 21:00", 40 + 5 * ((i * 5) % 7)) for i, d in enumerate(ret_days)]
    return ordered(outs), ordered(backs), out_days, ret_days


def test_date_grid_for_a_round_trip():
    outs, backs, out_days, ret_days = big_search(days=3, gap=1)
    grid = date_grid(outs, backs, out_days, ret_days)
    assert grid["outbound_dates"] == ["2026-12-10", "2026-12-11", "2026-12-12"]
    assert grid["return_dates"] == ["2027-01-03", "2027-01-04", "2027-01-05"]
    assert grid["outbound_by_date"] == [60, None, 74]
    assert grid["return_by_date"] == [40, 65, 55]
    assert grid["prices"] == [[100, 125, 115], [None, None, None], [114, 139, 129]]
    assert grid["lowest"] == 100


def test_date_grid_for_a_one_way_trip_and_without_options():
    outs, _, out_days, _ = big_search(days=3, gap=1)
    grid = date_grid(outs, None, out_days, None)
    assert grid["return_dates"] is None and grid["return_by_date"] is None
    assert grid["prices"] == grid["outbound_by_date"] == [60, None, 74]
    assert grid["lowest"] == 60
    empty = date_grid([], [], out_days, out_days)
    assert empty["lowest"] is None and empty["prices"] == [[None] * 3] * 3


def test_grid_days_use_the_searched_ranges():
    outs, backs, _, _ = big_search(days=3, gap=1)
    query = {"depart": ["2026-12-09", "2026-12-12"], "return": ["2027-01-03", "2027-01-04"]}
    out_days, ret_days = grid_days(query, outs, backs)
    assert out_days[0] == D(2026, 12, 9) and len(out_days) == 4 and ret_days == [D(2027, 1, 3), D(2027, 1, 4)]
    assert grid_days({**query, "return": None}, outs, [])[1] is None  # One way.
    assert grid_days({}, outs, None) == (
        [D(2026, 12, 10), D(2026, 12, 12)],
        None,
    )  # No query: the dates of the options.


def test_json_document_has_the_date_grid():
    outs, backs, out_days, ret_days = big_search(days=3, gap=1)
    query = {"depart": [str(out_days[0]), str(out_days[-1])], "return": [str(ret_days[0]), str(ret_days[-1])]}
    doc = json.loads(json.dumps(json_document(query, outs, backs, "GBP")))
    assert doc["date_grid"]["prices"][0] == [100, 125, 115]
    assert doc["date_grid"]["lowest"] == doc["cheapest_round_trip"]["total"] == 100
    one_way = json_document({**query, "return": None}, outs, [], "GBP")
    assert one_way["date_grid"]["prices"] == [60, None, 74]


def test_price_bins_split_the_prices_into_equal_groups():
    assert price_bins(list(range(100, 200))) == [120, 140, 160, 180]
    assert price_bins([100, 100, 100, 250]) == [250]  # Equal prices stay in one class.
    assert price_bins([80]) == [] and price_bins([]) == []


def report_text(width: int, **kw) -> str:
    console = Console(width=width, record=True, color_system=None)
    outs, backs, out_days, ret_days = big_search()
    print_report(console, outs, backs, "GBP", 0, days=(out_days, ret_days), stay=(0, 2), **kw)
    return console.export_text()


def test_terminal_grid_fits_80_columns_for_14_by_14_dates():
    text = report_text(80)
    assert "Lowest-price round trip for each pair of dates (GBP)" in text
    lines = text.splitlines()
    header = next(i for i, line in enumerate(lines) if line.strip().startswith("Jan"))
    assert lines[header + 1].split()[:3] == ["Sun", "Mon", "Tue"]
    assert "Out \\ Back" in lines[header + 2]
    rows = [line for line in lines if line.startswith(" Mon 14 Dec") or line.startswith(" Thu 10 Dec")]
    assert len(rows) == 2 and "—" in rows[1] and "100*" in rows[0]  # 14 Dec: no outbound option.
    assert all(len(line) <= 80 for line in lines)
    assert "0–2 days at the hub. — = no option. * = lowest price." in " ".join(text.split())


def test_terminal_grid_too_wide_shows_the_best_dates():
    text = report_text(60)
    assert "It is too wide for this terminal (60 characters)" in " ".join(text.split())
    assert "£100  out Thu 10 Dec · back Sun 03 Jan" in text
    assert "Out \\ Back" not in text


def test_terminal_grid_for_a_one_way_trip():
    console = Console(width=120, record=True, color_system=None)
    outs, _, out_days, _ = big_search(days=5, gap=2)
    print_report(console, outs, None, "GBP", 0, days=(out_days, None))
    text = console.export_text()
    assert "Lowest-price one-way trip for each date (GBP)" in text
    assert next(line for line in text.splitlines() if "Price" in line).split() == [
        "Price",
        "60*",
        "67",
        "—",
        "81",
        "88",
    ]
    assert "Columns: the date to leave home." in text
