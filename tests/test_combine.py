from datetime import date, timedelta

from helpers import connection, leg
from triangle_fares.combine import Rules, build_options, date_matrix, distinct
from triangle_fares.search import DirectionResult

DAYS = [date(2026, 12, 19)]


def rules(**kw):
    base = dict(
        stay_min=0, stay_max=2, min_connection=timedelta(minutes=150), airport_change_buffer=timedelta(minutes=120)
    )
    return Rules(**(base | kw))


def result(first=(), second=(), one=()):
    return DirectionResult("outbound", list(first), list(second), list(one))


A = leg("STN", "BGY", "2026-12-19 08:15", "2026-12-19 11:10", 79)


def test_same_day_needs_min_connection():
    tight = leg("BGY", "SKG", "2026-12-19 13:00", "2026-12-19 16:10", 40)  # 1h50 after landing
    ok = leg("BGY", "SKG", "2026-12-19 14:00", "2026-12-19 17:10", 45)  # 2h50
    options = build_options(result([A], [tight, ok]), DAYS, rules())
    assert [o.price for o in options] == [124]
    assert options[0].stay_days == 0
    assert options[0].connection == timedelta(hours=2, minutes=50)


def test_multi_day_stays_respect_range():
    next_day = leg("BGY", "SKG", "2026-12-20 09:00", "2026-12-20 12:10", 30)
    three_days = leg("BGY", "SKG", "2026-12-22 09:00", "2026-12-22 12:10", 10)
    options = build_options(result([A], [next_day, three_days]), DAYS, rules())
    assert [(o.stay_days, o.price) for o in options] == [(1, 109)]
    options = build_options(result([A], [next_day, three_days]), DAYS, rules(stay_min=3, stay_max=3))
    assert [(o.stay_days, o.price) for o in options] == [(3, 89)]


def test_airport_change_within_city_needs_buffer():
    mxp_tight = leg("MXP", "SKG", "2026-12-19 14:00", "2026-12-19 17:00", 20)  # 2h50: enough for same airport only
    mxp_ok = leg("MXP", "SKG", "2026-12-19 16:00", "2026-12-19 19:00", 25)  # 4h50 >= 150 + 120 min
    options = build_options(result([A], [mxp_tight, mxp_ok]), DAYS, rules())
    assert [o.price for o in options] == [104]
    assert options[0].hub == "BGY/MXP" and options[0].changes_airport
    assert build_options(result([A], [mxp_ok]), DAYS, rules(airport_change_buffer=None)) == []


def test_other_city_never_matches():
    elsewhere = leg("VIE", "SKG", "2026-12-19 18:00", "2026-12-19 21:00", 5)
    assert build_options(result([A], [elsewhere]), DAYS, rules()) == []


def test_one_ticket_options_and_filters():
    direct = connection(
        "LHR", "MUC", "SKG", ("2026-12-19 07:00", "2026-12-19 10:00", "2026-12-19 11:00", "2026-12-19 14:00"), 300
    )
    overnight = connection(
        "LHR", "MUC", "SKG", ("2026-12-19 20:00", "2026-12-19 23:00", "2026-12-20 07:00", "2026-12-20 10:00"), 150
    )
    options = build_options(result(one=[direct, overnight]), DAYS, rules(stay_max=0))
    assert [o.price for o in options] == [300]
    assert options[0].one_ticket and options[0].hub == "MUC"
    assert len(build_options(result(one=[direct, overnight]), DAYS, rules())) == 2


def test_travel_day_price_and_missing_price_filters():
    other_day = leg("STN", "BGY", "2026-12-21 08:15", "2026-12-21 11:10", 1)
    no_price = leg("STN", "BGY", "2026-12-19 06:00", "2026-12-19 09:00", None)
    onward = leg("BGY", "SKG", "2026-12-20 09:00", "2026-12-20 12:00", 40)
    options = build_options(result([A, other_day, no_price], [onward]), DAYS, rules())
    assert [o.legs[0] for o in options] == [A]
    assert build_options(result([A], [onward]), DAYS, rules(max_price=100)) == []


def test_sorted_cheapest_then_shortest_and_distinct():
    quick = leg("BGY", "SKG", "2026-12-19 14:00", "2026-12-19 17:00", 40)
    slow = leg("BGY", "SKG", "2026-12-19 20:00", "2026-12-19 23:00", 40)
    pricier = leg("BGY", "SKG", "2026-12-19 22:00", "2026-12-20 01:00", 45)
    options = build_options(result([A], [slow, pricier, quick]), DAYS, rules())
    assert [o.legs[1] for o in options] == [quick, slow, pricier]
    assert [o.legs[1] for o in distinct(options)] == [quick]


def test_date_matrix_pairs_cheapest_per_day():
    out = build_options(result([A], [leg("BGY", "SKG", "2026-12-19 14:00", "2026-12-19 17:00", 40)]), DAYS, rules())
    back_first = leg("SKG", "BGY", "2027-01-09 11:30", "2027-01-09 12:40", 88)
    back_second = leg("BGY", "STN", "2027-01-09 17:55", "2027-01-09 19:00", 16)
    back = build_options(DirectionResult("return", [back_first], [back_second], []), [date(2027, 1, 9)], rules())
    matrix = date_matrix(out, back)
    assert list(matrix) == [(date(2026, 12, 19), date(2027, 1, 9))]
    assert matrix[(date(2026, 12, 19), date(2027, 1, 9))].price == 119 + 104


def test_arrive_by_filters_on_final_landing_date():
    late = leg("BGY", "SKG", "2026-12-21 22:00", "2026-12-22 01:00", 10)
    early = leg("BGY", "SKG", "2026-12-20 09:00", "2026-12-20 12:00", 40)
    options = build_options(result([A], [late, early]), DAYS, rules(), arrive_by=date(2026, 12, 21))
    assert [o.legs[1] for o in options] == [early]
