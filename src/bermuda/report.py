"""Tables for the terminal, and the export to CSV and JSON."""

from __future__ import annotations

import csv
import json
from collections.abc import Sequence
from datetime import date, timedelta
from pathlib import Path
from typing import Any, TextIO

from rich import box
from rich.console import Console
from rich.table import Table
from rich.text import Text

from .airports import CITY_GROUPS, city_name, place_label
from .combine import Pairing, cheapest_by, date_matrix, distinct
from .models import Option, Segment
from .search import day_range

SYMBOLS = {"GBP": "£", "EUR": "€", "USD": "$"}


def money(amount: int, currency: str) -> str:
    symbol = SYMBOLS.get(currency)
    return f"{symbol}{amount:,}" if symbol else f"{amount:,} {currency}"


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


def options_table(title: str, options: Sequence[Option], currency: str, top: int) -> Table:
    table = Table(title=title, title_justify="left", title_style="bold", show_lines=True, expand=False)
    table.add_column("#", justify="right", style="dim")
    table.add_column("Total", justify="right", style="bold green")
    table.add_column("Date")
    table.add_column("Route")
    table.add_column("Leg 1")
    table.add_column("At hub")
    table.add_column("Leg 2")
    table.add_column("Ticket")
    for n, option in enumerate(options[:top], 1):
        leg1, leg2 = option_cells(option, currency)
        table.add_row(
            str(n),
            money(option.price, currency),
            short_day(option.travel_date),
            route(option),
            leg1,
            at_hub(option),
            leg2,
            "1 ticket" if option.one_ticket else "2 tickets",
        )
    return table


def hub_table(outbound: Sequence[Option], inbound: Sequence[Option], currency: str) -> Table:
    best_out = cheapest_by(outbound, lambda o: o.hub_city)
    best_in = cheapest_by(inbound, lambda o: o.hub_city)
    table = Table(title="Lowest price for each hub", title_justify="left", title_style="bold")
    table.add_column("Hub")
    table.add_column("Outbound", justify="right")
    table.add_column("Return", justify="right")
    table.add_column("Both", justify="right", style="bold")

    def cell(option: Option | None) -> str:
        if option is None:
            return "—"
        return f"{money(option.price, currency)}  {option.travel_date:%d %b}"

    hubs = sorted(set(best_out) | set(best_in), key=lambda h: _hub_sort(best_out.get(h), best_in.get(h)))
    for hub in hubs:
        o, i = best_out.get(hub), best_in.get(hub)
        both = money(o.price + i.price, currency) if o and i else "—"
        table.add_row(place_label(hub), cell(o), cell(i), both)
    return table


def _hub_sort(o: Option | None, i: Option | None) -> tuple[int, int]:
    if o and i:
        return (0, o.price + i.price)
    return (1, (o or i).price if (o or i) else 0)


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
) -> dict[str, Any]:
    """Return the date grid for the JSON file. The grid uses the same options as the table in the terminal.

    Round trip: ``prices[i][j]`` is the lowest total price to leave home on ``outbound_dates[i]`` and
    to leave the destination on ``return_dates[j]``. One way: ``prices[i]`` is the lowest price on
    ``outbound_dates[i]``. ``None`` means that there is no option.
    """
    best_out = cheapest_by(outbound, lambda o: o.travel_date)
    by_out = [best_out[d].price if d in best_out else None for d in out_days]
    doc: dict[str, Any] = {"outbound_dates": [d.isoformat() for d in out_days], "return_dates": None}
    if ret_days is None:
        doc.update(prices=by_out, outbound_by_date=by_out, return_by_date=None)
        cells = by_out
    else:
        matrix = date_matrix(outbound, inbound or [])
        best_in = cheapest_by(inbound or [], lambda o: o.travel_date)
        prices = [[p.price if (p := matrix.get((a, b))) else None for b in ret_days] for a in out_days]
        doc.update(
            return_dates=[d.isoformat() for d in ret_days],
            prices=prices,
            outbound_by_date=by_out,
            return_by_date=[best_in[d].price if d in best_in else None for d in ret_days],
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


def _grid_title(currency: str, one_way: bool) -> str:
    what = "one-way trip for each date" if one_way else "round trip for each pair of dates"
    return f"Lowest-price {what} ({currency})"


def _grid_caption(one_way: bool, stay: tuple[int, int] | None, green: bool) -> str:
    parts = [
        "Columns: the date to leave home."
        if one_way
        else "Rows: the date to leave home. Columns: the date to leave the destination."
    ]
    if stay is not None:
        parts.append(f"{stay[0]}–{stay[1]} days at the hub.")
    parts.append(
        "— = no option. * = lowest price." + (" Green: approximately the lowest 20% of the prices." if green else "")
    )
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
) -> tuple[Table, bool] | None:
    """Return a compact grid of the lowest prices (one row for a one-way trip), and True if some cells are green.

    Return None if there is no option.
    """
    doc = date_grid(outbound, inbound, out_days, ret_days)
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
    return table, first_limit is not None


