"""A small Google Flights client. It makes the ``tfs`` query, reads the page and parses the results.

Google Flights puts the search in a base64 protobuf (``?tfs=``). It sends the results in the
page as a JSON block (``<script class="ds:1">``). This client does not need an API key.
Limits of Google Flights (November 2026):

* A query can have a maximum of 10 airports on each side. With 11 or more, Google sends an error.
* The "other flights" list stops at 100 results. Thus a full list can be incomplete.
* If many requests arrive in a short time, Google sends a captcha page (HTTP 429). The client then waits.
* On routes in Europe, the "Bags" filter adds a cabin bag to the price. Google ignores a checked bag
  there, because it has fees for checked bags only for some airlines (for example, US airlines).

The message layout comes from the open-source ``fast-flights`` project (MIT license).
This encoder also repeats the airport fields. Google accepts this as a search with more than one airport.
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


CABINS = {"economy": 1, "premium": 2, "business": 3, "first": 4}
"""The cabin classes, and their values in the query (the field "seat" of Google Flights)."""

CABIN_NAMES = {"economy": "Economy", "premium": "Premium economy", "business": "Business", "first": "First"}


def encode_query(
    day: date,
    origins: Sequence[str],
    destinations: Sequence[str],
    *,
    max_stops: int | None = 0,
    connecting: Iterable[str] = (),
    adults: int = 1,
    children: int = 0,
    infants_in_seat: int = 0,
    infants_on_lap: int = 0,
    cabin: str = "economy",
    carry_on_bags: int = 0,
) -> str:
    """Return the base64 ``tfs`` value for a one-way search.

    The passengers are adults, children (2 to 11 years), infants in their own seat and infants on the lap of an
    adult (under 2 years). Google gives the price for all passengers together. ``cabin`` is a key of ``CABINS``.
    ``carry_on_bags`` sets the "Bags" filter of Google. The prices then include this number of
    cabin bags for all passengers together, not for each passenger. The price includes the fee
    of the airline, or the lowest fare with a cabin bag.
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
    # The passengers: a packed list with one value for each passenger. 1 = adult, 2 = child, 3 = infant in a seat,
    # 4 = infant on a lap.
    passengers = (
        _varint(1) * adults + _varint(2) * children + _varint(3) * infants_in_seat + _varint(4) * infants_on_lap
    )
    info += _bytes_field(8, passengers)
    info += _int_field(9, CABINS[cabin])
    if carry_on_bags:
        # Bags filter: field 2 is the cabin bags, field 3 is the checked bags (always 0, see the module docstring).
        info += _bytes_field(13, _int_field(2, carry_on_bags) + _int_field(3, 0))
    info += _int_field(19, 2)  # Trip.ONE_WAY
    return base64.b64encode(info).decode()


def search_url(tfs: str, currency: str, language: str) -> str:
    return f"{GOOGLE_FLIGHTS_URL}?tfs={tfs}&hl={language}&curr={currency}"


# --------------------------------------------------------------------------- parsing


class ParseError(Exception):
    """The page does not contain the data block. Possible causes are a new page layout or a captcha."""


class QueryRejected(Exception):
    """Google sent an error. For example, there are too many airports, or Google does not know an airport code."""


@dataclass
class ParsedPage:
    itineraries: list[Itinerary]
    truncated: bool  # The page has the maximum of 100 results. Some flights can be missing.


_DS1 = re.compile(r'<script class="ds:1"[^>]*>(.*?)</script>', re.S)


def extract_payload(html: str) -> Any:
    """Return the decoded ``ds:1`` JSON payload. Raises ParseError or QueryRejected."""
    match = _DS1.search(html)
    if not match:
        raise ParseError("the page has no flight data block (ds:1)")
    js = match.group(1)
    start = js.find("data:")
    if start < 0:
        raise ParseError("the ds:1 block has no data")
    try:
        payload, _ = json.JSONDecoder().raw_decode(js, start + len("data:"))
    except json.JSONDecodeError as exc:
        raise ParseError(f"cannot decode the ds:1 data: {exc}") from exc
    if "errorHasStatus: true" in js:
        raise QueryRejected("Google sent an error for this query")
    return payload


