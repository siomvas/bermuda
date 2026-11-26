# Bermuda

Bermuda finds the lowest price for a return trip from A to B through a hub in the Schengen area.

```
London ──► Schengen hub ──► SKG        (0–2 days at the hub)
London ◄── Schengen hub ◄── SKG
```

On this route, you enter and leave the Schengen area in a country that is not the country of
your destination. The flights between the hub and SKG are internal Schengen flights.
By default, Bermuda does not use a hub in the country of the destination.
Thus, for SKG, Bermuda does not use an airport in Greece as a hub.

Bermuda examines two types of trip in each direction:

- **Two tickets (self-transfer):** a nonstop flight to the hub, then a different nonstop flight
  from the hub. The second flight leaves on the same day or after 1 or more nights at the hub.
- **One ticket:** one booking with one connection at a hub. Example: LGW → CGN → SKG with Eurowings.

The prices come from Google Flights. Google Flights shows low-cost airlines (Ryanair, easyJet,
Wizz Air) and full-service airlines. You do not need an API key.

> **CAUTION:** Bermuda reads the public web pages of Google Flights. It does not use an official
> API. Google can change these pages at any time, and then Bermuda can stop. Google can also
> block your IP address if you send too many requests. Make sure that your use of Bermuda obeys
> the Google Terms of Service. Bermuda is not a Google product, and Google does not support it.

## Hub modes

By default, Bermuda uses only hubs in the Schengen area. You can change this:

- To also use hubs out of the Schengen area, clear **Schengen hubs only** in the GUI, or use
  `--any-hub` on the command line. Bermuda then also uses hubs such as Istanbul, Belgrade,
  Tirana, Skopje, Larnaca and Dublin.
- To also use hubs in the country of the destination, select
  **Allow hubs in the destination's country** in the GUI, or use `--allow-dest-country`.

> **NOTE:** With a hub out of the Schengen area, you enter the Schengen area at the destination.
> For example, the flight Istanbul → SKG lands in Greece. For this reason, `--any-hub` is not the default.

## Destinations and open-jaw trips

The home airports (`--from`) and the destination (`--to`) accept these codes. In the GUI, the two
fields of **Route** accept the same codes. Put commas between the codes.

- An airport code, for example `SKG`.
- A list of airports, for example `SKG,ATH`.
- A metropolitan-area code, for example `MIL` (MXP, LIN and BGY).
- A 2-letter country code, for example `GR`. Bermuda then uses all the airports in that country
  that it knows. For Greece, this is 18 airports. For the United Kingdom (`GB`), this is
  25 airports. Bermuda never uses a UK airport as a hub.

Bermuda uses the number of letters to find the type of each code:

- A code with 2 letters is a country.
- A code with 3 letters is a metropolitan area if it is in the table of metropolitan areas. Else, it is an airport.

IATA airport codes always have 3 letters. Thus a code cannot be a country and an airport.
The airports of each country are in `src/bermuda/airports.py`. If Bermuda knows no airports in
a country, it shows an error. You can add the airports to the table.

**Open-jaw trips:** With more than one destination airport, the return can leave from a
different airport. For example, you fly to SKG and you fly home from ATH. The outbound trip and
the return trip are always separate tickets. Thus the price of a round trip is the sum of the two
directions. The same rule applies to the home airports. With `--from LON`, you can leave from
LGW and come back to STN.

You can set a rule for each end of the trip:

- `--same-dest-airport` (in the GUI: **Return from the same destination airport**): the return
  leaves from the airport where you land.
- `--same-home-airport` (in the GUI: **Return to the same home airport**): the return lands at
  the airport where you leave home.

When the airports of a round trip are different, the results show it:

- Under the round trip with the lowest price, a **Different airports** line gives the airports.
- With more than one destination airport, each price in the grid of dates also shows the arrival
  airport. A different return airport is in color.
- The CSV file has a `from` column and a `to` column: the first departure airport and the last
  arrival airport of each option.
