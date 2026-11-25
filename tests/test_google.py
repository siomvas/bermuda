import base64
from datetime import date, datetime

import pytest

from bermuda.google import (
    RESULT_CAP,
    ParseError,
    QueryRejected,
    encode_query,
    extract_payload,
    parse_payload,
)
from helpers import html_for, payload, raw_item, raw_segment


def _fields(buf: bytes) -> list[tuple[int, int | bytes]]:
    """Decode one level of protobuf: [(field_no, value)]."""
    out, i = [], 0
    while i < len(buf):
        key, i = _varint(buf, i)
        field_no, wire = key >> 3, key & 7
        if wire == 0:
            value, i = _varint(buf, i)
        elif wire == 2:
            length, i = _varint(buf, i)
            value, i = buf[i : i + length], i + length
        else:
            raise AssertionError(f"unexpected wire type {wire}")
        out.append((field_no, value))
    return out


def _varint(buf: bytes, i: int) -> tuple[int, int]:
    shift = result = 0
    while True:
        b = buf[i]
        i += 1
        result |= (b & 0x7F) << shift
        shift += 7
        if not b & 0x80:
            return result, i


def test_encode_matches_reference_single_airport_query():
    # The same query as create_query(STN -> BGY, 2026-12-18, nonstop, 1 adult, economy, one-way) in fast-flights.
    assert encode_query(date(2026, 12, 18), ["STN"], ["BGY"], max_stops=0) == (
        "GhwSCjIwMjYtMTItMTgoAGoFEgNTVE5yBRIDQkdZQgEBSAGYAQI="
    )


def test_encode_repeats_airport_fields_and_connecting_airports():
    tfs = encode_query(date(2026, 12, 19), ["LHR", "LGW"], ["SKG"], max_stops=1, connecting=["MUC", "VIE"], adults=2)
    info = _fields(base64.b64decode(tfs))
    leg = dict(_fields(info[0][1])) | {}
    leg_fields = _fields(info[0][1])
    assert leg[2] == b"2026-12-19"
    assert leg[5] == 1
    origins = [dict(_fields(v))[2] for f, v in leg_fields if f == 13]
    assert origins == [b"LHR", b"LGW"]
    assert [v for f, v in leg_fields if f == 15] == [b"MUC", b"VIE"]
    passengers = dict(info)[8]
    assert passengers == b"\x01\x01"  # two adults, packed


def test_encode_bags_filter_only_when_asked():
    plain = _fields(base64.b64decode(encode_query(date(2026, 12, 10), ["STN"], ["MLA"], adults=2)))
    assert 13 not in dict(plain)  # No bags filter: the same query (and cache key) as before.
    tfs = encode_query(date(2026, 12, 10), ["STN"], ["MLA"], adults=2, carry_on_bags=2)
    info = _fields(base64.b64decode(tfs))
    assert [f for f, _ in info] == [3, 8, 9, 13, 19]  # The same order as in the URLs of Google.
    assert _fields(dict(info)[13]) == [(2, 2), (3, 0)]  # 2 cabin bags, 0 checked bags.


def _with_bags(item: list, carry_on_status: int | None) -> list:
    """Add the bag block (item[4]) and the flags (item[5]) of Google to one result."""
    in_price = carry_on_status in (1, 2)
    bags = [None, None, None, None, carry_on_status, None, [None, int(in_price)]]
    return [*item, None, None, bags, [int(not in_price), 0, int(carry_on_status == 3)]]


def test_parse_cabin_bag_keeps_fares_with_a_carry_on_in_the_price():
    seg = raw_segment("STN", "MLA", datetime(2026, 12, 10, 5, 55), datetime(2026, 12, 10, 10, 10))
    items = [
        _with_bags(raw_item([seg], 78, "KM"), 1),  # In the fare.
        _with_bags(raw_item([seg], 67, "FR"), 2),  # Ryanair: the fee is in the price.
        _with_bags(raw_item([seg], 34, "U2"), 3),  # easyJet: Google cannot price the bag.
        _with_bags(raw_item([seg], 60, "SK"), None),  # Not known.
        raw_item([seg], 50),  # No bag block.
    ]
    assert len(parse_payload(payload(items[:2], items[2:]), "x").itineraries) == 5
    page = parse_payload(payload(items[:2], items[2:]), "x", cabin_bag=True)
    assert [i.price for i in page.itineraries] == [78, 67]


def test_extract_payload_variants():
    assert extract_payload(html_for([1, 2, 3])) == [1, 2, 3]
    with pytest.raises(QueryRejected):
        extract_payload(html_for([3, None, []], error=True))
    with pytest.raises(ParseError):
        extract_payload("<html>captcha</html>")


