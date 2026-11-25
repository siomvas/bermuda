from datetime import date

import pytest

from triangle_fares.dates import DateRangeError, parse_range, parse_stay

TODAY = date(2026, 11, 25)


@pytest.mark.parametrize(
    "text, expected",
    [
        ("15-22 Dec", (date(2026, 12, 15), date(2026, 12, 22))),
        ("15 - 22 December", (date(2026, 12, 15), date(2026, 12, 22))),
        ("7-15 Jan", (date(2027, 1, 7), date(2027, 1, 15))),
        ("28 Dec - 3 Jan", (date(2026, 12, 28), date(2027, 1, 3))),
        ("28 Dec-3 Jan 2027", (date(2026, 12, 28), date(2027, 1, 3))),
        ("19 Dec", (date(2026, 12, 19), date(2026, 12, 19))),
        ("2026-12-15..2026-12-22", (date(2026, 12, 15), date(2026, 12, 22))),
        ("2026-12-15", (date(2026, 12, 15), date(2026, 12, 15))),
        ("1 Nov 2027 - 3 Nov 2027", (date(2027, 11, 1), date(2027, 11, 3))),
    ],
)
def test_parse_range(text, expected):
    assert parse_range(text, today=TODAY) == expected


def test_return_year_inferred_from_departure():
    assert parse_range("7-15 Jan", today=date(2026, 12, 15)) == (date(2027, 1, 7), date(2027, 1, 15))


@pytest.mark.parametrize("text", ["", "soon", "15-22", "32 Dec", "22-15 Dec", "2026-12-22..2026-12-15", "5 Foo"])
def test_parse_range_errors(text):
    with pytest.raises(DateRangeError):
        parse_range(text, today=TODAY)


def test_parse_stay():
    assert parse_stay("0-2") == (0, 2)
    assert parse_stay("1") == (1, 1)
    assert parse_stay(" 1 to 3 ") == (1, 3)
    with pytest.raises(DateRangeError):
        parse_stay("2-1")
    with pytest.raises(DateRangeError):
        parse_stay("x")
