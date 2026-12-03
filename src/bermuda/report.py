"""Tables for the terminal, and the export to CSV and JSON."""

from __future__ import annotations

import csv
import json
from collections.abc import Callable, Sequence
from datetime import date, timedelta
from pathlib import Path
from typing import Any, TextIO

from rich import box
from rich.console import Console
from rich.table import Table
from rich.text import Text

from .airlines import ticket_link
from .airports import CITY_GROUPS, city_name, place_label
from .combine import Pairing, SameAirports, cheapest_by, date_matrix, distinct, lowest_total
from .costs import CostSettings, Estimate, estimate
from .models import Option, Segment
from .search import day_range

SYMBOLS = {"GBP": "£", "EUR": "€", "USD": "$"}


def money(amount: int, currency: str) -> str:
    symbol = SYMBOLS.get(currency)
    return f"{symbol}{amount:,}" if symbol else f"{amount:,} {currency}"


def value_of(costs: CostSettings | None) -> Callable[[Option], int]:
    """Return the value that ranks the options: the fare, or the estimated total if total cost is on."""
    if costs is None:
        return lambda option: option.price
    return lambda option: estimate(option, costs).total


def short_day(d: date) -> str:
    return d.strftime("%a %d %b")


def hhmm(delta: timedelta) -> str:
    minutes = int(delta.total_seconds() // 60)
    return f"{minutes // 60}h{minutes % 60:02d}"


def route(option: Option) -> str:
    segs = option.segments
    return f"{segs[0].origin}→{option.hub}→{segs[-1].destination}"


def at_hub(option: Option) -> str:
    if option.stay_days == 0:
        text = f"{hhmm(option.connection)} connection"
    else:
        nights = option.stay_days
        place = option.hub_city if option.hub_city in CITY_GROUPS else city_name(option.hub_city)
        text = f"{nights} night{'s' if nights > 1 else ''} in {place}"
    if option.changes_airport:
        text += f"\nchange airport {option.hub.replace('/', '→')}"
    return text


def segment_cell(seg: Segment, price: int | None, currency: str, link: str | None, show_date: bool) -> Text:
    when = f"{short_day(seg.depart.date())} " if show_date else ""
    text = Text(f"{when}{seg.depart:%H:%M}→{seg.arrive:%H:%M}")
    if seg.arrive.date() != seg.depart.date():
        text.append("+1", style="yellow")
    text.append("\n")
    text.append(seg.flight, style=f"link {link}" if link else "")
    text.append(f" {seg.airline}", style="dim")
    if price is not None:
        text.append(f" · {money(price, currency)}")
    return text


def option_cells(option: Option, currency: str) -> tuple[Text, Text]:
    if option.one_ticket:
        leg = option.legs[0]
        first, second = leg.segments
        return (
            segment_cell(first, None, currency, leg.link, show_date=False),
            segment_cell(second, None, currency, leg.link, show_date=second.depart.date() != first.depart.date()),
        )
    a, b = option.legs
    return (
        segment_cell(a.segments[0], a.price, currency, a.link, show_date=False),
        segment_cell(b.segments[0], b.price, currency, b.link, show_date=option.stay_days > 0),
    )


def extra_lines(est: Estimate, option: Option, currency: str) -> list[str]:
    """Return the extra costs of an option, for example ["+£60 bags", "+£45 1 night"]. Only the costs that are not 0."""
    lines = []
    if est.bags or est.no_fee:
        lines.append(
            f"+{money(est.bags, currency)} bags" + (f" (no fee: {', '.join(est.no_fee)})" if est.no_fee else "")
        )
    if est.nights:
        lines.append(f"+{money(est.nights, currency)} {option.stay_days} night{'s' if option.stay_days > 1 else ''}")
    if est.airport_change:
        lines.append(f"+{money(est.airport_change, currency)} airport change")
    if est.time:
        lines.append(f"+{money(est.time, currency)} time ({hhmm(option.duration)})")
    return lines


def total_text(est: Estimate, currency: str) -> str:
    """Return the estimated total. A "?" shows that some bag fees are not known."""
    return money(est.total, currency) + ("?" if est.no_fee else "")


def options_table(
    title: str, options: Sequence[Option], currency: str, top: int, costs: CostSettings | None = None
) -> Table:
    table = Table(title=title, title_justify="left", title_style="bold", show_lines=True, expand=False)
    table.add_column("#", justify="right", style="dim")
    if costs is not None:
        table.add_column("Fare", justify="right")
        table.add_column("Extra costs", style="dim")
        table.add_column("Est. total", justify="right", style="bold green")
    else:
        table.add_column("Total", justify="right", style="bold green")
    table.add_column("Date")
    table.add_column("Route")
    table.add_column("Leg 1")
    table.add_column("At hub")
    table.add_column("Leg 2")
    table.add_column("Ticket")
    for n, option in enumerate(options[:top], 1):
        leg1, leg2 = option_cells(option, currency)
        if costs is not None:
            est = estimate(option, costs)
            amounts = [
                money(option.price, currency),
                "\n".join(extra_lines(est, option, currency)) or "—",
                total_text(est, currency),
            ]
        else:
            amounts = [money(option.price, currency)]
        table.add_row(
            str(n),
            *amounts,
            short_day(option.travel_date),
            route(option),
            leg1,
            at_hub(option),
            leg2,
            "1 ticket" if option.one_ticket else "2 tickets",
        )
    return table


def hub_table(
    outbound: Sequence[Option],
    inbound: Sequence[Option],
    currency: str,
    same: SameAirports | None = None,
    costs: CostSettings | None = None,
) -> Table:
    value = value_of(costs)
    best_out = cheapest_by(outbound, lambda o: o.hub_city)
    best_in = cheapest_by(inbound, lambda o: o.hub_city)
    both = {h: value(best_out[h]) + value(best_in[h]) for h in best_out if h in best_in}
    if same is not None and (same or same.nights is not None):
        # The two lowest values can use different airports, or give a different number of nights at the destination.
        # Pair only the options that obey the rule.
        for h in list(both):
            outs, ins = [o for o in outbound if o.hub_city == h], [i for i in inbound if i.hub_city == h]
            total = lowest_total(outs, ins, same, value)
            if total is None:
                del both[h]
            else:
                both[h] = total
    title = "Lowest estimated total for each hub" if costs is not None else "Lowest price for each hub"
    table = Table(title=title, title_justify="left", title_style="bold")
    table.add_column("Hub")
    table.add_column("Outbound", justify="right")
    table.add_column("Return", justify="right")
    table.add_column("Both", justify="right", style="bold")

    def cell(option: Option | None) -> str:
        if option is None:
            return "—"
        return f"{money(value(option), currency)}  {option.travel_date:%d %b}"

    hubs = sorted(
        set(best_out) | set(best_in), key=lambda h: _hub_sort(best_out.get(h), best_in.get(h), both.get(h), value)
    )
    for hub in hubs:
        o, i = best_out.get(hub), best_in.get(hub)
        table.add_row(place_label(hub), cell(o), cell(i), money(both[hub], currency) if hub in both else "—")
    return table


def _hub_sort(
    o: Option | None, i: Option | None, both: int | None, value: Callable[[Option], int] = Option.price.fget
) -> tuple[int, int]:
    if both is not None:
        return (0, both)
    return (1, value(o or i) if (o or i) else 0)


# --------------------------------------------------------------------------- date grid


def grid_days(
    query: dict[str, Any], outbound: Sequence[Option], inbound: Sequence[Option] | None
) -> tuple[list[date], list[date] | None]:
    """Return the dates of the grid: all dates in the searched ranges. None for the return dates of a one-way trip.

    If the query has no date ranges, use the dates of the options.
    """

    def days(span: Any, options: Sequence[Option]) -> list[date]:
        if span:
            return day_range(date.fromisoformat(span[0]), date.fromisoformat(span[1]))
        return sorted({o.travel_date for o in options})

    one_way = query.get("return") is None if "return" in query else inbound is None
    return days(query.get("depart"), outbound), None if one_way else days(query.get("return"), inbound or [])


def date_grid(
    outbound: Sequence[Option],
    inbound: Sequence[Option] | None,
    out_days: Sequence[date],
    ret_days: Sequence[date] | None,
    same: SameAirports | None = None,
    costs: CostSettings | None = None,
) -> dict[str, Any]:
    """Return the date grid for the JSON file. The grid uses the same options as the table in the terminal.

    Round trip: ``prices[i][j]`` is the lowest total to leave home on ``outbound_dates[i]`` and
    to leave the destination on ``return_dates[j]``. One way: ``prices[i]`` is the lowest value on
    ``outbound_dates[i]``. ``None`` means that there is no option. ``"value"`` tells what the numbers
    are: ``"fare"`` (the Google price), or ``"estimated_total"`` if total cost is on.
    ``"open_jaw"`` is True if one or more round trips in the grid use different airports.
    """
    value = value_of(costs)
    best_out = cheapest_by(outbound, lambda o: o.travel_date)
    by_out = [value(best_out[d]) if d in best_out else None for d in out_days]
    doc: dict[str, Any] = {
        "value": "fare" if costs is None else "estimated_total",
        "outbound_dates": [d.isoformat() for d in out_days],
        "return_dates": None,
        "open_jaw": False,
    }
    if ret_days is None:
        doc.update(prices=by_out, outbound_by_date=by_out, return_by_date=None)
        cells = by_out
    else:
        matrix = date_matrix(outbound, inbound or [], same, value)
        best_in = cheapest_by(inbound or [], lambda o: o.travel_date)
        prices = [
            [value(p.outbound) + value(p.inbound) if (p := matrix.get((a, b))) else None for b in ret_days]
            for a in out_days
        ]
        doc.update(
            return_dates=[d.isoformat() for d in ret_days],
            prices=prices,
            outbound_by_date=by_out,
            return_by_date=[value(best_in[d]) if d in best_in else None for d in ret_days],
            open_jaw=any(p.open_jaw for p in matrix.values()),
        )
        cells = [p for row in prices for p in row]
    doc["lowest"] = min((p for p in cells if p is not None), default=None)
    return doc


def price_bins(prices: Sequence[int], n: int = 5) -> list[int]:
    """Return the lower limits of the price classes 2 to n. Each class has approximately the same number of cells.

    The GUI uses the same rule for the colors of the grid.
    """
    values = sorted(prices)
    limits = {values[k * len(values) // n] for k in range(1, n)} if values else set()
    return sorted(limits - {values[0]}) if values else []


def _grid_title(currency: str, one_way: bool, total_cost: bool = False) -> str:
    what = "one-way trip for each date" if one_way else "round trip for each pair of dates"
    return f"{'Lowest estimated total for a' if total_cost else 'Lowest-price'} {what} ({currency})"


def _grid_caption(
    one_way: bool, stay: tuple[int, int] | None, green: bool, total_cost: bool = False, open_jaw: bool = False
) -> str:
    parts = [
        "Columns: the date to leave home."
        if one_way
        else "Rows: the date to leave home. Columns: the date to leave the destination."
    ]
    if stay is not None:
        parts.append(f"{stay[0]}–{stay[1]} days at the hub.")
    lowest = "lowest estimated total" if total_cost else "lowest price"
    parts.append(
        f"— = no option. * = {lowest}." + (" Green: approximately the lowest 20% of the prices." if green else "")
    )
    if open_jaw:
        parts.append("Some round trips use a different airport for the return.")
    return " ".join(parts)


def _grid_cell(price: int | None, lowest: int, first_limit: int | None) -> Text:
    if price is None:
        return Text("—", style="dim")
    if price == lowest:
        return Text(f"{price:,}*", style="bold green")
    return Text(f"{price:,}", style="green" if first_limit is not None and price < first_limit else "")


def grid_table(
    outbound: Sequence[Option],
    inbound: Sequence[Option] | None,
    out_days: Sequence[date],
    ret_days: Sequence[date] | None,
    same: SameAirports | None = None,
    costs: CostSettings | None = None,
) -> tuple[Table, bool, bool] | None:
    """Return a compact grid of the lowest prices (one row for a one-way trip), True if some cells are green,
    and True if some round trips use a different airport for the return.

    Return None if there is no option.
    """
    doc = date_grid(outbound, inbound, out_days, ret_days, same, costs)
    if doc["lowest"] is None:
        return None
    one_way = ret_days is None
    rows: list[list[int | None]] = [doc["prices"]] if one_way else doc["prices"]
    limits = price_bins([p for row in rows for p in row if p is not None])
    first_limit = limits[0] if limits else None
    table = Table(box=box.SIMPLE_HEAD, padding=0, pad_edge=False)
    table.add_column("\n\n" if one_way else "\n\nOut \\ Back", no_wrap=True)
    month = None
    for d in out_days if one_way else ret_days or ():  # The header shows the month only at the start of each month.
        table.add_column(f"{d:%b}\n{d:%a}\n{d.day}" if d.month != month else f"\n{d:%a}\n{d.day}", justify="right")
        month = d.month
    labels = ["Price"] if one_way else [d.strftime("%a %d %b") for d in out_days]
    for label, row in zip(labels, rows, strict=True):
        table.add_row(label, *(_grid_cell(p, doc["lowest"], first_limit) for p in row))
    return table, first_limit is not None, doc["open_jaw"]


def best_pairs_text(
    outbound: Sequence[Option],
    inbound: Sequence[Option],
    currency: str,
    n: int = 5,
    same: SameAirports | None = None,
    costs: CostSettings | None = None,
) -> list[str]:
    """Return the pairs of dates with the lowest prices, one line for each pair. Bermuda shows them if the grid is too wide."""
    value = value_of(costs)

    def total(p: Pairing) -> int:
        return value(p.outbound) + value(p.inbound)

    pairs = sorted(date_matrix(outbound, inbound, same, value).items(), key=lambda kv: (total(kv[1]), kv[0]))[:n]
    return [f"  {money(total(p), currency):>8}  out {short_day(a)} · back {short_day(b)}" for (a, b), p in pairs]


def best_pairing(
    outbound: Sequence[Option],
    inbound: Sequence[Option],
    same: SameAirports | None = None,
    costs: CostSettings | None = None,
) -> Pairing | None:
    """Return the round trip with the lowest price, or with the lowest estimated total if total cost is on.

    The options must be in order of the same value (the fare, or the estimated total).
    """
    value = value_of(costs)
    matrix = date_matrix(outbound, inbound, same, value)
    return min(matrix.values(), key=lambda p: value(p.outbound) + value(p.inbound)) if matrix else None


def different_airports(pairing: Pairing) -> list[str]:
    """Return one sentence for each end of the round trip where the two airports are different."""
    a = pairing.airports
    notes = []
    if a["land_at"] != a["return_from"]:
        notes.append(f"you land at {a['land_at']}, and the return leaves from {a['return_from']}")
    if a["leave_home"] != a["land_back_at"]:
        notes.append(f"you leave from {a['leave_home']}, and the return lands at {a['land_back_at']}")
    return notes


def describe_option(option: Option, currency: str, costs: CostSettings | None = None) -> str:
    parts = []
    for leg in option.legs:
        for seg in leg.segments:
            parts.append(
                f"{short_day(seg.depart.date())} {seg.origin} {seg.depart:%H:%M} → {seg.destination} "
                f"{seg.arrive:%H:%M} ({seg.flight})"
            )
    stay = at_hub(option).replace("\n", ", ")
    tickets = "one ticket" if option.one_ticket else "two tickets"
    amount = money(option.price, currency)
    if costs is not None:
        est = estimate(option, costs)
        amount = (
            f"{total_text(est, currency)} est. (fare {amount}"
            + "".join(f", {line}" for line in extra_lines(est, option, currency))
            + ")"
        )
    return f"{amount}: " + f"  ⟶  [{stay}]  ".join(parts) + f"  · {tickets}"


def _listing_title(name: str, shown: Sequence[Option], total: int, top: int, collapsed: bool, costs=None) -> str:
    measure = "estimated total" if costs is not None else "price"
    title = f"{name}: the {min(top, len(shown))} options with the lowest {measure}, of {total}"
    if collapsed and len(shown) < total:
        title += " (one row for each date, hub, stay and ticket type. Use --all-rows to show all flight times.)"
    return title


def print_grid(
    console: Console,
    outbound: Sequence[Option],
    inbound: Sequence[Option] | None,
    currency: str,
    days: tuple[Sequence[date], Sequence[date] | None],
    stay: tuple[int, int] | None = None,
    same: SameAirports | None = None,
    costs: CostSettings | None = None,
) -> None:
    """Show the date grid if it fits in the terminal. If not, show the dates with the lowest prices."""
    grid = grid_table(outbound, inbound, days[0], days[1], same, costs)
    if grid is None:
        return
    table, green, open_jaw = grid
    one_way = days[1] is None
    console.print()
    console.print(f"[bold]{_grid_title(currency, one_way, costs is not None)}[/]")
    # Measure without the limit of the terminal width. Thus a wide grid does not fit, and Bermuda does not cut it.
    if console.measure(table, options=console.options.update_width(10_000)).maximum <= console.width:
        console.print(table)
        console.print(_grid_caption(one_way, stay, green, costs is not None, open_jaw), style="dim", highlight=False)
        return
    console.print(
        f"[dim]The grid has {len(days[0] if one_way else days[1] or ())} columns. It is too wide for this terminal "
        f"({console.width} characters). Use a wider terminal, or use --json to get the full grid.[/]",
        highlight=False,
    )
    value = value_of(costs)
    if inbound is None:
        best = sorted(cheapest_by(outbound, lambda o: o.travel_date).values(), key=lambda o: (value(o), o.travel_date))
        lines = [f"  {money(value(o), currency):>8}  {short_day(o.travel_date)}" for o in best[:5]]
    else:
        lines = best_pairs_text(outbound, inbound, currency, same=same, costs=costs)
    console.print("The dates with the lowest prices:\n" + "\n".join(lines), highlight=False)


def print_report(
    console: Console,
    outbound: Sequence[Option] | None,
    inbound: Sequence[Option] | None,
    currency: str,
    top: int,
    all_rows: bool = False,
    same: SameAirports | None = None,
    costs: CostSettings | None = None,
    days: tuple[Sequence[date], Sequence[date] | None] | None = None,
    stay: tuple[int, int] | None = None,
) -> None:
    """Show the tables. ``days`` gives the searched dates for the date grid. Without it, the grid uses the dates of the options.

    With ``costs`` (total cost is on), the options must be in order of the estimated total.
    """
    for name, options in (("Outbound", outbound), ("Return", inbound)):
        if options is None:
            continue
        shown = list(options) if all_rows else distinct(options)
        title = _listing_title(name, shown, len(options), top, not all_rows, costs)
        console.print()
        console.print(options_table(title, shown, currency, top, costs))
    if outbound and inbound is None:
        print_grid(console, outbound, None, currency, days or grid_days({}, outbound, None), stay, costs=costs)
    if outbound and inbound:
        console.print()
        console.print(hub_table(outbound, inbound, currency, same, costs))
        print_grid(console, outbound, inbound, currency, days or grid_days({}, outbound, inbound), stay, same, costs)
        best = best_pairing(outbound, inbound, same, costs)
        if best and costs is not None:
            out, back = estimate(best.outbound, costs), estimate(best.inbound, costs)
            total = money(out.total + back.total, currency) + ("?" if out.no_fee or back.no_fee else "")
            console.print()
            console.print(
                f"[bold]Lowest estimated total for a round trip: [green]{total}[/green][/bold] "
                f"(fare {money(best.price, currency)} + extra costs {money(out.extras + back.extras, currency)})"
            )
            console.print(f"  Out:  {describe_option(best.outbound, currency, costs)}")
            console.print(f"  Back: {describe_option(best.inbound, currency, costs)}")
            for note in different_airports(best):
                console.print(f"  [yellow]Different airports:[/] {note}.")
        elif best:
            console.print()
            console.print(f"[bold]Lowest-price round trip: [green]{money(best.price, currency)}[/green][/bold]")
            console.print(f"  Out:  {describe_option(best.outbound, currency)}")
            console.print(f"  Back: {describe_option(best.inbound, currency)}")
            for note in different_airports(best):
                console.print(f"  [yellow]Different airports:[/] {note}.")


# --------------------------------------------------------------------------- export

CSV_FIELDS = [
    "direction", "total", "currency", "travel_date", "tickets", "hub", "stay_days", "connection",
    "from", "to",
    "leg1_flights", "leg1_from", "leg1_depart", "leg1_to", "leg1_arrive", "leg1_airline", "leg1_price", "leg1_link",
    "leg1_airline_link",
    "leg2_flights", "leg2_from", "leg2_depart", "leg2_to", "leg2_arrive", "leg2_airline", "leg2_price", "leg2_link",
    "leg2_airline_link",
]  # fmt: skip
"""The CSV columns. ``legN_link`` is the Google Flights search. ``legN_airline_link`` is the website of the airline
that sells the ticket: its search for the route and date, or its booking page. It is empty if Bermuda does not know
the airline. With one ticket, the two flights have the same links."""

# Only with total cost. The column "total" stays the Google fare.
COST_FIELDS = ["bags_cost", "nights_cost", "airport_change_cost", "time_cost", "estimated_total", "no_bag_fee"]


def _cost_columns(option: Option, costs: CostSettings) -> dict[str, Any]:
    est = estimate(option, costs)
    return {
        "bags_cost": est.bags,
        "nights_cost": est.nights,
        "airport_change_cost": est.airport_change,
        "time_cost": est.time,
        "estimated_total": est.total,
        "no_bag_fee": " ".join(est.no_fee),
    }


def _csv_row(option: Option, currency: str, adults: int = 1) -> dict[str, Any]:
    row: dict[str, Any] = {
        "direction": option.direction,
        "total": option.price,
        "currency": currency,
        "travel_date": option.travel_date.isoformat(),
        "tickets": len(option.legs),
        "hub": option.hub,
        "stay_days": option.stay_days,
        "connection": hhmm(option.connection),
        "from": option.start,
        "to": option.end,
    }
    for n, seg in enumerate(option.segments[:2], 1):
        leg = option.legs[0] if option.one_ticket else option.legs[n - 1]
        airline = ticket_link(leg, adults)
        row.update({
            f"leg{n}_flights": seg.flight,
            f"leg{n}_from": seg.origin,
            f"leg{n}_depart": seg.depart.isoformat(timespec="minutes"),
            f"leg{n}_to": seg.destination,
            f"leg{n}_arrive": seg.arrive.isoformat(timespec="minutes"),
            f"leg{n}_airline": seg.airline,
            f"leg{n}_price": "" if option.one_ticket else leg.price,
            f"leg{n}_link": leg.link,
            f"leg{n}_airline_link": airline.url if airline else "",
        })  # fmt: skip
    return row


def write_csv(
    dest: Path | TextIO,
    options: Sequence[Option],
    currency: str,
    costs: CostSettings | None = None,
    adults: int = 1,
) -> None:
    """Write each option as one CSV row, to a path or to an open text stream.

    With ``costs`` (total cost is on), the file has the columns of COST_FIELDS at the end.
    ``adults`` goes into the airline links.
    """
    if isinstance(dest, Path):
        with dest.open("w", newline="") as fh:
            write_csv(fh, options, currency, costs, adults)
        return
    writer = csv.DictWriter(dest, fieldnames=CSV_FIELDS + (COST_FIELDS if costs is not None else []))
    writer.writeheader()
    for option in options:
        row = _csv_row(option, currency, adults)
        if costs is not None:
            row.update(_cost_columns(option, costs))
        writer.writerow(row)


def _adults(query: dict[str, Any]) -> int:
    """Return the number of adults of the search, for the airline links. 1 if the query does not give it."""
    return int(query.get("adults") or 1)


def json_document(
    query: dict[str, Any],
    outbound: Sequence[Option],
    inbound: Sequence[Option],
    currency: str,
    same: SameAirports | None = None,
    costs: CostSettings | None = None,
) -> dict[str, Any]:
    """Return the JSON document. Each leg of an option has the link to the airline that sells it ("airline_link")."""
    if costs is not None:
        return _json_with_costs(query, outbound, inbound, currency, costs, same)
    adults = _adults(query)
    best = best_pairing(outbound, inbound, same)
    return {
        "query": query,
        "cheapest_round_trip": (
            {
                "total": best.price,
                "airports": best.airports,
                "open_jaw": best.open_jaw,
                "nights": best.nights,
                "outbound": best.outbound.to_dict(currency, adults),
                "return": best.inbound.to_dict(currency, adults),
            }
            if best
            else None
        ),
        "date_grid": date_grid(outbound, inbound, *grid_days(query, outbound, inbound), same),
        "outbound": [o.to_dict(currency, adults) for o in outbound],
        "return": [o.to_dict(currency, adults) for o in inbound],
    }


def _json_with_costs(
    query: dict[str, Any],
    outbound: Sequence[Option],
    inbound: Sequence[Option],
    currency: str,
    costs: CostSettings,
    same: SameAirports | None = None,
) -> dict[str, Any]:
    """Return the JSON document with an "estimate" for each option. The options are in order of the estimated total.

    "cheapest_round_trip" stays the round trip with the lowest fare.
    """
    adults = _adults(query)
    cheapest = best_pairing(sorted(outbound, key=Option.sort_key), sorted(inbound, key=Option.sort_key), same)
    best = best_pairing(outbound, inbound, same, costs)

    def option(o: Option) -> dict[str, Any]:
        return {**o.to_dict(currency, adults), "estimate": estimate(o, costs).to_dict()}

    estimated = None
    if best:
        out, back = estimate(best.outbound, costs), estimate(best.inbound, costs)
        estimated = {
            "estimated_total": out.total + back.total,
            "fare": best.price,
            "airports": best.airports,
            "open_jaw": best.open_jaw,
            "nights": best.nights,
            "outbound": option(best.outbound),
            "return": option(best.inbound),
        }
    return {
        "query": query,
        "cheapest_round_trip": (
            {
                "total": cheapest.price,
                "airports": cheapest.airports,
                "open_jaw": cheapest.open_jaw,
                "nights": cheapest.nights,
                "outbound": cheapest.outbound.to_dict(currency, adults),
                "return": cheapest.inbound.to_dict(currency, adults),
            }
            if cheapest
            else None
        ),
        "lowest_estimated_round_trip": estimated,
        "date_grid": date_grid(outbound, inbound, *grid_days(query, outbound, inbound), same, costs),
        "outbound": [option(o) for o in outbound],
        "return": [option(o) for o in inbound],
    }


def write_json(
    path: Path,
    query: dict[str, Any],
    outbound: Sequence[Option],
    inbound: Sequence[Option],
    currency: str,
    same: SameAirports | None = None,
    costs: CostSettings | None = None,
) -> None:
    path.write_text(json.dumps(json_document(query, outbound, inbound, currency, same, costs), indent=2))
