"""The 2.0 features together: open-jaw rules, total cost, the date grid and the hub zones."""

from datetime import date, timedelta

from bermuda.combine import SameAirports, date_matrix
from bermuda.costs import CostSettings, rank
from bermuda.models import Option
from bermuda.report import date_grid, value_of
from bermuda.search import NullReporter
from bermuda.service import SearchParams, resolve, run_search, search_rules
from helpers import leg
from test_search import FakeBackend

DEST = SameAirports(dest=True)
DAY = date(2026, 12, 19)
FEES = CostSettings(checked_bags=1, bag_fees={"FR": 50, "U2": 0})


def two_tickets(direction: str, a: str, hub: str, b: str, times: tuple[str, str, str, str], prices, flight="FR 1"):
    """Return a self-transfer option a → hub → b. ``times`` are the departure and arrival of the two legs."""
    d1, a1, d2, a2 = times
    return Option(direction, (leg(a, hub, d1, a1, prices[0], flight), leg(hub, b, d2, a2, prices[1], flight)))


def test_same_airport_rule_and_overlapping_dates_together():
    # The outbound trips land in the evening of 19 Dec. The return range starts on the same day.
    to_skg = two_tickets(
        "outbound",
        "STN",
        "VIE",
        "SKG",
        ("2026-12-19 08:00", "2026-12-19 11:00", "2026-12-19 15:00", "2026-12-19 18:00"),
        (50, 40),
    )
    to_ath = two_tickets(
        "outbound",
        "STN",
        "VIE",
        "ATH",
        ("2026-12-19 08:00", "2026-12-19 11:00", "2026-12-19 15:30", "2026-12-19 18:30"),
        (50, 50),
    )
    early_skg = two_tickets(
        "return",
        "SKG",
        "BGY",
        "STN",
        ("2026-12-19 09:00", "2026-12-19 11:00", "2026-12-19 12:00", "2026-12-19 13:00"),
        (10, 10),
    )
    late_ath = two_tickets(
        "return",
        "ATH",
        "BGY",
        "STN",
        ("2026-12-19 20:00", "2026-12-19 22:00", "2026-12-19 23:00", "2026-12-20 00:30"),
        (15, 15),
    )
    late_skg = two_tickets(
        "return",
        "SKG",
        "BGY",
        "STN",
        ("2026-12-19 21:00", "2026-12-19 23:00", "2026-12-19 23:30", "2026-12-20 01:00"),
        (40, 40),
    )
    outs = sorted([to_skg, to_ath], key=Option.sort_key)
    backs = sorted([early_skg, late_ath, late_skg], key=Option.sort_key)

    # No rule: the cheapest pair that agrees in time is an open-jaw trip (land at SKG, return from ATH).
    free = date_matrix(outs, backs)[(DAY, DAY)]
    assert (free.outbound, free.inbound) == (to_skg, late_ath)
    # The return must leave from the arrival airport. The early SKG return leaves before the landing.
    same = date_matrix(outs, backs, DEST)[(DAY, DAY)]
    assert (same.outbound, same.inbound) == (to_ath, late_ath)
    assert not same.open_jaw


def test_the_rank_value_selects_the_pair_and_fills_the_grid():
    fr = two_tickets(
        "outbound",
        "STN",
        "VIE",
        "SKG",
        ("2026-12-19 08:00", "2026-12-19 11:00", "2026-12-19 15:00", "2026-12-19 18:00"),
        (50, 40),
        "FR 1",
    )
    u2 = two_tickets(
        "outbound",
        "LGW",
        "MUC",
        "SKG",
        ("2026-12-19 07:00", "2026-12-19 10:00", "2026-12-19 14:00", "2026-12-19 17:00"),
        (60, 50),
        "U2 1",
    )
    back = two_tickets(
        "return",
        "SKG",
        "BGY",
        "STN",
        ("2027-01-09 08:00", "2027-01-09 10:00", "2027-01-09 15:00", "2027-01-09 16:00"),
        (20, 30),
        "FR 2",
    )
    by_fare = sorted([fr, u2], key=Option.sort_key)
    assert date_matrix(by_fare, [back])[(DAY, date(2027, 1, 9))].outbound == fr

    ranked = rank([fr, u2], FEES)  # FR: 90 + 2 tickets x 50. U2: 110 + 0.
    value = value_of(FEES)
    pair = date_matrix(ranked, [back], value=value)[(DAY, date(2027, 1, 9))]
    assert pair.outbound == u2
    grid = date_grid(ranked, [back], [DAY], [date(2027, 1, 9)], costs=FEES)
    assert grid["value"] == "estimated_total"
    assert grid["prices"] == [[value(u2) + value(back)]] == [[110 + 150]]
    assert grid["open_jaw"] is True  # Leave from LGW, land back at STN.
    assert date_grid(by_fare, [back], [DAY], [date(2027, 1, 9)])["value"] == "fare"


class Early(NullReporter):
    def __init__(self):
        self.options = None

    def partial(self, direction, options):
        self.options = list(options)


def test_the_outbound_options_during_the_search_are_the_final_ones_with_total_cost(tmp_path):
    flights = [
        leg("STN", "VIE", "2026-12-19 08:00", "2026-12-19 11:00", 50, "FR 1"),
        leg("VIE", "SKG", "2026-12-19 15:00", "2026-12-19 18:00", 40, "FR 2"),
        leg("LGW", "MUC", "2026-12-19 07:00", "2026-12-19 10:00", 60, "U2 1"),
        leg("MUC", "SKG", "2026-12-19 14:00", "2026-12-19 17:00", 50, "U2 2"),
        leg("SKG", "BGY", "2027-01-09 08:00", "2027-01-09 10:00", 20, "FR 3"),
        leg("BGY", "STN", "2027-01-09 15:00", "2027-01-09 16:00", 30, "FR 4"),
    ]
    backend = FakeBackend(flights)
    backend.on_wait, backend.requests_made = None, 0
    params = SearchParams(
        depart=(DAY, DAY),
        ret=(date(2027, 1, 9), date(2027, 1, 9)),
        dest="SKG",
        via="VIE,MUC,BGY",
        stay=(0, 1),
        total_cost=True,
        costs=FEES,
        cache_file=tmp_path / "c.sqlite3",
    )
    early = Early()
    outcome = run_search(params, early, backend=backend)
    assert [o.start for o in outcome.outbound] == ["LGW", "STN"]  # Ranked by the estimated total, not by the fare.
    assert early.options == outcome.outbound


def test_the_zone_gives_the_minimum_connection_to_the_rules():
    base = dict(depart=(DAY, DAY), ret=(date(2027, 1, 9), date(2027, 1, 9)), dest="SKG")
    gulf = SearchParams(**base, zone="gulf")
    assert search_rules(gulf, resolve(gulf)).min_connection == timedelta(minutes=240)
    schengen = SearchParams(**base)
    assert search_rules(schengen, resolve(schengen)).min_connection == timedelta(minutes=150)
    own = SearchParams(**base, zone="gulf", min_connection=90)
    assert search_rules(own, resolve(own)).min_connection == timedelta(minutes=90)
