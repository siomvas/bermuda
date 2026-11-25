"""Minimal Google Flights client: build the ``tfs`` query, fetch the page, parse results.

Google Flights encodes the search in a base64 protobuf (``?tfs=``) and ships results
inside the page as a JSON blob (``<script class="ds:1">``). Nothing here needs an
API key. Observed limits (Nov 2026):

* at most 10 airports per side of a query (11+ returns an error payload);
* the "other flights" list stops at 100 results, so a full list may be truncated;
* bursts of requests get redirected to a captcha page (HTTP 429) - we back off;
* the "Bags" filter prices in a carry-on (cabin) bag on European routes, but a checked
  bag is ignored there: Google only has checked-bag fees for some (e.g. US) carriers.

Message layout adapted from the open-source ``fast-flights`` project (MIT); the
encoder here additionally repeats the airport fields, which Google accepts as a
multi-airport search.
"""

from __future__ import annotations

import base64
import json
import random
import re
import threading
import time
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Any

from .models import Itinerary, Segment

GOOGLE_FLIGHTS_URL = "https://www.google.com/travel/flights"
MAX_AIRPORTS_PER_SIDE = 10
RESULT_CAP = 100

# --------------------------------------------------------------------------- encoding


def _varint(n: int) -> bytes:
    out = bytearray()
    while True:
        b = n & 0x7F
        n >>= 7
        if n:
            out.append(b | 0x80)
        else:
            out.append(b)
            return bytes(out)


def _key(field_no: int, wire_type: int) -> bytes:
    return _varint((field_no << 3) | wire_type)


def _bytes_field(field_no: int, payload: bytes) -> bytes:
    return _key(field_no, 2) + _varint(len(payload)) + payload


def _int_field(field_no: int, value: int) -> bytes:
    return _key(field_no, 0) + _varint(value)


def encode_query(
    day: date,
    origins: Sequence[str],
    destinations: Sequence[str],
    *,
    max_stops: int | None = 0,
    connecting: Iterable[str] = (),
    adults: int = 1,
    carry_on_bags: int = 0,
) -> str:
    """Base64 ``tfs`` value for a one-way economy search.

    ``carry_on_bags`` sets Google's "Bags" filter, so shown prices include that many
    carry-on (cabin) bags in total, not per passenger: the airline's fee, or the cheapest
    fare that includes one.
    """
    leg = _bytes_field(2, day.isoformat().encode())
    if max_stops is not None:
        leg += _int_field(5, max_stops)
    for code in origins:
        leg += _bytes_field(13, _bytes_field(2, code.encode()))
    for code in destinations:
        leg += _bytes_field(14, _bytes_field(2, code.encode()))
    for code in connecting:
        leg += _bytes_field(15, code.encode())
    info = _bytes_field(3, leg)
    info += _bytes_field(8, _varint(1) * adults)  # packed repeated Passenger.ADULT
    info += _int_field(9, 1)  # Seat.ECONOMY
    if carry_on_bags:
        # Bags filter: field 2 = carry-on bags, field 3 = checked bags (left at 0, see module doc).
        info += _bytes_field(13, _int_field(2, carry_on_bags) + _int_field(3, 0))
    info += _int_field(19, 2)  # Trip.ONE_WAY
    return base64.b64encode(info).decode()


def search_url(tfs: str, currency: str, language: str) -> str:
    return f"{GOOGLE_FLIGHTS_URL}?tfs={tfs}&hl={language}&curr={currency}"


# --------------------------------------------------------------------------- parsing


class ParseError(Exception):
    """The page did not contain the data blob we expect (layout change, captcha, ...)."""


class QueryRejected(Exception):
    """Google answered with an error payload (too many airports, unknown code, ...)."""


@dataclass
class ParsedPage:
    itineraries: list[Itinerary]
    truncated: bool  # the 100-result cap was hit; some flights may be missing


_DS1 = re.compile(r'<script class="ds:1"[^>]*>(.*?)</script>', re.S)


