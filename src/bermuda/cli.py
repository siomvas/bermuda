"""The entry point for the command line: ``bermuda --from LON --to SKG --depart '15-22 Dec' ...``."""

from __future__ import annotations

import argparse
import sys
from dataclasses import replace
from pathlib import Path

from rich.console import Console
from rich.markup import escape
from rich.progress import BarColumn, MofNCompleteColumn, Progress, TaskID, TextColumn, TimeElapsedColumn

from . import __version__
from .airports import city_name, country_of
from .cache import default_cache_path
from .costs import DISCLAIMER, MAX_BAGS, CostError, CostSettings, default_costs_path, load_costs
from .dates import DateRangeError, parse_range, parse_stay, parse_time
from .estimate import estimate_search
from .google import CABIN_NAMES, CABINS, ConsentRequired, RateLimited
from .models import passengers_text
from .report import money, print_report, write_csv, write_json
from .searchlock import SearchBusy, current_owner, set_program
from .service import (
    InvalidSearch,
    SearchParams,
    airline_tokens,
    airport_list_note,
    make_backend,
    resolve,
    run_search,
    same_airports,
    time_limits,
)
from .zones import DEFAULT_ZONE, ZoneError, caution, get_zone, load, user_zones_path

EPILOG = """
examples:
  bermuda --from LON --to SKG --depart "15-22 Dec" --return "7-15 Jan" --stay 0-2
  bermuda --to SKG --depart "15-22 Dec" --return "7-15 Jan" --via DE,AT,CH --csv trips.csv
  bermuda --to SKG --depart 2026-12-19 --stay 1-2 --via MUC,BGY,VIE
  bermuda --to SKG --depart "15-22 Dec" --zone any --via IST,BEG,TIA,DE
  bermuda --to BKK --depart "10-12 Feb" --stay 0-1 --zone gulf
  bermuda --to SKG,ATH --depart "15-22 Dec" --return "7-15 Jan" --same-home-airport
  bermuda --from GR --to LON --depart "2-5 Jan" --return "10-12 Jan"
  bermuda --to SKG+150 --depart "1-31 Mar" --return "1-31 Mar" --nights 7
  bermuda --to SKG --depart "15-22 Dec" --return "7-15 Jan" --adults 2 --children 1 --cabin premium

Dates: --depart is the date range to leave the --from airports. --return is the date range to
leave the --to airports. --stay is the number of calendar days at the hub between the two
flights (0 = a connection on the same day). A landing at the hub between 00:00 and 05:59 counts
as an arrival on the evening before. Example: land on Thursday at 01:40 and leave on Friday.
This is 2 nights. --nights is the number of nights at the destination, with the same rule. With
--nights 7, the date ranges can be wide (for example all of March): Bermuda pairs only the dates
that give 7 nights. This sends no more requests.

Airports: --from and --to accept airport codes, metropolitan-area codes (LON, MIL) and 2-letter
country codes (GR = all airports in Greece that Bermuda knows; for other countries, the large
airports in the airport table). A code with 2 letters is a country.
A code with 3 letters is a metropolitan area if Bermuda knows it as one, else an airport.
A code, "+" and a distance also adds the large and medium airports in that distance (a straight
line): SKG+150 (km) or SKG+90mi.
With more than one destination airport, the return can leave from a different airport (an
open-jaw trip). With more than one home airport, the return can land at a different airport.
--same-dest-airport and --same-home-airport stop this, one end at a time.

Hubs: a hub zone gives the possible hubs and the rules. The default zone is schengen: all
Schengen airports that Bermuda knows, but not the airports in the country of the destination
(for SKG, no airports in Greece). Thus you enter and leave the Schengen area in a different
country. To see all zones, use --list-zones.
--zone any also uses a selected set of hubs out of the Schengen area (Istanbul, Belgrade, Tirana,
Larnaca, Dublin and more), and --via accepts all country codes and airport codes. --any-hub is
the old name for --zone any. --zone gulf uses large hubs in Istanbul and the Gulf for long trips,
for example London to Bangkok. --exclude applies in all zones, after --via.
--allow-dest-country also lets Bermuda use hubs in the country of the destination (for example,
ATH for SKG).

One search at a time: only one search on this computer can send requests to Google. bermuda,
bermuda-gui and bermuda-mcp use the same lock file (search.lock in the cache directory). If a
different search has the lock, bermuda does not wait: it shows that search and stops with exit
code 75. Start the search again when the other search ends. A search that reads only the cache,
and --plan, do not need the lock.

Saved searches: bermuda history shows the searches of the GUI (the Recent list) and the lowest
price of each search. bermuda history --clear removes them.
"""

