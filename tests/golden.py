"""A fixed set of options, and the output that the report and the GUI make from them.

``tests/fixtures/output_without_total_cost.json`` keeps this output with total cost off. The file
first came from Bermuda 1.2. It was written again for 2.0 (open-jaw trips and hub zones add fields)
and for the airline links (the CSV columns ``leg1_airline_link`` and ``leg2_airline_link``, and
``airline_link`` in each leg of the JSON file and the GUI result), and for 2.2 (the query has the nights at
the destination, the maximum connection, the passengers and the cabin).
The test ``test_total_cost.py::test_output_without_total_cost_is_unchanged`` compares the
output of the current code with it.

If you change the output on purpose, write the file again with this command:

    uv run python tests/golden.py
"""

from __future__ import annotations

import io
import json
import sys
from dataclasses import replace
from datetime import date
from pathlib import Path
from typing import Any

from rich.console import Console

sys.path.insert(0, str(Path(__file__).parent))

from bermuda.gui import serialize
from bermuda.models import Itinerary, Option
from bermuda.report import json_document, print_report, write_csv
from bermuda.service import Plan, SearchOutcome, SearchParams
from helpers import connection, leg

FIXTURE = Path(__file__).parent / "fixtures" / "output_without_total_cost.json"


def on(itin: Itinerary, flight: str, airline: str) -> Itinerary:
    """Return the same itinerary on a different airline."""
    segs = tuple(replace(s, flight=flight, airline=airline) for s in itin.segments)
    return replace(itin, segments=segs, airline=airline)


def sample_options() -> tuple[list[Option], list[Option]]:
    """Return outbound and return options with all the cases: two tickets, one ticket, nights, a night landing and an airport change."""
    out = [
        # 2 tickets, 1 night in Vienna.
        Option("outbound", (leg("STN", "VIE", "2026-12-19 19:40", "2026-12-19 22:50", 123, "FR 730"),
                            leg("VIE", "SKG", "2026-12-20 18:35", "2026-12-20 21:25", 119, "FR 180"))),
        # 2 tickets, a change of airport in Milan on the same day.
        Option("outbound", (on(leg("LGW", "BGY", "2026-12-19 06:00", "2026-12-19 09:10", 40), "U2 8461", "easyJet"),
                            on(leg("MXP", "SKG", "2026-12-19 14:30", "2026-12-19 17:40", 60), "W6 4301", "Wizz Air"))),
        # 2 tickets, a landing at 01:40 and the next flight on the same day: 1 night.
        Option("outbound", (leg("STN", "MLA", "2026-12-18 22:30", "2026-12-19 01:40", 35, "FR 2"),
                            leg("MLA", "SKG", "2026-12-19 16:00", "2026-12-19 19:00", 45, "FR 3"))),
        # 1 ticket with a connection in Munich.
        Option("outbound", (connection("LHR", "MUC", "SKG", ("2026-12-19 07:00", "2026-12-19 10:00",
                                                             "2026-12-19 12:00", "2026-12-19 15:00"), 210),)),
    ]  # fmt: skip
    back = [
        # 2 tickets, a change of airport in Milan on the same day.
        Option("return", (leg("SKG", "BGY", "2027-01-09 11:30", "2027-01-09 12:40", 88, "FR 412"),
                          leg("MXP", "STN", "2027-01-09 17:55", "2027-01-09 19:00", 16, "FR 8317"))),
        # 2 tickets, 2 nights in Vienna.
        Option("return", (on(leg("SKG", "VIE", "2027-01-08 10:00", "2027-01-08 11:00", 70), "OS 802", "Austrian"),
                          on(leg("VIE", "LGW", "2027-01-10 09:00", "2027-01-10 10:30", 30), "U2 8462", "easyJet"))),
        # 1 ticket, a landing in Munich at 00:30 and the next flight at 07:00: 1 night.
        Option("return", (connection("SKG", "MUC", "LHR", ("2027-01-09 21:30", "2027-01-10 00:30",
                                                           "2027-01-10 07:00", "2027-01-10 08:00"), 150),)),
    ]  # fmt: skip
    return sorted(out, key=Option.sort_key), sorted(back, key=Option.sort_key)


def sample_outcome(**params: Any) -> SearchOutcome:
    out, back = sample_options()
    p = SearchParams(
        depart=(date(2026, 12, 18), date(2026, 12, 20)), ret=(date(2027, 1, 8), date(2027, 1, 10)), **params
    )
    plan = Plan(
        origins=["LHR", "LGW", "STN"],
        dests=["SKG"],
        hubs=["VIE", "BGY", "MXP", "MLA", "MUC"],
        excluded_countries=["GR"],
        depart_days=[date(2026, 12, 18), date(2026, 12, 19), date(2026, 12, 20)],
        return_days=[date(2027, 1, 8), date(2027, 1, 9), date(2027, 1, 10)],
    )
    return SearchOutcome(params=p, plan=plan, outbound=out, inbound=back, warnings=[], requests=0, cache_hits=0)


def _fixed_date(doc: Any) -> Any:
    """Replace the "fetched" date of the query, because it changes each day."""
    if isinstance(doc, dict):
        return {k: ("<today>" if k == "fetched" else _fixed_date(v)) for k, v in doc.items()}
    if isinstance(doc, list):
        return [_fixed_date(v) for v in doc]
    return doc


def outputs(outcome: SearchOutcome, **report_kw: Any) -> dict[str, Any]:
    """Return the terminal report, the CSV file, the JSON file and the GUI result for one outcome."""
    currency = outcome.params.currency
    tables = {}
    for all_rows in (False, True):
        console = Console(file=io.StringIO(), width=160, color_system=None, force_terminal=False)
        print_report(console, outcome.outbound, outcome.inbound, currency, 15, all_rows=all_rows, **report_kw)
        tables[f"all_rows={all_rows}"] = console.file.getvalue()
    buf = io.StringIO()
    write_csv(buf, [*outcome.outbound, *(outcome.inbound or [])], currency, **report_kw)
    doc = json_document(outcome.query_summary(), outcome.outbound, outcome.inbound or [], currency, **report_kw)
    return {
        "report": tables,
        "csv": buf.getvalue(),
        "json": _fixed_date(json.loads(json.dumps(doc))),
        "gui": _fixed_date(json.loads(json.dumps(serialize(outcome)))),
    }


if __name__ == "__main__":
    FIXTURE.parent.mkdir(exist_ok=True)
    FIXTURE.write_text(json.dumps(outputs(sample_outcome()), indent=1, ensure_ascii=False) + "\n")
    print(f"Wrote {FIXTURE}")
