# Use Bermuda from an AI agent

Bermuda has an MCP server, `bermuda-mcp`. MCP (Model Context Protocol) is the standard that AI
agents use to connect to tools. With the server, Claude, ChatGPT, Cursor, VS Code and other agents
can do a Bermuda search for you. You ask in plain words. The agent finds the airport codes,
starts the search, waits for the results, and shows you the options with the links to the airlines
and to Google Flights.

- [Claude Desktop](#claude-desktop): install a bundle with a double-click. You do not use a terminal.
- [Claude Code](#claude-code), [Cursor and VS Code](#cursor-and-vs-code): add the server to the configuration.
- [ChatGPT](#chatgpt): ChatGPT needs a public HTTPS address. Read the warnings first.

> **CAUTION:** Bermuda reads the public web pages of Google Flights. Google can block your IP
> address for some time if you send too many requests. The server has limits to prevent this (see
> [Guardrails](#guardrails)). Do not increase these limits more than necessary.

## What to ask

Give the origin, the destination and the dates. A range of dates usually finds lower prices.

- "Find me a low-cost return trip from London to Thessaloniki. Out 15–22 Dec, back 7–15 Jan."
- "Do the same search, but with a cabin suitcase in the price, in euros."
- "I do not want to stay a night at the hub."
- "Do not use Ryanair."
- "Show me the lowest price for each pair of dates."
- "Fly me to any airport in Greece." (The agent uses the country code `GR`.)
- "I must come back to the same airport, because my car is there."
- "Find a trip from London to Bangkok through the Gulf." (The agent uses the zone `gulf`.)
- "Include my checked bag and the hotel nights in the total." (The agent uses your cost file.)
- "Stop the search."

A search takes some minutes. The agent tells you the progress. If you did not give the dates, the
agent asks for them.

Before you book, read the warnings that the agent gives you:

- **2 tickets is a self-transfer.** If the first flight is late and you miss the second flight,
  the airline does not help you.
- **The prices come from Google Flights, and they can change.** Make sure that the price is
  correct on the website of the airline.
- **A round trip can use different airports.** With more than one airport at one end (for
  example all London airports, or SKG and ATH), the return can leave from a different airport, or
  land at a different airport at home. The agent tells you when this occurs. If you want the
  same airport, ask for it.

## Claude Desktop

Claude Desktop installs Bermuda from one file, `bermuda-<version>.mcpb` (an "extension" or "bundle").
The same file works on macOS and Windows.

### Get the file

Ask the person who gave you Bermuda for the file `bermuda-<version>.mcpb`. (To make the file
yourself, see [Make the bundle](#make-the-bundle).)

### Install the extension

1. Install [Claude Desktop](https://claude.ai/download), and log in.
2. Double-click the file `bermuda-<version>.mcpb`. You can also drag the file into the Claude Desktop window.
   Another method: open **Settings > Extensions > Advanced settings**, and then click **Install Extension**.
3. Claude Desktop shows the extension "Bermuda flight search". Click **Install**.
4. Claude Desktop shows the settings of the extension:
   - **Currency**: the currency of the prices, for example `GBP`, `EUR` or `USD`.
   - **Maximum requests for each search**: keep the default (500).
5. Make sure that the extension is enabled.

The first start can take one minute. During this time, Claude Desktop installs Python and the
libraries that Bermuda uses. Your computer must be connected to the internet.

### Do a search

1. Start a new chat.
2. Type your question, for example: "Find me a low-cost return trip from London to Thessaloniki.
   Out 15–22 Dec, back 7–15 Jan."
3. Claude can ask for permission to use a Bermuda tool. Allow it.
4. Wait some minutes. Claude shows the options with the lowest price and the links.

### If there is a problem

- **Claude shows an error when the extension starts:** wait one minute, and then restart Claude Desktop.
  The first start installs the libraries, and this can take more time than Claude waits.
- **Claude says that it cannot find "uv", or it cannot install the extension:** your version of
  Claude Desktop cannot use this type of extension. Update Claude Desktop. If the problem continues,
  install [uv](https://docs.astral.sh/uv/), and then restart Claude Desktop.
- **Claude says that Google limits the request rate:** wait 10 minutes. Then ask again. The cache keeps the
  pages that Bermuda received. Thus the next search continues from that point.
- **Claude says that the search needed more requests than the limit:** ask for a shorter range of dates.
- **Claude says that a different Bermuda search sends requests to Google:** the Bermuda GUI or the
  `bermuda` command on this computer does a search. Only one search at a time can send requests.
  Wait until that search ends. Then ask again. The message gives the program and its start time.

## Claude Code

1. Install [uv](https://docs.astral.sh/uv/).
2. Add the server for all your projects:

   ```bash
   claude mcp add --scope user bermuda -- uvx --from "bermuda[mcp] @ git+https://github.com/siomvas/bermuda" bermuda-mcp
   ```

3. To set the currency or the request limit, add `-e` options after the name:

   ```bash
   claude mcp add --scope user bermuda -e BERMUDA_CURRENCY=EUR -e BERMUDA_MAX_REQUESTS=500 -- uvx --from "bermuda[mcp] @ git+https://github.com/siomvas/bermuda" bermuda-mcp
   ```

In a clone of the repository, use the code of the clone:

```bash
claude mcp add bermuda -- uv run --directory /path/to/bermuda --extra mcp bermuda-mcp
```

## Cursor and VS Code

First, install the command `bermuda-mcp`:

```bash
uv tool install "bermuda[mcp] @ git+https://github.com/siomvas/bermuda"
```

Some editors do not find the commands in `~/.local/bin`. In this case, use the full path, for
example `/Users/you/.local/bin/bermuda-mcp`. To find the path, use `which bermuda-mcp` (macOS and
Linux) or `where bermuda-mcp` (Windows).

**Cursor:** add the server to `~/.cursor/mcp.json` (all projects) or to `.cursor/mcp.json` (one project):

```json
{
  "mcpServers": {
    "bermuda": {
      "command": "bermuda-mcp",
      "env": { "BERMUDA_CURRENCY": "GBP", "BERMUDA_MAX_REQUESTS": "500" }
    }
  }
}
```

**VS Code:** add the server to `.vscode/mcp.json` (one project), or use the command
**MCP: Open User Configuration** (all projects):

```json
{
  "servers": {
    "bermuda": {
      "type": "stdio",
      "command": "bermuda-mcp",
      "env": { "BERMUDA_CURRENCY": "GBP", "BERMUDA_MAX_REQUESTS": "500" }
    }
  }
}
```

Other agents that run a local command use the same command: `bermuda-mcp`, with no arguments.

## ChatGPT

ChatGPT (developer mode, on the web) connects only to a remote MCP server, with an HTTPS address.
It cannot start `bermuda-mcp` on your computer. Bermuda does not give a hosted server.
You can make a temporary tunnel from the internet to your computer. Read these warnings first:

> **WARNING:** Bermuda has no authentication. Each person who knows the address of the tunnel can
> use your server, and the searches go out from your IP address. Stop the tunnel when you do not use it.

- **All searches use one IP address.** With a tunnel, this is the IP address of your computer.
  The server limits the load (one search at a time, a limit of requests for each search).
- **Do not host Bermuda on a server.** A server in a data center has an IP address that Google
  blocks quickly. A public server also needs authentication (for example OAuth), and Bermuda does not have it.

To use a tunnel:

1. Start the server with Streamable HTTP. Give the host name of the tunnel with `--allow-host`.
   Without it, the server refuses the requests from the tunnel.

   ```bash
   bermuda-mcp --http --port 8000 --allow-host example-name.trycloudflare.com
   ```

2. Start a tunnel to `http://127.0.0.1:8000`. For example, with
   [cloudflared](https://developers.cloudflare.com/cloudflare-one/connections/connect-networks/):

   ```bash
   cloudflared tunnel --url http://127.0.0.1:8000
   ```

   The tunnel gives an address, for example `https://example-name.trycloudflare.com`. If the name is
   different from the name in step 1, stop the server and start it again with the correct name.
3. In ChatGPT on the web, turn on developer mode in the settings for apps and connectors.
4. Add a new connector. Give the address of the tunnel with `/mcp` at the end, for example
   `https://example-name.trycloudflare.com/mcp`. Select "No authentication".
5. Stop the tunnel and the server when you finish.

ChatGPT asks you to confirm each tool that can change data. The search tools are read-only. Only
`cancel_search` can ask for a confirmation. The names of the menus in ChatGPT can change. If you
cannot find them, read the ChatGPT help about developer mode.

## The tools

| Tool | What it does |
| --- | --- |
| `find_airports` | Finds the codes for a city, an airport or a country ("Thessaloniki" → SKG, "London" → LON). It does not use the network. |
| `estimate_search` | Gives the number of requests to Google and the time for a search, before it starts. It has the same inputs as `start_search`. It sends no requests: it reads only the page cache. |
| `start_search` | Starts a search and returns a `search_id` immediately. The inputs are the airports, the date ranges, the nights at the hub, the cabin bag, the currency and the other search settings (see [Search settings](#search-settings)). |
| `get_search` | Gives the progress. When the search is done, it gives the options with the lowest price, the links to the airlines and to Google Flights, the lowest total for each pair of dates, and the warnings. Each round trip tells if it uses different airports. Each call waits for a maximum of 20 seconds. |
| `cancel_search` | Stops a search. |

Each tool has an output schema. The result has structured data and a short text summary. The
errors tell the agent what to do next, for example "Wait 10 minutes. Do not start the search again now."

### Search settings

`start_search` and `estimate_search` have the same inputs. These inputs use the 2.0 functions of
Bermuda (see the [README](../README.md)):

| Input | What it does |
| --- | --- |
| `origin`, `destination` | Airport codes (`SKG`), city codes (`LON`) or 2-letter country codes (`GR`), with commas between them. A country code gives all the airports of the country that Bermuda knows. If a list has more than 10 airports, the result `notes` has a warning, because the search needs more requests. |
| `same_dest_airport` | `true`: the return leaves from the airport where the outbound trip landed. Default `false`. |
| `same_home_airport` | `true`: the return lands at the airport where the outbound trip started. Default `false`. |
| `zone` | The hub zone: `schengen` (the default), `non-schengen`, `any` or `gulf`, and the zones of your zone file (the server reads the file when it starts). The result `notes` has the caution of the zone. `any_hub` is the old name for `zone: "any"`, and it continues to work. |
| `total_cost` | `true`: rank the options by the estimated total cost, with the values in your cost file. Each option then has an `estimate`, and the warnings have the disclaimer. The estimated totals are not prices. |

By default, a round trip can be open-jaw: the return can use a different airport at the
destination or at home. Then the round trip has `different_airports: true` and `airport_notes`
(for example "you land at SKG, and the return leaves from ATH"), and the text summary has a
**Different airports** line. The date pairs (`date_pairs`) and the lowest round trip obey
`same_dest_airport` and `same_home_airport`.

**The cost file.** `total_cost` reads `~/.config/bermuda/costs.json` (or the file of `--costs`).
To edit the values, use the cost editor in the GUI (`bermuda-gui`), or write the file (see
[docs/costs.example.json](costs.example.json)). If there is no file, all extra costs are 0, and
the result tells the agent. The Claude Desktop bundle uses the same default file.

The server works with clients for the MCP versions 2026-07-28 and 2025-11-25 (and older).
The SDK does not support the tasks extension of MCP yet. Thus the agent asks `get_search` for the progress.

## Guardrails

The server keeps the load on Google low:

- Only one search runs at a time. The server refuses a second search until the first search stops.
- Only one search on the computer sends requests to Google at a time. The server, the Bermuda GUI and
  the `bermuda` command use the same lock file (`~/.cache/bermuda/search.lock`). If a different
  program has the lock, `start_search` does not start the search. Its error gives the program, the
  process ID and the start time, and it tells the agent to wait 2 minutes and then to call
  `start_search` again. If the other program takes the lock after the search starts, the search stops
  before its first request, and `get_search` gives the error code `busy`. A search that reads only
  the cache does not need the lock, and `estimate_search` never takes it. For more, see
  [One search at a time](../README.md#one-search-at-a-time).
- Each search has a maximum number of requests to Google (default: 500). The agent can set a lower
  limit, but not a higher limit. A page from the cache is not a request.
- After Google limits the request rate, the server refuses new searches for 10 minutes.
- The interval between requests and the number of workers are the defaults of Bermuda. The agent cannot change them.
- The server always uses the page cache (`~/.cache/bermuda`). The agent cannot ignore it.

## Settings

| Setting | Environment variable | Option |
| --- | --- | --- |
| The default currency (default: GBP) | `BERMUDA_CURRENCY` | `--currency EUR` |
| The maximum number of requests for each search (default: 500, from 10 to 3000) | `BERMUDA_MAX_REQUESTS` | `--max-requests 300` |
| The location of the page cache | | `--cache-file PATH` |
| The cost file for `total_cost` (default: `~/.config/bermuda/costs.json`) | | `--costs FILE` |
| Streamable HTTP, not stdio | | `--http` |
| The HTTP address and port (default: 127.0.0.1:8000) | | `--host`, `--port` |
| An extra host name for HTTP, for example a tunnel | | `--allow-host NAME` |

The options have priority over the environment variables.

## Make the bundle

The bundle uses the server type `uv` of the [MCPB format](https://github.com/modelcontextprotocol/mcpb)
(manifest version 0.4). Claude Desktop reads the `pyproject.toml` in the bundle, and it installs
Python 3.13 and the dependencies with uv.

We selected the type `uv` for these reasons:

- One file works on macOS (Apple silicon and Intel), Windows and Linux.
- The bundle contains no program files that the operating system must accept. A `binary` bundle
  (for example, from PyInstaller) needs one file for each platform, and macOS blocks a program
  that has no Apple signature. Antivirus software also often blocks PyInstaller programs.
- The type `python` needs the dependencies in the bundle. Bermuda uses `primp`, which has compiled
  code for each platform. Thus a `python` bundle also needs one file for each platform.

The disadvantages: the first start needs the internet and takes more time, and the type `uv` is
newer than the other types.

To make the bundle, do this command in a clone of the repository:

```bash
uv run --frozen python scripts/build_mcpb.py
```

The script writes `dist/bermuda-<version>.mcpb`. The CI also makes the bundle for each push. You
can download it from the workflow run (the artifact `bermuda-mcpb`).

To examine the manifest, use the MCPB command-line tool:

```bash
npx -y @anthropic-ai/mcpb@2.1.2 validate build/mcpb/manifest.json
```

To examine the server, use the [MCP Inspector](https://github.com/modelcontextprotocol/inspector):

```bash
npx -y @modelcontextprotocol/inspector@2.16.0 --cli uv run --extra mcp bermuda-mcp --method tools/list
```
