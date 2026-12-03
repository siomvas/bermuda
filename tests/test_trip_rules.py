"""The features from ITA Matrix: nights at the destination, the maximum connection, nearby airports, the cabin
class, and children and infants."""

from __future__ import annotations

import base64
from datetime import date, timedelta

import pytest
from test_google import _fields

from bermuda.airports import expand_airports, nearby_distance
from bermuda.cli import main as cli_main
from bermuda.combine import Rules, SameAirports, build_options, date_matrix, lowest_total, nights_at_destination
from bermuda.google import GoogleFlights, encode_query
from bermuda.gui import params_from_json
from bermuda.history import search_key, settings_of
from bermuda.models import Option, passengers_text
from bermuda.places import airports, distance_km, nearby
from bermuda.search import DirectionResult
from bermuda.service import InvalidSearch, SearchParams, resolve, same_airports
from bermuda.share import Trip, trip_text
from helpers import connection, leg

DAY = date(2026, 12, 15)


def option(direction: str, dep: str, arr: str, price: int = 50) -> Option:
    """Return a one-ticket option with a connection at MUC. ``dep`` and ``arr`` are the first and last times."""
    start, end = ("LGW", "SKG") if direction == "outbound" else ("SKG", "LGW")
    d, a = dep.replace(" ", "T"), arr.replace(" ", "T")
    mid = d[:11] + "12:00"
    return Option(direction, (connection(start, "MUC", end, (d, mid, mid[:11] + "13:00", a), price),))


# --------------------------------------------------------------------------- nights at the destination


def test_nights_at_destination_count_an_early_landing_as_the_night_before():
    late = option("outbound", "2026-12-15 08:00", "2026-12-15 23:30")
    early = option("outbound", "2026-12-15 08:00", "2026-12-16 01:10")
    assert nights_at_destination(late, date(2026, 12, 22)) == 7
    assert nights_at_destination(early, date(2026, 12, 22)) == 7


def test_date_matrix_pairs_only_the_dates_with_the_nights():
    outs = [option("outbound", f"2026-12-{d} 08:00", f"2026-12-{d} 16:00", 40 + d) for d in (15, 16, 17)]
    backs = [option("return", f"2026-12-{d} 08:00", f"2026-12-{d} 16:00", 30) for d in (22, 23, 24)]
    outs.sort(key=Option.sort_key)
    every = date_matrix(outs, backs)
    week = date_matrix(outs, backs, SameAirports(nights=(7, 7)))
    assert len(every) == 9
    assert sorted(week) == [(date(2026, 12, d), date(2026, 12, d + 7)) for d in (15, 16, 17)]
    assert all(p.nights == 7 for p in week.values())
    # The lowest total obeys the limit too: 15 Dec + 22 Dec, not the lowest outbound with any return.
    assert lowest_total(outs, backs, SameAirports(nights=(8, 9))) == 55 + 30


def test_same_airports_of_the_search_has_the_nights():
    params = SearchParams(depart=(DAY, DAY), ret=(DAY + timedelta(days=7), DAY + timedelta(days=9)), nights=(7, 8))
    assert same_airports(params).nights == (7, 8)
    assert not same_airports(params)  # No airport rule.


def test_nights_need_a_return_trip_and_a_correct_range():
    with pytest.raises(InvalidSearch, match="only for a return trip"):
        resolve(SearchParams(depart=(DAY, DAY), nights=(7, 7)))
    with pytest.raises(InvalidSearch, match="Nights at the destination"):
        resolve(SearchParams(depart=(DAY, DAY), ret=(DAY + timedelta(days=7),) * 2, nights=(9, 7)))


# --------------------------------------------------------------------------- the maximum connection


def test_max_connection_removes_long_waits_on_the_same_day_only():
    first = leg("LGW", "MUC", "2026-12-15 07:00", "2026-12-15 10:00", 40)
    soon = leg("MUC", "SKG", "2026-12-15 13:00", "2026-12-15 16:00", 30, "FR 2")
    late = leg("MUC", "SKG", "2026-12-15 21:00", "2026-12-16 00:10", 20, "FR 3")
    next_day = leg("MUC", "SKG", "2026-12-16 21:00", "2026-12-17 00:10", 10, "FR 4")
    result = DirectionResult("outbound", [first], [soon, late, next_day], [])
    rules = Rules(0, 1, timedelta(minutes=150), timedelta(minutes=120))
    assert len(build_options(result, [DAY], rules)) == 3
    limited = build_options(result, [DAY], Rules(0, 1, timedelta(minutes=150), None, max_connection=timedelta(hours=6)))
    assert [o.legs[1].flights for o in limited] == ["FR 4", "FR 2"]  # The 11-hour wait is gone; the night stays.


def test_max_connection_must_not_be_less_than_the_minimum():
    params = SearchParams(depart=(DAY, DAY), max_connection=120)  # The zone schengen has a minimum of 150.
    with pytest.raises(InvalidSearch, match="150 minutes"):
        resolve(params)


# --------------------------------------------------------------------------- nearby airports


def test_distance_and_nearby_airports():
    table = airports()
    assert 330 < distance_km(table["LHR"], table["CDG"]) < 360
    near = nearby("SKG", 150)
    assert near[0] == "SKG" and "KVA" in near
    assert all(table[c].size in ("L", "M") for c in near[1:])


