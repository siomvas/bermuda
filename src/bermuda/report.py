"""Tables for the terminal, and the export to CSV and JSON."""

from __future__ import annotations

import csv
import json
from collections.abc import Sequence
from datetime import date, timedelta
from pathlib import Path
from typing import Any, TextIO

from rich.console import Console
from rich.table import Table
from rich.text import Text

from .airports import CITY_GROUPS, city_name, place_label
from .combine import Pairing, cheapest_by, date_matrix, distinct, lowest_total
from .models import Option, Segment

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


def hub_table(
    outbound: Sequence[Option], inbound: Sequence[Option], currency: str, same_airport: bool = False
) -> Table:
    best_out = cheapest_by(outbound, lambda o: o.hub_city)
    best_in = cheapest_by(inbound, lambda o: o.hub_city)
    both = {h: best_out[h].price + best_in[h].price for h in best_out if h in best_in}
    if same_airport:  # The two lowest prices can use different airports. Pair only the options with the same airports.
        for h in list(both):
            outs, ins = [o for o in outbound if o.hub_city == h], [i for i in inbound if i.hub_city == h]
            total = lowest_total(outs, ins, same_airport=True)
            if total is None:
                del both[h]
            else:
                both[h] = total
    table = Table(title="Lowest price for each hub", title_justify="left", title_style="bold")
    table.add_column("Hub")
    table.add_column("Outbound", justify="right")
    table.add_column("Return", justify="right")
    table.add_column("Both", justify="right", style="bold")

    def cell(option: Option | None) -> str:
        if option is None:
            return "—"
        return f"{money(option.price, currency)}  {option.travel_date:%d %b}"

    hubs = sorted(set(best_out) | set(best_in), key=lambda h: _hub_sort(best_out.get(h), best_in.get(h), both.get(h)))
    for hub in hubs:
        o, i = best_out.get(hub), best_in.get(hub)
        table.add_row(place_label(hub), cell(o), cell(i), money(both[hub], currency) if hub in both else "—")
    return table


def _hub_sort(o: Option | None, i: Option | None, both: int | None) -> tuple[int, int]:
    if both is not None:
        return (0, both)
    return (1, (o or i).price if (o or i) else 0)


def matrix_table(
    outbound: Sequence[Option], inbound: Sequence[Option], currency: str, same_airport: bool = False
) -> Table | None:
    matrix = date_matrix(outbound, inbound, same_airport)
    if not matrix:
        return None
    out_days = sorted({k[0] for k in matrix})
    in_days = sorted({k[1] for k in matrix})
    cheapest = min(p.price for p in matrix.values())
    # With more than one destination airport, each cell also shows the airports at the destination.
    many = len({o.end for o in outbound} | {i.start for i in inbound}) > 1
    caption = f"rows: outbound departure · columns: departure from {_end_label(inbound)}"
    if many:
        caption += "\nunder each price: the arrival airport, and in yellow a different return airport"
    table = Table(
        title="Lowest-price round trip for each pair of dates",
        caption=caption,
        title_justify="left",
        caption_justify="left",
        title_style="bold",
    )
    table.add_column("Out \\ Back")
    for d in in_days:
        table.add_column(d.strftime("%a\n%d %b"), justify="right")
    for d_out in out_days:
        row = [d_out.strftime("%a %d %b")]
        for d_in in in_days:
            pairing = matrix.get((d_out, d_in))
            if pairing is None:
                row.append("—")
            else:
                text = f"[bold green]{pairing.price}[/]" if pairing.price == cheapest else str(pairing.price)
                if many:
                    o, i = pairing.outbound, pairing.inbound
                    text += f"\n[dim]{o.end}[/]" + (f"/[yellow]{i.start}[/]" if i.start != o.end else "")
                row.append(text)
        table.add_row(*row)
    return table


def _end_label(inbound: Sequence[Option]) -> str:
    starts = {o.start for o in inbound}
    if len(starts) > 1:
        return "the destination airports"
    return inbound[0].segments[0].origin if inbound else "destination"


def best_pairing(outbound: Sequence[Option], inbound: Sequence[Option], same_airport: bool = False) -> Pairing | None:
    matrix = date_matrix(outbound, inbound, same_airport)
    return min(matrix.values(), key=lambda p: p.price) if matrix else None


def different_airports(pairing: Pairing) -> list[str]:
    """Return one sentence for each end of the round trip where the two airports are different."""
    a = pairing.airports
    notes = []
    if a["land_at"] != a["return_from"]:
        notes.append(f"you land at {a['land_at']}, and the return leaves from {a['return_from']}")
    if a["leave_home"] != a["land_back_at"]:
        notes.append(f"you leave from {a['leave_home']}, and the return lands at {a['land_back_at']}")
    return notes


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


def print_report(
    console: Console,
    outbound: Sequence[Option] | None,
    inbound: Sequence[Option] | None,
    currency: str,
    top: int,
    all_rows: bool = False,
    same_airport: bool = False,
) -> None:
    for name, options in (("Outbound", outbound), ("Return", inbound)):
        if options is None:
            continue
        shown = list(options) if all_rows else distinct(options)
        console.print()
        console.print(options_table(_listing_title(name, shown, len(options), top, not all_rows), shown, currency, top))
    if outbound and inbound:
        console.print()
        console.print(hub_table(outbound, inbound, currency, same_airport))
        matrix = matrix_table(outbound, inbound, currency, same_airport)
        if matrix is not None:
            console.print()
            console.print(matrix)
        best = best_pairing(outbound, inbound, same_airport)
        if best:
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
        "from": option.start,
        "to": option.end,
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
    query: dict[str, Any],
    outbound: Sequence[Option],
    inbound: Sequence[Option],
    currency: str,
    same_airport: bool = False,
) -> dict[str, Any]:
    best = best_pairing(outbound, inbound, same_airport)
    return {
        "query": query,
        "cheapest_round_trip": (
            {
                "total": best.price,
                "airports": best.airports,
                "open_jaw": best.open_jaw,
                "outbound": best.outbound.to_dict(currency),
                "return": best.inbound.to_dict(currency),
            }
            if best
            else None
        ),
        "outbound": [o.to_dict(currency) for o in outbound],
        "return": [o.to_dict(currency) for o in inbound],
    }


def write_json(
    path: Path,
    query: dict[str, Any],
    outbound: Sequence[Option],
    inbound: Sequence[Option],
    currency: str,
    same_airport: bool = False,
) -> None:
    path.write_text(json.dumps(json_document(query, outbound, inbound, currency, same_airport), indent=2))
