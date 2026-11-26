"""The entry point for the command line: ``bermuda --from LON --to SKG --depart '15-22 Dec' ...``."""

from __future__ import annotations

import argparse
import sys
from dataclasses import replace
from pathlib import Path

from rich.console import Console
from rich.progress import BarColumn, MofNCompleteColumn, Progress, TaskID, TextColumn, TimeElapsedColumn

from . import __version__
from .airports import city_name, country_of
from .cache import default_cache_path
from .costs import DISCLAIMER, MAX_BAGS, CostError, CostSettings, default_costs_path, load_costs
from .dates import DateRangeError, parse_range, parse_stay, parse_time
from .google import ConsentRequired, RateLimited
from .report import money, print_report, write_csv, write_json
from .service import InvalidSearch, SearchParams, airline_tokens, make_backend, resolve, run_search, time_limits

EPILOG = """
examples:
  bermuda --from LON --to SKG --depart "15-22 Dec" --return "7-15 Jan" --stay 0-2
  bermuda --to SKG --depart "15-22 Dec" --return "7-15 Jan" --via DE,AT,CH --csv trips.csv
  bermuda --to SKG --depart 2026-12-19 --stay 1-2 --via MUC,BGY,VIE
  bermuda --to SKG --depart "15-22 Dec" --any-hub --via IST,BEG,TIA,DE

Dates: --depart is the date range to leave the --from airports. --return is the date range to
leave the --to airports. --stay is the number of calendar days at the hub between the two
flights (0 = a connection on the same day). A landing at the hub between 00:00 and 05:59 counts
as an arrival on the evening before. Example: land on Thursday at 01:40 and leave on Friday.
This is 2 nights.

Hubs: by default, Bermuda uses all Schengen airports that it knows, but not the airports in the
country of the destination (for SKG, no airports in Greece). Thus you enter and leave the
Schengen area in a different country.
--any-hub removes the Schengen limit. Bermuda then also uses a selected set of hubs out of the
Schengen area (Istanbul, Belgrade, Tirana, Larnaca, Dublin and more), and --via accepts all
country codes and airport codes. --exclude applies in the two modes, after --via.
--allow-dest-country also lets Bermuda use hubs in the country of the destination (for example,
ATH for SKG).
"""


