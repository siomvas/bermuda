"""Estimate the size of a search before it starts. The estimate sends no requests to Google,
and it does not take the search lock (see the module searchlock).

Bermuda runs the search plan with a backend that only counts the requests, and with a cache that it
does not change. The pages in the cache give real flights. Thus the estimate is exact when the cache
has the first queries of each direction.

The queries for the second leg depend on the hubs that the first queries find. For a page that is
not in the cache, Bermuda does not know these hubs. Thus the estimate gives two numbers:

* the minimum: the pages that are not in the cache give no flights;
* the maximum: the pages that are not in the cache give flights to all hubs on the same day.

Google can send more than 100 results for a large query. Then Bermuda divides the query, and it sends
some more requests. The estimate does not include these requests, because nobody knows them before the search.

With ``SearchParams.direct``, the two numbers include the requests for the direct flights (see the module
direct). ``Estimate.direct`` gives these requests separately. Their number does not depend on the hubs.
"""

from __future__ import annotations

import math
import threading
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, replace
from datetime import date, datetime, time
from typing import Any

from .cache import PageCache, default_cache_path
from .google import ParsedPage
from .models import Itinerary, Segment
from .search import LegFetcher, SearchBackend
from .service import Plan, SearchParams, resolve, run_search, search_direct

PAGE_SECONDS = 2.0
"""The approximate time that Google needs to send one page. With 3 workers, the interval sets the speed."""

INTERVAL_SPREAD = 1.05
"""The mean of the random factor (0.8 to 1.3) that the fetcher applies to the interval."""

LARGE_SEARCH = 400
"""A search with more requests than this (maximum estimate) is large. The GUI asks the user to confirm it."""


@dataclass(frozen=True)
class Estimate:
    requests_min: int  # Pages from Google if the pages that are not in the cache give no flights.
    requests_max: int  # Pages from Google if the pages that are not in the cache give flights to all hubs.
    cached: int  # Pages that the search reads from the cache (with the minimum estimate).
    workers: int
    interval: float
    direct: int = 0  # The requests for the direct flights. They are also in requests_min and requests_max.

    @property
    def seconds_per_request(self) -> float:
        return max(self.interval * INTERVAL_SPREAD, PAGE_SECONDS / max(1, self.workers))

    @property
    def seconds_min(self) -> float:
        return self.requests_min * self.seconds_per_request

    @property
    def seconds_max(self) -> float:
        return self.requests_max * self.seconds_per_request

    @property
    def large(self) -> bool:
        return self.requests_max > LARGE_SEARCH

    def to_dict(self) -> dict[str, Any]:
        return {
            "requests_min": self.requests_min,
            "requests_max": self.requests_max,
            "cached": self.cached,
            "seconds_min": round(self.seconds_min),
            "seconds_max": round(self.seconds_max),
            "workers": self.workers,
            "interval": self.interval,
            "large": self.large,
            "large_limit": LARGE_SEARCH,
            "direct": self.direct,
            "text": self.describe(),
        }

    def describe(self) -> str:
        """Return one or two sentences for the CLI and the GUI."""
        if self.requests_max == 0:
            return f"The cache has all {self.cached} pages for this search. Bermuda sends no requests to Google."
        lo, hi = self.requests_min, self.requests_max
        count = f"{lo}" if lo == hi else f"{lo} to {hi}"
        cache = f"{self.cached} page{'s' if self.cached != 1 else ''} from the cache"
        direct = f" ({self.direct} for the direct flights)" if self.direct else ""
        return (
            f"Requests to Google: {count}{direct}, and {cache}. "
            f"Time: {duration(self.seconds_min, self.seconds_max)} "
            f"({self.workers} worker{'s' if self.workers != 1 else ''}, {self.interval:g} s between requests)."
        )


