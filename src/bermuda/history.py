"""Saved searches and their price history: the Recent list of the GUI.

Each search that ends in the GUI becomes a saved search. Bermuda keeps the settings of the search (the form
values) and, for each run, the lowest prices: the time of the run, the lowest round trip and its dates, the
lowest outbound price, the lowest return price, the currency and the number of options. A check of a watched
search (see the module watch) also adds a run.

Two searches are the same search if they have the same normalized settings (see ``settings_of``): the
route, the date ranges, the days at the hub, the zone and the hubs, and the other options that change the
results. The filters of the results in the page are not settings of the search. The ranking by estimated
total cost is not a setting either, because it does not change the flights or their prices.

The data is in the SQLite file ``history.sqlite3`` next to the page cache (``~/.cache/bermuda/history.sqlite3``,
or ``$XDG_CACHE_HOME/bermuda/history.sqlite3``). It is not in the cache file, because the cache is temporary:
the pages expire after some hours, you can delete the cache file at any time, and ``--cache-file`` can move it.
The saved searches stay when you delete the cache. The file has a schema version (``PRAGMA user_version``).
A program that finds a newer version does not change the file.

``bermuda history`` shows the saved searches in the terminal, and ``bermuda history --clear`` removes them.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sqlite3
import threading
import time
from collections.abc import Sequence
from datetime import date, datetime
from pathlib import Path
from typing import Any

from .cache import default_cache_path
from .combine import date_matrix
from .models import Option
from .service import SearchOutcome, SearchParams, airline_tokens, same_airports, zone_of

SCHEMA_VERSION = 1
"""The version of the tables. Increase it when the tables change, and add the change to ``History._migrate``."""

MAX_SEARCHES = 40
"""The file keeps this number of saved searches. It removes the oldest searches that are not watched."""

MAX_RUNS = 120
"""The file keeps this number of runs for each search (about two months with two checks each day)."""

POINTS = 60
"""The number of runs that the page receives for the chart of each search."""

TIME_FIELDS = ("out_leave_after", "out_land_by", "back_leave_after", "back_land_by")


class HistoryError(Exception):
    """Bermuda cannot read or write the history file. The message tells the user what to do."""


def default_history_path() -> Path:
    return default_cache_path().parent / "history.sqlite3"


# --------------------------------------------------------------------------- the same search


def _codes(text: str | None) -> list[str]:
    """Return the codes of a text such as "stn, LGW,BGY" as a sorted list without duplicates."""
    return sorted({t for t in re.split(r"[\s,]+", (text or "").upper()) if t})


def _iso(value: date | None) -> str | None:
    return value.isoformat() if value else None


def settings_of(params: SearchParams) -> dict[str, Any]:
    """Return the settings that make a search different from other searches, in a normalized form.

    The order of the codes, their case and the spaces do not change the result. The settings that do not
    change the flights or their prices are not in the result: the ranking by estimated total cost, the
    cost values, "Read new prices from Google", the language and the speed of the search.
    """
    return {
        "origin": _codes(params.origin),
        "dest": _codes(params.dest),
        "depart": [params.depart[0].isoformat(), params.depart[1].isoformat()],
        "return": [params.ret[0].isoformat(), params.ret[1].isoformat()] if params.ret else None,
        "stay": [params.stay[0], params.stay[1]],
        "zone": zone_of(params),
        "via": _codes(params.via) or None,
        "exclude": _codes(params.exclude),
        "exclude_airlines": sorted({t.lower() for t in airline_tokens(params.exclude_airlines)}),
        "same_dest_airport": bool(params.same_dest_airport),
        "same_home_airport": bool(params.same_home_airport),
        "allow_dest_country": bool(params.allow_dest_country),
        "min_connection": params.min_connection,
        "airport_change": params.airport_change,
        "one_ticket": bool(params.one_ticket),
        "arrive_by": _iso(params.arrive_by),
        "back_by": _iso(params.back_by),
        "times": {name: t.strftime("%H:%M") if (t := getattr(params, name)) else None for name in TIME_FIELDS},
        "max_price": params.max_price,
        "cabin_bag": bool(params.cabin_bag),
        "currency": params.currency.upper(),
        "adults": params.adults,
        # The settings of version 2.2 are in the result only if they are not the default. Thus the key of a
        # search that does not use them is the same as before.
        **{
            name: value
            for name, value in (
                ("nights", list(params.nights) if params.nights else None),
                ("max_connection", params.max_connection),
                ("children", params.children),
                ("infants_in_seat", params.infants_in_seat),
                ("infants_on_lap", params.infants_on_lap),
                ("cabin", None if params.cabin == "economy" else params.cabin),
            )
            if value
        },
    }


def search_key(params: SearchParams) -> str:
    """Return a short key for the settings of the search. The same search always has the same key."""
    text = json.dumps(settings_of(params), sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(text.encode()).hexdigest()[:16]


# --------------------------------------------------------------------------- the lowest prices of a run


def _by_price(options: Sequence[Option]) -> list[Option]:
    # With total cost on, the lists are in order of the estimated total. date_matrix needs the order of the price.
    return sorted(options, key=lambda o: o.sort_key())


def summarize(outcome: SearchOutcome) -> dict[str, Any]:
    """Return the lowest prices of a search, for one run in the history.

    "round_trip" is the lowest round trip, with the rules of the date grid and the summary of the page:
    the return leaves after the outbound trip lands, and it obeys the same-airport settings.
    "lowest" is the round trip, or the lowest outbound price for a one-way search. It is None if
    Bermuda found no trip.
    """
    out = _by_price(outcome.outbound)
    back = _by_price(outcome.inbound) if outcome.inbound is not None else None
    run: dict[str, Any] = {
        "currency": outcome.params.currency.upper(),
        "outbound": out[0].price if out else None,
        "inbound": back[0].price if back else None,
        "round_trip": None,
        "out_date": None,
        "back_date": None,
        "options": len(out) + len(back or []),
        "requests": outcome.requests,
    }
    if back is None:
        if out:
            run["out_date"] = out[0].travel_date.isoformat()
        run["lowest"] = run["outbound"]
        return run
    pairs = date_matrix(out, back, same_airports(outcome.params)).values() if out and back else ()
    if best := min(pairs, key=lambda p: (p.price, p.outbound.travel_date, p.inbound.travel_date), default=None):
        run["round_trip"] = best.price
        run["out_date"] = best.outbound.travel_date.isoformat()
        run["back_date"] = best.inbound.travel_date.isoformat()
    run["lowest"] = run["round_trip"]
    return run


# --------------------------------------------------------------------------- the file

_TABLES = """
CREATE TABLE searches (
    key TEXT PRIMARY KEY,
    settings TEXT NOT NULL,          -- settings_of(params), as JSON
    form TEXT NOT NULL,              -- the form values of the last run, as JSON. The page fills the form with them.
    created REAL NOT NULL,
    last_run REAL NOT NULL,
    watch_target INTEGER,            -- the target price of the watch. NULL: the search is not watched.
    watch_since REAL,
    last_check REAL,                 -- the end of the last check of the watch
    retry_at REAL,                   -- a check that could not run tries again at this time
    watch_note TEXT,                 -- the last problem of a check, for the page
    notified INTEGER,                -- the price of the last notification, until the price goes above the target
    alert TEXT                       -- the last notification that the page did not show yet
);
CREATE TABLE runs (
    id INTEGER PRIMARY KEY,
    key TEXT NOT NULL REFERENCES searches(key) ON DELETE CASCADE,
    ran_at REAL NOT NULL,
    source TEXT NOT NULL,            -- "search" (a search in the GUI) or "watch" (a check of the watch)
    currency TEXT NOT NULL,
    lowest INTEGER,                  -- the round trip, or the outbound price of a one-way search
    round_trip INTEGER,
    outbound INTEGER,
    inbound INTEGER,
    out_date TEXT,
    back_date TEXT,
    options INTEGER NOT NULL,
    requests INTEGER NOT NULL
);
CREATE INDEX runs_by_search ON runs (key, ran_at);
CREATE TABLE meta (name TEXT PRIMARY KEY, value TEXT);
"""

_RUN_FIELDS = (
    "ran_at", "source", "currency", "lowest", "round_trip", "outbound", "inbound", "out_date", "back_date",
    "options", "requests",
)  # fmt: skip


class History:
    """The saved searches in the history file. All threads of the program can use one instance.

    The class opens the file at the first use. Thus a program that does not use the history makes no file.
    """

    def __init__(self, path: Path | None = None):
        self.path = path or default_history_path()
        self._db: sqlite3.Connection | None = None
        self._lock = threading.RLock()

    # ------------------------------------------------------------------ open and close

    def _conn(self) -> sqlite3.Connection:
        if self._db is not None:
            return self._db
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            db = sqlite3.connect(self.path, check_same_thread=False, timeout=10)
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys = ON")
            self._migrate(db)
        except sqlite3.DatabaseError as exc:
            raise HistoryError(
                f"Bermuda cannot read the file of the saved searches ({self.path}): {exc}. "
                "Move the file to a different folder, and Bermuda makes a new file."
            ) from None
        except OSError as exc:
            raise HistoryError(f"Bermuda cannot make the file of the saved searches ({self.path}): {exc}") from None
        self._db = db
        return db

    def _migrate(self, db: sqlite3.Connection) -> None:
        version = db.execute("PRAGMA user_version").fetchone()[0]
        if version > SCHEMA_VERSION:
            db.close()
            raise HistoryError(
                f"A newer version of Bermuda made the file of the saved searches ({self.path}). "
                "Update Bermuda to see the saved searches."
            )
        if version == 0:
            with db:
                db.executescript(_TABLES)
                db.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
        # A later schema version adds its changes here: "if version < 2: ...".

    def close(self) -> None:
        with self._lock:
            if self._db is not None:
                self._db.close()
                self._db = None

    # ------------------------------------------------------------------ runs

    def record(
        self,
        params: SearchParams,
        outcome: SearchOutcome,
        form: dict[str, Any],
        source: str = "search",
        now: float | None = None,
    ) -> dict[str, Any]:
        """Add a run of the search, and keep the form values. Return the run (see ``summarize``)."""
        now = time.time() if now is None else now
        key = search_key(params)
        run = {**summarize(outcome), "ran_at": now, "source": source}
        settings = json.dumps(settings_of(params), sort_keys=True)
        form_text = json.dumps({**form, "refresh": False}, sort_keys=True)
        with self._lock:
            db = self._conn()
            with db:
                db.execute(
                    "INSERT INTO searches (key, settings, form, created, last_run) VALUES (?, ?, ?, ?, ?) "
                    "ON CONFLICT (key) DO UPDATE SET form = excluded.form, last_run = excluded.last_run",
                    (key, settings, form_text, now, now),
                )
                db.execute(
                    f"INSERT INTO runs (key, {', '.join(_RUN_FIELDS)}) VALUES (?{', ?' * len(_RUN_FIELDS)})",
                    (key, *(run[f] for f in _RUN_FIELDS)),
                )
                db.execute(
                    "DELETE FROM runs WHERE key = ? AND id NOT IN "
                    "(SELECT id FROM runs WHERE key = ? ORDER BY ran_at DESC, id DESC LIMIT ?)",
                    (key, key, MAX_RUNS),
                )
                db.execute(
                    "DELETE FROM searches WHERE watch_target IS NULL AND key NOT IN "
                    "(SELECT key FROM searches ORDER BY watch_target IS NULL, last_run DESC LIMIT ?)",
                    (MAX_SEARCHES,),
                )
        return run

    # ------------------------------------------------------------------ read

    def searches(self) -> list[dict[str, Any]]:
        """Return the saved searches for the page, the last run first. Each has its last runs for the chart."""
        with self._lock:
            db = self._conn()
            rows = db.execute("SELECT * FROM searches ORDER BY last_run DESC").fetchall()
            return [self._search_json(db, row) for row in rows]

    def get(self, key: str) -> dict[str, Any] | None:
        with self._lock:
            db = self._conn()
            row = db.execute("SELECT * FROM searches WHERE key = ?", (key,)).fetchone()
            return self._search_json(db, row) if row else None

    def _search_json(self, db: sqlite3.Connection, row: sqlite3.Row) -> dict[str, Any]:
        runs = db.execute(
            f"SELECT {', '.join(_RUN_FIELDS)} FROM runs WHERE key = ? ORDER BY ran_at DESC, id DESC LIMIT ?",
            (row["key"], POINTS),
        ).fetchall()
        count = db.execute("SELECT COUNT(*) FROM runs WHERE key = ?", (row["key"],)).fetchone()[0]
        settings = json.loads(row["settings"])
        last = dict(runs[0]) if runs else None
        return {
            "key": row["key"],
            "form": json.loads(row["form"]),
            "origin": settings["origin"],
            "dest": settings["dest"],
            "depart": settings["depart"],
            "return": settings["return"],
            "stay": settings["stay"],
            "currency": settings["currency"],
            "created": row["created"],
            "last_run": row["last_run"],
            "runs": count,
            "last": last,
            "previous": dict(runs[1]) if len(runs) > 1 else None,
            # [time, lowest price] of each run, the oldest first. The price is None if Bermuda found no trip.
            "points": [[r["ran_at"], r["lowest"]] for r in reversed(runs)],
            "watch": self._watch_json(row),
        }

    @staticmethod
    def _watch_json(row: sqlite3.Row) -> dict[str, Any] | None:
        if row["watch_target"] is None:
            return None
        return {
            "target": row["watch_target"],
            "since": row["watch_since"],
            "last_check": row["last_check"],
            "retry_at": row["retry_at"],
            "note": row["watch_note"],
            "alert": row["alert"],
        }

    # ------------------------------------------------------------------ change

    def remove(self, key: str) -> bool:
        """Remove a saved search and its runs. Return False if the search is not in the file."""
        with self._lock:
            db = self._conn()
            with db:
                return db.execute("DELETE FROM searches WHERE key = ?", (key,)).rowcount > 0

    def clear(self) -> int:
        """Remove all saved searches. Return their number."""
        with self._lock:
            db = self._conn()
            with db:
                return db.execute("DELETE FROM searches").rowcount

    # ------------------------------------------------------------------ the price watch (see the module watch)

    def _update(self, key: str, **values: Any) -> bool:
        with self._lock:
            db = self._conn()
            with db:
                names = ", ".join(f"{name} = ?" for name in values)
                return db.execute(f"UPDATE searches SET {names} WHERE key = ?", (*values.values(), key)).rowcount > 0

    def set_watch(self, key: str, target: int | None, now: float | None = None) -> bool:
        """Watch the search with this target price, or stop the watch (None). Return False if the search is not in the file."""
        if target is None:
            return self._update(
                key, watch_target=None, watch_since=None, retry_at=None, watch_note=None, notified=None, alert=None
            )
        with self._lock:
            row = self._conn().execute("SELECT watch_since FROM searches WHERE key = ?", (key,)).fetchone()
            if row is None:
                return False
            since = row["watch_since"] or (time.time() if now is None else now)
            # A new target can notify again.
            return self._update(key, watch_target=target, watch_since=since, notified=None, watch_note=None)

    def watched(self) -> list[dict[str, Any]]:
        """Return the watched searches, the search with the oldest run first."""
        return sorted((s for s in self.searches() if s["watch"]), key=lambda s: s["last_run"])

    def check_done(self, key: str, now: float) -> None:
        """Keep the time of a check that ended without a problem."""
        self._update(key, last_check=now, retry_at=None, watch_note=None)

    def check_later(self, key: str, retry_at: float | None, note: str) -> None:
        """Keep the problem of a check, and the time of the next try."""
        self._update(key, retry_at=retry_at, watch_note=note)

    def notified_price(self, key: str) -> int | None:
        with self._lock:
            row = self._conn().execute("SELECT notified FROM searches WHERE key = ?", (key,)).fetchone()
            return row["notified"] if row else None

    def set_notified(self, key: str, price: int | None, alert: str | None = None) -> None:
        """Keep the price of the last notification. ``alert``: the text for the mark in the page."""
        if alert is None:
            self._update(key, notified=price)
        else:
            self._update(key, notified=price, alert=alert)

    def alerts(self) -> int:
        """Return the number of notifications that the page did not show yet."""
        with self._lock:
            return self._conn().execute("SELECT COUNT(*) FROM searches WHERE alert IS NOT NULL").fetchone()[0]

    def seen(self) -> None:
        """The page showed the notifications: remove the mark."""
        with self._lock:
            db = self._conn()
            with db:
                db.execute("UPDATE searches SET alert = NULL WHERE alert IS NOT NULL")

    def get_meta(self, name: str) -> str | None:
        with self._lock:
            row = self._conn().execute("SELECT value FROM meta WHERE name = ?", (name,)).fetchone()
            return row["value"] if row else None

    def set_meta(self, name: str, value: str | None) -> None:
        with self._lock:
            db = self._conn()
            with db:
                if value is None:
                    db.execute("DELETE FROM meta WHERE name = ?", (name,))
                else:
                    db.execute("INSERT OR REPLACE INTO meta (name, value) VALUES (?, ?)", (name, value))


# --------------------------------------------------------------------------- bermuda history


def _when(ts: float) -> str:
    moment = datetime.fromtimestamp(ts)
    return f"{moment:%H:%M}" if moment.date() == date.today() else f"{moment:%d %b %H:%M}"


def _span(pair: list[str]) -> str:
    """Return a date range as the page shows it: for example "18-20 Dec", "28 Dec-3 Jan" or "18 Dec"."""
    a, b = (date.fromisoformat(d) for d in pair)
    if a == b:
        return f"{a.day} {a:%b}"
    return f"{a.day}–{b.day} {b:%b}" if (a.year, a.month) == (b.year, b.month) else f"{a.day} {a:%b}–{b.day} {b:%b}"


def main(argv: list[str] | None = None) -> int:
    """``bermuda history``: show the saved searches of the GUI, or remove them with ``--clear``."""
    from rich.console import Console
    from rich.table import Table

    from .report import money

    parser = argparse.ArgumentParser(
        prog="bermuda history",
        description="Show the saved searches of the GUI (the Recent list) and the lowest price of each search.",
    )
    parser.add_argument("--clear", action="store_true", help="remove all saved searches and their price history")
    parser.add_argument("--file", type=Path, help=f"the history file (default: {default_history_path()})")
    args = parser.parse_args(argv)
    console = Console()
    history = History(args.file)
    try:
        if args.clear:
            count = history.clear()
            console.print(f"Bermuda removed {count} saved search{'' if count == 1 else 'es'}.")
            return 0
        searches = history.searches() if args.file or history.path.exists() else []
    except HistoryError as exc:
        console.print(f"[red]{exc}[/]")
        return 1
    finally:
        history.close()
    if not searches:
        console.print("There are no saved searches. Each search in the GUI adds a saved search.")
        return 0
    console.print(f"Saved searches in {history.path}:")
    table = Table(show_lines=True)
    table.add_column("Search", no_wrap=True)
    table.add_column("Lowest price", no_wrap=True)
    table.add_column("Last run", no_wrap=True)
    for s in searches:
        last, cur, watch = s["last"] or {}, s["currency"], s["watch"]
        lowest = money(last["lowest"], cur) if last.get("lowest") is not None else "none"
        days = [f"{date.fromisoformat(d):%a %d %b}" for d in (last.get("out_date"), last.get("back_date")) if d]
        runs = f"{s['runs']} run{'' if s['runs'] == 1 else 's'}"
        table.add_row(
            f"{', '.join(s['origin'])} → {', '.join(s['dest'])}\nleave {_span(s['depart'])}, "
            + (f"back {_span(s['return'])}" if s["return"] else "one way"),
            f"{lowest}\n{' → '.join(days)}" + (f"\nwatch: {money(watch['target'], cur)} or less" if watch else ""),
            f"{_when(s['last_run'])}\n{runs}",
        )
    console.print(table)
    return 0
