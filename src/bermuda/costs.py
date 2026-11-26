"""The estimated total cost of an option: the Google fare plus the costs that the user enters.

This function is off by default. To use it, use ``--total-cost`` (CLI) or select
"Rank by estimated total cost" (GUI). Bermuda then adds these values to the fare:

* checked bags: the number of bags x the fee of the airline, for each ticket;
* nights at the hub: the cost of one night x ``Option.stay_days`` (see ``models.hub_day``);
* a change of airport in the same city, for example BGY -> MXP;
* travel time: a value for each hour from the first takeoff to the last landing.

The values come from a JSON file that the user writes (or edits in the GUI). Bermuda does not
supply airline fees. The results are estimates, not prices. The fare from Google does not change.
"""

from __future__ import annotations

import json
import math
import os
import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from .models import Option

DISCLAIMER = (
    "The estimated totals are not prices. Bermuda adds your cost values to the Google fare. "
    "Airline fees change. Examine the fees on the website of the airline before you book."
)

MAX_VALUE = 100_000
MAX_BAGS = 20
_AIRLINE = re.compile(r"[A-Z0-9]{2}")
_PAIR = re.compile(r"([A-Z]{3})\s*[-/ ]\s*([A-Z]{3})")
_NUMBERS = ("night_cost", "airport_change_cost", "hour_value")


class CostError(ValueError):
    """The cost values are not valid. Bermuda shows the message to the user without changes."""


def default_costs_path() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config"
    return Path(base) / "bermuda" / "costs.json"


@dataclass
class CostSettings:
    """The cost values of the user. All values are for the whole group of passengers, in ``currency``."""

    currency: str | None = None  # None: the currency of the search.
    checked_bags: int = 0  # The checked bags of the whole group.
    bag_fees: dict[str, float] = field(default_factory=dict)  # Airline code -> the fee for one bag on one ticket.
    other_bag_fee: float | None = None  # The fee for the airlines that are not in bag_fees. None: not known.
    night_cost: float = 0  # Each night at the hub.
    airport_change_cost: float = 0  # Each change of airport in a city, if the pair is not in airport_change_costs.
    airport_change_costs: dict[str, float] = field(default_factory=dict)  # "BGY-MXP" -> cost.
    hour_value: float = 0  # Each hour from the first takeoff to the last landing.
    path: Path | None = None  # The file of the values. Bermuda does not write this item in the file.
    found: bool = True  # False: the file does not exist, and all values are the defaults.

    @classmethod
    def from_dict(cls, data: Any, path: Path | None = None) -> CostSettings:
        """Read and examine the values. Raise CostError if a value is not correct.

        Bermuda ignores the keys that start with "_". Use them for notes.
        """
        if not isinstance(data, dict):
            raise CostError("The cost values must be a JSON object")
        known = {"currency", "checked_bags", "bag_fees", "other_bag_fee", "airport_change_costs", *_NUMBERS}
        for key in data:
            if not str(key).startswith("_") and key not in known:
                raise CostError(f"{key!r} is not a cost setting. The settings are: {', '.join(sorted(known))}")
        currency = data.get("currency")
        if currency in (None, ""):
            currency = None
        elif not isinstance(currency, str) or not re.fullmatch(r"[A-Za-z]{3}", currency.strip()):
            raise CostError("currency: use a 3-letter code, for example GBP or EUR")
        else:
            currency = currency.strip().upper()
        bags = data.get("checked_bags", 0)
        if isinstance(bags, bool) or not isinstance(bags, int) or not 0 <= bags <= MAX_BAGS:
            raise CostError(f"checked_bags: use a whole number from 0 to {MAX_BAGS}")
        other = data.get("other_bag_fee")
        return cls(
            currency=currency,
            checked_bags=bags,
            bag_fees=_table(data.get("bag_fees"), "bag_fees", _airline_code),
            other_bag_fee=None if other in (None, "") else _number(other, "other_bag_fee"),
            airport_change_costs=_table(data.get("airport_change_costs"), "airport_change_costs", _pair_key),
            path=path,
            **{name: _number(data.get(name, 0), name) for name in _NUMBERS},
        )

    def to_dict(self) -> dict[str, Any]:
        """Return the values in the format of the cost file."""
        return {
            "currency": self.currency,
            "checked_bags": self.checked_bags,
            "bag_fees": dict(sorted(self.bag_fees.items())),
            "other_bag_fee": self.other_bag_fee,
            "night_cost": self.night_cost,
            "airport_change_cost": self.airport_change_cost,
            "airport_change_costs": dict(sorted(self.airport_change_costs.items())),
            "hour_value": self.hour_value,
        }

    def summary(self) -> dict[str, Any]:
        """Return the values, the file and the disclaimer for the query summary in the results."""
        return {
            **self.to_dict(),
            "file": str(self.path) if self.path else None,
            "found": self.found,
            "disclaimer": DISCLAIMER,
        }

    def bag_fee(self, airline: str) -> float | None:
        return self.bag_fees.get(airline.upper(), self.other_bag_fee)

    def change_cost(self, a: str, b: str) -> float:
        return self.airport_change_costs.get(_pair_key(f"{a}-{b}"), self.airport_change_cost)


