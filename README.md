# Bermuda

Bermuda finds the lowest price for a return trip from A to B through a hub.
By default, the hub is in the Schengen area.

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

## Quick start on a Mac

For friends and family: these steps make the Bermuda app on your Mac. You need macOS 11.3 or
later. You do not need to know Python.

1. Get the code. Open **Terminal** (in **Applications** > **Utilities**), and enter this command:

   ```bash
   git clone https://github.com/siomvas/bermuda.git
   ```

   If macOS asks to install the command line developer tools, click **Install**. When the
   installation ends, enter the command again. Or, on the GitHub page of Bermuda, click
   **Code** > **Download ZIP**, and open the ZIP file in your Downloads folder.
2. Make the app. Enter these commands (after a ZIP download, use `cd ~/Downloads/bermuda-main`):

   ```bash
   cd bermuda
   ./install-mac.sh
   ```

   If Terminal says "permission denied", enter `bash install-mac.sh`.
   The first time, this takes some minutes. The script needs uv, a tool that downloads Python and
   the packages of Bermuda. If uv is not installed, the script asks before it installs it. uv does
   not change the Python of your Mac.
3. Bermuda opens. Later, open it from Launchpad, Spotlight or the Applications folder.

The app is made on your Mac, thus it opens with a double-click: macOS does not block it as a
download. To update Bermuda later, enter `cd bermuda`, `git pull` and `./install-mac.sh` in Terminal.

Before your first search:

- Enter where you leave from and where you go: an airport (`LGW`), a city code (`LON` = all
  London airports) or a country code (`GR`).
- Start with a small search: few dates and few days at the hub. Next to the **Search** button of
  the search sheet, Bermuda shows the number of requests to Google. If you send many requests, Google can refuse
  more requests from your network for some time. For more than 400 requests, Bermuda asks first.
- The prices come from Google Flights. Each flight number opens the website of the airline, where
  you book.
- **2 tickets** are two separate bookings. If the first flight is late and you miss the second
  flight, the airline does not help you. Keep enough time at the hub.
- Bermuda sends requests only to Google Flights. It sends no data about you to other places.