def test_parse_reads_best_and_other_buckets_and_times():
    best = [
        raw_item(
            [raw_segment("STN", "BGY", datetime(2026, 12, 18, 8, 15), datetime(2026, 12, 18, 11, 10), "FR", "1")], 79
        )
    ]
    other = [
        raw_item(
            [raw_segment("STN", "BGY", datetime(2026, 12, 18, 0, 31), datetime(2026, 12, 18, 3, 0), "FR", "2")], 80
        ),
        raw_item(
            [raw_segment("LGW", "MXP", datetime(2026, 12, 18, 23, 0), datetime(2026, 12, 19, 1, 55), "U2", "3")], None
        ),
        ["garbage"],
    ]
    page = parse_payload(payload(best, other), "https://link")
    assert [i.price for i in page.itineraries] == [79, 80, None]
    first, second, third = page.itineraries
    assert first.depart == datetime(2026, 12, 18, 8, 15)
    assert first.segments[0].flight == "FR 1" and first.segments[0].airline == "Ryanair"
    assert second.depart == datetime(2026, 12, 18, 0, 31)  # Google encodes 00:31 as [None, 31]
    assert third.arrive == datetime(2026, 12, 19, 1, 55)
    assert not page.truncated


def test_parse_flags_truncated_lists_and_empty_pages():
    seg = raw_segment("STN", "BGY", datetime(2026, 12, 18, 8), datetime(2026, 12, 18, 11))
    page = parse_payload(payload(None, [raw_item([seg], 10)] * RESULT_CAP), "x")
    assert page.truncated
    assert parse_payload(payload(None, None), "x").itineraries == []


def test_parse_real_layout_sample():
    """A one-ticket itinerary from a live response. The fields that Bermuda does not read are removed."""
    flight = [
        "EW", ["Eurowings"],
        [
            [None, None, None, "LGW", "London Gatwick Airport", "Cologne Bonn Airport", "CGN", None, [7, 50], None,
             [10, 10], 80, [], 2, "74 cm", None, 1, "Airbus A319", None, 0, [2026, 12, 19], [2026, 12, 19],
             ["EW", "471", None, "Eurowings"]],
            [None, None, None, "CGN", "Cologne Bonn Airport", "Thessaloniki Airport", "SKG", None, [17, 15], None,
             [20, 45], 150, [], 2, "74 cm", None, 1, "Airbus A320neo", None, 0, [2026, 12, 19], [2026, 12, 19],
             ["EW", "652", None, "Eurowings"]],
        ],
        "LGW", [2026, 12, 19], [7, 50], "SKG", [2026, 12, 19], [20, 45], 655,
    ]  # fmt: skip
    page = parse_payload(payload([[flight, [[None, 270], "token"]]], None), "x")
    (itin,) = page.itineraries
    assert itin.price == 270
    assert itin.via == ("CGN",)
    assert itin.flights == "EW 471 + EW 652"
    assert itin.arrive == datetime(2026, 12, 19, 20, 45)


class _Resp:
    def __init__(self, status: int, text: str, url: str = "https://www.google.com/travel/flights?tfs=x"):
        self.status_code, self.text, self.url = status, text, url


class _ScriptedHTTP:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = 0
        self.params = []

    def get(self, url, params=None):
        self.calls += 1
        self.params.append(params)
        return self.responses.pop(0)


def _client_with(monkeypatch, responses, **kw):
    import bermuda.google as g

    http = _ScriptedHTTP(responses)
    waits = []
    client = g.GoogleFlights(min_interval=0, on_wait=waits.append, **kw)
    monkeypatch.setattr(client, "_client", lambda: http)
    monkeypatch.setattr(client, "_sleep", lambda seconds: None)
    return client, http, waits


def test_client_backs_off_on_429_then_succeeds(monkeypatch):
    seg = raw_segment("STN", "BGY", datetime(2026, 12, 18, 8), datetime(2026, 12, 18, 11))
    ok = _Resp(200, html_for(payload([raw_item([seg], 79)], None)))
    sorry = _Resp(429, "captcha", url="https://www.google.com/sorry/index?continue=x")
    client, http, waits = _client_with(monkeypatch, [sorry, ok])
    page = client.search(date(2026, 12, 18), ["STN"], ["BGY"])
    assert [i.price for i in page.itineraries] == [79]
    assert http.calls == 2 and client.requests_made == 2
    assert waits and "limits the request rate" in waits[0]


def test_client_cabin_bag_asks_for_one_bag_per_adult_and_filters(monkeypatch):
    from bermuda.google import GoogleFlights

    seg = raw_segment("STN", "MLA", datetime(2026, 12, 10, 5, 55), datetime(2026, 12, 10, 10, 10))
    page = payload([_with_bags(raw_item([seg], 134), 2), _with_bags(raw_item([seg], 68, "U2"), 3)], None)
    client, http, _ = _client_with(monkeypatch, [_Resp(200, html_for(page))], adults=2, cabin_bag=True)
    result = client.search(date(2026, 12, 10), ["STN"], ["MLA"])
    assert [i.price for i in result.itineraries] == [134]
    info = dict(_fields(base64.b64decode(http.params[0]["tfs"])))
    assert _fields(info[13]) == [(2, 2), (3, 0)]
    assert result.itineraries[0].link == client.url_for(date(2026, 12, 10), ["STN"], ["MLA"])
    # The URL is the key of the page cache. Thus a search with a cabin bag never uses pages without bags.
    plain = GoogleFlights(adults=2).url_for(date(2026, 12, 10), ["STN"], ["MLA"])
    assert plain != client.url_for(date(2026, 12, 10), ["STN"], ["MLA"])