def _number(value: Any, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise CostError(f"{name}: use a number from 0 to {MAX_VALUE}, not {value!r}")
    if not 0 <= value <= MAX_VALUE:
        raise CostError(f"{name}: use a number from 0 to {MAX_VALUE}")
    return int(value) if float(value).is_integer() else float(value)


def _airline_code(key: str) -> str:
    code = key.strip().upper()
    if not _AIRLINE.fullmatch(code):
        raise CostError(
            f"bag_fees: {key!r} is not an airline code. Use the 2-character IATA code, for example FR or U2"
        )
    return code


def _pair_key(key: str) -> str:
    """Return "BGY-MXP" for "MXP-BGY", "bgy/mxp" and "BGY MXP". The order of the two airports is not important."""
    m = _PAIR.fullmatch(key.strip().upper())
    if not m or m.group(1) == m.group(2):
        raise CostError(f"airport_change_costs: {key!r} is not a pair of airports. Use two codes, for example BGY-MXP")
    return "-".join(sorted(m.groups()))


def _table(value: Any, name: str, key) -> dict[str, float]:
    if value in (None, ""):
        return {}
    if not isinstance(value, dict):
        raise CostError(f'{name}: use a JSON object, for example {{"FR": 30}}')
    return {key(str(k)): _number(v, f"{name} {k}") for k, v in value.items()}


def load_costs(path: Path | None = None) -> CostSettings:
    """Read the cost file. If the file does not exist, return the defaults (no extra costs) with ``found=False``."""
    path = path or default_costs_path()
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return CostSettings(path=path, found=False)
    except OSError as exc:
        raise CostError(f"Bermuda cannot read the cost file {path}: {exc.strerror or exc}") from None
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise CostError(f"The cost file {path} is not valid JSON (line {exc.lineno}: {exc.msg})") from None
    try:
        return CostSettings.from_dict(data, path)
    except CostError as exc:
        raise CostError(f"The cost file {path}: {exc}") from None


def save_costs(costs: CostSettings, path: Path | None = None) -> CostSettings:
    """Write the values to the cost file, and return them with the path."""
    path = path or costs.path or default_costs_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + ".tmp")
    temp.write_text(json.dumps(costs.to_dict(), indent=2) + "\n", encoding="utf-8")
    temp.replace(path)
    return replace(costs, path=path, found=True)


def check_currency(costs: CostSettings, currency: str) -> None:
    if costs.currency and costs.currency != currency.upper():
        raise CostError(
            f"The cost values are in {costs.currency}, but the search uses {currency.upper()}. "
            "Bermuda does not convert currencies. Change the currency of the search or of the cost values."
        )