def extract_payload(html: str) -> Any:
    """Return the decoded ``ds:1`` JSON payload. Raises ParseError / QueryRejected."""
    match = _DS1.search(html)
    if not match:
        raise ParseError("no flight data block (ds:1) in page")
    js = match.group(1)
    start = js.find("data:")
    if start < 0:
        raise ParseError("ds:1 block has no data")
    try:
        payload, _ = json.JSONDecoder().raw_decode(js, start + len("data:"))
    except json.JSONDecodeError as exc:
        raise ParseError(f"could not decode ds:1 data: {exc}") from exc
    if "errorHasStatus: true" in js:
        raise QueryRejected("Google returned an error for this query")
    return payload


def _hm(value: list[int | None] | None) -> tuple[int, int]:
    # Google drops zero components: [8] = 08:00, [None, 31] = 00:31, None = 00:00.
    padded = [*(value or []), None, None]
    return padded[0] or 0, padded[1] or 0


def _segment(raw: list[Any]) -> Segment:
    dep_h, dep_m = _hm(raw[8])
    arr_h, arr_m = _hm(raw[10])
    flight_info = raw[22] or []
    carrier = flight_info[0] if len(flight_info) > 0 else ""
    number = flight_info[1] if len(flight_info) > 1 else ""
    airline = flight_info[3] if len(flight_info) > 3 and flight_info[3] else carrier
    return Segment(
        origin=raw[3],
        destination=raw[6],
        depart=datetime(*raw[20], dep_h, dep_m),
        arrive=datetime(*raw[21], arr_h, arr_m),
        flight=f"{carrier} {number}".strip(),
        airline=airline,
    )


# Each result's bag block (item[4]) is
# [_, _, checked-bag status, _, carry-on status, _, [checked bags, carry-on bags in the price]]
# with status 1 = included in the fare, 2 = fee added to the shown price, 3 = not included,
# 4 = only in a dearer fare, None = unknown. With the carry-on filter on, Google moves the
# price to 1 or 2 where it can; easyJet, Wizz Air, Transavia, Norwegian... stay at 3.
_BAG_IN_PRICE = (1, 2)


def carry_on_in_price(item: list[Any]) -> bool:
    """Whether a ``ds:1`` result's shown price covers a carry-on bag."""
    bags = item[4] if len(item) > 4 else None
    return isinstance(bags, list) and len(bags) > 4 and bags[4] in _BAG_IN_PRICE


def parse_payload(payload: Any, link: str, *, cabin_bag: bool = False) -> ParsedPage:
    """Turn the ``ds:1`` payload into itineraries.

    ``payload[2]`` holds Google's "best" picks and ``payload[3]`` the other flights;
    they don't overlap and both are needed. With ``cabin_bag``, results whose price
    doesn't cover a carry-on bag are dropped.
    """
    itineraries: list[Itinerary] = []
    truncated = False
    for index in (2, 3):
        bucket = payload[index] if len(payload) > index else None
        items = bucket[0] if bucket else None
        if not items:
            continue
        if index == 3 and len(items) >= RESULT_CAP:
            truncated = True
        for item in items:
            if cabin_bag and not carry_on_in_price(item):
                continue
            try:
                flight = item[0]
                price_block = item[1][0] if item[1] else None
                price = price_block[1] if price_block and len(price_block) > 1 else None
                segments = tuple(_segment(s) for s in flight[2])
                airline = ", ".join(flight[1]) if flight[1] else segments[0].airline
            except (IndexError, TypeError, ValueError):
                continue  # skip one malformed result rather than the whole page
            itineraries.append(Itinerary(segments=segments, price=price, airline=airline, link=link))
    return ParsedPage(itineraries=itineraries, truncated=truncated)


# --------------------------------------------------------------------------- fetching


class RateLimited(Exception):
    """Google kept refusing requests even after backing off."""


class ConsentRequired(Exception):
    """Google redirected to its cookie-consent page."""


class Cancelled(Exception):
    """The search was stopped (Ctrl-C or another query failed)."""


