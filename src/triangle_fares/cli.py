"""Command line entry point: ``triangle-fares --from LON --to SKG --depart '15-22 Dec' ...``."""

from __future__ import annotations

import argparse
import sys
from datetime import date, timedelta
from pathlib import Path

from rich.console import Console
from rich.progress import BarColumn, MofNCompleteColumn, Progress, TaskID, TextColumn, TimeElapsedColumn

from . import __version__
from .airports import SCHENGEN_AIRPORTS, country_of, expand_airports, non_schengen, resolve_hubs
from .cache import PageCache, default_cache_path
from .combine import Rules, build_options
from .dates import DateRangeError, parse_range, parse_stay
from .google import ConsentRequired, GoogleFlights, RateLimited
from .report import print_report, write_csv, write_json
from .search import LegFetcher, day_range, search_direction

EPILOG = """
examples:
  triangle-fares --from LON --to SKG --depart "15-22 Dec" --return "7-15 Jan" --stay 0-2
  triangle-fares --to SKG --depart "15-22 Dec" --return "7-15 Jan" --via DE,AT,CH --csv trips.csv
  triangle-fares --to SKG --depart 2026-12-19 --stay 1-2 --via MUC,BGY,VIE

Dates: --depart is when you leave the --from airports, --return is when you leave the --to
airport(s). --stay counts calendar days spent at the hub between the two flights (0 = same
day connection). Hubs default to every Schengen airport the tool knows, minus the destination's
country (so for SKG, no Greek airports): you always enter and leave Schengen elsewhere.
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

    hubs = p.add_argument_group("hubs and connections")
    hubs.add_argument("--via", help="only these hubs: airports and/or country codes, e.g. MUC,VIE or DE,IT")
    hubs.add_argument("--exclude", default="", help="never use these hubs: airports and/or country codes")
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
    net.add_argument("--debug-dir", type=Path, help="save unexpected Google pages here")
    p.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    return p


def _split_exclusions(spec: str) -> tuple[set[str], set[str]]:
    countries, airports = set(), set()
    for token in (t.strip().upper() for t in spec.replace(" ", ",").split(",")):
        if len(token) == 2:
            countries.add(token)
        elif token:
            airports.add(token)
    return countries, airports


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    console = Console()

    try:
        dep_first, dep_last = parse_range(args.depart)
        ret_range = parse_range(args.ret, today=dep_first) if args.ret else None
        stay_min, stay_max = parse_stay(args.stay)
        arrive_by = parse_range(args.arrive_by, today=dep_first)[1] if args.arrive_by else None
        back_by = parse_range(args.back_by, today=dep_first)[1] if args.back_by else None
    except DateRangeError as exc:
        console.print(f"[red]{exc}[/]")
        return 2
    if ret_range and ret_range[0] <= dep_first:
        console.print("[red]--return starts before --depart[/]")
        return 2

    origins = expand_airports(args.origin)
    dests = expand_airports(args.dest)
    ex_countries, ex_airports = _split_exclusions(args.exclude)
    dest_countries = {c for c in (country_of(d) for d in dests) if c}
    ex_countries |= dest_countries
    ex_airports |= set(origins) | set(dests)
    try:
        hubs = resolve_hubs(args.via, ex_countries, ex_airports)
    except ValueError as exc:
        console.print(f"[red]{exc}[/]")
        return 2
    if not hubs:
        console.print("[red]No hub airports left after exclusions.[/]")
        return 2
    if odd := non_schengen(hubs):
        console.print(f"[yellow]Not in the Schengen table (used anyway): {', '.join(odd)}[/]")

    if args.list_hubs:
        console.print(f"{len(hubs)} hubs (excluding countries: {', '.join(sorted(ex_countries)) or 'none'}):")
        console.print(", ".join(f"{h} {SCHENGEN_AIRPORTS.get(h, ('?', ''))[0]}" for h in hubs))
        return 0

    depart_days = day_range(dep_first, dep_last)
    return_days = day_range(*ret_range) if ret_range else []
    console.print(
        f"[bold]{'/'.join(origins)} → {'/'.join(dests)}[/] via {len(hubs)} Schengen hubs "
        f"(no hubs in {', '.join(sorted(dest_countries)) or '—'})\n"
        f"  out {dep_first:%a %d %b} – {dep_last:%a %d %b %Y}"
        + (f" · back {ret_range[0]:%a %d %b} – {ret_range[1]:%a %d %b %Y}" if ret_range else " · one way")
        + f" · {stay_min}–{stay_max} days at hub · {args.adults} adult(s), {args.currency}"
    )

    client = GoogleFlights(
        currency=args.currency.upper(),
        language=args.lang,
        adults=args.adults,
        min_interval=args.interval,
        debug_dir=args.debug_dir,
    )
    cache = PageCache(
        args.cache_file or default_cache_path(), ttl_seconds=0 if args.refresh else args.cache_hours * 3600
    )
    common = dict(
        hubs=hubs,
        stay_min=stay_min,
        stay_max=stay_max,
        one_ticket=not args.no_one_ticket,
        airport_change=not args.no_airport_change,
    )
    try:
        with RichReporter(console) as reporter:
            client.on_wait = reporter.note
            fetcher = LegFetcher(client, cache, workers=args.workers, reporter=reporter)
            outbound_result = search_direction(
                fetcher, direction="outbound", starts=origins, ends=dests, travel_days=depart_days, **common
            )
            inbound_result = (
                search_direction(
                    fetcher, direction="return", starts=dests, ends=origins, travel_days=return_days, **common
                )
                if return_days
                else None
            )
    except (RateLimited, ConsentRequired) as exc:
        console.print(f"[red]{exc}[/]")
        return 3
    except KeyboardInterrupt:
        console.print("[yellow]Interrupted - pages fetched so far are cached; re-run to continue.[/]")
        return 130
    finally:
        cache.close()

    rules = Rules(
        stay_min=stay_min,
        stay_max=stay_max,
        min_connection=timedelta(minutes=args.min_connection),
        airport_change_buffer=None if args.no_airport_change else timedelta(minutes=args.airport_change),
        max_price=args.max_price,
    )
    outbound = build_options(outbound_result, depart_days, rules, arrive_by=arrive_by)
    inbound = build_options(inbound_result, return_days, rules, arrive_by=back_by) if inbound_result else None

    currency = args.currency.upper()
    print_report(console, outbound, inbound, currency, args.top, all_rows=args.all_rows)

    for warning in fetcher.warnings:
        console.print(f"[yellow]warning:[/] {warning}")
    if not outbound:
        console.print("[yellow]No outbound options found - try a wider --stay, --via or date range.[/]")
    if inbound is not None and not inbound:
        console.print("[yellow]No return options found - try a wider --stay, --via or date range.[/]")

    if args.csv:
        write_csv(args.csv, [*outbound, *(inbound or [])], currency)
        console.print(f"CSV written to {args.csv}")
    if args.json:
        query = {
            "from": origins, "to": dests, "hubs": hubs,
            "depart": [dep_first.isoformat(), dep_last.isoformat()],
            "return": [d.isoformat() for d in ret_range] if ret_range else None,
            "stay": [stay_min, stay_max], "currency": currency, "adults": args.adults,
            "fetched": date.today().isoformat(),
        }  # fmt: skip
        write_json(args.json, query, outbound, inbound or [], currency)
        console.print(f"JSON written to {args.json}")

    console.print(
        f"\n[dim]{client.requests_made} Google Flights requests, {cache.hits} pages from cache. "
        "Prices are Google's displayed fares per search (bags extra on low-cost airlines). "
        "'2 tickets' means a self-transfer: a missed connection is not protected. "
        "'1 ticket' is one Google result; check the booking page confirms a protected connection.[/]"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
