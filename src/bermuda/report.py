"""Tables for the terminal, and the export to CSV and JSON."""

from __future__ import annotations

import csv
import json
from collections.abc import Callable, Sequence
from datetime import date, timedelta
from pathlib import Path
from typing import Any, TextIO

from rich.console import Console
from rich.table import Table
from rich.text import Text

from .airports import CITY_GROUPS, city_name, place_label
from .combine import Pairing, SameAirports, cheapest_by, date_matrix, distinct, lowest_total
from .costs import CostSettings, Estimate, estimate
from .models import Option, Segment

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
    if same:  # The two lowest values can use different airports. Pair only the options that obey the rule.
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


def matrix_table(
    outbound: Sequence[Option],
    inbound: Sequence[Option],
    currency: str,
    same: SameAirports | None = None,
    costs: CostSettings | None = None,
) -> Table | None:
    value = value_of(costs)
    matrix = date_matrix(outbound, inbound, same, value)
    if not matrix:
        return None
    out_days = sorted({k[0] for k in matrix})
    in_days = sorted({k[1] for k in matrix})
    cheapest = min(value(p.outbound) + value(p.inbound) for p in matrix.values())
    # With more than one destination airport, each cell also shows the airports at the destination.
    many = len({o.end for o in outbound} | {i.start for i in inbound}) > 1
    caption = f"rows: outbound departure · columns: departure from {_end_label(inbound)}"
    if many:
        caption += "\nunder each price: the arrival airport, and in yellow a different return airport"
    table = Table(
        title=(
            "Lowest estimated total for a round trip, for each pair of dates"
            if costs is not None
            else "Lowest-price round trip for each pair of dates"
        ),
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
                continue
            amount = value(pairing.outbound) + value(pairing.inbound)
            text = f"[bold green]{amount}[/]" if amount == cheapest else str(amount)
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


def print_report(
    console: Console,
    outbound: Sequence[Option] | None,
    inbound: Sequence[Option] | None,
    currency: str,
    top: int,
    all_rows: bool = False,
    same: SameAirports | None = None,
    costs: CostSettings | None = None,
) -> None:
    """Print the tables. With ``costs`` (total cost is on), the options must be in order of the estimated total."""
    for name, options in (("Outbound", outbound), ("Return", inbound)):
        if options is None:
            continue
        shown = list(options) if all_rows else distinct(options)
        title = _listing_title(name, shown, len(options), top, not all_rows, costs)
        console.print()
        console.print(options_table(title, shown, currency, top, costs))
    if outbound and inbound:
        console.print()
        console.print(hub_table(outbound, inbound, currency, same, costs))
        matrix = matrix_table(outbound, inbound, currency, same, costs)
        if matrix is not None:
            console.print()
            console.print(matrix)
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
    "leg2_flights", "leg2_from", "leg2_depart", "leg2_to", "leg2_arrive", "leg2_airline", "leg2_price", "leg2_link",
]  # fmt: skip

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


def write_csv(dest: Path | TextIO, options: Sequence[Option], currency: str, costs: CostSettings | None = None) -> None:
    """Write each option as one CSV row, to a path or to an open text stream.

    With ``costs`` (total cost is on), the file has the columns of COST_FIELDS at the end.
    """
    if isinstance(dest, Path):
        with dest.open("w", newline="") as fh:
            write_csv(fh, options, currency, costs)
        return
    writer = csv.DictWriter(dest, fieldnames=CSV_FIELDS + (COST_FIELDS if costs is not None else []))
    writer.writeheader()
    for option in options:
        row = _csv_row(option, currency)
        if costs is not None:
            row.update(_cost_columns(option, costs))
        writer.writerow(row)


def json_document(
    query: dict[str, Any],
    outbound: Sequence[Option],
    inbound: Sequence[Option],
    currency: str,
    same: SameAirports | None = None,
    costs: CostSettings | None = None,
) -> dict[str, Any]:
    if costs is not None:
        return _json_with_costs(query, outbound, inbound, currency, costs, same)
    best = best_pairing(outbound, inbound, same)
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
    cheapest = best_pairing(sorted(outbound, key=Option.sort_key), sorted(inbound, key=Option.sort_key), same)
    best = best_pairing(outbound, inbound, same, costs)

    def option(o: Option) -> dict[str, Any]:
        return {**o.to_dict(currency), "estimate": estimate(o, costs).to_dict()}

    estimated = None
    if best:
        out, back = estimate(best.outbound, costs), estimate(best.inbound, costs)
        estimated = {
            "estimated_total": out.total + back.total,
            "fare": best.price,
            "airports": best.airports,
            "open_jaw": best.open_jaw,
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
                "outbound": cheapest.outbound.to_dict(currency),
                "return": cheapest.inbound.to_dict(currency),
            }
            if cheapest
            else None
        ),
        "lowest_estimated_round_trip": estimated,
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
