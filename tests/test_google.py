import base64
from datetime import date, datetime

import pytest

from helpers import html_for, payload, raw_item, raw_segment
from triangle_fares.google import (
    RESULT_CAP,
    ParseError,
    QueryRejected,
    encode_query,
    extract_payload,
    parse_payload,
)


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
    # Same query as fast-flights' create_query(STN -> BGY, 2026-12-18, nonstop, 1 adult, economy, one-way).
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
    """A one-ticket itinerary copied from a live response (fields we don't read trimmed)."""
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

    def get(self, url, params=None):
        self.calls += 1
        return self.responses.pop(0)


def _client_with(monkeypatch, responses, **kw):
    import triangle_fares.google as g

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
    assert waits and "rate-limiting" in waits[0]


def test_client_gives_up_when_rate_limited(monkeypatch):
    from triangle_fares.google import RateLimited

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
    from triangle_fares.google import ConsentRequired

    client, _, _ = _client_with(monkeypatch, [_Resp(200, "consent", url="https://consent.google.com/ml?continue=x")])
    with pytest.raises(ConsentRequired):
        client.search(date(2026, 12, 18), ["STN"], ["BGY"])


def test_cancel_wakes_sleepers(monkeypatch):
    import threading
    import time

    from triangle_fares.google import Cancelled, GoogleFlights

    client = GoogleFlights(min_interval=0)
    client._pause_until = time.monotonic() + 600  # as if Google had asked us to wait 10 minutes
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
    from triangle_fares.google import VerificationRequired

    client, http, _ = _client_with(monkeypatch, [_VERIFYING, _VERIFYING, _VERIFYING], debug_dir=tmp_path)
    with pytest.raises(VerificationRequired) as err:
        client.search(date(2026, 12, 23), ["LHR", "STN"], ["SKG"], max_stops=1, connecting=["MUC"])
    assert http.calls == 2
    saved = sorted(tmp_path.iterdir())
    assert len(saved) == 2 and all("-verification-" in p.name for p in saved)
    assert str(saved[-1]) in str(err.value)
    assert saved[0].read_text().startswith("<!-- triangle-fares verification: HTTP 200 for https://www.google.com/travel/")


def test_bot_check_that_clears_on_retry_returns_results(monkeypatch):
    seg = raw_segment("STN", "BGY", datetime(2026, 12, 18, 8), datetime(2026, 12, 18, 11))
    ok = _Resp(200, html_for(payload([raw_item([seg], 79)], None)))
    client, http, _ = _client_with(monkeypatch, [_VERIFYING, ok])
    page = client.search(date(2026, 12, 18), ["STN"], ["BGY"])
    assert [i.price for i in page.itineraries] == [79] and http.calls == 2


def test_unreadable_pages_are_labelled(monkeypatch, tmp_path):
    no_data = _Resp(200, "<html>new layout</html>")
    client, _, _ = _client_with(monkeypatch, [no_data, no_data], debug_dir=tmp_path)
    with pytest.raises(ParseError, match="page had no flight data .page saved as"):
        client.search(date(2026, 12, 18), ["STN"], ["BGY"])
    empty_block = _Resp(200, "<script class=\"ds:1\" nonce=\"x\">AF_initDataCallback({key: 'ds:1'});</script>")
    client, _, _ = _client_with(monkeypatch, [empty_block], debug_dir=tmp_path)
    with pytest.raises(ParseError, match="ds:1 block has no data"):
        client.search(date(2026, 12, 18), ["STN"], ["BGY"])
    kinds = sorted(p.name.split("-")[3] for p in tmp_path.iterdir())
    assert kinds == ["no", "no", "unparseable"]  # "no-data" twice (first try and retry), then "unparseable"


def test_saved_pages_are_pruned_without_touching_other_files(tmp_path):
    from triangle_fares.google import GoogleFlights

    (tmp_path / "my-notes.html").write_text("keep me")
    client = GoogleFlights(debug_dir=tmp_path, max_dumps=3)
    paths = [client._dump("tfs", f"page {i}", "no-data", "https://example.invalid", 200) for i in range(5)]
    assert all(paths)
    remaining = sorted(p.name for p in tmp_path.iterdir())
    assert "my-notes.html" in remaining and len(remaining) == 4
    assert [p.name for p in paths[-3:]] == [n for n in remaining if n != "my-notes.html"]