def best_pairs_text(outbound: Sequence[Option], inbound: Sequence[Option], currency: str, n: int = 5) -> list[str]:
    """Return the pairs of dates with the lowest prices, one line for each pair. Bermuda shows them if the grid is too wide."""
    pairs = sorted(date_matrix(outbound, inbound).items(), key=lambda kv: (kv[1].price, kv[0]))[:n]
    return [f"  {money(p.price, currency):>8}  out {short_day(a)} · back {short_day(b)}" for (a, b), p in pairs]


def best_pairing(outbound: Sequence[Option], inbound: Sequence[Option]) -> Pairing | None:
    matrix = date_matrix(outbound, inbound)
    return min(matrix.values(), key=lambda p: p.price) if matrix else None


def describe_option(option: Option, currency: str) -> str:
    parts = []
    for leg in option.legs:
        for seg in leg.segments:
            parts.append(
                f"{short_day(seg.depart.date())} {seg.origin} {seg.depart:%H:%M} → {seg.destination} "
                f"{seg.arrive:%H:%M} ({seg.flight})"
            )
    stay = at_hub(option).replace("\n", ", ")
    tickets = "one ticket" if option.one_ticket else "two tickets"
    return f"{money(option.price, currency)}: " + f"  ⟶  [{stay}]  ".join(parts) + f"  · {tickets}"


def _listing_title(name: str, shown: Sequence[Option], total: int, top: int, collapsed: bool) -> str:
    title = f"{name}: the {min(top, len(shown))} options with the lowest price, of {total}"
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
) -> None:
    """Show the date grid if it fits in the terminal. If not, show the dates with the lowest prices."""
    grid = grid_table(outbound, inbound, days[0], days[1])
    if grid is None:
        return
    table, green = grid
    one_way = days[1] is None
    console.print()
    console.print(f"[bold]{_grid_title(currency, one_way)}[/]")
    # Measure without the limit of the terminal width. Thus a wide grid does not fit, and Bermuda does not cut it.
    if console.measure(table, options=console.options.update_width(10_000)).maximum <= console.width:
        console.print(table)
        console.print(_grid_caption(one_way, stay, green), style="dim", highlight=False)
        return
    console.print(
        f"[dim]The grid has {len(days[0] if one_way else days[1] or ())} columns. It is too wide for this terminal "
        f"({console.width} characters). Use a wider terminal, or use --json to get the full grid.[/]",
        highlight=False,
    )
    if inbound is None:
        best = sorted(cheapest_by(outbound, lambda o: o.travel_date).values(), key=lambda o: (o.price, o.travel_date))
        lines = [f"  {money(o.price, currency):>8}  {short_day(o.travel_date)}" for o in best[:5]]
    else:
        lines = best_pairs_text(outbound, inbound, currency)
    console.print("The dates with the lowest prices:\n" + "\n".join(lines), highlight=False)