- In the JSON file, each option has `from` and `to`. `cheapest_round_trip` has `airports`
  (`leave_home`, `land_at`, `return_from` and `land_back_at`) and `open_jaw` (`true` if the
  airports are different).

**Hubs:** Bermuda does not use hubs in the country of each destination airport. For example, for
`--to SKG,LCA`, Bermuda uses no hubs in Greece or Cyprus. Bermuda never uses a destination airport as a hub.

**The number of requests:** A query to Google can have a maximum of 10 airports on each side
(home and destination).
Bermuda divides a longer list into groups of 10 airports or fewer. Thus a search to the 18
airports in Greece sends approximately 2 times the requests of a search to one airport. Bermuda
shows the number of home airports and destination airports. It shows a warning when a list has more than 10 airports.

## Install

You must have Python 3.10 or later.

To install the commands `bermuda` and `bermuda-gui` with [uv](https://docs.astral.sh/uv/), do this command:

```bash
uv tool install git+https://github.com/siomvas/bermuda
```

To work on the code, clone the repository and install the dependencies:

```bash
git clone https://github.com/siomvas/bermuda.git
cd bermuda
uv sync
```

In a clone, put `uv run` before each command, for example `uv run bermuda-gui`.
Without uv, use a virtual environment and pip:

```bash
python3 -m venv .venv
.venv/bin/pip install -e .
```

## Use the GUI

1. Start the GUI:

   ```bash
   bermuda-gui
   ```

2. Bermuda opens the GUI in your browser at `http://127.0.0.1:8765`.
3. To stop the GUI, push Ctrl-C in the terminal.

The GUI is a small local web page. It uses only the Python standard library.
Other computers cannot connect to it.

![The Bermuda GUI](docs/gui.png)

### The search form

- Bermuda puts the dates of the next Christmas trip in the form. It keeps the values of your last search.
- For a return trip, set the two date ranges. For a one-way trip, clear **Return trip**.
- **Route:** the two fields accept airports, a city code or a country code (see
  [Destinations and open-jaw trips](#destinations-and-open-jaw-trips)). Under the fields, the
  GUI shows the number of airports. It shows a warning for a large list.
- **Return from the same destination airport** and **Return to the same home airport** set
  the rule for each end. If you clear them (the default), the return can use a different airport.
- **Hubs:**
  - **Schengen hubs only** is selected by default.
  - **Only these hubs** limits the search to some airports or countries, for example `DE, AT, MIL`.
  - Clear **Schengen hubs only** to select hubs from a list of all known hubs. The list shows
    the hubs by country. The hubs out of the Schengen area are first. Use the filter box to find
    a hub. Use the box of a country to select all hubs in that country. If you select no hub,
    Bermuda uses all hubs in the list.
  - **Allow hubs in the destination's country** adds hubs such as Athens for SKG.
    Bermuda never uses the destination airport as a hub.
  - **Never use these hubs** applies in the two modes.
- **More options** contains these settings: the "land by" dates, the flight times, the connection
  times, the maximum price, **Cabin suitcase in the price**, the currency and the number of adults.
  The command line has the same settings.

### The results

- The results have four tabs:
  - **Outbound** and **Return** show the options. You can filter them by hub, date, days at the
    hub, ticket type and maximum price. You can sort them by price, departure time or travel time.
  - **By hub** shows the option with the lowest price through each hub. Click a row to see its flights.
  - **By date** shows a grid of outbound dates and return dates. Click a cell to show that trip at the top.
- Three dropdown lists with check boxes apply to all tabs and to the trip at the top:
  - **Leave from** (on the **Return** tab: **Land back at**) selects the airports of your home city.
    It applies to the departure airport of the outbound trip and to the arrival airport of the
    return trip. It operates only when you search from a city code such as `LON`.
  - **Land at** (on the **Return** tab: **Return from**) selects the destination airports. It
    applies to the arrival airport of the outbound trip and to the departure airport of the
    return trip. It operates only when you search more than one destination airport.
  - **Airlines** shows all airlines in the results. Clear an airline (for example, Ryanair) to
    hide all options with a flight on that airline.
- If the round trip at the top uses different airports, a **Different airports** line gives them.
- The **ⓘ** buttons give an explanation of one-ticket connections, of the return airports and of
  **One row per date, hub and stay**.
- Each flight number is a link to the related search in Google Flights.
- To download all options, use **CSV** or **JSON** at the bottom of the page.
- The first search can take some minutes. The page shows the progress. Bermuda keeps the pages
  from Google in a cache for 6 hours. Thus a new search with different filters, stays or dates
  in the same range is immediate.

## Use the command line

```bash
bermuda --from LON --to SKG --depart "15-22 Dec" --return "7-15 Jan" --stay 0-2
```

- `--from LON` includes the six London airports (LHR, LGW, STN, LTN, LCY, SEN). This is the default.
  `--from` accepts the same codes as `--to`, for example `--from GB` for all UK airports.
- `--to SKG` is the destination. You can also use a list (`SKG,ATH`), a metropolitan-area code
  (`MIL`) or a country code (`GR`). See [Destinations and open-jaw trips](#destinations-and-open-jaw-trips).
- `--depart` is the range of dates to leave home. `--return` is the range of dates to leave the destination.
- `--stay 0-2` is the number of days at the hub. 0 is a connection on the same day. 2 is two nights.

**Night landings:** If you land at the hub between 00:00 and 05:59, Bermuda counts that night
as a night at the hub. The rule also applies to the return. Examples:

- You leave STN on Wednesday at 22:30, land at MLA on Thursday at 01:40, and leave MLA on Friday.
  This is 2 nights.
- You land at 01:00 and leave at 18:00 on the same day. This is 1 night, not a connection on the same day.

**Land-by dates:** Because of the stop at the hub, you can land after the end of the date range.
For example, you leave SKG on 15 January and stay 2 nights at the hub. You then land at home on
17 or 18 January.

- To set the latest date to land at home, use `--back-by "15 Jan"`.
- To set the latest date to arrive at SKG, use `--arrive-by "23 Dec"`.

**Flight times:** These are optional limits for the time of day. They use the local time of each airport.

```bash
bermuda --to SKG --depart "15-22 Dec" --return "7-15 Jan" \
  --out-leave-after 07:00 --out-land-by 23:00 --back-leave-after 10:00 --back-land-by 22:00
```

- `--out-leave-after` and `--out-land-by` apply to the outbound trip. In this example, you leave
  London at 07:00 or later, and you land at SKG at 23:00 or earlier.
- `--back-leave-after` and `--back-land-by` apply to the return trip.
- The limits apply only to the first takeoff and the last landing. The flights at the hub use
  the connection rules.
- A landing between 00:00 and 05:59 counts as later than 23:59. Thus `--out-land-by 23:00`
  removes a landing at 00:45, but `--out-land-by 01:00` accepts it.
- You can write a time as `07:00`, `7:30`, `0730` or `10pm`.

### Output

Bermuda shows these tables, with the lowest price first:

1. **Outbound:** the options with the lowest price. Each row is one combination of date, hub,
   stay and ticket type. To show all flight times, use `--all-rows`.
2. **Return:** the same for the return trip.
3. **Lowest price for each hub**, in the two directions.
4. **Lowest-price round trip for each pair of dates:** a grid of outbound dates and return dates.
   With more than one destination airport, each cell also shows the airports at the destination.
5. The round trip with the lowest price, with all its flights. If the airports are different,
   a **Different airports** line gives them.

In terminals that support links, each flight number is a link to the Google Flights page.
`--csv trips.csv` and `--json trips.json` save all options, not only the top rows.

### Options

| Option | Function |
|---|---|
| `--via DE,AT,MUC,MIL` | Search only these hubs. You can use country codes, airport codes and metropolitan-area codes. The default is approximately 130 Schengen airports. To see them, use `--list-hubs`. |
| `--same-dest-airport` | The return leaves from the airport where the outbound trip landed. By default, it can leave from a different destination airport (an open-jaw trip). |
| `--same-home-airport` | The return lands at the airport where the outbound trip started. By default, it can land at a different home airport. |
| `--exclude IT,BVA` | Do not use these hubs. This option applies after `--via`, in the two hub modes. Bermuda does not use the country of the destination, except with `--allow-dest-country`. |
| `--any-hub` | Do not limit the hubs to the Schengen area. Without `--via`, Bermuda searches the Schengen table and approximately 20 hubs out of the Schengen area (IST SAW BEG TIA SKP TGD TIV SJJ PRN LCA PFO DUB RMO and more). With `--via`, you can use all airport codes and country codes, for example `--any-hub --via TR,BEG,DE`. |
| `--allow-dest-country` | Also use hubs in the country of the destination, for example ATH for SKG. Bermuda never uses the destination airport as a hub. |
| `--min-connection 150` | The minimum number of minutes between two separate tickets on the same day (default: 150). |
| `--airport-change 120` | Extra minutes when the next flight leaves from a different airport in the same city, for example land at BGY and leave from MXP (default: 120). To use only one airport, use `--no-airport-change`. |
| `--no-one-ticket` | Show only self-transfer options. |
| `--exclude-airline FR,"Wizz Air"` | Remove all options with a flight on these airlines. Use IATA codes or names (full words, upper case or lower case). You can use this option more than one time. |
| `--max-price 250` | Remove the options with a higher total price than this, for each direction. |
| `--cabin-bag` | Show only fares with a cabin suitcase (a large cabin bag) in the price, one for each adult. See [Bags](#bags). |
| `--currency EUR`, `--adults 2` | The currency and the number of passengers. The prices are for all adults. |
| `--workers 3 --interval 0.7` | The rate of requests. If Google limits the requests, decrease `--workers` or increase `--interval`. |
| `--cache-hours 6`, `--refresh` | The cache for the Google pages is in `~/.cache/bermuda/`. |

Because of the cache, a new search with a different `--stay`, `--min-connection`, `--top`,
`--max-price` or flight time shows the results immediately. If a search stops (for example,
because Google limits the requests), the next search continues from that point.
The flight times filter the results from Google. They do not change the query. But a limit can
remove some queries that follow. Thus, if you make a limit wider, Bermuda can read some more pages.

## How Bermuda searches

1. **The side with fewer airports first.** For the outbound trip, Bermuda asks Google for the
   nonstop flights from all possible hubs to SKG, on each day for the second flight. Each query
   has a maximum of 10 airports, because this is the limit of Google. In winter, only
   approximately 15 to 20 Schengen airports have flights to SKG.
2. **Then the London side.** Bermuda searches only the hubs from step 1, and the other airports
   in the same city (Milan MXP/LIN/BGY, Rome FCO/CIA, Paris CDG/ORY/BVA, Brussels BRU/CRL and more).
3. **One-ticket connections.** Bermuda searches London → SKG with a maximum of 1 stop, at a hub in the hub list.
4. **The return trip.** Bermuda uses the same procedure in the opposite direction. It searches
   SKG → hubs first. Then it searches hubs → London, only on the necessary days.
5. **Options.** Bermuda joins the legs into options. The two legs are in the same city, the
   stay is in the `--stay` range, and the connection time is sufficient. The option must also
   obey the land-by dates and the flight times.
   The outbound trip and the return trip are separate tickets. Thus, for a pair of dates, the best
   round trip is the lowest-price outbound option and the lowest-price return option.
   With `--same-dest-airport` or `--same-home-airport`, the two options must also use the same airport at that end.

A full search for Christmas (8 outbound days × 9 return days × stays of 0 to 2 days × all London
airports × 130 hubs) sent 371 requests and took approximately 7 minutes. A new search uses the cache.

Google shows a maximum of 100 "other flights" on each page. If a page has 100 results, Bermuda
divides the query until each page is complete.

## Bags

`--cabin-bag` (in the GUI: **Cabin suitcase in the price**) uses the **Bags** filter of Google Flights.

- **Cabin suitcase (a large cabin bag):** Google gives the price with a cabin bag for most
  airlines on these routes:
  - Ryanair: Google adds the fee for the bag to the fare.
  - Basic fares without a cabin bag (Air France, KLM, Lufthansa, SWISS, Austrian and more):
    Google shows the lowest fare with a cabin bag.
  - Fares that include a cabin bag (BA, Aegean and more): the price does not change.
  - easyJet, Wizz Air, Transavia and Norwegian: Google cannot give a price with a bag.
    Thus `--cabin-bag` removes these flights.
- **Checked suitcase:** Google has fees for checked bags only for some airlines (for example,
  US airlines). On routes between London and Europe, Google ignores this setting. Thus Bermuda
  cannot add the fees for checked bags. Look at the website of the airline for these fees.

With `--cabin-bag`, the Google query is different. Thus it has its own pages in the cache and
its own Google Flights links.

## Limits

- **Bermuda reads web pages. It does not use an official API.** If Google changes its pages,
  Bermuda can stop. Bermuda keeps each page that it cannot read in
  `~/.cache/bermuda/unreadable/` (or in the `--debug-dir` directory). The file name shows the
  problem: `verification`, `no-data`, `unparseable` or `httpNNN`. Bermuda keeps only the newest
  50 files. If Google limits the requests (a captcha page), Bermuda waits and then stops.
  Wait some minutes, and then do the search again.
- **The "Verifying…" bot check.** Sometimes Google sends a bot-check page for a large query,
  but not for smaller queries. An example of a large query is the one-ticket search from the six
  London airports through 130 hubs. Bermuda sends such a query again one time, after a short
  pause. Then it divides the query into smaller queries.
- **The prices are the prices that Google shows** for the lowest fare. On low-cost airlines,
  this fare usually includes only a small bag. Checked bags cost more (see [Bags](#bags)).
  Before you book, make sure that the price is correct on the website of the airline.
- **1 ticket** means that Google shows the trip as one result with one connection. Usually this
  is one ticket for the full trip, for example Aegean + Lufthansa or SWISS + SWISS. Sometimes
  Google joins airlines that sell separate tickets, for example Transavia + KLM. Make sure that
  the booking page shows one booking with a protected connection.
- **2 tickets is a self-transfer.** If the first flight is late and you miss the second flight,
  the airline does not help you. Use long connection times, or stay one night at the hub.
- For a change of airport in the same city (for example, BGY → MXP), Bermuda uses the
  `--airport-change` time. Make sure that this time is sufficient.
- The Schengen table (`src/bermuda/airports.py`) shows the members at the end of 2026.
  These include Bulgaria and Romania (full members from January 2025) and Croatia.
  Cyprus will possibly join in 2027. Until then, LCA and PFO are in the table of hubs out of the
  Schengen area. The two tables contain only data, and you can change them.
- On internal Schengen flights, you must have an identity document. Some member states use
  border checks on internal borders for a limited time.

## Development

To run the tests, do this command:

```bash
uv run pytest
```

The tests use a fake Google backend and recorded data. They do not connect to the network.
For the rules for contributions, see [CONTRIBUTING.md](CONTRIBUTING.md).

The modules in `src/bermuda/` are:

- `service.py`: runs one full search. The CLI and the GUI use this module.
- `gui.py` and `static/index.html`: the local web GUI. They use only the standard library and plain JavaScript.
- `google.py`: encodes the queries, parses the pages and controls the rate of requests.
- `search.py`: plans, groups and divides the queries.
- `combine.py`: joins the legs into options.
- `report.py`: makes the tables and the exports.
- `airports.py`: the airport data.

## License

Copyright (C) 2026 Vasilis Siomos.

Bermuda is free software. You can redistribute it and change it under the terms of the
GNU General Public License, version 3 or (at your choice) any later version.
Bermuda comes with no warranty. For the full terms, see [LICENSE](LICENSE).