def _hm(value: list[int | None] | None) -> tuple[int, int]:
    # Google does not send the parts that are zero: [8] is 08:00, [None, 31] is 00:31, None is 00:00.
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


# The bag block of each result (item[4]) is:
# [_, _, checked-bag status, _, cabin-bag status, _, [checked bags, cabin bags in the price]]
# The status values are: 1 = in the fare, 2 = the fee is in the price, 3 = not in the fare,
# 4 = only in a more expensive fare, None = not known. With the cabin-bag filter, Google changes
# the status to 1 or 2 when it can. For easyJet, Wizz Air, Transavia and Norwegian, it stays at 3.
_BAG_IN_PRICE = (1, 2)


def carry_on_in_price(item: list[Any]) -> bool:
    """Return True if the price of a ``ds:1`` result includes a cabin bag."""
    bags = item[4] if len(item) > 4 else None
    return isinstance(bags, list) and len(bags) > 4 and bags[4] in _BAG_IN_PRICE


def parse_payload(payload: Any, link: str, *, cabin_bag: bool = False) -> ParsedPage:
    """Change the ``ds:1`` payload into itineraries.

    ``payload[2]`` contains the "best" flights of Google, and ``payload[3]`` contains the other
    flights. The two lists are different, and Bermuda needs both. With ``cabin_bag``, Bermuda
    removes the results whose price does not include a cabin bag.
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
                continue  # Ignore one incorrect result, not the full page.
            itineraries.append(Itinerary(segments=segments, price=price, airline=airline, link=link))
    return ParsedPage(itineraries=itineraries, truncated=truncated)


# --------------------------------------------------------------------------- fetching


class RateLimited(Exception):
    """Google refused the requests again after the client waited."""


class ConsentRequired(Exception):
    """Google sent its page for cookie consent."""


class Cancelled(Exception):
    """The search stopped, because of Ctrl-C or because a different query failed."""


class VerificationRequired(Exception):
    """Google sent its "Verifying…" bot check for a query, not the results.

    This occurs with large queries (six London airports, one stop, 130 hubs). Smaller queries
    from the same connection continue to work. Thus the caller must divide the query.
    """


def is_verification_page(final_url: str, text: str) -> bool:
    """Return True for the JavaScript bot check of Google: a redirect to /sgsync, with a page titled "Verifying…"."""
    return "/sgsync" in final_url or "sgsync-verification" in text


_DUMP_NAME = re.compile(r"^\d{8}-\d{6}-\d{6}-")  # Bermuda deletes only its own dump files.

_IMPERSONATE = ("chrome_146", "chrome_145", "chrome")
# Reply "reject all" to the cookie banner of Google. Thus users in the EU and the UK receive results, not a consent page.
_COOKIES = {"SOCS": "CAI"}


@dataclass
class GoogleFlights:
    """A fetcher that is safe for threads and limits the rate of requests. Each thread has its own HTTP client."""

    currency: str = "GBP"
    language: str = "en-GB"
    adults: int = 1
    children: int = 0  # 2 to 11 years.
    infants_in_seat: int = 0  # Under 2 years, in their own seat.
    infants_on_lap: int = 0  # Under 2 years, on the lap of an adult.
    cabin: str = "economy"  # A key of CABINS.
    # Add one cabin bag for each adult and each child to the price. Remove the fares that Google cannot price with a bag.
    cabin_bag: bool = False
    min_interval: float = 0.7  # Seconds between the starts of two requests, for all threads.
    max_retries: int = 5
    timeout: float = 30.0
    verify_pause: float = 8.0  # Seconds to wait before Bermuda sends a query again after a bot check.
    debug_dir: Path | None = None  # Bermuda keeps the pages that it cannot read here. Each file name shows the problem.
    max_dumps: int = 50  # Keep only this number of the newest pages.
    on_wait: Callable[[str], None] | None = None
    requests_made: int = 0

    _local: threading.local = field(default_factory=threading.local, repr=False)
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)
    _next_slot: float = 0.0
    _pause_until: float = 0.0
    _stop: threading.Event = field(default_factory=threading.Event, repr=False)

    def cancel(self) -> None:
        """Wake all threads that wait, and stop the searches that run."""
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
        bags = self.adults + self.children if self.cabin_bag else 0  # Google counts the bags for the full booking.
        return encode_query(
            day,
            origins,
            destinations,
            max_stops=max_stops,
            connecting=connecting,
            adults=self.adults,
            children=self.children,
            infants_in_seat=self.infants_in_seat,
            infants_on_lap=self.infants_on_lap,
            cabin=self.cabin,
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
                except Exception as exc:  # This primp version does not know the impersonation profile.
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
                return  # A different thread already paused all threads.
            self._pause_until = until
        if self.on_wait:
            self.on_wait(f"{reason}. Pause of {delay} s (attempt {attempt + 1} of {self.max_retries})")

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
            except Exception as exc:  # A network problem.
                self._back_off(attempt, f"network error ({type(exc).__name__})")
                continue
            with self._lock:
                self.requests_made += 1
            final_url = str(getattr(response, "url", ""))
            text = response.text
            if "consent.google" in final_url:
                raise ConsentRequired(
                    "Google sent its cookie-consent page. Open google.com/travel/flights one time "
                    "in a browser on this network, or report the problem."
                )
            if response.status_code == 429 or "/sorry/" in final_url:
                self._back_off(attempt, "Google limits the request rate (HTTP 429)")
                continue
            if is_verification_page(final_url, text):
                # HTTP 200, but a bot check for this query. Send the query again one time after a pause.
                # Then the caller divides it into smaller queries. The other queries continue.
                saved = self._dump(tfs, text, "verification", link, response.status_code)
                verification_pages += 1
                if verification_pages >= 2:
                    raise VerificationRequired(_with_saved('Google sent its "Verifying…" bot check', saved))
                self._sleep(self.verify_pause * random.uniform(0.8, 1.3))
                continue
            if response.status_code != 200:
                self._dump(tfs, text, f"http{response.status_code}", link, response.status_code)
                self._back_off(attempt, f"incorrect reply (HTTP {response.status_code})")
                continue
            if 'class="ds:1"' not in text:
                # A usual page, but with no flight data. Send the query again one time. Then stop only this query.
                saved = self._dump(tfs, text, "no-data", link, response.status_code)
                pages_without_data += 1
                if pages_without_data >= 2:
                    raise ParseError(_with_saved("the page has no flight data", saved))
                continue
            return text
        raise RateLimited(
            "Google refused the requests again and again. The cache keeps the results that Bermuda received. "
            "Wait some minutes and do the search again. You can also decrease --workers or increase --interval."
        )

    def _dump(self, tfs: str, text: str, kind: str, url: str, status: int) -> Path | None:
        """Save a page that Bermuda cannot read as ``<time>-<kind>-<query>.html``.

        Return the path of the file, or None if Bermuda cannot save it.
        """
        if self.debug_dir is None:
            return None
        name = re.sub(r"[^A-Za-z0-9]", "", tfs)[:40]
        path = self.debug_dir / f"{datetime.now():%Y%m%d-%H%M%S-%f}-{kind}-{name}.html"
        try:
            self.debug_dir.mkdir(parents=True, exist_ok=True)
            path.write_text(f"<!-- bermuda {kind}: HTTP {status} for {url} -->\n{text}", encoding="utf-8")
            ours = sorted(p for p in self.debug_dir.glob("*.html") if _DUMP_NAME.match(p.name))
            for old in ours[: max(0, len(ours) - self.max_dumps)]:
                old.unlink(missing_ok=True)
        except OSError:
            return None
        return path


def _with_saved(message: str, saved: Path | None) -> str:
    return f"{message} (Bermuda saved the page as {saved})" if saved else message