def print_report(
    console: Console,
    outbound: Sequence[Option] | None,
    inbound: Sequence[Option] | None,
    currency: str,
    top: int,
    all_rows: bool = False,
    days: tuple[Sequence[date], Sequence[date] | None] | None = None,
    stay: tuple[int, int] | None = None,
) -> None:
    """Show the tables. ``days`` gives the searched dates for the date grid. Without it, the grid uses the dates of the options."""
    for name, options in (("Outbound", outbound), ("Return", inbound)):
        if options is None:
            continue
        shown = list(options) if all_rows else distinct(options)
        console.print()
        console.print(options_table(_listing_title(name, shown, len(options), top, not all_rows), shown, currency, top))
    if outbound and inbound is None:
        print_grid(console, outbound, None, currency, days or grid_days({}, outbound, None), stay)
    if outbound and inbound:
        console.print()
        console.print(hub_table(outbound, inbound, currency))
        print_grid(console, outbound, inbound, currency, days or grid_days({}, outbound, inbound), stay)
        best = best_pairing(outbound, inbound)
        if best:
            console.print()
            console.print(f"[bold]Lowest-price round trip: [green]{money(best.price, currency)}[/green][/bold]")
            console.print(f"  Out:  {describe_option(best.outbound, currency)}")
            console.print(f"  Back: {describe_option(best.inbound, currency)}")


# --------------------------------------------------------------------------- export

CSV_FIELDS = [
    "direction", "total", "currency", "travel_date", "tickets", "hub", "stay_days", "connection",
    "leg1_flights", "leg1_from", "leg1_depart", "leg1_to", "leg1_arrive", "leg1_airline", "leg1_price", "leg1_link",
    "leg2_flights", "leg2_from", "leg2_depart", "leg2_to", "leg2_arrive", "leg2_airline", "leg2_price", "leg2_link",
]  # fmt: skip


def _csv_row(option: Option, currency: str) -> dict[str, Any]:
    row: dict[str, Any] = {
        "direction": option.direction,
        "total": option.price,
        "currency": currency,
        "travel_date": option.travel_date.isoformat(),
        "tickets": len(option.legs),
        "hub": option.hub,
        "stay_days": option.stay_days,
        "connection": hhmm(option.connection),
    }
    for n, seg in enumerate(option.segments[:2], 1):
        leg = option.legs[0] if option.one_ticket else option.legs[n - 1]
        row.update({
            f"leg{n}_flights": seg.flight,
            f"leg{n}_from": seg.origin,
            f"leg{n}_depart": seg.depart.isoformat(timespec="minutes"),
            f"leg{n}_to": seg.destination,
            f"leg{n}_arrive": seg.arrive.isoformat(timespec="minutes"),
            f"leg{n}_airline": seg.airline,
            f"leg{n}_price": "" if option.one_ticket else leg.price,
            f"leg{n}_link": leg.link,
        })  # fmt: skip
    return row


def write_csv(dest: Path | TextIO, options: Sequence[Option], currency: str) -> None:
    """Write each option as one CSV row, to a path or to an open text stream."""
    if isinstance(dest, Path):
        with dest.open("w", newline="") as fh:
            write_csv(fh, options, currency)
        return
    writer = csv.DictWriter(dest, fieldnames=CSV_FIELDS)
    writer.writeheader()
    for option in options:
        writer.writerow(_csv_row(option, currency))


def json_document(
    query: dict[str, Any], outbound: Sequence[Option], inbound: Sequence[Option], currency: str
) -> dict[str, Any]:
    best = best_pairing(outbound, inbound)
    return {
        "query": query,
        "cheapest_round_trip": (
            {"total": best.price, "outbound": best.outbound.to_dict(currency), "return": best.inbound.to_dict(currency)}
            if best
            else None
        ),
        "date_grid": date_grid(outbound, inbound, *grid_days(query, outbound, inbound)),
        "outbound": [o.to_dict(currency) for o in outbound],
        "return": [o.to_dict(currency) for o in inbound],
    }


def write_json(
    path: Path, query: dict[str, Any], outbound: Sequence[Option], inbound: Sequence[Option], currency: str
) -> None:
    path.write_text(json.dumps(json_document(query, outbound, inbound, currency), indent=2))
