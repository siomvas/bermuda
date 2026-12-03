# Changelog

This file shows the important changes to Bermuda.
It uses the format of [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).
The version numbers follow [Semantic Versioning](https://semver.org/).

## [Unreleased]

### Added

- Features from ITA Matrix:
  - **Nights at the destination** (`--nights 7`, `--nights 5-9`; in the GUI, below the return dates; MCP:
    `min_nights` and `max_nights`). Bermuda pairs only the dates with this number of nights, from the landing at the
    destination to the date that the return leaves. A landing at 00:00–05:59 counts as the night before. The limit
    sends no more requests, thus a search can use wide date ranges. The date grid, the trip at the top, the Hubs
    view, the Direct view, the JSON file, the history and the price watch use it. The JSON file has `nights` in
    `cheapest_round_trip`, and the price line of the GUI gives the nights.
  - **Nearby airports**: `SKG+150` (km) or `SKG+90mi` in the route gives the airport and the large and medium
    airports in that distance. `LON+60` works for a city code. The airport table has the latitude and the longitude
    of each airport (from OurAirports).
  - **Maximum connection on the same day** (`--max-connection 360`; GUI: **More options**; MCP:
    `max_connection_minutes`): no longer wait at the hub on the same day. Stays with nights have no maximum.
  - **Cabin class** (`--cabin economy|premium|business|first`) and **children and infants**
    (`--children`, `--infants-seat`, `--infants-lap`; GUI: **More options**; MCP: `cabin`, `children`,
    `infants_in_seat`, `infants_on_lap`). The prices are for all passengers. The text of the Share button and the
    footer of the results give the passengers. The airline links fill in only the adults.
  - The JSON query has `nights`, `max_connection`, `children`, `infants_in_seat`, `infants_on_lap`, `passengers`
    and `cabin`. The key of a saved search changes only if the search uses a new setting.

- GUI: **Share** button on the trip (Trip view and Calendar view). "Copy as text" puts the trip on the clipboard for
  a message or an email: each flight with its date, local times, airports, flight number, airline and price, the stay
  at the hub, the self-transfer note, the total for the adults, and the booking links. "Download a calendar file
  (.ics)" gives one event for each flight and one event for each stay with nights, with the time zone of each airport.
  New modules `share` and `timezones`, and the endpoints `/api/job/<id>/trip.txt` and `trip.ics`.
- GUI: a fourth view, **Direct**. It shows the nonstop flights from home to the destination and back,
  and compares them with the trips through a hub: the lowest round trip of each type, the lowest price
  for each date and direction with the difference, and a list of the direct flights with the airline
  links. The filter bar applies to the direct flights too. The option "Compare with direct flights"
  (on by default in the GUI) adds one nonstop query for each date and direction, after the other
  queries; the estimate shows these requests. A rate limit in this phase gives a warning, and the
  trips through a hub stay. The CSV and JSON downloads include the direct flights. The CLI and the
  MCP server do not search direct flights (`SearchParams.direct` is off by default).
- `install-mac.sh`: one command makes Bermuda.app, puts it in the Applications folder and opens it.
  It asks before it installs uv. An app that is made on the Mac opens with a double-click (macOS
  does not block it as a download), and it is for the processor of that Mac. Run it again to update
  the app. The README has a new section, **Quick start on a Mac**, for people who do not use Python.

- **Time filters in the GUI.** The filter bar of the results has a slider with two handles for
  the time of the first takeoff and of the last landing in each direction: **Out: leave**,
  **Out: land**, **Back: leave** and **Back: land**. The scale is 00:00 to 24:00, in steps of 15
  minutes. When you move a handle, the page filters the options immediately, and it sends no
  request: all the views change.
  - The selected times show above the slider, for example 06:00–14:30. A slider that is not **All**
    has a blue mark, and the line above the date grid shows it.
  - **All times**, **Clear** above the date grid and **Clear the filters** show all times again.
  - Keyboard: the arrow keys move a handle 15 minutes, **Page Up** and **Page Down** one hour.
    Each handle has a label for screen readers, and it tells its time. A click on the rail moves the
    nearest handle.
  - The GUI keeps the times for the next search.
- **A Mac app.** `scripts/build_mac_app.py` makes `Bermuda.app`, which you open with a
  double-click. The app shows the GUI in its own window. It contains Python, thus it does not need
  uv or the clone. Links to the airlines and to Google Flights open in your default browser. To
  stop the app, close the window or push ⌘Q; if a search runs, the app asks first. The new command
  `bermuda-app` opens the same window. It needs the new extra `app` (pywebview).
- **The 2.0 search settings in the MCP server.** `start_search` and `estimate_search` have new
  inputs: `zone` (the hub zone, default `schengen`), `same_dest_airport` and `same_home_airport`
  (default `false`), and `total_cost` (rank by the estimated total cost, with your cost file).
  `origin` and `destination` accept 2-letter country codes, for example `GR`.
- The results of `start_search` and `estimate_search` have the zone and more `notes`: the caution
  of the zone, a warning for a list of more than 10 airports, the airport rule of a round trip,
  and the cost file.
- In `get_search`, each round trip (the lowest round trip and each date pair) has
  `different_airports` and `airport_notes`. The text summary has a **Different airports** line, and
  the warnings tell you when a round trip uses different airports. With `total_cost`, each option
  has an `estimate`, and the warnings have the disclaimer.
- `bermuda-mcp --costs FILE`: the cost file for `total_cost`.
- `scripts/dev_gui.py`: a dev server for work on the GUI. It uses fake flights and sends no
  requests to Google.
- **One search at a time on the computer.** The command line, the GUI and the MCP server use the
  same lock file (`~/.cache/bermuda/search.lock`). Only the search that has the lock sends requests
  to Google. Before this change, two programs could send requests at the same time, and a rate
  limit was more probable. A search takes the lock before its first request to Google. A search
  that reads only the cache, the estimate and `--plan` do not need the lock. If a program stops,
  the operating system releases its lock. Thus a lock from a program that stopped does not block a search.
  - If a different program has the lock, the message gives that program, its process ID and its start time.
  - The command line does not wait: it stops with exit code 75.
  - The GUI does not start the search. `/api/search` replies with HTTP 409.
  - The MCP tool `start_search` tells the agent to wait 2 minutes and then to try again.
    `get_search` has the new error code `busy`.
- **Recent searches in the GUI.** Bermuda keeps each search of the GUI that ends, with its
  settings and its lowest price. The new **Recent** item in the toolbar opens the list.
  - Each search shows the route and the dates, the last lowest price (the round trip, or the
    outbound price of a one-way search) with the dates of that trip, the change since the run
    before, the time of the last run and a small chart of the lowest price over time.
  - The same settings make the same search, thus each new run adds a point to its chart. The
    filters of the results, the ranking by estimated total cost and **Read new prices from
    Google** are not settings of the search.
  - Click a search to put its settings in the form. The search does not start. **Remove**
    removes a search and its price history.
  - The data is in a new SQLite file next to the cache, `~/.cache/bermuda/history.sqlite3`, with
    a schema version. It is not in the cache file, thus it stays when you delete the cache. The file
    keeps 40 searches and 120 runs for each search. The searches of the MCP server do not go into
    the list.
  - `bermuda history` shows the saved searches in the terminal. `bermuda history --clear` removes
    them.
  - The dev server (`scripts/dev_gui.py`) has two new options: `--demo-history` adds saved searches
    with runs over the last two weeks, and `--drift` changes the prices for each new search.
- **Price watch.** In the Recent list, **Watch the price** sets a target price on a saved search.
  While the Mac app (or `bermuda-gui`) runs, Bermuda checks each watched search once or twice a
  day (a setting), and when you push **Check now**. When the lowest price is at the target or below
  it, or when it falls by 15 % or more, the Mac app shows a macOS notification, and **Recent** gets a
  mark. Each check adds a point to the chart.
  - Each check sends requests to Google, thus the rules are strict: only a search with 150 requests
    or fewer (the estimate without the cache) can be watched, and the list tells why a search
    cannot; 5 watched searches at most; one check at a time, with a pause between checks.
  - A check reuses the cache and takes the search lock. If a different search has the lock, the
    check tries again later. A check never starts during a search of the user, and a search of the
    user stops a check that runs.
  - After a rate limit or a consent page (in a check or in a search of the user), the price watch
    stops until the next day.
  - The notification uses `osascript` on macOS (it works in the ad-hoc signed app and in
    `bermuda-gui`), and `notify-send` on Linux if it is installed.
  - `bermuda-gui` checks only while it runs. The page says so.
  - New module `watch.py`. `desktop.run_window()` opens the app window; the dev server has the new
    options `--notify` and `--app`.

### Changed

- The GUI form starts with an empty route, not London → Thessaloniki. After a search, the page keeps
  the route of the user, as before. The fake-flight dev server still starts with LON → SKG.

- The search form of the GUI no longer has the four **Flight times** fields. The search gets the
  flights at all times, and the time filters of the results select the times. Thus you can change
  the times without a new search.
  - If your saved form has flight times, the time filters get them one time. A "land by" time
    also hides the landings at 00:00–05:59, as before.
  - A first flight out of the times caused no query for the second flight. Thus a search with
    times in the form could send some fewer requests. Now the GUI search sends the requests of a
    search without times (the maximum of the estimate before).
  - The command line and the MCP server keep their time options. `/api/search` still accepts the
    four times.
- In the GUI, the **CSV** and **JSON** links have the `download` attribute. In a browser, nothing
  changes. In the app, they open a save dialog.
- **A new layout and a new look for the GUI**, for a window of its own (the Mac app) as much as for
  a browser tab. A calm palette: a warm off-white canvas, white cards with fine edges, ink text and
  one periwinkle accent, with a dark theme. The page uses the font of the system. It still loads
  no file from the internet, and it is about 45 KB smaller.
  - The form is not on the left now. A toolbar at the top shows the search as short items (the
    route, the dates, the days at the hub and **Settings**), the three views and the **Search**
    button. A click on an item opens the search sheet with all the settings. The sheet is open
    before the first search, and it closes when a search starts.
  - The results have three views: **Trip** (the trip, other dates, the days and the lists),
    **Calendar** (the date grid, with the selected round trip at the right) and **Hubs** (the
    lowest trip through each hub). One filter bar applies to all the views.
  - The lowest round trip is a timeline: the times on the line and the airport codes below them,
    a ring at each takeoff and a dot at each landing, and the stay at the hub. One ticket has one
    line through the hub. Two tickets have a dotted line, with a note that you collect your bags
    and check in again. In a narrow window, the route is a vertical timeline. When a search ends,
    the lines draw in about half a second (not with reduced motion).
  - **Other dates:** the four lowest round trips on other dates. **Leave home on:** the lowest round
    trip for each date to leave home. A click shows that trip.
  - **Cancel** is now **Stop the search**.
  - **More options** and **Estimated total cost** show **2 changed** or **On** when some of their
    settings are not the defaults. The **Settings** item shows the number.
  - Each filter that is not **All** has a blue mark. The tables have a sticky header in their own
    scroll box.
  - The progress shows the pages done of the estimate, and the time.
  - Labels use sentence case. The date grid has softer colours, and the text in each colour has a
    contrast of 4.5:1 or more.
- **The GUI shows more clearly when each flight is.** All the results use one format: the day,
  the time of takeoff and the time of landing, for example `Sun 20 Dec 07:15 → 11:20`. The page
  tells you that all times are local times at the airports.
  - A landing on the next day has a **+1** mark. The mark gives the date of the landing. In the
    trip at the top, that date is also above the time.
  - In the trip at the top, the dates and the times are larger and in ink, not grey.
  - With nights at the hub, the stay also shows the time between the flights, for example
    **1 night in Vienna** and **24h15 between the flights**. The tables use the same text as the
    trip at the top: **2h50 in Rome**, not **2h50 connection**.
  - In the **Outbound** and **Return** tables, each flight shows its date, and the times of all
    rows start at the same position. The **Trip** column shows the date that you leave and the
    date that you land.
  - **By hub** and the tips of the date grid show each direction from the first takeoff to the
    last landing, for example `Sun 20 Dec 07:15 → Tue 22 Dec 09:15`, with the stay at the hub.
    Before, they showed only the first date.
  - Dates have no zero before the day (`Sat 9 Jan`, not `Sat 09 Jan`), as in the date grid.
  - `scripts/dev_gui.py` has two flights that land after midnight.
- **Links to the airlines.** In the GUI, each flight number now opens the website of the airline
  that sells the ticket, not Google Flights. The link opens in a new tab, thus the results stay on
  the page. For Ryanair, Wizz Air, British Airways, KLM, Air France, Norwegian, Eurowings and
  Pegasus, the link opens the search of the airline with the route, the date and the number of
  adults. For approximately 40 other airlines, it opens the booking page. Two tickets have two
  links. A small **Google Flights** link stays next to each ticket. The trip lines at the top and
  the **By hub** rows also have the links. The new module `airlines.py` has the table.
- The airline links are also in the exports and the results: the CSV columns `leg1_airline_link`
  and `leg2_airline_link`, `airline_link` in each leg of the JSON file and of the GUI result
  (`airline`, `url`, `search`), and `airline_link` in each ticket of the MCP tool `get_search`.
- `get_search` uses `same_dest_airport` and `same_home_airport` for the date pairs and the lowest
  round trip.
- `find_airports` now tells the agent that a country code is also correct in `origin` and `destination`.
- `any_hub` is now the old name for `zone: "any"`. It continues to work.
- In the GUI and in the MCP server, a new search that replaces a running search now waits until
  the old search stops (a maximum of 45 seconds). Then it starts.

### Fixed

- In the GUI, a message from the search lock (a different program searches) was below the end of
  the form, at 1440 × 900 out of view. Now it is next to the **Search** button.
- When the return search stopped with an error, the GUI still said that the return search continues.
- In the date grid of the GUI, the text in each colour step now has a contrast of 4.5:1 or more in
  the two themes. Before, two steps had less.

## [2.0.0] - 2026-11-26

### Added

- **Hub zones.** A zone gives the possible hubs and the rules of a search. The zones are
  `schengen` (the default, the same hubs as in 1.2), `non-schengen`, `any` and `gulf` (large hubs
  in Istanbul and the Gulf for long trips, with a minimum connection of 240 minutes).
  Use `--zone` and `--list-zones`, or the **Zone** list in the GUI. You can add zones or change
  them in a user zone file (`~/.config/bermuda/zones.json` or `$BERMUDA_ZONES`).
  The GUI and the CLI show a caution for the zones that are not the default.
- **Open-jaw trips and flexible airports.** `--from` and `--to` accept lists (`SKG,ATH`),
  metropolitan-area codes (`LON`) and 2-letter country codes (`GR`, `GB`). By default, the return
  can leave from a different destination airport and land at a different home airport.
  `--same-dest-airport` and `--same-home-airport` stop this, one end at a time. The GUI has the
  same two boxes. A **Different airports** line shows when a round trip uses different airports.
- Airport data: 11 more Greek airports and 25 UK airports. Bermuda never uses them as hubs.
  For a country with no airports in the tables of Bermuda, a country code uses the large
  airports of that country from the airport table (OurAirports).
- A warning when a list has more than 10 airports, because the search then needs more requests.
- **Estimated total cost** (off by default): `--total-cost`, `--costs FILE` and `--checked-bags N`.
  Bermuda adds your costs (checked bags, nights at the hub, airport changes and the value of your
  time) to the Google fare, and ranks the options by the estimated total. The GUI has a switch and
  an editor for the cost file (`~/.config/bermuda/costs.json`). Bermuda gives no airline fees.
  You enter them. The estimated totals are not prices: the GUI and the CLI show a disclaimer.
- **The date grid.** In the GUI, **Prices by date** shows the lowest round-trip price for each pair
  of dates, with five color steps. Click a cell to show only those dates in the tables. The grid
  has keyboard navigation. The CLI shows a compact grid, and the JSON file has `date_grid`.
- **Search estimate.** Before a search, the CLI and the GUI show the number of requests to Google,
  the pages in the cache and the time. `--plan` shows the estimate and stops. The GUI asks you to
  confirm a search with more than 400 requests.
- The GUI shows the outbound options while the return search continues.
- **An MCP server for AI agents** (`bermuda-mcp`, install with `bermuda[mcp]`). With it, Claude,
  ChatGPT, Cursor, VS Code and other agents can do a search. It has five tools: `find_airports`,
  `estimate_search`, `start_search`, `get_search` and `cancel_search`. Guardrails keep the load on
  Google low: one search at a time, a request limit for each search, and a pause after a rate limit.
  A bundle for Claude Desktop (`.mcpb`) installs with a double-click. See `docs/agents.md`.
- Columns `from` and `to` in the CSV file. The JSON file has the airports of each round trip and
  `open_jaw`.

### Changed

- `--any-hub` is now the old name for `--zone any`. It continues to work.
- The default minimum connection comes from the zone. `--min-connection` replaces it.
- The date table in the CLI is now a compact grid. In the GUI, the **By date** tab is now the
  **Prices by date** panel above the tables.
- The JSON query has more keys: `zone`, `min_connection`, `same_dest_airport`,
  `same_home_airport`, `times`, `arrive_by`, `back_by`, `max_price` and `one_ticket`.
- Some messages changed. For example, "not a Schengen country" is now "not a country in the zone schengen".
- A new screenshot of the GUI.

### Fixed

- If the outbound dates and the return dates overlap, a pair of dates now shows the best round
  trip in which the return leaves after the outbound trip lands. Before this fix, the pair
  sometimes showed no price.

## [1.2.0] - 2026-11-25

This is the first open-source version.

### Added

- The GNU General Public License v3.0 or later, in the file `LICENSE`.
- The package data: author, license, links and classifiers.
- A GitHub Actions workflow. It runs the lint checks, and it runs the tests on Python 3.10 to 3.14.
- The files `CONTRIBUTING.md`, `SECURITY.md` and `CHANGELOG.md`.
- Templates for problem reports and feature requests.

### Changed

- All text for persons is now in ASD-STE100 Simplified Technical English. This includes the
  documentation, comments, help text, GUI text and messages.
- A new screenshot of the GUI.

## [1.1.0] - 2026-11-25

### Added

- **Schengen hubs only**, selected by default. Clear it, or use `--any-hub`, to also use hubs
  out of the Schengen area, for example Istanbul, Belgrade, Tirana, Larnaca and Dublin.
  You can select these hubs from a list, by country.
- **Allow hubs in the destination's country** (`--allow-dest-country`).
- Limits for the flight times in each direction: `--out-leave-after`, `--out-land-by`,
  `--back-leave-after` and `--back-land-by`.
- Two filters in the results: the home airport and the airlines.
  `--exclude-airline` on the command line.
- **Cabin suitcase in the price** (`--cabin-bag`). It uses the bag filter of Google Flights.
- Explanations (ⓘ) for one-ticket connections and for **One row per date, hub and stay**.

### Changed

- A landing at the hub between 00:00 and 05:59 now counts as one more night at the hub.
- The project name is now Bermuda. The commands are `bermuda` and `bermuda-gui`.
  The cache is in `~/.cache/bermuda/`.

### Fixed

- Google sometimes sends a "Verifying…" page (a bot check) for a large query. Bermuda now
  sends the query again after a pause. If the bot check continues, Bermuda divides the query
  into smaller queries. Before this fix, Bermuda stopped the query with "page had no flight data".
- Bermuda now keeps each page that it cannot read in `~/.cache/bermuda/unreadable/`.
  The file name shows the type of problem.

## [1.0.0] - 2026-11-25

### Added

- The command `triangle-fares` and the local web GUI `triangle-fares-gui`.
- Searches with two tickets and 0 or more days at the hub.
- Searches with one ticket and one connection at the hub.
- A cache for the Google Flights pages. Each page stays in the cache for 6 hours.

[Unreleased]: https://github.com/siomvas/bermuda/compare/v2.0...HEAD
[2.0.0]: https://github.com/siomvas/bermuda/compare/v1.2...v2.0
[1.2.0]: https://github.com/siomvas/bermuda/compare/v1.1...v1.2
[1.1.0]: https://github.com/siomvas/bermuda/compare/v1.0...v1.1
[1.0.0]: https://github.com/siomvas/bermuda/releases/tag/v1.0