class RichReporter:
    """Show a progress bar for each phase of the search."""

    def __init__(self, console: Console):
        self.console = console
        self.progress = Progress(
            TextColumn("{task.description}"),
            BarColumn(bar_width=24),
            MofNCompleteColumn(),
            TimeElapsedColumn(),
            console=console,
            transient=False,
        )
        self.task: TaskID | None = None

    def __enter__(self) -> RichReporter:
        self.progress.start()
        return self

    def __exit__(self, *exc: object) -> None:
        self.progress.stop()

    def start(self, label: str, total: int) -> None:
        self.task = self.progress.add_task(label, total=total)

    def advance(self, n: int = 1) -> None:
        if self.task is not None:
            self.progress.advance(self.task, n)

    def add_total(self, n: int) -> None:
        if self.task is not None:
            current = self.progress.tasks[self.task].total or 0
            self.progress.update(self.task, total=current + n)

    def finish(self) -> None:
        self.task = None

    def note(self, message: str) -> None:
        self.progress.console.print(f"[yellow]{message}[/]")


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="bermuda",
        description="Find the lowest-price return trip from A to B with a stop at a Schengen hub in each "
        "direction. Bermuda examines two separate tickets with 0 to N days at the hub, and one ticket with a connection.",
        epilog=EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    trip = p.add_argument_group("trip")
    trip.add_argument(
        "--from",
        dest="origin",
        default="LON",
        help="the origin airports or a metropolitan-area code (default: LON, the 6 London airports)",
    )
    trip.add_argument("--to", dest="dest", required=True, help="the destination airports, for example SKG")
    trip.add_argument("--depart", required=True, help='the date range to leave home, for example "15-22 Dec"')
    trip.add_argument(
        "--return",
        dest="ret",
        help='the date range to leave the destination, for example "7-15 Jan" (not for a one-way trip)',
    )
    trip.add_argument("--stay", default="0-2", help="the number of days at the hub, for example 0-2 (default: 0-2)")
    trip.add_argument("--arrive-by", help='the latest date to land at the destination, for example "23 Dec"')
    trip.add_argument("--back-by", help='the latest date to land at home, for example "15 Jan"')
    trip.add_argument(
        "--cabin-bag",
        action="store_true",
        help="show only fares with a cabin suitcase (a large cabin bag) in the price. Bermuda removes the fares "
        "that Google cannot price with a bag (easyJet, Wizz Air, Transavia and more)",
    )

    times = p.add_argument_group(
        "flight times",
        "The local time of day at each airport. Without an option, all times are possible. The limits apply "
        "to the first takeoff and the last landing in each direction. The connections at the hub use the rules "
        "below. A landing at 00:00-05:59 counts as later than 23:59.",
    )
    times.add_argument("--out-leave-after", metavar="HH:MM", help="the earliest time to leave home, for example 07:00")
    times.add_argument(
        "--out-land-by", metavar="HH:MM", help="the latest time to land at the destination, for example 23:00"
    )
    times.add_argument("--back-leave-after", metavar="HH:MM", help="the earliest time to leave the destination")
    times.add_argument("--back-land-by", metavar="HH:MM", help="the latest time to land at home, for example 22:00")

    hubs = p.add_argument_group("hubs and connections")
    hubs.add_argument("--via", help="use only these hubs: airport codes or country codes, for example MUC,VIE or DE,IT")
    hubs.add_argument("--exclude", default="", help="do not use these hubs: airport codes or country codes")
    hubs.add_argument(
        "--any-hub",
        action="store_true",
        help="do not limit the hubs to the Schengen area. Also search the selected hubs out of the Schengen area "
        "(IST, BEG, LCA, DUB and more), and accept all airports and countries in --via",
    )
    hubs.add_argument(
        "--allow-dest-country",
        action="store_true",
        help="also use hubs in the country of the destination, for example ATH for SKG (not by default)",
    )
    hubs.add_argument(
        "--min-connection",
        type=int,
        default=150,
        metavar="MIN",
        help="the minimum number of minutes between two separate tickets at the hub (default: 150)",
    )
    hubs.add_argument(
        "--airport-change",
        type=int,
        default=120,
        metavar="MIN",
        help="extra minutes when the next flight leaves from a different airport in the same city, "
        "for example land at BGY and leave from MXP (default: 120)",
    )
    hubs.add_argument("--no-airport-change", action="store_true", help="do not change airports at the hub")
    hubs.add_argument("--no-one-ticket", action="store_true", help="do not search for one-ticket connections")
    hubs.add_argument(
        "--exclude-airline",
        action="append",
        default=[],
        metavar="AIRLINES",
        help="remove all options with a flight on these airlines. Use IATA codes or names, with commas "
        'between them, for example FR or "Ryanair,Wizz Air". You can use this option more than one time',
    )

    out = p.add_argument_group("output")
    out.add_argument("--top", type=int, default=15, help="the number of rows for each direction (default: 15)")
    out.add_argument(
        "--all-rows", action="store_true", help="show all flight times, not one row for each date, hub and stay"
    )
    out.add_argument(
        "--max-price", type=int, help="remove the options with a higher price than this (for each direction)"
    )
    out.add_argument("--currency", default="GBP")
    out.add_argument("--lang", default="en-GB", help="the language for Google Flights (default: en-GB)")
    out.add_argument("--adults", type=int, default=1)
    out.add_argument("--csv", type=Path, help="write all options to this CSV file")
    out.add_argument("--json", type=Path, help="write all options to this JSON file")
    out.add_argument("--list-hubs", action="store_true", help="show the hub airports for the search, then stop")

    cost = p.add_argument_group(
        "estimated total cost (off by default)",
        "Add your own estimates to the Google fare: checked bags, nights at the hub, a change of airport and "
        "travel time. The fare does not change. The values are in a JSON file (see the README). "
        "The totals are estimates: examine the fees on the website of the airline before you book.",
    )
    cost.add_argument(
        "--total-cost",
        action="store_true",
        help="show the estimated total for each option, and sort the options by it",
    )
    cost.add_argument(
        "--costs",
        type=Path,
        metavar="FILE",
        help=f"the cost file for --total-cost (default: {default_costs_path()})",
    )
    cost.add_argument(
        "--checked-bags",
        type=int,
        metavar="N",
        help="the number of checked bags for all passengers. This value replaces the value in the cost file",
    )

    net = p.add_argument_group("requests to Google")
    net.add_argument("--workers", type=int, default=3, help="the number of requests at the same time (default: 3)")
    net.add_argument("--interval", type=float, default=0.7, help="seconds between requests (default: 0.7)")
    net.add_argument(
        "--cache-hours", type=float, default=6, help="the number of hours to keep pages in the cache (default: 6)"
    )
    net.add_argument(
        "--refresh", action="store_true", help="ignore the pages in the cache (Bermuda still saves the new pages)"
    )
    net.add_argument("--cache-file", type=Path, default=None, help=f"default: {default_cache_path()}")
    net.add_argument(
        "--debug-dir",
        type=Path,
        help="the directory for the Google pages that Bermuda cannot read (default: ~/.cache/bermuda/unreadable)",
    )
    p.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    return p