On Windows and Linux, use the GUI in your browser: see [Install](#install) and [Use the GUI](#use-the-gui).

## Hub zones

A hub zone is a set of possible hubs, with the rules for the search. In the GUI, select the zone
in **Zone**. On the command line, use `--zone NAME`. To see all zones, use `--list-zones`.

| Zone | Hubs | Minimum connection | Use |
|---|---|---|---|
| `schengen` (default) | 137 airports in the Schengen area | 150 minutes | Trips in Europe. You enter the Schengen area at the hub. |
| `non-schengen` | 21 airports near Europe, out of the Schengen area: Istanbul, Belgrade, Tirana, Skopje, Larnaca, Dublin, Tbilisi, Tel Aviv and more | 150 minutes | Trips in Europe through the Balkans, Turkey, Cyprus, Ireland or the Caucasus. |
| `any` | The hubs of `schengen` and `non-schengen` | 150 minutes | All hubs in and near Europe. `--any-hub` is the old name for `--zone any`. |
| `gulf` | 13 large hub airports: Istanbul (IST, SAW), Doha, Dubai, Sharjah, Abu Dhabi, Bahrain, Kuwait, Muscat, Riyadh, Jeddah, Amman and Cairo | 240 minutes | Long trips from Europe to Asia, Africa or Oceania, for example London to Bangkok. |

Each zone has these rules:

- **No hub in the country of the destination.** All built-in zones use this rule. Thus, for SKG,
  Bermuda does not use an airport in Greece as a hub. To also use these hubs, select
  **Allow hubs in the destination's country** in the GUI, or use `--allow-dest-country`.
  Bermuda never uses the destination airport as a hub.
- **The country codes for the hub list.** `--via` accepts the country codes of the zone.
  In the zone `any`, `--via` accepts all country codes that Bermuda knows. In all zones, `--via`
  accepts all airport codes.
- **The minimum connection** between two separate tickets. A long-haul flight can have a long
  delay. Also, with separate tickets at a hub out of the Schengen area, you go through passport
  control two times: into the country and out of it. Thus the zone `gulf` uses 240 minutes. `--min-connection` (in the GUI:
  **More options**) replaces the value of the zone.

> **NOTE:** With a hub out of the Schengen area, you enter the Schengen area at the destination.
> For example, the flight Istanbul → SKG lands in Greece. For this reason, `schengen` is the default zone.

> **CAUTION:** With separate tickets at a hub out of the Schengen area, you usually go through
> passport control in the country of the hub. Make sure that you can enter that country.

The zones other than `schengen` have more hubs or busier hubs. Thus the search is slower, and it
can stop before the end. See [Limits](#limits).

### Add or change zones

You can add zones, or replace a built-in zone, in a user file. Bermuda looks for the file here:

1. The path in the environment variable `BERMUDA_ZONES`.
2. Else `$XDG_CONFIG_HOME/bermuda/zones.json`.
3. Else `~/.config/bermuda/zones.json`.

The file is JSON. It has the same format as the built-in file `src/bermuda/zones.json`. Example:

```json
{
  "zones": {
    "asia": {
      "title": "South-East Asia",
      "description": "Hubs for trips in South-East Asia.",
      "include": ["gulf"],
      "rules": {"min_connection": 240, "long_haul": true},
      "hubs": [["BKK", "Bangkok", "TH"], ["KUL", "Kuala Lumpur", "MY"], ["SIN", "Singapore", "SG"]]
    }
  },
  "countries": {"TH": "Thailand", "MY": "Malaysia", "SG": "Singapore"}
}
```

- A zone with a new name adds a zone. A zone with the name of a built-in zone replaces that zone.
  Use lower-case letters, digits and hyphens in a zone name.
- `hubs`: the airports. Write each airport as `[code, city, country]`, with a 2-letter ISO country
  code. Bermuda searches the hubs in this order.
- `include` (optional): the names of other zones. Their hubs come after the hubs of this zone.
  In the GUI, the hub list has one section for this zone and one section for each included zone.
- `countries` in a zone (optional): the country codes that `--via` accepts. The default is the
  countries of the hubs.
- `rules` (optional):
  - `no_dest_country` (default `true`): no hub in the country of the destination.
  - `open_via` (default `false`): `--via` accepts all country codes that Bermuda knows.
  - `min_connection` (default `150`): the default minimum connection, in minutes.
  - `long_haul` (default `false`): add the long-haul text to the caution of the zone.
- `countries` at the top of the file (optional): the names of the countries for the GUI.
- `title`, `description` and `notes` are text for persons.

To make sure that Bermuda can read the file, use `bermuda --list-zones`. The GUI reads the file
again when it changes. Reload the page to see the new zones.

## Destinations and open-jaw trips

The home airports (`--from`) and the destination (`--to`) accept these codes. In the GUI, the two
fields of **Route** accept the same codes. Put commas between the codes.

- An airport code, for example `SKG`.
- A list of airports, for example `SKG,ATH`.
- A metropolitan-area code, for example `MIL` (MXP, LIN and BGY).
- A 2-letter country code, for example `GR`. Bermuda then uses all the airports in that country
  that it knows. For Greece, this is 18 airports. For the United Kingdom (`GB`), this is
  25 airports. Bermuda never uses a UK airport as a hub.
- **Nearby airports:** an airport code, `+` and a distance, for example `SKG+150`. Bermuda then uses
  that airport and all the large and medium airports in 150 km of it, nearest first. For SKG, this
  is SKG, KZI, VOL and KVA. Add `mi` for miles (`SKG+90mi`). A city code also works: `LON+60` uses
  the airports near each London airport. The distance is a straight line, not the distance by road,
  and the maximum is 1000 km. The list can cross a border: then Bermuda also uses no hubs in that
  country. The airport positions come from OurAirports, in `src/bermuda/data/airports.tsv`.

Bermuda uses the number of letters to find the type of each code:

- A code with 2 letters is a country.
- A code with 3 letters is a metropolitan area if it is in the table of metropolitan areas. Else, it is an airport.

IATA airport codes always have 3 letters. Thus a code cannot be a country and an airport.
The airports of each country are in `src/bermuda/airports.py`: the hubs and a table of other
airports with international flights. For a country that is not in these tables (for example `MA`,
Morocco), Bermuda uses the large airports of that country from the airport table in
`src/bermuda/data/airports.tsv` (from OurAirports). A large country can give many airports, for
example `US`. Then Bermuda shows a warning, because the search needs many more requests.
Use the ISO code `GB` for the United Kingdom, not `UK`.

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
Other computers cannot connect to it. The page loads no file from the internet. It uses the font of
your system. The page has a light theme and a dark theme. It uses the theme of your system.

The window has three parts:

- **The toolbar** at the top shows your search as short items: the route, the dates, the days at
  the hub and **Settings**. Click an item to change it. The toolbar also has **Recent** (your
  searches before, see [Recent searches](#recent-searches)), the views of the results (**Trip**,
  **Calendar** and **Hubs**) and the **Search** button.
- **The search sheet** has all the settings. It opens below the toolbar when you click an item.
  Before the first search, it is open. When a search starts, it closes. **Hide the search** also
  closes it.
- **The results** use the full width of the window.

![The Bermuda GUI](docs/gui.png)

### The Mac app

On macOS, you can make `Bermuda.app`. The app shows the GUI in its own window, and you open it
with a double-click. You do not use a terminal to start it.

The easy way is `./install-mac.sh` (see [Quick start on a Mac](#quick-start-on-a-mac)): it makes the
app, puts it in your Applications folder and opens it. If Bermuda.app is already in `/Applications`,
the script replaces it there; else it uses `~/Applications`. If that copy of the app is open, the
script closes it first. The manual steps:

1. In a clone, make the app:

   ```bash
   uv run --extra app --group mac-app python scripts/build_mac_app.py
   ```

2. Drag `dist/Bermuda.app` to your Applications folder.
3. Double-click **Bermuda**.

- The app contains Python, Bermuda and [pywebview](https://pywebview.flowrl.com). It does not
  need uv, Python or the clone.
- A link to an airline or to Google Flights opens in your default browser. **CSV** and **JSON**
  open a save dialog.
- To stop the app, close the window or push ⌘Q. If a search runs, the app asks first.
- The app uses the same cache, cost file and search lock as `bermuda-gui`. It uses the port 8764,
  thus the app and `bermuda-gui` can run at the same time.
- While the app is open, it checks your watched searches (see [Price watch](#price-watch)). When a
  price is at your target or below it, it shows a macOS notification, and **Recent** gets a mark.
  When the app is closed, nothing is checked.
- The app is for the processor of the Mac that made it (Apple silicon or Intel).
- The app has an ad-hoc signature, not an Apple Developer ID. On the Mac that made it, it opens
  with a double-click. If you copy it to a different Mac, macOS blocks it the first time. Then open
  **System Settings** > **Privacy & Security**, and push **Open Anyway**.
- After a change to the code (for example after `git pull`), make the app again.
- To open the same window without the build, do `uv run --extra app bermuda-app`.

### The search form

- The first time, the route is empty, and the form has the dates of the next Christmas trip. After a
  search, Bermuda keeps the values of your last search.
- For a return trip, set the two date ranges. For a one-way trip, clear **Return trip**.
- **Route:** the two fields accept airports, a city code or a country code (see
  [Destinations and open-jaw trips](#destinations-and-open-jaw-trips)). Under the fields, the
  GUI shows the number of airports. It shows a warning for a large list.
- **Return from the same destination airport** and **Return to the same home airport** set
  the rule for each end. If you clear them (the default), the return can use a different airport.
- **Hubs:**
  - **Zone** selects the [hub zone](#hub-zones). The default is **Schengen area**. Below the
    zone, the GUI shows a description of the zone. For the other zones, it also shows a caution.
  - In the zone **Schengen area**, **Only these hubs** limits the search to some airports or
    countries, for example `DE, AT, MIL`.
  - In the other zones, you can select hubs from the list of the zone. The list has one section
    for each part of the zone, for example **Not in the Schengen area** and **Schengen area**.
    The section with the fewest hubs is first. In each section, the list shows the hubs by
    country. Use the filter box to find a hub. Use the box of a country to select all hubs in
    that country. If you select no hub, Bermuda uses all hubs in the list.
  - **Allow hubs in the destination's country** adds hubs such as Athens for SKG.
    Bermuda never uses the destination airport as a hub.
  - **Never use these hubs** applies in all zones.
- **Nights at the destination** (below the return dates) limits a round trip to this number of nights,
  for example 7 to 7 for one week, or 5 to 9. Empty fields: no limit. One field alone is the minimum or
  the maximum. The nights count from the landing at the destination to the date that the return
  leaves, with the rule of the hub: a landing at 00:00–05:59 counts as the night before. This limit
  sends no more requests. Thus you can give wide date ranges (for example, leave home and leave the
  destination between 1 and 31 March), and Bermuda pairs only the dates with these nights. The date
  grid then shows only these pairs. The toolbar shows the limit next to the return dates.
- **More options** contains these settings: the "land by" dates, the connection times, the maximum
  price, **Cabin suitcase in the price**, the currency, the cabin and the passengers.
  If the minimum connection is empty, Bermuda uses the value of the zone.
  The command line has the same settings.
  - **Maximum connection on the same day** removes the options with a longer wait at the hub, for
    example 360 for 6 hours. It applies to the two types of trip, but not to a stay with nights at
    the hub (**Days at the hub** limits those). Empty: no limit.
  - **Cabin**: Economy (the default), Premium economy, Business or First.
  - **Passengers**: adults, children (2 to 11 years), infants in their own seat and infants on a lap
    (under 2 years). Each infant on a lap must have one adult, and Google accepts a maximum of 9
    passengers. The prices are for all passengers together. The airline links fill in only the adults:
    add the children and the infants on the website of the airline.
- The form has no flight times. The search gets the flights at all times of the day, and you
  select the times in the results with the [time filters](#the-results). The command line and the
  MCP server have time limits for the search.
- **Estimated total cost** contains the switch **Rank by estimated total cost** (off by default)
  and the editor for your cost values. **Save the costs** writes the values to the cost file.
  **Add the airlines in the results** adds a row for each airline of the last search.
  See [Estimated total cost](#estimated-total-cost).
- The **Search** button, the estimate and the form errors are at the bottom of the search sheet.
  The **Search** button in the toolbar starts the same search. During a search, **Stop the search**
  (in the toolbar and in the sheet) stops it. If the form has an error, the sheet opens and shows it.
- When **More options** or **Estimated total cost** is closed, its title shows if some of its
  settings are not the defaults, for example **2 changed** or **On**. The **Settings** item in the
  toolbar shows the number of these settings.
- Below the **Search** button, Bermuda shows an estimate for the search: the number of requests
  to Google, the number of pages in the cache and the time. The estimate changes when you change
  the form. It sends no requests to Google. See [Plan a search](#plan-a-search).
- If the search is large (more than 400 requests), Bermuda asks you to confirm it before it starts.
- If a different Bermuda program (the command line or the MCP server) sends requests to Google,
  the GUI does not start the search. It shows which program has the lock. See
  [One search at a time](#one-search-at-a-time).

### The results

- The results have four views. Select a view in the toolbar:
  - **Trip:** the trip at the top, **Other dates**, **Leave home on** and the lists of all options.
  - **Calendar:** the date grid, with the selected round trip at the right. See [The date grid](#the-date-grid).
  - **Hubs:** the option with the lowest price through each hub. Click a row to see its flights in
    the lists of the **Trip** view.
  - **Direct:** the nonstop flights from home to the destination and back, compared with the trips
    through a hub: the lowest round trip of each type, the lowest price for each date and direction
    (with the difference), and a list of the direct flights. The filter bar applies to them too.
    The option **Compare with direct flights** (in **More options**, on by default) adds one request
    for each date and direction; the estimate shows these requests, for example "(17 for the direct
    flights)". If a search has no direct flights, the **Direct** button is off, and its tip tells why.
    The CSV and JSON downloads include the direct flights (in the CSV file, the hub is empty).
- **The trip at the top** shows the lowest round trip as a timeline: the date of each flight, the
  times on the line, the airport codes below the times, the flight numbers, the stay at the hub and
  the price of each direction. Above it, the price line also gives the nights at the destination.
  - One ticket has one line through the hub.
  - Two tickets have a dotted line at the hub. There, you collect your bags and check in again.
  - In a narrow window (and in the **Calendar** view), the route is a vertical timeline.
- **Other dates** shows the four lowest round trips on other dates. **Leave home on** shows the
  lowest round trip for each date to leave home. Click one to see that trip at the top.
  - When a search ends, the lines of the route draw from home to the destination. If your system
    reduces motion, nothing moves.
- **When each flight is.** All the results use one format: the day, the time of takeoff and the
  time of landing, for example **Sun 20 Dec 07:15 → 11:20**. All times are local times at the
  airports, as on your ticket.
  - **+1** after a time: the flight lands on the next day. Put the pointer on the mark to see the
    date. In the trip at the top, that date is also above the time.
  - The stay at the hub gives the time between the flights, for example **2h50 in Rome**. With
    nights, it also gives the hours, for example **1 night in Vienna** and **24h15 between the
    flights**. A landing at the hub at 00:00–05:59 counts as the night before.
  - In the tables, each flight shows its date. The **Trip** column shows the date that you leave
    and the date that you land, for example **Tue 15 Dec → Wed 16 Dec**.
  - **Hubs** and the tips of the date grid show each direction from the first takeoff to the
    last landing, for example **Sun 20 Dec 07:15 → Tue 22 Dec 09:15**.
- The lists in the **Trip** view have two tabs: **Outbound** and **Return**. You can filter them by
  hub, date, days at the hub, ticket type and maximum price. You can sort them by price, departure
  time or travel time.
- One filter bar applies to all views: the trip at the top, the other dates, the lists, the date
  grid and the hubs. It has three dropdown lists with check boxes and the time filters:
  - **Home airport** selects the airports of your home city. It applies to the departure airport
    of the outbound trip and to the arrival airport of the return trip. It operates only when you
    search from a city code such as `LON`.
  - **Destination airport** selects the destination airports. It applies to the arrival airport of
    the outbound trip and to the departure airport of the return trip. It operates only when you
    search more than one destination airport.
  - **Airlines** shows all airlines in the results. Clear an airline (for example, Ryanair) to
    hide all options with a flight on that airline.
- **Time filters:** sliders with two handles select the time of the first takeoff and of the last
  landing: **Out: leave**, **Out: land**, **Back: leave** and **Back: land**. A one-way search has
  the two **Out** sliders.
  - The scale is from 00:00 to 24:00, in steps of 15 minutes, in the local time of each airport.
    Above each slider, the GUI shows the selected times, for example **06:00–14:30**.
  - When you move a handle, the page changes immediately: the trip at the top, the other dates,
    the lists, the date grid and the hubs. The GUI sends no request to Google for this.
  - Keyboard: the arrow keys move a handle 15 minutes. **Page Up** and **Page Down** move it one
    hour. **Home** and **End** move it to the ends. A click on the rail moves the nearest handle.
  - The scale is the time on the clock. Thus a landing at 00:40 (the next day) is at the left end.
    To hide the landings in the night, move the left handle of the landing, for example to 06:00.
  - To show all times again, use **All times** next to the sliders, **Clear** in the line above the
    date grid, or **Clear the filters** at the top.
  - The GUI keeps the times for your next search.
- A filter that is not **All** has a blue mark on its label. Thus no filter hides options without a sign.
- If the round trip at the top uses different airports, a **Different airports** line gives them.
- The **ⓘ** buttons give an explanation of one-ticket connections, of the return airports and of
  **One row per date, hub and stay**.
- Each flight number opens the website of the airline that sells the ticket, in a new tab. Thus
  the results stay on the page. Two tickets have two links, often to two airlines. One ticket with
  a connection has one link: the airline that sells the ticket. The small **Google Flights** links
  open the Google Flights search, also in a new tab. In the **Hubs** view, the airline names are
  links. For the airlines that Bermuda can link to, see [Links to the airlines](#links-to-the-airlines).
- With **Rank by estimated total cost**, each option shows the Google fare and the estimated total,
  with the extra costs below it. The views, the sort order and the trip at the top use the estimated total.
- To download all options, use **CSV** or **JSON** at the bottom of the page.
- The first search can take some minutes. The page shows the progress: the pages done of the
  estimate, the time, and a bar for each part of the search. Bermuda keeps the pages
  from Google in a cache for 6 hours. Thus a new search with different filters, stays or dates
  in the same range is immediate.
- During a round-trip search, the page shows the outbound options when the outbound search ends.
  The return search continues above them. The grid then shows the lowest outbound price for each
  date. You can filter and sort the outbound options. At the end of the search, the page shows the
  round trips, and it keeps your outbound filters. If the search stops, the outbound options stay.

### Share a trip

One person often searches, and a different person books or travels. The **Share** button at the right of the price
of the trip (in the Trip view and in the Calendar view) has two actions. Both use the trip that the page shows, after
your filters and your selected dates. They also work for a one-way search.

- **Copy as text**: the trip goes on the clipboard, for WhatsApp, Messages or an email. For each direction: each flight
  with its date, the local times, the airports, the flight number, the airline and the price; the stay at the hub
  ("1 night in Milan, 13h40 between the flights"); and for two tickets, the self-transfer note. Then the total for
  all passengers and the links to book each ticket (the airline website, else Google Flights).
- **Download a calendar file (.ics)**: one event for each flight ("FR 2289 STN → BGY", at the departure airport,
  with the booking link and the ticket note), and one event for each stay with nights at the hub. The stay does not
  block your calendar.

Time zones: Google Flights gives local times without a time zone. Bermuda finds the IANA time zone of each airport
from a small table (module `timezones`): the zone of the country for the countries with one zone, and a zone for each
airport where this is not sufficient (the Canary Islands, the Azores and Madeira, and the large airports of the USA,
Canada, Russia, Australia, Brazil, Mexico and Indonesia). Each event has the local time with its zone
(`TZID=Europe/London`), and the file has the rules of each zone (VTIMEZONE, made from Python's `zoneinfo`). Thus your
calendar shows each flight at the correct time in all time zones. If Bermuda does not know the zone of an airport,
that event uses the times of the ticket in all time zones ("floating" time), and its description says so. On
Windows, Python has no time-zone data: install `tzdata` (`pip install tzdata`), else all events use floating times.

### The date grid

- Each row is a date to leave home. Each column is a date to leave the destination.
  Each cell shows the lowest price for a round trip on these two dates.
  A cell with a dot (·) has no option. Put the pointer on a cell (or move to it with the
  keyboard) to see the two trips with their dates and times, or the reason for an empty cell.
- For a one-way search, the grid has one row: the lowest price on each date.
- The color shows the price. Each of the five colors contains approximately the same number of
  cells. A stronger color is a lower price. The legend above the grid gives the price range of
  each color. A ring shows the lowest price.
- The line above the grid shows the settings that change the prices: the days at the hub, the
  time filters, the land-by dates, the maximum price and the other filters.
- Click a cell to see the round trip of those two dates at the right of the grid. The lists of the
  **Trip** view then show only the options for those dates. To remove the filter, click the cell
  again, or click **Clear the dates**.
- Click a date in the header to filter only one direction.
- The grid uses the same options as the lists. The filter bar changes the grid too.
- For a large grid (for example, 14 × 14 dates), the grid scrolls, and the dates stay in view.

### Recent searches

Bermuda keeps each search of the GUI that ends. Click **Recent** in the toolbar to see the list.

- Each search shows the route and the dates, the last lowest price and the dates of that trip,
  the change since the run before and the time of the last run. For a round trip, the price is the
  lowest round trip, with the rules of the date grid. For a one-way search, it is the lowest
  outbound price.
- A small chart shows the lowest price of each run over time. Put the pointer on the chart to see
  the highest, the lowest and the last price.
- Click a search to put its settings in the form. The search does not start: push **Search**.
- **Remove** removes a search and its price history.

Two searches are the same search if they have the same settings: the route, the date ranges, the
days at the hub, the zone and the hubs, and the other options that change the results (for example
the currency, the passengers or the maximum price). A new run of the same search adds a point to
its chart. The filters of the results are not settings of the search. The ranking by estimated
total cost is not a setting either, because it does not change the prices.

The list is in the file `~/.cache/bermuda/history.sqlite3` (or `$XDG_CACHE_HOME/bermuda`) on your
computer. It is a different file from the page cache: when you delete the cache, the list stays.
The file keeps the last 40 searches, and the last 120 runs of each search. `bermuda-gui` and the
Mac app use the same file. The searches of the MCP server do not go into the list.

In the terminal, `bermuda history` shows the saved searches, and `bermuda history --clear`
removes them all.

### Price watch

You can watch the price of a saved search: Bermuda then checks it automatically and tells you when
it is at your target price or below it.

1. Click **Recent**, then **Watch the price** on a saved search.
2. Bermuda examines the size of the search. It sends no request for this. If the search is too
   large, the list tells you why.
3. Enter your target, for example "Tell me when the round trip costs £120 or less", and push
   **Watch**.

- **When Bermuda checks:** once or twice a day (the setting at the end of the list), and when you
  push **Check now**. In the Mac app, the checks run only while the app is open. In `bermuda-gui`,
  they run only while `bermuda-gui` runs: keep its terminal window open. When the program starts
  again, a check that is late runs soon.
- **A check is a normal search** with the saved settings. It adds a point to the chart of the
  search. A search of your own with the same settings also adds a point, and the next check is a
  day (or half a day) after it.
- **The notification:** when the lowest price is at the target or below it, Bermuda shows a
  notification, and **Recent** gets a mark with the number of new prices. A lower price later gives
  a new notification. The same price does not. A fall of 15 % or more (and of 10 or more) since the
  run before also gives a notification. On macOS, the notification comes from `osascript`, thus
  macOS can show it as a notification of Script Editor, and it can ask you to allow these
  notifications. On Linux, Bermuda uses `notify-send` if it is installed.
- **The rules, because each check sends requests to Google:**
  - Bermuda watches only a small search: 150 requests or fewer, from the estimate without the cache.
    Use fewer dates, fewer hubs or fewer days at the hub for a larger trip.
  - Bermuda watches 5 searches at most. It checks one search at a time, with a pause between
    two checks.
  - A check reuses the cache, and it takes the search lock (see
    [One search at a time](#one-search-at-a-time)). If a different search has the lock, the check
    tries again 15 minutes later.
  - A check never starts during your own search. If you start a search during a check, the check
    stops at once and tries again later.
  - If Google limits the requests or shows a consent page (in a check or in your own search), the
    price watch stops until the next day.
- **Stop watching** removes the watch. **Remove** removes the search and its watch.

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
4. **Lowest-price round trip for each pair of dates:** a compact grid of outbound dates (rows) and
   return dates (columns). `*` shows the lowest price. `—` shows a pair of dates with no option.
   A 14 × 14 grid needs approximately 70 characters. If the grid is too wide for the terminal,
   Bermuda shows the five pairs of dates with the lowest prices. For a one-way search, the grid
   has one row. With total cost on, the grid shows the estimated totals.
5. The round trip with the lowest price, with all its flights. If the airports are different,
   a **Different airports** line gives them.

In terminals that support links, each flight number is a link to the Google Flights page.
`--csv trips.csv` and `--json trips.json` save all options, not only the top rows. They also have
the [links to the airlines](#links-to-the-airlines): in the CSV file, the columns `leg1_airline_link`
and `leg2_airline_link`; in the JSON file, `airline_link` in each leg.

The JSON file also contains `date_grid`, with the same prices as the grid:

- `outbound_dates` and `return_dates`: all dates in the two ranges. `return_dates` is `null` for a one-way trip.
- `prices`: for a round trip, `prices[i][j]` is the lowest total price to leave home on
  `outbound_dates[i]` and to leave the destination on `return_dates[j]`. For a one-way trip,
  `prices[i]` is the lowest price on `outbound_dates[i]`. `null` means that there is no option.
- `outbound_by_date` and `return_by_date`: the lowest price for each date in each direction.
- `lowest`: the lowest price in the grid.

### Options

| Option | Function |
|---|---|
| `--zone gulf` | Use the hubs and the rules of this [hub zone](#hub-zones). The default is `schengen`. |
| `--list-zones` | Show the zones and the location of the user zone file, then stop. |
| `--via DE,AT,MUC,MIL` | Search only these hubs. You can use country codes, airport codes and metropolitan-area codes. The default is all hubs of the zone. For the zone `schengen`, this is approximately 130 airports. To see them, use `--list-hubs`. |
| `--same-dest-airport` | The return leaves from the airport where the outbound trip landed. By default, it can leave from a different destination airport (an open-jaw trip). |
| `--same-home-airport` | The return lands at the airport where the outbound trip started. By default, it can land at a different home airport. |
| `--exclude IT,BVA` | Do not use these hubs. This option applies after `--via`, in all zones. Bermuda does not use the country of the destination, except with `--allow-dest-country`. |
| `--any-hub` | The old name for `--zone any`. Without `--via`, Bermuda searches the Schengen hubs and approximately 20 hubs out of the Schengen area (IST SAW BEG TIA SKP TGD TIV SJJ PRN LCA PFO DUB RMO and more). With `--via`, you can use all airport codes and country codes, for example `--any-hub --via TR,BEG,DE`. |
| `--allow-dest-country` | Also use hubs in the country of the destination, for example ATH for SKG. Bermuda never uses the destination airport as a hub. |
| `--min-connection 150` | The minimum number of minutes between two separate tickets on the same day. The default is the value of the zone: 150 minutes, or 240 minutes for `gulf`. |
| `--airport-change 120` | Extra minutes when the next flight leaves from a different airport in the same city, for example land at BGY and leave from MXP (default: 120). To use only one airport, use `--no-airport-change`. |
| `--no-one-ticket` | Show only self-transfer options. |
| `--exclude-airline FR,"Wizz Air"` | Remove all options with a flight on these airlines. Use IATA codes or names (full words, upper case or lower case). You can use this option more than one time. |
| `--max-price 250` | Remove the options with a higher total price than this, for each direction. |
| `--cabin-bag` | Show only fares with a cabin suitcase (a large cabin bag) in the price, one for each adult and child. See [Bags](#bags). |
| `--total-cost` | Show an estimated total for each option (the fare plus your costs), and sort by it. Off by default. See [Estimated total cost](#estimated-total-cost). |
| `--costs FILE`, `--checked-bags 1` | The cost file for `--total-cost` (default: `~/.config/bermuda/costs.json`), and the number of checked bags for all passengers. `--checked-bags` replaces the value in the file. |
| `--nights 7`, `--nights 5-9` | The nights at the destination for a round trip (see [The search form](#the-search-form)). The default is no limit. It sends no more requests. |
| `--max-connection 360` | The maximum minutes between the two flights of a connection on the same day, for the two types of trip. It does not apply to nights at the hub. The default is no limit. |
| `--currency EUR`, `--adults 2` | The currency and the number of adults. |
| `--children 1`, `--infants-seat 1`, `--infants-lap 1` | Children (2 to 11 years), infants in their own seat and infants on a lap (under 2 years). Each infant on a lap must have one adult. The maximum is 9 passengers in all. The prices are for all passengers. |
| `--cabin business` | The cabin class: `economy` (the default), `premium` (premium economy), `business` or `first`. |
| `--workers 3 --interval 0.7` | The rate of requests. If Google limits the requests, decrease `--workers` or increase `--interval`. |
| `--cache-hours 6`, `--refresh` | The cache for the Google pages is in `~/.cache/bermuda/`. |
| `--plan` | Show the estimate for the search (requests, pages in the cache and time), then stop. Bermuda sends no requests to Google. See [Plan a search](#plan-a-search). |

If a different Bermuda search sends requests to Google, `bermuda` does not wait. It shows that
search and stops with exit code 75. See [One search at a time](#one-search-at-a-time).

Because of the cache, a new search with a different `--stay`, `--min-connection`, `--top`,
`--max-price` or flight time shows the results immediately. If a search stops (for example,
because Google limits the requests), the next search continues from that point.
The flight times filter the results from Google. They do not change the query. But a limit can
remove some queries that follow. Thus, if you make a limit wider, Bermuda can read some more pages.

### Plan a search

Before each search, Bermuda shows an estimate:

```
Requests to Google: 264 to 379, and 0 pages from the cache. Time: about 4 to 5 minutes (3 workers, 0.7 s between requests).
```

- To see the estimate and stop before the search, use `--plan`. Bermuda sends no requests to Google.
- The estimate uses the search plan and the cache. The pages in the cache give real flights.
- The queries to the second leg depend on the hubs that the first queries find. Thus the estimate
  gives a range. The minimum is for no flights in the pages that are not in the cache. The maximum
  is for flights to all hubs. If the cache has the first queries, the estimate is exact.
- If Google sends 100 results for a query, Bermuda divides the query and sends some more requests.
  The estimate does not include these requests.
- The time is the number of requests × the interval (`--interval`, with its random spread),
  or approximately 2 seconds for each page ÷ `--workers`. Bermuda uses the longer time.

## Use Bermuda from an AI agent

Bermuda has an MCP server, `bermuda-mcp`. With it, Claude, ChatGPT, Cursor, VS Code and other AI
agents can do a search for you. Ask in plain words, for example: "Find me a low-cost return trip
from London to Thessaloniki. Out 15–22 Dec, back 7–15 Jan."

For Claude Desktop, you install a bundle with a double-click. You do not use a terminal.
For the instructions, see [docs/agents.md](docs/agents.md).

## One search at a time

Only one search on your computer can send requests to Google at a time. Two searches from the
same network at the same time make a rate limit or a "Verifying…" bot check more probable.
The command line (`bermuda`), the GUI (`bermuda-gui`), the Mac app (`bermuda-app`) and the MCP
server (`bermuda-mcp`) use the same lock file for this: `~/.cache/bermuda/search.lock` (or `$XDG_CACHE_HOME/bermuda/search.lock`).
The lock file does not move with `--cache-file`.

- A search takes the lock before its first request to Google. It releases the lock when its
  requests end, also when it stops because of an error or Ctrl-C.
- A search that reads only the cache does not need the lock. The estimate and `--plan` never take it.
- If a different program has the lock, the new search does not start. The message gives that
  program, its process ID and its start time, for example
  `bermuda-gui (process 4242), started at 14:05`. Wait until that search ends, and then start
  your search again.
  - The command line stops with exit code 75. It does not wait.
  - The GUI shows the message below the **Search** button.
  - The MCP server tells the agent to wait 2 minutes, and then to try again.
- The operating system keeps the lock, not the file. If a program stops (also after a crash),
  the operating system releases its lock. Thus a lock from a program that stopped does not block
  a search. You do not have to delete the file.
- In the GUI and in the MCP server, a new search replaces the search that runs. The new search
  waits some seconds until the old search stops and releases the lock.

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
   round trip is the lowest-price outbound option and the lowest-price return option. The return
   must leave after the outbound trip lands. If the date ranges overlap and the two options do
   not agree, Bermuda uses the lowest-price pair that agrees.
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
its own Google Flights links. With children, Bermuda asks for one cabin bag for each adult and each
child. An infant gets no cabin bag.

The cabin class and the passengers also change the Google query. Thus each combination has its own
pages in the cache. Economy and adults only give the same query as before.

## Links to the airlines

Bermuda reads the prices from Google Flights, but you book on the website of the airline. For each
ticket, Bermuda makes a link to the airline that sells the ticket (`src/bermuda/airlines.py`):

- **The search of the airline**, with the route, the date and the number of adults: Ryanair,
  Wizz Air, British Airways, KLM, Air France, Norwegian, Eurowings and Pegasus. Air France and
  Eurowings fill in the search form. On the first visit, KLM and Air France can show the form
  after the cookie question.
- **The booking page of the airline**, for approximately 40 other airlines, for example easyJet,
  Vueling, Lufthansa, Austrian, SWISS, Aegean, SKY express, ITA Airways, Turkish Airlines, Jet2,
  Transavia and Volotea. Their websites do not put the search in the address, or a security check
  stops the link. Enter the route and the date on that page.
- **No link** for an airline that is not in the table. Then the flight number opens Google Flights.

Some airlines sell the tickets of other airlines of the same group. For example, a Lufthansa City
Airlines flight (VL) links to Lufthansa, and Wizz Air UK (W9) links to Wizz Air. A ticket with a
connection links to the airline of the first flight. The links open the UK English version of the
websites. The airlines change their websites. If a link stops working, tell us (see
[CONTRIBUTING.md](CONTRIBUTING.md)).

## Estimated total cost

The lowest fare is not always the lowest cost. For example, a trip with two tickets has two bag
fees, and a night at the hub can need a hotel. Bermuda can add your own estimates of these costs
to the fare. This function is off by default.

> **CAUTION:** The estimated totals are estimates, not prices. Bermuda does not know the fees of
> the airlines. Airline fees change, and they are different for each route and date. Examine the
> fees on the website of the airline before you book.

To use the function:

- In the GUI, open **Estimated total cost**. Enter your values, then push **Save the costs**.
  Select **Rank by estimated total cost**, then push **Search**.
- On the command line, write the cost file (see below). Then use `--total-cost`:

  ```bash
  bermuda --to SKG --depart "15-22 Dec" --return "7-15 Jan" --total-cost --checked-bags 1
  ```

Bermuda adds these costs to the Google fare of each option:

| Cost | Calculation |
|---|---|
| Checked bags | The number of checked bags × the fee of the airline, for each ticket. Two tickets have two fees. One ticket has one fee, also with a connection. If one ticket has two airlines, Bermuda uses the higher fee. |
| Nights at the hub | The cost of one night × the number of nights at the hub. A landing at the hub between 00:00 and 05:59 adds one night (see **Night landings** in [Use the command line](#use-the-command-line)). |
| Change of airport | The cost for each change of airport in the same city, for example BGY → MXP. You can set a different cost for each pair of airports. |
| Travel time | Your value for each hour from the first takeoff to the last landing. This time includes the time at the hub. The default is 0 (not used). |

The results show the Google fare without changes, the extra costs, and the estimated total.
Bermuda sorts the options by the estimated total. The hub table, the date grid and the best round
trip also use the estimated total. `--max-price` applies to the fare.
The terminal output and the GUI show the caution above next to the totals.

### The cost file

By default, the file is `~/.config/bermuda/costs.json`. To use a different file, use
`--costs FILE` (also with `bermuda-gui`). The GUI writes this file when you push **Save the costs**.
This is an example:

```json
{
  "currency": "GBP",
  "checked_bags": 1,
  "bag_fees": {"XX": 25, "YY": 40},
  "other_bag_fee": null,
  "night_cost": 60,
  "airport_change_cost": 15,
  "airport_change_costs": {"BGY-MXP": 20},
  "hour_value": 0
}
```

- All values are for all passengers together, in the currency of the file. If the currency of the
  search is different, Bermuda stops. Bermuda does not convert currencies.
- `checked_bags` is the number of checked bags for all passengers. `--checked-bags N` replaces
  this value for one search.
- `bag_fees` gives the fee for one checked bag on one ticket, for each airline code. The code is
  the first part of the flight number, for example `FR` for `FR 730`.
- `other_bag_fee` is the fee for the airlines that are not in `bag_fees`. If the value is `null`,
  Bermuda does not add bags for these airlines. Bermuda then shows `?` after the total, and it
  gives a warning with the names of the airlines.
- Keys that start with `_` are notes. Bermuda ignores them. Bermuda stops if a key is not known,
  because a spelling error can give incorrect totals.

Bermuda does not supply airline fees. The fees for checked bags change, and they are different for
each route, date and bag weight. Find the fees on the website of each airline. The example file
[docs/costs.example.json](docs/costs.example.json) uses XX and YY, which are not airlines.

**With `--cabin-bag`:** the Google fare includes the cabin suitcase. Bermuda adds only the fees
for checked bags. Google can show a fare type that also includes a checked bag (for example, with
some full-service airlines). Bermuda cannot see this. If your fare includes a checked bag, set the
fee for that airline to 0.

**Travel time:** Bermuda uses the local times of the airports. Thus the travel time is not exact if
the two ends of the trip are in different time zones. The error is the same for all options in one
direction, and for a round trip the two errors cancel.

**CSV and JSON:** with `--total-cost`, the CSV file has these extra columns: `bags_cost`,
`nights_cost`, `airport_change_cost`, `time_cost`, `estimated_total` and `no_bag_fee`. The column
`total` stays the Google fare. In the JSON file, each option has an `estimate`, and the query has
the cost values. `cheapest_round_trip` stays the round trip with the lowest fare.
`lowest_estimated_round_trip` is the round trip with the lowest estimated total.

Without `--total-cost`, Bermuda does not read the cost file, and the output does not change.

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
- **The zones other than `schengen` are slower.** These zones have more hubs or busier hubs, for
  example Istanbul, Doha and Dubai. Thus Google more often shows its limit of 100 results, and
  Bermuda must divide more queries. Google also sends the "Verifying…" bot check more often.
  Thus the search is slower, and it can stop before the end. The long-haul zones, for example
  `gulf`, have this problem most. Use fewer dates, fewer hubs or `--no-one-ticket`. For these
  zones, the command line shows a caution, and the GUI shows it below **Zone**.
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
- The zone `schengen` (`src/bermuda/zones.json`) shows the members at the end of 2026.
  These include Bulgaria and Romania (full members from January 2025) and Croatia.
  Cyprus will possibly join in 2027. Until then, LCA and PFO are in the zone `non-schengen`.
  The zones contain only data. To change them, use a [user zone file](#add-or-change-zones).
- On internal Schengen flights, you must have an identity document. Some member states use
  border checks on internal borders for a limited time.

## Development

To run the tests, do this command:

```bash
uv run pytest
```

The tests use a fake Google backend and recorded data. They do not connect to the network.
For the rules for contributions, see [CONTRIBUTING.md](CONTRIBUTING.md).

To work on the GUI, start the dev server. It uses fake flights and temporary folders, and it
sends no requests to Google:

```bash
uv run python scripts/dev_gui.py
```

Then open `http://127.0.0.1:8766`. The destination airport selects the state of the page: `SKG`
for the results, `CFU` for no round trip, `RHO` for a rate limit, `HER` for an error and `JTR` for
a search lock that a different program has. For the Recent list, `--demo-history` adds saved
searches with runs over the last two weeks, and `--drift` changes the prices for each new search.
The price watch runs with the fake flights: its notifications go to the terminal, or to the
system with `--notify`. `--app` opens the page in the window of the Mac app (use
`uv run --extra app`).

The modules in `src/bermuda/` are:

- `service.py`: runs one full search. The CLI, the GUI and the MCP server use this module.
- `searchlock.py`: the search lock. Only one search on the computer sends requests to Google at a time.
- `gui.py` and `static/index.html`: the local web GUI. They use only the standard library and plain JavaScript.
- `desktop.py`: the GUI in its own window (`bermuda-app`, and `Bermuda.app` on macOS). It needs pywebview.
- `history.py`: the saved searches of the GUI (Recent) and their price history, and `bermuda history`.
- `watch.py`: the price watch: the schedule, the rules for the checks and the notifications.
- `google.py`: encodes the queries, parses the pages and controls the rate of requests.
- `search.py`: plans, groups and divides the queries.
- `combine.py`: joins the legs into options.
- `report.py`: makes the tables and the exports.
- `airlines.py`: the links to the websites of the airlines.
- `costs.py`: the cost file and the estimated total cost.
- `airports.py`: the airport data and the hub lists for a search.
- `zones.py` and `zones.json`: the hub zones and their rules, and the user zone file.
- `mcp_server.py` and `places.py`: the MCP server for AI agents, and the airport names that it finds.

## License

Copyright (C) 2026 Vasilis Siomos.

Bermuda is free software. You can redistribute it and change it under the terms of the
GNU General Public License, version 3 or (at your choice) any later version.
Bermuda comes with no warranty. For the full terms, see [LICENSE](LICENSE).