EXIT_BUSY = 75
"""The exit code if a different search has the search lock (EX_TEMPFAIL: try again later)."""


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


def print_zones(console: Console) -> int:
    """Show the hub zones. Return the exit code."""
    try:
        data = load()
    except ZoneError as exc:
        console.print(f"[red]{escape(str(exc))}[/]")
        return 2
    for zone in data.zones.values():
        default = " (default)" if zone.name == DEFAULT_ZONE else ""
        countries = {cc for _, cc in zone.hubs.values()}
        console.print(
            f"[bold]{escape(zone.name)}[/]{default}: {escape(zone.title)}. {len(zone.hubs)} hubs in "
            f"{len(countries)} countries. Minimum connection: {zone.min_connection} minutes.",
            highlight=False,
        )
        if zone.description:
            console.print(f"  {escape(zone.description)}", highlight=False)
        if len(zone.hubs) <= 30:
            console.print(f"  Hubs: {' '.join(zone.hubs)}", highlight=False)
        if zone.source != "built-in":
            console.print(f"  From the file {escape(zone.source)}", highlight=False)
    path = user_zones_path()
    console.print(f"\nUser zone file: {path} ({'used' if data.user_file else 'not found'})", highlight=False)
    return 0


class ListZones(argparse.Action):
    """Show the hub zones, then stop. As with --version, the other options are not necessary."""

    def __init__(self, option_strings: list[str], dest: str, **kwargs: object) -> None:
        super().__init__(option_strings, dest, nargs=0, default=argparse.SUPPRESS, **kwargs)  # type: ignore[arg-type]

    def __call__(self, parser: argparse.ArgumentParser, *args: object) -> None:
        parser.exit(print_zones(Console()))


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="bermuda",
        description="Find the lowest-price return trip from A to B with a stop at a hub in each direction. "
        "By default, the hub is in the Schengen area. Bermuda examines two separate tickets with 0 to N days at the "
        "hub, and one ticket with a connection.",
        epilog=EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    trip = p.add_argument_group("trip")
    trip.add_argument(
        "--from",
        dest="origin",
        default="LON",
        help="the home airports: airport codes, a metropolitan-area code or a 2-letter country code "
        "(default: LON, the 6 London airports)",
    )
    trip.add_argument(
        "--to",
        dest="dest",
        required=True,
        help="the destination: airport codes, a metropolitan-area code or a 2-letter country code, "
        "for example SKG, SKG,ATH, MIL or GR",
    )
    trip.add_argument(
        "--same-dest-airport",
        action="store_true",
        help="make the return leave from the airport where the outbound trip landed. By default, the return "
        "can leave from a different destination airport (an open-jaw trip)",
    )
    trip.add_argument(
        "--same-home-airport",
        action="store_true",
        help="make the return land at the airport where the outbound trip started. By default, the return "
        "can land at a different home airport",
    )
    trip.add_argument("--depart", required=True, help='the date range to leave home, for example "15-22 Dec"')
    trip.add_argument(
        "--return",
        dest="ret",
        help='the date range to leave the destination, for example "7-15 Jan" (not for a one-way trip)',
    )
    trip.add_argument("--stay", default="0-2", help="the number of days at the hub, for example 0-2 (default: 0-2)")
    trip.add_argument(
        "--nights",
        help="the number of nights at the destination for a round trip, for example 7 or 5-9 (default: no limit)",
    )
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
    hubs.add_argument(
        "--zone",
        default=DEFAULT_ZONE,
        type=str.lower,
        metavar="NAME",
        help=f"the hub zone: the possible hubs and the rules (default: {DEFAULT_ZONE}). "
        "Other zones: non-schengen, any and gulf. To see the zones, use --list-zones",
    )
    hubs.add_argument("--list-zones", action=ListZones, help="show the hub zones, then stop")
    hubs.add_argument("--via", help="use only these hubs: airport codes or country codes, for example MUC,VIE or DE,IT")
    hubs.add_argument("--exclude", default="", help="do not use these hubs: airport codes or country codes")
    hubs.add_argument(
        "--any-hub",
        dest="zone",
        action="store_const",
        const="any",
        help="the old name for --zone any: the Schengen hubs and the selected hubs out of the Schengen area "
        "(IST, BEG, LCA, DUB and more). --via accepts all airports and countries",
    )
    hubs.add_argument(
        "--allow-dest-country",
        action="store_true",
        help="also use hubs in the country of the destination, for example ATH for SKG (not by default)",
    )
    hubs.add_argument(
        "--min-connection",
        type=int,
        default=None,
        metavar="MIN",
        help="the minimum number of minutes between two separate tickets at the hub "
        "(default: the value of the zone, 150 for schengen and 240 for gulf)",
    )
    hubs.add_argument(
        "--max-connection",
        type=int,
        default=None,
        metavar="MIN",
        help="the maximum number of minutes between the two flights of a connection on the same day, for the two "
        "types of trip (default: no limit). It does not apply to connections with nights at the hub",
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
    out.add_argument("--children", type=int, default=0, help="the number of children (2 to 11 years)")
    out.add_argument(
        "--infants-seat", type=int, default=0, help="the number of infants (under 2 years) in their own seat"
    )
    out.add_argument(
        "--infants-lap", type=int, default=0, help="the number of infants (under 2 years) on the lap of an adult"
    )
    out.add_argument(
        "--cabin",
        choices=list(CABINS),
        default="economy",
        help="the cabin class (default: economy). premium is premium economy",
    )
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
        "--plan",
        action="store_true",
        help="show the number of requests and the time for the search, then stop. Bermuda sends no requests to Google",
    )
    net.add_argument(
        "--debug-dir",
        type=Path,
        help="the directory for the Google pages that Bermuda cannot read (default: ~/.cache/bermuda/unreadable)",
    )
    p.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    return p


