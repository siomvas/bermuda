# triangle-fares

Find the cheapest way to fly **A → B and back, always passing through a Schengen hub**:

```
London ──► Schengen hub ──► SKG        (stay 0–2 days at the hub)
London ◄── Schengen hub ◄── SKG
```

You enter and leave the Schengen area in a country other than the destination's.
Flights between the hub and SKG are internal Schengen flights. By default no hub is
in the destination's country, so for SKG no Greek airport is ever used as the connection.

Schengen hubs are the default. You can lift that restriction (GUI: untick **Schengen hubs
only**; command line: `--any-hub`) to also use a curated set of non-Schengen hubs such as
Istanbul, Belgrade, Tirana, Skopje, Larnaca or Dublin, and separately allow hubs in the
destination's country (**Allow hubs in the destination's country**, `--allow-dest-country`).

For each direction it considers:

- **2 tickets (self-transfer):** a nonstop to the hub, then a separate nonstop onward,
  same day or after 1–N nights at the hub.
- **1 ticket:** a single booking with exactly one connection at a Schengen hub, e.g.
  LGW → CGN → SKG on Eurowings.

Prices come from Google Flights, which covers low-cost carriers (Ryanair, easyJet, Wizz)
as well as full-service ones. No API key is needed.

## Install

Python 3.10+.

```bash
git clone https://github.com/siomvas/triangle-fares.git && cd triangle-fares
uv sync            # or: python -m venv .venv && .venv/bin/pip install -e .
```

## GUI

```bash
uv run triangle-fares-gui
```

This opens the app in your browser at `http://127.0.0.1:8765`. It is a small local web page
served by Python's standard library: no extra dependencies, and nothing is exposed beyond
your machine. Stop it with Ctrl-C in the terminal.

![triangle-fares GUI](docs/gui.png)

- The form is prefilled with the next Christmas trip and remembers what you last searched.
  Leave both date ranges set for a round trip, or untick **Return trip** for one way.
- **Hubs**: **Schengen hubs only** is ticked by default and behaves as before. "Only these hubs"
  narrows it (airports or countries, e.g. `DE, AT, MIL`). Untick it to pick hubs from a
  checklist of every known hub, grouped by country with the non-Schengen ones first. A filter
  box and a tick-the-whole-country box help. If you tick nothing, every hub in the list is
  searched. **Allow hubs in the destination's country** adds e.g. Athens for SKG (never SKG
  itself). **Never use these hubs** applies in both modes.
- **More options** has connection times, "land by" dates, max price, currency and passengers.
  These are the same settings as the command-line flags below.
- Results have four tabs:
  - **Outbound** and **Return** list the options. Filter by hub, date, days at the hub,
    ticket type or max price, and sort by price, departure time or duration.
  - **By hub** shows the cheapest option through each hub. Click a row to see its flights.
  - **By date** is a grid of outbound date × return date. Click a cell to show that trip at the top.
- Flight numbers link to the matching Google Flights search. **CSV** / **JSON** at the bottom
  download every option.
- A first search takes a few minutes, with progress shown as it runs. After that, results are
  cached for 6 hours, so changing stays, dates within the same range, or filters is instant.

## Command line

```bash
uv run triangle-fares --from LON --to SKG --depart "15-22 Dec" --return "7-15 Jan" --stay 0-2
```

- `--from LON` covers all six London airports (LHR LGW STN LTN LCY SEN). This is the default.
- `--depart` is the date range for leaving London. `--return` is the date range for leaving SKG.
- `--stay 0-2` is the number of calendar days at the hub: 0 is a same-day connection, 2 is two nights.
- Because of the stopover you can land after the date range ends. Leaving SKG on 15 Jan with
  2 nights at the hub gets you home on 17 or 18 Jan. Use `--back-by "15 Jan"` to set the latest
  date you land home, and `--arrive-by "23 Dec"` to set the latest date you reach SKG.

Output, cheapest first:

1. **Outbound**, the cheapest options, one row per date × hub × stay length × ticket type.
   `--all-rows` shows every flight time.
2. **Return**, the same.
3. **Cheapest per hub**, for both directions.
4. **Cheapest round trip by date**, a grid of outbound date × return date.
5. The single cheapest round trip, spelled out.

Flight numbers are clickable links to the Google Flights page, in terminals that support links.
`--csv trips.csv` and `--json trips.json` save every option, not just the top rows.

### Useful options