def duration(lo: float, hi: float) -> str:
    """Return a short text for a time range, for example "about 2 to 4 minutes"."""

    def minutes(s: float) -> int:
        return max(1, math.ceil(s / 60))

    if hi < 60:
        return "less than 1 minute"
    first, last = minutes(lo), minutes(hi)
    if first == last:
        return f"about {last} minute{'s' if last > 1 else ''}"
    return f"about {first} to {last} minutes"


class _ReadOnlyCache:
    """Read the pages from the real cache. Keep the new pages of the estimate in memory only."""

    def __init__(self, real: PageCache):
        self.real = real
        self.pages: dict[str, ParsedPage] = {}
        self.hits = 0
        self._lock = threading.Lock()

    def get(self, url: str) -> ParsedPage | None:
        with self._lock:
            if url in self.pages:
                return self.pages[url]
        page = self.real.get(url)
        if page is not None:
            with self._lock:
                self.hits += 1
        return page

    def put(self, url: str, page: ParsedPage) -> None:
        with self._lock:
            self.pages[url] = page

    def close(self) -> None:
        pass


class _CountingBackend:
    """Count the pages that the search needs from Google. Send no request.

    ``fill`` False: each page has no flights. ``fill`` True: each nonstop page has one flight
    between each pair of airports, at 10:00 to 12:00 on the day of the query.
    """

    def __init__(self, urls: Any, fill: bool):
        self.urls = urls
        self.fill = fill
        self.requests_made = 0
        self._lock = threading.Lock()

    def url_for(self, day: date, origins: Sequence[str], destinations: Sequence[str], **kw: Any) -> str:
        return self.urls.url_for(day, origins, destinations, **kw)

    def search(
        self,
        day: date,
        origins: Sequence[str],
        destinations: Sequence[str],
        *,
        max_stops: int | None = 0,
        connecting: Iterable[str] = (),
    ) -> ParsedPage:
        with self._lock:
            self.requests_made += 1
        if not self.fill or max_stops != 0:
            return ParsedPage([], False)
        leave, land = datetime.combine(day, time(10)), datetime.combine(day, time(12))
        return ParsedPage(
            [
                Itinerary((Segment(o, d, leave, land, "XX 0", "Estimate"),), 1, "Estimate", "")
                for o in origins
                for d in destinations
            ],
            False,
        )


def estimate_search(
    params: SearchParams,
    url_backend: SearchBackend | Any,
    plan: Plan | None = None,
    cache: PageCache | None = None,
) -> Estimate:
    """Return the estimate for this search. ``url_backend`` gives the URLs of the queries (the cache keys) only.

    The function reads the cache. It does not change the cache, and it sends no requests.
    """
    plan = plan or resolve(params)
    own = cache is None
    real = cache or PageCache(
        params.cache_file or default_cache_path(),
        ttl_seconds=0 if params.refresh else params.cache_hours * 3600,
    )
    try:
        low_cache = _ReadOnlyCache(real)
        low = _CountingBackend(url_backend, fill=False)
        run_search(params, backend=low, plan=plan, cache=low_cache, lock=False)
        high = low
        if low.requests_made:
            # The time limits remove some flights before the second queries. Without them, the maximum is safe.
            loose = replace(params, out_leave_after=None, out_land_by=None, back_leave_after=None, back_land_by=None)
            high = _CountingBackend(url_backend, fill=True)
            run_search(loose, backend=high, plan=plan, cache=_ReadOnlyCache(real), lock=False)
        direct = 0
        if params.direct and low.requests_made:
            only_direct = _CountingBackend(url_backend, fill=False)
            search_direct(LegFetcher(only_direct, _ReadOnlyCache(real)), params, plan)
            direct = only_direct.requests_made
    finally:
        if own:
            real.close()
    return Estimate(
        requests_min=low.requests_made,
        requests_max=max(low.requests_made, high.requests_made),
        cached=low_cache.hits,
        workers=params.workers,
        interval=params.interval,
        direct=direct,
    )
