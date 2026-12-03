"""Parse date ranges in the formats that persons use, for example ``15-22 Dec``, ``28 Dec - 3 Jan`` or
``2026-12-15..2026-12-22``.
"""

from __future__ import annotations

import re
from datetime import date, time

_MONTHS = {
    m: i
    for i, names in enumerate(
        [
            ("jan", "january"), ("feb", "february"), ("mar", "march"), ("apr", "april"),
            ("may",), ("jun", "june"), ("jul", "july"), ("aug", "august"),
            ("sep", "sept", "september"), ("oct", "october"), ("nov", "november"), ("dec", "december"),
        ],
        start=1,
    )
    for m in names
}  # fmt: skip

_ISO = r"\d{4}-\d{2}-\d{2}"
_SEP = r"\s*(?:\.\.|–|—|-|to|:)\s*"
_ISO_RANGE = re.compile(rf"({_ISO})(?:{_SEP}({_ISO}))?")
_DAY_MONTH = r"(\d{1,2})(?:\s*([A-Za-z]+))?(?:\s+(\d{4}))?"
_HUMAN_RANGE = re.compile(rf"{_DAY_MONTH}(?:{_SEP}{_DAY_MONTH})?")


class DateRangeError(ValueError):
    pass


def _month(name: str | None) -> int | None:
    if name is None:
        return None
    try:
        return _MONTHS[name.lower()]
    except KeyError:
        raise DateRangeError(f"{name!r} is not a month") from None


def _next_occurrence(day: int, month: int, today: date) -> date:
    candidate = date(today.year, month, day)
    return candidate if candidate >= today else date(today.year + 1, month, day)


def parse_range(text: str, today: date | None = None) -> tuple[date, date]:
    """Return the first date and the last date. The range includes the two dates.

    If the text has no year, use the next date in the future.
    """
    today = today or date.today()
    text = text.strip()

    if m := _ISO_RANGE.fullmatch(text):
        first = date.fromisoformat(m.group(1))
        last = date.fromisoformat(m.group(2)) if m.group(2) else first
    elif m := _HUMAN_RANGE.fullmatch(text):
        d1, mon1, y1, d2, mon2, y2 = m.groups()
        month2 = _month(mon2)
        month1 = _month(mon1) or month2
        if month1 is None:
            raise DateRangeError(f"there is no month in {text!r}")
        try:
            first = date(int(y1), month1, int(d1)) if y1 else None
            if d2 is None:
                first = first or _next_occurrence(int(d1), month1, today)
                last = first
            else:
                month2 = month2 or month1
                if first is None and y2:
                    # "28 Dec - 3 Jan 2027": use the year of the end date.
                    last = date(int(y2), month2, int(d2))
                    first = date(last.year if month1 <= month2 else last.year - 1, month1, int(d1))
                else:
                    first = first or _next_occurrence(int(d1), month1, today)
                    last = date(int(y2) if y2 else first.year, month2, int(d2))
                    if last < first and not y2 and month2 < month1:  # "28 Dec - 3 Jan"
                        last = date(first.year + 1, month2, int(d2))
        except ValueError as exc:
            raise DateRangeError(f"incorrect date in {text!r}: {exc}") from None
    else:
        raise DateRangeError(f"cannot read the date range {text!r}. Use '15-22 Dec' or '2026-12-15..2026-12-22'.")

    if last < first:
        raise DateRangeError(f"the range {text!r} ends before it starts")
    return first, last


def parse_stay(text: str, name: str = "stay") -> tuple[int, int]:
    """Parse a range of nights: ``"0-2"`` -> (0, 2), ``"1"`` -> (1, 1). ``name`` is for the error message."""
    m = re.fullmatch(r"\s*(\d+)\s*(?:(?:-|–|\.\.|to)\s*(\d+))?\s*", text)
    if not m:
        raise DateRangeError(f"cannot read the {name} {text!r}. Use a range such as '0-2'.")
    lo = int(m.group(1))
    hi = int(m.group(2)) if m.group(2) else lo
    if hi < lo:
        raise DateRangeError(f"the {name} range {text!r} starts with the larger number")
    return lo, hi


_TIME = re.compile(r"\s*(\d{1,2})(?:[:.h]?(\d{2}))?\s*([ap]m?)?\s*", re.IGNORECASE)


def parse_time(text: str) -> time:
    """Parse a time of day: ``"07:00"``, ``"7:30"``, ``"0730"``, ``"7"``, ``"10pm"`` -> ``time``."""
    m = _TIME.fullmatch(text)
    if not m:
        raise DateRangeError(f"cannot read the time {text!r}. Use a time such as '07:00' or '22:30'.")
    hour, minute = int(m.group(1)), int(m.group(2) or 0)
    if m.group(3):
        if not 1 <= hour <= 12:
            raise DateRangeError(f"incorrect time {text!r}: with am or pm, use an hour from 1 to 12")
        hour = hour % 12 + (12 if m.group(3).lower().startswith("p") else 0)
    if hour > 23 or minute > 59:
        raise DateRangeError(f"incorrect time {text!r}: use a time from 00:00 to 23:59")
    return time(hour, minute)