def test_nearby_codes_in_the_route():
    assert nearby_distance("SKG") is None
    assert nearby_distance("skg+90mi") == ("SKG", pytest.approx(144.84, abs=0.01))
    assert expand_airports("SKG+150") == nearby("SKG", 150)
    london = expand_airports("LON+30")
    assert london[:1] == ["LHR"] and set(london) >= {"LHR", "LGW", "STN", "LTN", "LCY", "SEN"}
    with pytest.raises(ValueError, match="distance"):
        expand_airports("SKG+0")
    with pytest.raises(ValueError, match="for example SKG"):
        expand_airports("SKG+")


def test_gui_accepts_nearby_codes_and_the_new_settings():
    params = params_from_json(
        {
            "depart_from": "2026-12-15",
            "depart_to": "2026-12-16",
            "return_from": "2027-01-07",
            "return_to": "2027-01-09",
            "origin": "LON",
            "dest": "SKG+150",
            "nights_min": "20",
            "nights_max": "",
            "max_connection": "360",
            "children": "1",
            "infants_on_lap": "1",
            "adults": "2",
            "cabin": "premium",
        }
    )
    assert params.dest == "SKG+150"
    assert params.nights == (20, 365)
    assert params.max_connection == 360
    assert (params.adults, params.children, params.infants_in_seat, params.infants_on_lap) == (2, 1, 0, 1)
    assert params.cabin == "premium"
    one_way = params_from_json({"depart_from": "2026-12-15", "depart_to": "2026-12-15", "nights_min": "7"})
    assert one_way.nights is None
    with pytest.raises(InvalidSearch, match="Cabin"):
        params_from_json({"depart_from": "2026-12-15", "depart_to": "2026-12-15", "cabin": "luxury"})


# --------------------------------------------------------------------------- passengers and cabin


def test_query_has_the_passengers_and_the_cabin():
    tfs = encode_query(
        date(2027, 1, 12), ["LHR"], ["SKG"], adults=2, children=1, infants_in_seat=1, infants_on_lap=1, cabin="business"
    )
    info = dict(_fields(base64.b64decode(tfs)))
    assert info[8] == bytes([1, 1, 2, 3, 4])  # 2 adults, 1 child, 1 infant in a seat, 1 infant on a lap.
    assert info[9] == 3  # Business.
    # Economy and adults only give the same query as before (thus the same cache key).
    assert encode_query(DAY, ["STN"], ["BGY"], adults=2) == encode_query(
        DAY, ["STN"], ["BGY"], adults=2, cabin="economy"
    )


def test_cabin_bags_for_adults_and_children():
    client = GoogleFlights(adults=2, children=1, infants_on_lap=1, cabin_bag=True)
    info = dict(_fields(base64.b64decode(client._tfs(DAY, ["STN"], ["MLA"], 0, ()))))
    assert _fields(info[13]) == [(2, 3), (3, 0)]


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"adults": 1, "infants_on_lap": 2}, "lap must have one adult"),
        ({"adults": 5, "children": 5}, "maximum of 9"),
        ({"children": -1}, "less than 0"),
        ({"cabin": "luxury"}, "Cabin"),
    ],
)
def test_passengers_and_cabin_are_checked(change, message):
    with pytest.raises(InvalidSearch, match=message):
        resolve(SearchParams(depart=(DAY, DAY), **change))


def test_passengers_text_and_share_text():
    assert passengers_text(1) == "1 adult"
    assert passengers_text(2, 1) == "2 adults and 1 child"
    assert passengers_text(2, 2, 1, 1) == "2 adults, 2 children and 2 infants"
    out = option("outbound", "2026-12-15 08:00", "2026-12-15 16:00")
    assert "for 2 adults and 1 child" in trip_text(Trip(out, None, "GBP", 2, passengers="2 adults and 1 child"))
    assert "for 2 adults (GBP)" in trip_text(Trip(out, None, "GBP", 2))


def test_saved_search_keys_change_only_with_the_new_settings():
    base = SearchParams(depart=(DAY, DAY))
    for name in ("nights", "max_connection", "children", "infants_in_seat", "infants_on_lap", "cabin"):
        assert name not in settings_of(base)
    assert search_key(base) == search_key(SearchParams(depart=(DAY, DAY), cabin="economy"))
    assert search_key(base) != search_key(SearchParams(depart=(DAY, DAY), cabin="business"))
    assert settings_of(SearchParams(depart=(DAY, DAY), children=1))["children"] == 1


def test_cli_plan_shows_the_new_settings(capsys):
    code = cli_main(
        [
            "--to", "SKG+150", "--depart", "15 Dec 2026", "--return", "7 Jan 2027", "--nights", "20-25",
            "--adults", "2", "--children", "1", "--cabin", "premium", "--max-connection", "300", "--plan",
        ]
    )  # fmt: skip
    out = " ".join(capsys.readouterr().out.split())  # The console breaks long lines.
    assert code == 0
    assert "SKG/KZI/VOL/KVA" in out
    assert "20–25 nights at the destination" in out
    assert "2 adults and 1 child, premium economy" in out
    assert "300 min or less" in out
