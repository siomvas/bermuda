"""Tiny SQLite cache of parsed Google Flights pages, keyed by the query URL.

Lets you re-run with different stay lengths, sorting or filters without fetching
everything again, and lets an interrupted (rate-limited) search resume.
"""

from __future__ import annotations

import json
import os
import sqlite3
import threading
import time
from pathlib import Path

from .google import ParsedPage
from .models import Itinerary


def default_cache_path() -> Path:
    base = os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache"
    return Path(base) / "triangle-fares" / "cache.sqlite3"


def default_dump_dir() -> Path:
    """Where Google pages that could not be read are kept, labelled by what went wrong."""
    return default_cache_path().parent / "unreadable"


class PageCache:
    def __init__(self, path: Path, ttl_seconds: float):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.ttl = ttl_seconds
        self._lock = threading.Lock()
        self._db = sqlite3.connect(path, check_same_thread=False)
        self._db.execute("CREATE TABLE IF NOT EXISTS pages (url TEXT PRIMARY KEY, fetched_at REAL, body TEXT)")
        self._db.commit()
        self.hits = 0

    def get(self, url: str) -> ParsedPage | None:
        with self._lock:
            row = self._db.execute("SELECT fetched_at, body FROM pages WHERE url = ?", (url,)).fetchone()
            if row is None or time.time() - row[0] > self.ttl:
                return None
            self.hits += 1
        body = json.loads(row[1])
        return ParsedPage(
            itineraries=[Itinerary.from_dict(d) for d in body["itineraries"]],
            truncated=body["truncated"],
        )

    def put(self, url: str, page: ParsedPage) -> None:
        body = json.dumps({"itineraries": [i.to_dict() for i in page.itineraries], "truncated": page.truncated})
        with self._lock:
            self._db.execute(
                "INSERT OR REPLACE INTO pages (url, fetched_at, body) VALUES (?, ?, ?)",
                (url, time.time(), body),
            )
            self._db.commit()

    def close(self) -> None:
        with self._lock:
            self._db.close()