def _nights_text(nights: tuple[int, int]) -> str:
    lo, hi = nights
    return f"{lo} night{'' if lo == 1 else 's'}" if lo == hi else f"{lo}–{hi} nights"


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
    words = sys.argv[1:] if argv is None else argv
    if words[:1] == ["history"]:  # bermuda history: the saved searches of the GUI.
        from .history import main as history_main

        return history_main(words[1:])
    args = build_parser().parse_args(argv)
    console = Console()
    set_program("bermuda")

    try:
        depart = parse_range(args.depart)
        params = SearchParams(
            depart=depart,
            ret=parse_range(args.ret, today=depart[0]) if args.ret else None,
            origin=args.origin,
            dest=args.dest,
            same_dest_airport=args.same_dest_airport,
            same_home_airport=args.same_home_airport,
            stay=parse_stay(args.stay),
            nights=parse_stay(args.nights, "nights") if args.nights else None,
            via=args.via,
            exclude=args.exclude,
            exclude_airlines=",".join(args.exclude_airline),
            zone=args.zone,
            allow_dest_country=args.allow_dest_country,
            min_connection=args.min_connection,
            max_connection=args.max_connection,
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
            children=args.children,
            infants_in_seat=args.infants_seat,
            infants_on_lap=args.infants_lap,
            cabin=args.cabin,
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
        console.print(
            f"{len(plan.hubs)} hubs in the zone {plan.zone} "
            f"(excluded countries: {', '.join(plan.excluded_countries) or 'none'}):"
        )
        console.print(", ".join(f"{h} {city_name(h)}" for h in plan.hubs))
        return 0

    (dep_first, dep_last), ret_range = params.depart, params.ret
    stay_min, stay_max = params.stay
    dest_countries = sorted({c for c in (country_of(d) for d in plan.dests) if c})
    zone = get_zone(plan.zone)
    dest_allowed = params.allow_dest_country or not zone.no_dest_country
    console.print(
        f"[bold]{'/'.join(plan.origins)} → {'/'.join(plan.dests)}[/] via {len(plan.hubs)} hubs in the zone "
        f"{plan.zone} ({'hubs allowed' if dest_allowed else 'no hubs'} in {', '.join(dest_countries) or '—'})\n"
        f"  out {dep_first:%a %d %b} – {dep_last:%a %d %b %Y}"
        + (f" · back {ret_range[0]:%a %d %b} – {ret_range[1]:%a %d %b %Y}" if ret_range else " · one way")
        + f" · {stay_min}–{stay_max} days at hub"
        + (f" · {_nights_text(params.nights)} at the destination" if params.nights and ret_range else "")
        + (f" · same-day connections of {params.max_connection} min or less" if params.max_connection else "")
        + f" · {passengers_text(params.adults, params.children, params.infants_in_seat, params.infants_on_lap)}"
        + (f", {CABIN_NAMES[params.cabin].lower()}" if params.cabin != "economy" else "")
        + f", {params.currency}"
        + (f" · no {', '.join(airlines)}" if (airlines := airline_tokens(params.exclude_airlines)) else "")
        + (" · with cabin bag" if params.cabin_bag else "")
    )
    for name, airports, same, rule, other in (
        ("home", plan.origins, params.same_home_airport, "lands at the start airport", "land at a different one"),
        ("destination", plan.dests, params.same_dest_airport, "leaves from the arrival airport", "leave from a different one"),
    ):  # fmt: skip
        if len(airports) > 1:
            return_rule = f" · the return {rule if same else 'can ' + other}" if ret_range else ""
            console.print(f"  {len(airports)} {name} airports{return_rule}")
        if note := airport_list_note(name, airports):
            console.print(f"[yellow]warning:[/] {note}")
    out_times, back_times = time_limits(params)
    if limits := [f"{name}: {t}" for name, t in (("out", out_times), ("back", back_times if ret_range else None)) if t]:
        console.print(f"  times {' · '.join(limits)}")
    if text := caution(zone):
        console.print(f"[yellow]caution:[/] {escape(text)}")
    if params.costs is not None:
        console.print(_cost_line(params.costs, params.currency))
    estimate = estimate_search(params, make_backend(params), plan=plan)
    console.print(f"  {estimate.describe()}", style="dim", highlight=False)
    if args.plan:
        if estimate.requests_min != estimate.requests_max:
            console.print(
                "The number of requests depends on the flights that the first queries find. "
                "If Google sends more than 100 results for a query, Bermuda divides it and sends some more requests.",
                highlight=False,
            )
        console.print("Bermuda sent no requests to Google. To do the search, remove --plan.", highlight=False)
        return 0
    # A search that reads only the cache does not need the search lock. run_search takes the lock at the
    # first request to Google. This check only stops the search before the progress bars start.
    if estimate.requests_max and (owner := current_owner()) is not None:
        console.print(f"[red]{escape(str(SearchBusy(owner)))}[/]")
        return EXIT_BUSY

    try:
        with RichReporter(console) as reporter:
            backend = make_backend(params)
            backend.on_wait = reporter.note
            outcome = run_search(params, reporter, backend=backend, plan=plan)
    except (RateLimited, ConsentRequired) as exc:
        console.print(f"[red]{exc}[/]")
        return 3
    except SearchBusy as exc:
        console.print(
            f"[red]{escape(str(exc))}[/] [yellow]The cache keeps the pages that Bermuda received before it stopped.[/]"
        )
        return EXIT_BUSY
    except KeyboardInterrupt:
        console.print(
            "[yellow]The search stopped. The cache keeps the pages that Bermuda received. Do the search again to continue.[/]"
        )
        return 130

    outbound, inbound, currency = outcome.outbound, outcome.inbound, params.currency
    days = (plan.depart_days, plan.return_days if inbound is not None else None)
    print_report(
        console,
        outbound,
        inbound,
        currency,
        args.top,
        all_rows=args.all_rows,
        same=same_airports(params),
        costs=outcome.costs,
        days=days,
        stay=params.stay,
    )
    if outcome.costs is not None:
        console.print(f"\n[bold yellow]Estimated totals:[/] {DISCLAIMER}")

    for warning in outcome.warnings:
        console.print(f"[yellow]warning:[/] {warning}")
    if not outbound:
        console.print("[yellow]Bermuda found no outbound options. Try a wider --stay, --via or date range.[/]")
    if inbound is not None and not inbound:
        console.print("[yellow]Bermuda found no return options. Try a wider --stay, --via or date range.[/]")

    if args.csv:
        write_csv(args.csv, [*outbound, *(inbound or [])], currency, outcome.costs, outcome.params.adults)
        console.print(f"Bermuda wrote the CSV file {args.csv}")
    if args.json:
        write_json(
            args.json, outcome.query_summary(), outbound, inbound or [], currency, same_airports(params), outcome.costs
        )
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