# --------------------------------------------------------------------------- estimate


def _whole(amount: float) -> int:
    return math.floor(amount + 0.5)


def carrier(flight: str) -> str:
    """Return the airline code of a flight number: "FR" for "FR 730"."""
    return flight.split(" ", 1)[0].upper()


@dataclass(frozen=True)
class Estimate:
    """The parts of the estimated total of one option. All amounts are whole units of the currency."""

    fare: int  # The fare from Google, without changes.
    bags: int
    nights: int
    airport_change: int
    time: int
    no_fee: tuple[str, ...] = ()  # The airlines with no bag fee. The bags on their tickets are not in the total.

    @property
    def extras(self) -> int:
        return self.bags + self.nights + self.airport_change + self.time

    @property
    def total(self) -> int:
        return self.fare + self.extras

    def to_dict(self) -> dict[str, Any]:
        return {
            "fare": self.fare,
            "bags": self.bags,
            "nights": self.nights,
            "airport_change": self.airport_change,
            "time": self.time,
            "total": self.total,
            "no_bag_fee": list(self.no_fee),
        }


def estimate(option: Option, costs: CostSettings) -> Estimate:
    """Return the estimated total of an option.

    * Bags: one fee for each bag on each ticket. Two tickets have two fees. One ticket with two
      airlines uses the higher fee, because the bag stays on the same ticket to the destination.
    * Nights: ``option.stay_days``. Thus a landing at the hub at 00:00-05:59 adds one night.
    * Travel time: ``option.duration``, from the first takeoff to the last landing, in local times.
    """
    bags, no_fee = 0.0, []
    if costs.checked_bags:
        for leg in option.legs:
            fees = []
            for code in dict.fromkeys(carrier(s.flight) for s in leg.segments):
                fee = costs.bag_fee(code)
                if fee is None:
                    no_fee.append(code)
                else:
                    fees.append(fee)
            bags += costs.checked_bags * max(fees, default=0)
    change = (
        costs.change_cost(option.segments[0].destination, option.segments[1].origin) if option.changes_airport else 0
    )
    hours = max(option.duration.total_seconds(), 0) / 3600
    return Estimate(
        fare=option.price,
        bags=_whole(bags),
        nights=_whole(costs.night_cost * option.stay_days),
        airport_change=_whole(change),
        time=_whole(costs.hour_value * hours),
        no_fee=tuple(dict.fromkeys(no_fee)),
    )


def rank(options: Iterable[Option], costs: CostSettings) -> list[Option]:
    """Return the options with the lowest estimated total first. Then the lowest fare, the shortest time and the earliest departure."""

    def key(option: Option) -> tuple:
        return (estimate(option, costs).total, *option.sort_key())

    return sorted(options, key=key)


def no_fee_airlines(options: Sequence[Option], costs: CostSettings) -> dict[str, str]:
    """Return the airlines in the options that have no bag fee: {code: name}."""
    found: dict[str, str] = {}
    if not costs.checked_bags:
        return found
    for option in options:
        for seg in option.segments:
            code = carrier(seg.flight)
            if code not in found and costs.bag_fee(code) is None:
                found[code] = seg.airline
    return dict(sorted(found.items()))


def cost_warnings(costs: CostSettings, options: Sequence[Option]) -> list[str]:
    warnings = []
    if not costs.found:
        warnings.append(
            f"Bermuda found no cost file at {costs.path}. All extra costs are 0. "
            "Edit the costs in the GUI, or write the file (see the README)."
        )
    if missing := no_fee_airlines(options, costs):
        names = ", ".join(f"{code} ({name})" if name and name != code else code for code, name in missing.items())
        warnings.append(
            f"The cost file has no checked-bag fee for these airlines: {names}. "
            "The estimated totals do not include their bags (Bermuda shows these totals with '?')."
        )
    return warnings