class VerificationRequired(Exception):
    """Google answered a query with its "Verifying…" bot check instead of results.

    Seen on heavy queries (all six London airports, one stop, 130 allowed hubs) while lighter
    queries from the same connection still work, so the caller should split the query.
    """


def is_verification_page(final_url: str, text: str) -> bool:
    """Google's JavaScript bot check: a redirect to /sgsync serving a page titled "Verifying…"."""
    return "/sgsync" in final_url or "sgsync-verification" in text


_DUMP_NAME = re.compile(r"^\d{8}-\d{6}-\d{6}-")  # our own dump files, the only ones pruned

_IMPERSONATE = ("chrome_146", "chrome_145", "chrome")
# Answer Google's cookie banner with "reject all" so EU/UK users get results, not a consent page.
_COOKIES = {"SOCS": "CAI"}


@dataclass
class GoogleFlights:
    """Thread-safe, rate-limited fetcher. One HTTP client per thread."""

    currency: str = "GBP"
    language: str = "en-GB"
    adults: int = 1
    cabin_bag: bool = False  # price in one carry-on bag per passenger; drop fares Google can't
    min_interval: float = 0.7  # seconds between request starts, across all threads
    max_retries: int = 5
    timeout: float = 30.0
    verify_pause: float = 8.0  # seconds to wait before retrying a query that got the bot check
    debug_dir: Path | None = None  # unreadable pages are saved here, labelled by what went wrong
    max_dumps: int = 50  # keep only the newest saved pages
    on_wait: Callable[[str], None] | None = None
    requests_made: int = 0

    _local: threading.local = field(default_factory=threading.local, repr=False)
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)
    _next_slot: float = 0.0
    _pause_until: float = 0.0
    _stop: threading.Event = field(default_factory=threading.Event, repr=False)

    def cancel(self) -> None:
        """Wake every waiting thread and make in-flight searches stop."""
        self._stop.set()

    def url_for(
        self,
        day: date,
        origins: Sequence[str],
        destinations: Sequence[str],
        *,
        max_stops: int | None = 0,
        connecting: Iterable[str] = (),
    ) -> str:
        tfs = self._tfs(day, origins, destinations, max_stops, connecting)
        return search_url(tfs, self.currency, self.language)

    def search(
        self,
        day: date,
        origins: Sequence[str],
        destinations: Sequence[str],
        *,
        max_stops: int | None = 0,
        connecting: Iterable[str] = (),
    ) -> ParsedPage:
        connecting = tuple(connecting)
        tfs = self._tfs(day, origins, destinations, max_stops, connecting)
        link = search_url(tfs, self.currency, self.language)
        html = self._fetch(tfs)
        try:
            return parse_payload(extract_payload(html), link, cabin_bag=self.cabin_bag)
        except ParseError as exc:
            saved = self._dump(tfs, html, "unparseable", link, 200)
            raise ParseError(_with_saved(str(exc), saved)) from exc

    # -- internals

    def _tfs(
        self,
        day: date,
        origins: Sequence[str],
        destinations: Sequence[str],
        max_stops: int | None,
        connecting: Iterable[str],
    ) -> str:
        bags = self.adults if self.cabin_bag else 0  # Google counts bags for the whole booking
        return encode_query(
            day,
            origins,
            destinations,
            max_stops=max_stops,
            connecting=connecting,
            adults=self.adults,
            carry_on_bags=bags,
        )

    def _client(self) -> Any:
        client = getattr(self._local, "client", None)
        if client is None:
            import primp

            last_error: Exception | None = None
            for name in _IMPERSONATE:
                try:
                    client = primp.Client(
                        impersonate=name,
                        impersonate_os="macos",
                        cookie_store=True,
                        referer=True,
                        timeout=self.timeout,
                        cookies=_COOKIES,
                    )
                    break
                except Exception as exc:  # unknown impersonation profile in this primp version
                    last_error = exc
            if client is None:
                raise RuntimeError(f"could not create HTTP client: {last_error}")
            self._local.client = client
        return client

    def _wait_turn(self) -> None:
        with self._lock:
            now = time.monotonic()
            start = max(now, self._next_slot, self._pause_until)
            self._next_slot = start + self.min_interval * random.uniform(0.8, 1.3)
        if start > now:
            self._sleep(start - now)

    def _sleep(self, seconds: float) -> None:
        if self._stop.wait(seconds):
            raise Cancelled()

    def _back_off(self, attempt: int, reason: str) -> None:
        delay = min(15 * 2**attempt, 300)
        with self._lock:
            until = time.monotonic() + delay
            if until <= self._pause_until:
                return  # another thread already paused everyone
            self._pause_until = until
        if self.on_wait:
            self.on_wait(f"{reason}; pausing {delay}s (attempt {attempt + 1}/{self.max_retries})")

    def _fetch(self, tfs: str) -> str:
        params = {"tfs": tfs, "hl": self.language, "curr": self.currency}
        link = search_url(tfs, self.currency, self.language)
        pages_without_data = 0
        verification_pages = 0
        for attempt in range(self.max_retries):
            if self._stop.is_set():
                raise Cancelled()
            self._wait_turn()
            try:
                response = self._client().get(GOOGLE_FLIGHTS_URL, params=params)
            except Exception as exc:  # network hiccup
                self._back_off(attempt, f"network error ({type(exc).__name__})")
                continue
            with self._lock:
                self.requests_made += 1
            final_url = str(getattr(response, "url", ""))
            text = response.text
            if "consent.google" in final_url:
                raise ConsentRequired(
                    "Google redirected to its cookie-consent page. Open google.com/travel/flights "
                    "once in a browser from this network, or report the issue."
                )
            if response.status_code == 429 or "/sorry/" in final_url:
                self._back_off(attempt, "Google is rate-limiting (429)")
                continue
            if is_verification_page(final_url, text):
                # HTTP 200 but a bot check aimed at this query: one retry after a pause, then let the
                # caller split it into lighter queries (other queries keep going meanwhile).
                saved = self._dump(tfs, text, "verification", link, response.status_code)
                verification_pages += 1
                if verification_pages >= 2:
                    raise VerificationRequired(_with_saved('Google showed its "Verifying…" bot check', saved))
                self._sleep(self.verify_pause * random.uniform(0.8, 1.3))
                continue
            if response.status_code != 200:
                self._dump(tfs, text, f"http{response.status_code}", link, response.status_code)
                self._back_off(attempt, f"unexpected response (HTTP {response.status_code})")
                continue
            if 'class="ds:1"' not in text:
                # A normal page without flight data: retry once, then give up on this query only.
                saved = self._dump(tfs, text, "no-data", link, response.status_code)
                pages_without_data += 1
                if pages_without_data >= 2:
                    raise ParseError(_with_saved("page had no flight data", saved))
                continue
            return text
        raise RateLimited(
            "Google kept refusing requests. Results fetched so far are cached; "
            "wait a while and re-run (or lower --workers / raise --interval)."
        )

    def _dump(self, tfs: str, text: str, kind: str, url: str, status: int) -> Path | None:
        """Save an unreadable page as ``<time>-<kind>-<query>.html``; return its path (None if not saved)."""
        if self.debug_dir is None:
            return None
        name = re.sub(r"[^A-Za-z0-9]", "", tfs)[:40]
        path = self.debug_dir / f"{datetime.now():%Y%m%d-%H%M%S-%f}-{kind}-{name}.html"
        try:
            self.debug_dir.mkdir(parents=True, exist_ok=True)
            path.write_text(f"<!-- triangle-fares {kind}: HTTP {status} for {url} -->\n{text}", encoding="utf-8")
            ours = sorted(p for p in self.debug_dir.glob("*.html") if _DUMP_NAME.match(p.name))
            for old in ours[: max(0, len(ours) - self.max_dumps)]:
                old.unlink(missing_ok=True)
        except OSError:
            return None
        return path


def _with_saved(message: str, saved: Path | None) -> str:
    return f"{message} (page saved as {saved})" if saved else message
