"""Command line entry point: ``triangle-fares --from LON --to SKG --depart '15-22 Dec' ...``."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from rich.console import Console
from rich.progress import BarColumn, MofNCompleteColumn, Progress, TaskID, TextColumn, TimeElapsedColumn

from . import __version__
from .airports import city_name, country_of
from .cache import default_cache_path
from .dates import DateRangeError, parse_range, parse_stay, parse_time
from .google import ConsentRequired, RateLimited
from .report import print_report, write_csv, write_json
from .service import InvalidSearch, SearchParams, airline_tokens, make_backend, resolve, run_search, time_limits

EPILOG = """
examples:
  triangle-fares --from LON --to SKG --depart "15-22 Dec" --return "7-15 Jan" --stay 0-2
  triangle-fares --to SKG --depart "15-22 Dec" --return "7-15 Jan" --via DE,AT,CH --csv trips.csv
  triangle-fares --to SKG --depart 2026-12-19 --stay 1-2 --via MUC,BGY,VIE
  triangle-fares --to SKG --depart "15-22 Dec" --any-hub --via IST,BEG,TIA,DE

Dates: --depart is when you leave the --from airports, --return is when you leave the --to
airport(s). --stay counts calendar days spent at the hub between the two flights (0 = same
day connection). Landing at the hub between 00:00 and 05:59 counts as arriving the evening
before: land Thu 01:40 and leave Fri is 2 nights. Hubs default to every Schengen airport the
tool knows, minus the destination's country (so for SKG, no Greek airports): you always enter
and leave Schengen elsewhere.
--any-hub lifts the Schengen restriction: hubs come from the Schengen table plus a curated
non-Schengen set (Istanbul, Belgrade, Tirana, Larnaca, Dublin, ...), and --via takes any
country or airport code. --exclude applies in both modes, after --via.
--allow-dest-country also allows hubs in the destination's country (e.g. ATH for SKG).
"""


class RichReporter:
    """Progress bars per search phase."""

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
        prog="triangle-fares",
        description="Find the cheapest way to fly A -> B and back with a stop in a Schengen country "
        "on both legs (separate tickets with a 0-N day stopover, or one ticket with a connection).",
        epilog=EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    trip = p.add_argument_group("trip")
    trip.add_argument(
        "--from",
        dest="origin",
        default="LON",
        help="origin airports or metro code (default: LON = all 6 London airports)",
    )
    trip.add_argument("--to", dest="dest", required=True, help="destination airport(s), e.g. SKG")
    trip.add_argument("--depart", required=True, help='outbound date range, e.g. "15-22 Dec"')
    trip.add_argument("--return", dest="ret", help='return date range, e.g. "7-15 Jan" (omit for one way)')
    trip.add_argument("--stay", default="0-2", help="days at the hub, e.g. 0-2 (default: 0-2)")
    trip.add_argument("--arrive-by", help='outbound must land at the destination by this date, e.g. "23 Dec"')
    trip.add_argument("--back-by", help='return must land back home by this date, e.g. "15 Jan"')
    trip.add_argument(
        "--cabin-bag",
        action="store_true",
        help="only fares with a cabin suitcase (large carry-on) in the price; drops fares Google "
        "can't price with one (easyJet, Wizz Air, Transavia...)",
    )

    times = p.add_argument_group(
        "flight times",
        "Time of day, local to each airport; omit for any time. They apply to the first take-off "
        "and the final landing of each direction (connections at the hub keep the rules below). "
        "A landing at 00:00-05:59 counts as later than 23:59.",
    )
    times.add_argument("--out-leave-after", metavar="HH:MM", help="leave home no earlier than this, e.g. 07:00")
    times.add_argument("--out-land-by", metavar="HH:MM", help="land at the destination no later than this, e.g. 23:00")
    times.add_argument("--back-leave-after", metavar="HH:MM", help="leave the destination no earlier than this")
    times.add_argument("--back-land-by", metavar="HH:MM", help="land back home no later than this, e.g. 22:00")

    hubs = p.add_argument_group("hubs and connections")
    hubs.add_argument("--via", help="only these hubs: airports and/or country codes, e.g. MUC,VIE or DE,IT")
    hubs.add_argument("--exclude", default="", help="never use these hubs: airports and/or country codes")
    hubs.add_argument(
        "--any-hub",
        action="store_true",
        help="don't limit hubs to Schengen: scan the curated non-Schengen hubs too (IST, BEG, LCA, DUB, ...), "
        "and let --via name any airport or country",
    )
    hubs.add_argument(
        "--allow-dest-country",
        action="store_true",
        help="allow hubs in the destination's country, e.g. ATH for SKG (excluded by default)",
    )
    hubs.add_argument(
        "--min-connection",
        type=int,
        default=150,
        metavar="MIN",
        help="minimum minutes between two separate tickets at the hub (default: 150)",
    )
    hubs.add_argument(
        "--airport-change",
        type=int,
        default=120,
        metavar="MIN",
        help="extra minutes when the onward flight leaves another airport in the same city, "
        "e.g. arrive BGY, leave MXP (default: 120)",
    )
    hubs.add_argument("--no-airport-change", action="store_true", help="never switch airports at the hub")
    hubs.add_argument("--no-one-ticket", action="store_true", help="skip single-ticket connecting flights")
    hubs.add_argument(
        "--exclude-airline",
        action="append",
        default=[],
        metavar="AIRLINES",
        help="drop every option with a flight on these airlines: IATA codes or names, comma-separated, "
        'e.g. FR or "Ryanair,Wizz Air" (repeatable)',
    )

    out = p.add_argument_group("output")
    out.add_argument("--top", type=int, default=15, help="rows per direction (default: 15)")
    out.add_argument(
        "--all-rows", action="store_true", help="list every flight-time variant instead of one row per date/hub/stay"
    )
    out.add_argument("--max-price", type=int, help="drop options above this price (per direction)")
    out.add_argument("--currency", default="GBP")
    out.add_argument("--lang", default="en-GB", help="Google Flights language (default: en-GB)")
    out.add_argument("--adults", type=int, default=1)
    out.add_argument("--csv", type=Path, help="write every option to this CSV file")
    out.add_argument("--json", type=Path, help="write every option to this JSON file")
    out.add_argument("--list-hubs", action="store_true", help="print the hub airports that would be scanned and exit")

    net = p.add_argument_group("fetching")
    net.add_argument("--workers", type=int, default=3, help="parallel requests (default: 3)")
    net.add_argument("--interval", type=float, default=0.7, help="seconds between requests (default: 0.7)")
    net.add_argument("--cache-hours", type=float, default=6, help="reuse fetched pages for this long (default: 6)")
    net.add_argument("--refresh", action="store_true", help="ignore cached pages (still saves new ones)")
    net.add_argument("--cache-file", type=Path, default=None, help=f"default: {default_cache_path()}")
    net.add_argument(
        "--debug-dir", type=Path, help="save unreadable Google pages here (default: ~/.cache/triangle-fares/unreadable)"
    )
    p.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    return p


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
        console.print(f"{len(plan.hubs)} hubs (excluding countries: {', '.join(plan.excluded_countries) or 'none'}):")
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

    try:
        with RichReporter(console) as reporter:
            backend = make_backend(params)
            backend.on_wait = reporter.note
            outcome = run_search(params, reporter, backend=backend, plan=plan)
    except (RateLimited, ConsentRequired) as exc:
        console.print(f"[red]{exc}[/]")
        return 3
    except KeyboardInterrupt:
        console.print("[yellow]Interrupted - pages fetched so far are cached; re-run to continue.[/]")
        return 130

    outbound, inbound, currency = outcome.outbound, outcome.inbound, params.currency
    print_report(console, outbound, inbound, currency, args.top, all_rows=args.all_rows)

    for warning in outcome.warnings:
        console.print(f"[yellow]warning:[/] {warning}")
    if not outbound:
        console.print("[yellow]No outbound options found - try a wider --stay, --via or date range.[/]")
    if inbound is not None and not inbound:
        console.print("[yellow]No return options found - try a wider --stay, --via or date range.[/]")

    if args.csv:
        write_csv(args.csv, [*outbound, *(inbound or [])], currency)
        console.print(f"CSV written to {args.csv}")
    if args.json:
        write_json(args.json, outcome.query_summary(), outbound, inbound or [], currency)
        console.print(f"JSON written to {args.json}")

    bags = "including a cabin bag; checked bags extra" if params.cabin_bag else "bags extra on low-cost airlines"
    console.print(
        f"\n[dim]{outcome.requests} Google Flights requests, {outcome.cache_hits} pages from cache. "
        f"Prices are Google's displayed fares per search ({bags}). "
        "'2 tickets' means a self-transfer: a missed connection is not protected. "
        "'1 ticket' is one Google result; check the booking page confirms a protected connection.[/]"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