| Option | What it does |
|---|---|
| `--via DE,AT,MUC,MIL` | Only scan these hubs. Accepts country codes, airports and metro codes. Default: ~130 Schengen airports, see `--list-hubs` |
| `--exclude IT,BVA` | Never use these as hubs. Applied after `--via`, in both hub modes. The destination's country is excluded unless `--allow-dest-country` |
| `--any-hub` | Don't limit hubs to Schengen. Without `--via`, scans the Schengen table plus ~20 non-Schengen hubs (IST SAW BEG TIA SKP TGD TIV SJJ PRN LCA PFO DUB RMO …). With `--via`, any airport or country code works, e.g. `--any-hub --via TR,BEG,DE` |
| `--allow-dest-country` | Also allow hubs in the destination's country, e.g. ATH for SKG. The destination airport itself is never a hub |
| `--min-connection 150` | Minimum minutes between two separate tickets on the same day (default 150) |
| `--airport-change 120` | Extra minutes when the onward flight leaves another airport in the same city, e.g. land BGY, leave MXP (default 120). `--no-airport-change` disables this |
| `--no-one-ticket` | Only self-transfer options |
| `--max-price 250` | Drop options above this total, per direction |
| `--currency EUR`, `--adults 2` | Currency and passenger count. Prices are for all adults |
| `--workers 3 --interval 0.7` | Request pacing. Lower `--workers` or raise `--interval` if Google starts rate-limiting |
| `--cache-hours 6`, `--refresh` | Fetched pages are cached in `~/.cache/triangle-fares/` |

Because of the cache, you can re-run with a different `--stay`, `--min-connection`, `--top` or
`--max-price` and get results instantly. An interrupted or rate-limited run picks up where it stopped.

## How it works

1. **Scan the thin side first.** For the outbound, it asks Google for nonstop flights from
   every candidate hub to SKG on each day you could fly onward. That's up to 10 airports per
   query, which is Google's limit. Only ~15–20 Schengen airports fly to SKG in winter.
2. **Then the London side**, only to the hubs found in step 1 plus same-city alternatives
   (Milan MXP/LIN/BGY, Rome FCO/CIA, Paris CDG/ORY/BVA, Brussels BRU/CRL, …).
3. **One-ticket connections**: London → SKG with max 1 stop, restricted to the hub list.
4. The return works the same way, mirrored. It scans SKG → hubs first, then hubs → London
   on exactly the days needed.
5. Legs are joined into options: same city, a stay within `--stay`, and enough connection time.
   Outbound and return are independent tickets, so the best round trip for a pair of dates
   is the cheapest outbound plus the cheapest return.

A full Christmas search (8 outbound days × 9 return days × 0–2 day stays × all London
airports × 130 hubs) took 371 requests and about 7 minutes in testing. Re-runs come from the cache.

Google returns at most 100 "other flights" per page. When that limit is hit, the query is
split until every page is complete.

## Caveats

- **Google Flights scraping, not an official API.** The page format can change and break the
  parser. If that happens, `--debug-dir` saves the raw pages. If Google rate-limits (captcha
  page), the tool backs off and then stops. Wait a while and re-run.
- **Prices are what Google shows** for the cheapest fare: typically hand luggage only on
  low-cost airlines, with checked bags extra. Always confirm on the airline's site before booking.
- **1 ticket** means Google lists the trip as a single result with one connection. That is
  usually a through ticket, e.g. Aegean + Lufthansa or SWISS + SWISS. Google occasionally
  combines carriers that sell separately, e.g. Transavia + KLM. Check that the booking page
  shows one booking with a protected connection.
- **2 tickets = self-transfer.** If the first flight is late and you miss the second, the
  airline owes you nothing. Leave generous connections, or prefer an overnight stay.
- Same-city airport changes (e.g. BGY → MXP) assume you can cross town within
  `--airport-change` minutes. Check transfer times yourself.
- The Schengen table (`src/triangle_fares/airports.py`) reflects membership as of late 2026,
  including Bulgaria and Romania (full members since January 2025) and Croatia. Cyprus is
  expected to join in 2027: until then LCA and PFO sit in the non-Schengen hub set. Both
  tables are plain data, so edit them as needed. Internal Schengen flights still require ID,
  and some member states temporarily reintroduce internal border checks.
- With a non-Schengen hub you enter Schengen at the destination (e.g. Istanbul → SKG lands
  in Greece), which is why `--any-hub` is opt-in.

## Development

```bash
uv run --group dev pytest
```

The tests use a fake Google backend and recorded payload shapes, so they make no network calls.

Code map:

- `service.py`: one search end to end, shared by the CLI and the GUI
- `gui.py` and `static/index.html`: the local web GUI, using only the standard library and vanilla JS
- `google.py`: query encoding, page parsing and the rate-limited client
- `search.py`: query planning, batching and splitting
- `combine.py`: joining legs into options
- `report.py`: tables and exports
- `airports.py`: reference data