def test_client_gives_up_when_rate_limited(monkeypatch):
    from bermuda.google import RateLimited

    client, http, _ = _client_with(monkeypatch, [_Resp(429, "")] * 3, max_retries=3)
    with pytest.raises(RateLimited):
        client.search(date(2026, 12, 18), ["STN"], ["BGY"])
    assert http.calls == 3


def test_client_reports_pages_without_data_as_parse_errors(monkeypatch):
    client, http, _ = _client_with(monkeypatch, [_Resp(200, "<html>new layout</html>")] * 5)
    with pytest.raises(ParseError):
        client.search(date(2026, 12, 18), ["STN"], ["BGY"])
    assert http.calls == 2


def test_client_detects_consent_redirect(monkeypatch):
    from bermuda.google import ConsentRequired

    client, _, _ = _client_with(monkeypatch, [_Resp(200, "consent", url="https://consent.google.com/ml?continue=x")])
    with pytest.raises(ConsentRequired):
        client.search(date(2026, 12, 18), ["STN"], ["BGY"])


def test_cancel_wakes_sleepers(monkeypatch):
    import threading
    import time

    from bermuda.google import Cancelled, GoogleFlights

    client = GoogleFlights(min_interval=0)
    client._pause_until = time.monotonic() + 600  # As if Google told the client to wait 10 minutes.
    errors = []

    def worker():
        try:
            client._wait_turn()
        except Cancelled as exc:
            errors.append(exc)

    t = threading.Thread(target=worker)
    t.start()
    client.cancel()
    t.join(timeout=5)
    assert not t.is_alive() and len(errors) == 1


_VERIFYING = _Resp(
    200,
    "<html><head><title>Verifying...</title><style>.sgsync-verification-message{}</style></head></html>",
    url="https://www.google.com/sgsync?url=https://www.google.com/travel/flights",
)


def test_bot_check_is_retried_once_then_reported_and_saved(monkeypatch, tmp_path):
    from bermuda.google import VerificationRequired

    client, http, _ = _client_with(monkeypatch, [_VERIFYING, _VERIFYING, _VERIFYING], debug_dir=tmp_path)
    with pytest.raises(VerificationRequired) as err:
        client.search(date(2026, 12, 23), ["LHR", "STN"], ["SKG"], max_stops=1, connecting=["MUC"])
    assert http.calls == 2
    saved = sorted(tmp_path.iterdir())
    assert len(saved) == 2 and all("-verification-" in p.name for p in saved)
    assert str(saved[-1]) in str(err.value)
    assert saved[0].read_text().startswith("<!-- bermuda verification: HTTP 200 for https://www.google.com/travel/")


def test_bot_check_that_clears_on_retry_returns_results(monkeypatch):
    seg = raw_segment("STN", "BGY", datetime(2026, 12, 18, 8), datetime(2026, 12, 18, 11))
    ok = _Resp(200, html_for(payload([raw_item([seg], 79)], None)))
    client, http, _ = _client_with(monkeypatch, [_VERIFYING, ok])
    page = client.search(date(2026, 12, 18), ["STN"], ["BGY"])
    assert [i.price for i in page.itineraries] == [79] and http.calls == 2


def test_unreadable_pages_are_labelled(monkeypatch, tmp_path):
    no_data = _Resp(200, "<html>new layout</html>")
    client, _, _ = _client_with(monkeypatch, [no_data, no_data], debug_dir=tmp_path)
    with pytest.raises(ParseError, match=r"the page has no flight data \(Bermuda saved the page as"):
        client.search(date(2026, 12, 18), ["STN"], ["BGY"])
    empty_block = _Resp(200, '<script class="ds:1" nonce="x">AF_initDataCallback({key: \'ds:1\'});</script>')
    client, _, _ = _client_with(monkeypatch, [empty_block], debug_dir=tmp_path)
    with pytest.raises(ParseError, match="ds:1 block has no data"):
        client.search(date(2026, 12, 18), ["STN"], ["BGY"])
    kinds = sorted(p.name.split("-")[3] for p in tmp_path.iterdir())
    assert kinds == [
        "no",
        "no",
        "unparseable",
    ]  # "no-data" two times (the first request and the second request), then "unparseable".


def test_saved_pages_are_pruned_without_touching_other_files(tmp_path):
    from bermuda.google import GoogleFlights

    (tmp_path / "my-notes.html").write_text("keep me")
    client = GoogleFlights(debug_dir=tmp_path, max_dumps=3)
    paths = [client._dump("tfs", f"page {i}", "no-data", "https://example.invalid", 200) for i in range(5)]
    assert all(paths)
    remaining = sorted(p.name for p in tmp_path.iterdir())
    assert "my-notes.html" in remaining and len(remaining) == 4
    assert [p.name for p in paths[-3:]] == [n for n in remaining if n != "my-notes.html"]
