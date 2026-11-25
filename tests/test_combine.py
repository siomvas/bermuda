from datetime import date, datetime, time, timedelta

from bermuda.combine import Rules, build_options, date_matrix, distinct
from bermuda.models import TimeLimits, hub_day
from bermuda.report import at_hub, describe_option
from bermuda.search import DirectionResult
from helpers import connection, leg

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
    tight = leg("BGY", "SKG", "2026-12-19 13:00", "2026-12-19 16:10", 40)  # 1h50 after the landing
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
    mxp_tight = leg(
        "MXP", "SKG", "2026-12-19 14:00", "2026-12-19 17:00", 20
    )  # 2h50: sufficient only for the same airport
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


# ----------------------------------------------------------------- night landings at the hub


def test_hub_day_counts_night_landings_as_the_evening_before():
    assert hub_day(datetime(2026, 12, 18, 1, 40)) == date(2026, 12, 17)
    assert hub_day(datetime(2026, 12, 18, 0, 0)) == date(2026, 12, 17)
    assert hub_day(datetime(2026, 12, 18, 5, 59)) == date(2026, 12, 17)
    assert hub_day(datetime(2026, 12, 18, 6, 0)) == date(2026, 12, 18)
    assert hub_day(datetime(2026, 12, 17, 23, 59)) == date(2026, 12, 17)


def test_night_landing_at_hub_is_an_extra_night():
    # Leave STN Wed 17 Dec 22:30, land MLA Thu 18 Dec 01:40, leave MLA Fri 19 Dec: 2 nights, not 1.
    late = leg("STN", "MLA", "2026-12-17 22:30", "2026-12-18 01:40", 40)
    friday = leg("MLA", "SKG", "2026-12-19 12:00", "2026-12-19 14:30", 60)
    days = [date(2026, 12, 17)]
    options = build_options(result([late], [friday]), days, rules(stay_min=0, stay_max=2))
    assert [o.stay_days for o in options] == [2]
    assert at_hub(options[0]) == "2 nights in Malta"
    assert build_options(result([late], [friday]), days, rules(stay_min=0, stay_max=1)) == []


def test_night_landing_and_same_date_departure_is_one_night_not_same_day():
    late = leg("STN", "MLA", "2026-12-17 22:00", "2026-12-18 01:00", 40)
    evening = leg("MLA", "SKG", "2026-12-18 18:00", "2026-12-18 20:30", 60)
    days = [date(2026, 12, 17)]
    options = build_options(result([late], [evening]), days, rules(stay_min=1, stay_max=1))
    assert [o.stay_days for o in options] == [1]
    assert at_hub(options[0]) == "1 night in Malta"
    assert "[1 night in Malta]" in describe_option(options[0], "GBP")
    assert build_options(result([late], [evening]), days, rules(stay_max=0)) == []


def test_night_landing_rule_applies_to_the_return_and_one_ticket():
    back = leg("SKG", "BGY", "2027-01-09 22:50", "2027-01-10 00:20", 30)
    onward = leg("BGY", "STN", "2027-01-10 15:00", "2027-01-10 16:00", 20)
    res = DirectionResult("return", [back], [onward], [])
    options = build_options(res, [date(2027, 1, 9)], rules())
    assert [(o.stay_days, o.price) for o in options] == [(1, 50)]

    red_eye = connection(
        "LHR", "MUC", "SKG", ("2026-12-18 22:00", "2026-12-19 01:00", "2026-12-19 07:00", "2026-12-19 09:30"), 120
    )
    options = build_options(result(one=[red_eye]), [date(2026, 12, 18)], rules())
    assert [o.stay_days for o in options] == [1]
    assert build_options(result(one=[red_eye]), [date(2026, 12, 18)], rules(stay_max=0)) == []


# ----------------------------------------------------------------- time-of-day limits

EARLY = leg("STN", "BGY", "2026-12-19 06:10", "2026-12-19 09:05", 30)
ON_TIME = leg("BGY", "SKG", "2026-12-19 14:00", "2026-12-19 17:00", 40)  # lands 17:00
LATE = leg("BGY", "SKG", "2026-12-19 21:00", "2026-12-19 23:30", 20)  # lands 23:30
AFTER_MIDNIGHT = leg("BGY", "SKG", "2026-12-19 22:00", "2026-12-20 00:45", 10)  # lands at 00:45 on the next day


def _second_legs(options):
    return {(o.legs[0].depart.strftime("%H:%M"), o.legs[-1].arrive.strftime("%H:%M")) for o in options}


def test_time_limits_apply_to_first_takeoff_and_final_landing():
    res = result([A, EARLY], [ON_TIME, LATE, AFTER_MIDNIGHT])
    assert len(build_options(res, DAYS, rules())) == 6

    options = build_options(res, DAYS, rules(), times=TimeLimits(leave_after=time(7)))
    assert {o.legs[0] for o in options} == {A}

    options = build_options(res, DAYS, rules(), times=TimeLimits(land_by=time(23)))
    assert _second_legs(options) == {("08:15", "17:00"), ("06:10", "17:00")}  # 00:45 is later than 23:00

    options = build_options(res, DAYS, rules(), times=TimeLimits(leave_after=time(7), land_by=time(23, 30)))
    assert _second_legs(options) == {("08:15", "17:00"), ("08:15", "23:30")}

    # A land-by time after midnight accepts landings late in the evening and early in the night, up to that time.
    options = build_options(res, DAYS, rules(), times=TimeLimits(leave_after=time(7), land_by=time(1)))
    assert _second_legs(options) == {("08:15", "17:00"), ("08:15", "23:30"), ("08:15", "00:45")}


def test_time_limits_ignore_the_hub_legs_and_cover_one_ticket():
    # With leave_after=07:00, a departure from the hub at 06:00 is correct: only the first takeoff counts.
    early_onward = leg("BGY", "SKG", "2026-12-20 06:00", "2026-12-20 08:30", 25)
    options = build_options(result([A], [early_onward]), DAYS, rules(), times=TimeLimits(leave_after=time(7)))
    assert [o.legs[1] for o in options] == [early_onward]

    dawn = connection(
        "LHR", "MUC", "SKG", ("2026-12-19 06:00", "2026-12-19 09:00", "2026-12-19 11:00", "2026-12-19 14:00"), 150
    )
    assert build_options(result(one=[dawn]), DAYS, rules(), times=TimeLimits(leave_after=time(7))) == []
    assert len(build_options(result(one=[dawn]), DAYS, rules(), times=TimeLimits(leave_after=time(6)))) == 1


def test_time_limits_str_and_truthiness():
    assert not TimeLimits()
    assert str(TimeLimits(time(7), time(23))) == "leave after 07:00, land by 23:00"
    assert str(TimeLimits(land_by=time(22, 30))) == "land by 22:30"