def _costs(args: argparse.Namespace) -> CostSettings | None:
    """Read the cost file for --total-cost. Raise InvalidSearch if the values are not correct."""
    if not args.total_cost:
        if args.costs is not None or args.checked_bags is not None:
            raise InvalidSearch("Use --costs and --checked-bags only with --total-cost")
        return None
    try:
        costs = load_costs(args.costs)
    except CostError as exc:
        raise InvalidSearch(str(exc)) from None
    if args.checked_bags is not None:
        if not 0 <= args.checked_bags <= MAX_BAGS:
            raise InvalidSearch(f"--checked-bags: use a whole number from 0 to {MAX_BAGS}")
        costs = replace(costs, checked_bags=args.checked_bags)
    return costs


def _cost_line(costs: CostSettings, currency: str) -> str:
    """Return a short description of the cost values for the header."""
    cur = costs.currency or currency

    def m(amount: float) -> str:
        return money(int(amount), cur) if float(amount).is_integer() else f"{amount:g} {cur}"

    bags = f"{costs.checked_bags} checked bag{'' if costs.checked_bags == 1 else 's'}"
    if costs.checked_bags:
        bags += f" ({len(costs.bag_fees)} airline fee{'' if len(costs.bag_fees) == 1 else 's'}"
        bags += f", other airlines {m(costs.other_bag_fee)})" if costs.other_bag_fee is not None else ")"
    source = str(costs.path) if costs.found else f"no file at {costs.path}"
    return (
        f"  total cost: {bags} · {m(costs.night_cost)} a night · {m(costs.airport_change_cost)} an airport change"
        f" · {m(costs.hour_value)} an hour · {source}"
    )


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    console = Console()

    try:
        depart = parse_range(args.depart)
        params = SearchParams(
            depart=depart,
            ret=parse_range(args.ret, today=depart[0]) if args.ret else None,
            origin=args.origin,
            dest=args.dest,
            stay=parse_stay(args.stay),
            via=args.via,
            exclude=args.exclude,
            exclude_airlines=",".join(args.exclude_airline),
            any_hub=args.any_hub,
            allow_dest_country=args.allow_dest_country,
            min_connection=args.min_connection,
            airport_change=None if args.no_airport_change else args.airport_change,
            one_ticket=not args.no_one_ticket,
            arrive_by=parse_range(args.arrive_by, today=depart[0])[1] if args.arrive_by else None,
            back_by=parse_range(args.back_by, today=depart[0])[1] if args.back_by else None,
            out_leave_after=parse_time(args.out_leave_after) if args.out_leave_after else None,
            out_land_by=parse_time(args.out_land_by) if args.out_land_by else None,
            back_leave_after=parse_time(args.back_leave_after) if args.back_leave_after else None,
            back_land_by=parse_time(args.back_land_by) if args.back_land_by else None,
            max_price=args.max_price,
            cabin_bag=args.cabin_bag,
            total_cost=args.total_cost,
            costs=_costs(args),
            currency=args.currency.upper(),
            language=args.lang,
            adults=args.adults,
            workers=args.workers,
            interval=args.interval,
            cache_hours=args.cache_hours,
            refresh=args.refresh,
            cache_file=args.cache_file,
            debug_dir=args.debug_dir,
        )
        plan = resolve(params)
    except (DateRangeError, InvalidSearch) as exc:
        console.print(f"[red]{exc}[/]")
        return 2

    if args.list_hubs:
        console.print(f"{len(plan.hubs)} hubs (excluded countries: {', '.join(plan.excluded_countries) or 'none'}):")
        console.print(", ".join(f"{h} {city_name(h)}" for h in plan.hubs))
        return 0

    (dep_first, dep_last), ret_range = params.depart, params.ret
    stay_min, stay_max = params.stay
    dest_countries = sorted({c for c in (country_of(d) for d in plan.dests) if c})
    console.print(
        f"[bold]{'/'.join(plan.origins)} → {'/'.join(plan.dests)}[/] via {len(plan.hubs)} "
        f"{'' if params.any_hub else 'Schengen '}hubs "
        f"({'hubs allowed' if params.allow_dest_country else 'no hubs'} in {', '.join(dest_countries) or '—'})\n"
        f"  out {dep_first:%a %d %b} – {dep_last:%a %d %b %Y}"
        + (f" · back {ret_range[0]:%a %d %b} – {ret_range[1]:%a %d %b %Y}" if ret_range else " · one way")
        + f" · {stay_min}–{stay_max} days at hub · {params.adults} adult(s), {params.currency}"
        + (f" · no {', '.join(airlines)}" if (airlines := airline_tokens(params.exclude_airlines)) else "")
        + (" · with cabin bag" if params.cabin_bag else "")
    )
    out_times, back_times = time_limits(params)
    if limits := [f"{name}: {t}" for name, t in (("out", out_times), ("back", back_times if ret_range else None)) if t]:
        console.print(f"  times {' · '.join(limits)}")
    if params.costs is not None:
        console.print(_cost_line(params.costs, params.currency))

    try:
        with RichReporter(console) as reporter:
            backend = make_backend(params)
            backend.on_wait = reporter.note
            outcome = run_search(params, reporter, backend=backend, plan=plan)
    except (RateLimited, ConsentRequired) as exc:
        console.print(f"[red]{exc}[/]")
        return 3
    except KeyboardInterrupt:
        console.print(
            "[yellow]The search stopped. The cache keeps the pages that Bermuda received. Do the search again to continue.[/]"
        )
        return 130

    outbound, inbound, currency = outcome.outbound, outcome.inbound, params.currency
    print_report(console, outbound, inbound, currency, args.top, all_rows=args.all_rows, costs=outcome.costs)
    if outcome.costs is not None:
        console.print(f"\n[bold yellow]Estimated totals:[/] {DISCLAIMER}")

    for warning in outcome.warnings:
        console.print(f"[yellow]warning:[/] {warning}")
    if not outbound:
        console.print("[yellow]Bermuda found no outbound options. Try a wider --stay, --via or date range.[/]")
    if inbound is not None and not inbound:
        console.print("[yellow]Bermuda found no return options. Try a wider --stay, --via or date range.[/]")

    if args.csv:
        write_csv(args.csv, [*outbound, *(inbound or [])], currency, outcome.costs)
        console.print(f"Bermuda wrote the CSV file {args.csv}")
    if args.json:
        write_json(args.json, outcome.query_summary(), outbound, inbound or [], currency, outcome.costs)
        console.print(f"Bermuda wrote the JSON file {args.json}")

    bags = "with a cabin bag; checked bags cost more" if params.cabin_bag else "bags cost more on low-cost airlines"
    console.print(
        f"\n[dim]{outcome.requests} Google Flights requests, {outcome.cache_hits} pages from the cache. "
        f"The prices are the fares that Google shows for each search ({bags}). "
        "'2 tickets' is a self-transfer: if you miss the connection, the airline does not help you. "
        "'1 ticket' is one Google result: make sure that the booking page shows a protected connection.[/]"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
