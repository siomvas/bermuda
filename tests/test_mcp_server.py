"""Tests for the MCP server. The tests use the in-memory client of the MCP SDK and a fake Google backend."""

import threading
from datetime import date

import pytest

pytest.importorskip("mcp")

import json

import anyio
import jsonschema
from mcp import Client
from test_cli import FLIGHTS
from test_open_jaw import OPEN_JAW_FLIGHTS

from bermuda import mcp_server
from bermuda.airports import expand_airports
from bermuda.costs import DISCLAIMER
from bermuda.google import Cancelled, RateLimited
from bermuda.mcp_server import RequestBudget, Searches, ServerSettings, build_server
from test_search import FakeBackend

TODAY = date(2026, 11, 26)
TRIP = {
    "origin": "LON",
    "destination": "SKG",
    "depart_from": "2026-12-18",
    "depart_to": "2026-12-20",
    "return_from": "2027-01-08",
    "return_to": "2027-01-10",
}
TOOLS = {"find_airports", "estimate_search", "start_search", "get_search", "cancel_search"}


def fake_backend(flights=FLIGHTS):
    backend = FakeBackend(flights)
    backend.on_wait, backend.requests_made = None, 0
    return backend


class SlowBackend(FakeBackend):
    """Wait in the first query until Bermuda cancels the search."""

    def __init__(self):
        super().__init__(FLIGHTS)
        self.on_wait, self.requests_made = None, 0
        self.started, self.stop = threading.Event(), threading.Event()

    def cancel(self):
        self.stop.set()

    def search(self, *args, **kwargs):
        self.started.set()
        self.stop.wait(5)
        raise Cancelled()


def make(tmp_path, backend=None, clock=None, **settings):
    backend = backend if backend is not None else fake_backend()
    searches = Searches(
        ServerSettings(cache_file=tmp_path / "cache.sqlite3", **settings),
        backend_factory=lambda params: backend,
        today=lambda: TODAY,
        **({"clock": clock} if clock else {}),
    )
    return searches, build_server(searches)


def run(server, steps, mode="auto"):
    """Connect a client to the server in this process, and run ``steps(client)``."""

    async def main():
        async with Client(server, mode=mode) as client:
            return await steps(client)

    return anyio.run(main)


def text(result) -> str:
    return "\n".join(block.text for block in result.content)


async def finish(client, search_id):
    for _ in range(20):
        result = await client.call_tool("get_search", {"search_id": search_id, "wait_seconds": 5})
        if result.structured_content["status"] != "running":
            return result
    raise AssertionError("the search did not stop")


@pytest.mark.parametrize("mode", ["auto", "legacy"])  # auto: protocol 2026-07-28. legacy: the 2025-11-25 handshake.
def test_tools_schemas_annotations_and_instructions(tmp_path, mode):
    _, server = make(tmp_path)

    async def steps(client):
        return client.protocol_version, client.instructions, (await client.list_tools()).tools

    version, instructions, tools = run(server, steps, mode)
    assert version == ("2026-07-28" if mode == "auto" else "2025-11-25")
    assert (
        "find_airports" in instructions and "self-transfer" in instructions and "Do not guess the dates" in instructions
    )
    by_name = {t.name: t for t in tools}
    assert set(by_name) == TOOLS
    for tool in tools:
        assert tool.title and tool.description
        assert tool.output_schema["type"] == "object" and tool.output_schema["properties"]
        for name, prop in tool.input_schema["properties"].items():
            assert prop.get("description"), f"{tool.name}.{name} has no description"
    # The tools that read Google must not ask for the confirmation of a write action.
    start = by_name["start_search"].annotations
    assert start.read_only_hint is True and start.open_world_hint is True
    for name in ("find_airports", "estimate_search", "get_search"):
        assert by_name[name].annotations.read_only_hint is True
        assert by_name[name].annotations.open_world_hint is False
    cancel = by_name["cancel_search"].annotations
    assert cancel.read_only_hint is False and cancel.destructive_hint is False

    schema = by_name["start_search"].input_schema
    assert by_name["estimate_search"].input_schema["properties"] == schema["properties"]  # The same inputs.
    assert sorted(schema["required"]) == ["depart_from", "destination", "origin"]
    assert schema["properties"]["depart_from"]["format"] == "date"
    assert "interval" not in schema["properties"] and "refresh" not in schema["properties"]  # Guardrails.
    # The 2.0 search settings.
    props = schema["properties"]
    assert props["zone"]["enum"] == ["schengen", "non-schengen", "any", "gulf"]
    assert props["zone"]["default"] == "schengen" and "gulf" in props["zone"]["description"]
    for name in ("same_dest_airport", "same_home_airport", "total_cost", "any_hub"):
        assert props[name]["type"] == "boolean" and props[name]["default"] is False, name
    assert props["origin"]["minLength"] == props["destination"]["minLength"] == 2  # For example GR.
    assert "country codes" in props["origin"]["description"] and "GR" in props["destination"]["description"]
    assert "240 minutes" in props["min_connection_minutes"]["description"]  # The default of the zone gulf.
    assert "same_dest_airport" in instructions and "total_cost" in instructions and "gulf" in instructions
    result = by_name["get_search"].output_schema["$defs"]
    assert {"different_airports", "airport_notes", "airports"} <= set(result["RoundTrip"]["properties"])
    assert {"different_airports", "airport_notes"} <= set(result["DatePair"]["properties"])
    assert set(by_name["get_search"].output_schema["properties"]["status"]["enum"]) == {
        "running",
        "done",
        "failed",
        "cancelled",
    }


def test_estimate_search_sends_no_requests(tmp_path):
    backend = fake_backend()
    searches, server = make(tmp_path, backend=backend, max_requests=200)

    async def steps(client):
        first = await client.call_tool("estimate_search", TRIP)
        started = await client.call_tool("start_search", TRIP)
        await finish(client, started.structured_content["search_id"])
        again = await client.call_tool("estimate_search", TRIP)
        wide = await client.call_tool("estimate_search", {**TRIP, "depart_to": "2026-12-30"})
        bad = await client.call_tool("estimate_search", {**TRIP, "origin": "Londres"})
        return first, again, wide, bad

    first, again, wide, bad = run(server, steps)
    assert not first.is_error
    est = first.structured_content
    assert est["origin_airports"] and est["depart_dates"][0] == "2026-12-18"
    assert 0 < est["requests_min"] <= est["requests_max"] and est["pages_in_cache"] == 0
    assert est["request_limit"] == 200 and est["within_limit"] and "start_search" in est["next_step"]
    assert "Requests to Google" in text(first)
    # The search filled the cache. Then the estimate needs no requests.
    assert again.structured_content["requests_max"] == 0 and again.structured_content["pages_in_cache"] > 0
    # 13 outbound days need more than the limit of 200 requests.
    assert wide.structured_content["within_limit"] is False and "fewer dates" in wide.structured_content["next_step"]
    assert bad.is_error and "find_airports" in text(bad)
    assert searches.running() is None


def test_find_airports(tmp_path):
    _, server = make(tmp_path)

    async def steps(client):
        tool = next(t for t in (await client.list_tools()).tools if t.name == "find_airports")
        out = {}
        for query in ("Thessaloniki", "London", "Greece", "Nowhere-at-all"):
            result = await client.call_tool("find_airports", {"query": query})
            assert not result.is_error
            jsonschema.validate(result.structured_content, tool.output_schema)
            out[query] = result
        return out

    found = run(server, steps)
    skg = found["Thessaloniki"].structured_content["matches"][0]
    assert (skg["code"], skg["kind"], skg["country"], skg["hub"]) == ("SKG", "airport", "Greece", True)
    assert "SKG (airport)" in text(found["Thessaloniki"])
    lon = found["London"].structured_content["matches"][0]
    assert (lon["code"], lon["kind"]) == ("LON", "metro") and {"LHR", "LGW", "STN"} <= set(lon["airports"])
    greece = found["Greece"].structured_content["matches"][0]
    assert (greece["code"], greece["kind"]) == ("GR", "country") and "ATH" in greece["airports"]
    next_step = found["Greece"].structured_content["next_step"]
    assert "a country code in the origin or destination" in next_step and "estimate_search" in next_step
    assert found["Nowhere-at-all"].structured_content["matches"] == []
    assert "Ask the user" in found["Nowhere-at-all"].structured_content["next_step"]


@pytest.mark.parametrize("mode", ["auto", "legacy"])
def test_search_round_trip(tmp_path, mode):
    backend = fake_backend()
    _, server = make(tmp_path, backend)

    async def steps(client):
        tools = {t.name: t for t in (await client.list_tools()).tools}
        started = await client.call_tool("start_search", TRIP)
        assert not started.is_error, text(started)
        jsonschema.validate(started.structured_content, tools["start_search"].output_schema)
        done = await finish(client, started.structured_content["search_id"])
        jsonschema.validate(done.structured_content, tools["get_search"].output_schema)
        return started, done

    started, done = run(server, steps, mode)
    s = started.structured_content
    assert s["status"] == "running" and s["origin_airports"][:3] == ["LHR", "LGW", "STN"]
    assert s["depart_dates"] == ["2026-12-18", "2026-12-19", "2026-12-20"] and s["request_limit"] == 500
    assert "get_search" in s["next_step"]

    d = done.structured_content
    assert d["status"] == "done" and d["error"] is None
    assert d["requests_sent"] == len(backend.queries) > 0
    r = d["result"]
    assert r["currency"] == "GBP" and r["lowest_round_trip"]["total"] == 346
    assert r["lowest_round_trip"]["return"]["hub"] == "BGY/MXP"
    out = r["outbound"][0]
    assert (out["price"], out["price_text"], out["date"], out["hub"], out["hub_city"]) == (
        242,
        "£242",
        "2026-12-19",
        "VIE",
        "Vienna",
    )
    assert out["ticket_count"] == 2 and out["self_transfer"] and out["nights_at_hub"] == 1
    assert [t["price"] for t in out["tickets"]] == [123, 119]
    assert out["tickets"][0]["google_flights_url"].startswith("https://example.test/STNVIE")
    site = out["tickets"][0]["airline_link"]
    assert site["airline"] == "Ryanair" and site["search"] is True
    assert "dateOut=2026-12-19" in site["url"] and "originIata=STN&destinationIata=VIE" in site["url"]
    assert out["tickets"][0]["flights"][0]["flight"] == "FR 730"
    assert [o["price"] for o in r["return"]] == [104] and r["return_count"] == 1
    assert r["date_pairs"] == [
        {
            "depart_date": "2026-12-19",
            "return_date": "2027-01-09",
            "total": 346,
            "estimated_total": None,
            "outbound_price": 242,
            "return_price": 104,
            "different_airports": False,
            "airport_notes": [],
        }
    ]
    rt = r["lowest_round_trip"]
    assert rt["airports"] == {"leave_home": "STN", "land_at": "SKG", "return_from": "SKG", "land_back_at": "STN"}
    assert rt["different_airports"] is False and rt["airport_notes"] == [] and rt["estimated_total"] is None
    assert r["ranked_by"] == "price" and out["estimate"] is None
    assert not any("different airports" in w for w in r["warnings"])
    assert r["outbound_by_date"] == [{"date": "2026-12-19", "price": 242, "hub": "VIE"}]
    assert any("self-transfer" in w for w in r["warnings"])
    assert any("website of the airline" in w for w in r["warnings"])
    summary = text(done)
    assert "Lowest round trip: £346" in summary and "https://example.test/STNVIE" in summary
    assert "self-transfer" in summary and "Next step:" in summary


def test_one_way_search_and_cabin_bag(tmp_path):
    _, server = make(tmp_path)

    async def steps(client):
        started = await client.call_tool(
            "start_search", {"origin": "STN", "destination": "skg", "depart_from": "2026-12-19", "cabin_bag": True}
        )
        assert not started.is_error, text(started)
        return await finish(client, started.structured_content["search_id"])

    r = run(server, steps).structured_content["result"]
    assert r["return"] is None and r["lowest_round_trip"] is None and r["date_pairs"] == []
    assert [o["price"] for o in r["outbound"]] == [242] and r["query"]["cabin_bag"] is True
    assert any("cabin suitcase" in w for w in r["warnings"])
    assert not any("round trip" in w for w in r["warnings"])  # Only for a return trip.


# Fly into SKG or ATH through VIE. Fly home from SKG or ATH through BGY. See tests/test_open_jaw.py.
OPEN_JAW_TRIP = {
    "origin": "STN",
    "destination": "SKG,ATH",
    "depart_from": "2026-12-19",
    "return_from": "2027-01-09",
    "max_days_at_hub": 1,
    "hubs": "VIE,BGY",
}


def test_round_trips_say_when_they_use_different_airports(tmp_path):
    _, server = make(tmp_path, fake_backend(OPEN_JAW_FLIGHTS))

    async def steps(client):
        tools = {t.name: t for t in (await client.list_tools()).tools}
        out = []
        for extra in ({}, {"same_dest_airport": True}):
            started = await client.call_tool("start_search", {**OPEN_JAW_TRIP, **extra})
            assert not started.is_error, text(started)
            done = await finish(client, started.structured_content["search_id"])
            jsonschema.validate(done.structured_content, tools["get_search"].output_schema)
            out.append((started, done))
        return out

    (open_started, open_done), (same_started, same_done) = run(server, steps)
    # By default, the return can leave from a different destination airport (an open-jaw trip).
    assert any(
        "2 destination airports" in n and "same_dest_airport" in n for n in open_started.structured_content["notes"]
    )
    assert "same_dest_airport" in text(open_started)
    assert "uses different airports: tell the user clearly" in open_done.structured_content["next_step"]
    assert "different airports" not in same_done.structured_content["next_step"]
    r = open_done.structured_content["result"]
    rt = r["lowest_round_trip"]
    assert rt["total"] == 140 and rt["different_airports"] is True  # SKG (90) + the return from ATH (50).
    assert rt["airports"] == {"leave_home": "STN", "land_at": "SKG", "return_from": "ATH", "land_back_at": "STN"}
    assert rt["airport_notes"] == ["you land at SKG, and the return leaves from ATH"]
    assert (
        r["date_pairs"][0]["different_airports"] is True and r["date_pairs"][0]["airport_notes"] == rt["airport_notes"]
    )
    assert any("different airports" in w for w in r["warnings"])
    assert r["query"]["same_dest_airport"] is False
    summary = text(open_done)
    assert "Different airports: you land at SKG, and the return leaves from ATH." in summary
    assert "back Sat 09 Jan: £140. Different airports: you land at SKG" in summary

    # same_dest_airport: the return leaves from the arrival airport. get_search uses the rule for all round trips.
    assert any("must use the same airport" in n for n in same_started.structured_content["notes"])
    r = same_done.structured_content["result"]
    rt = r["lowest_round_trip"]
    assert rt["total"] == 160 and rt["different_airports"] is False and rt["airport_notes"] == []  # ATH and ATH.
    assert rt["airports"]["land_at"] == rt["airports"]["return_from"] == "ATH"
    assert [p["total"] for p in r["date_pairs"]] == [160] and not r["date_pairs"][0]["different_airports"]
    assert not any("different airports" in w for w in r["warnings"]) and r["query"]["same_dest_airport"] is True
    assert "Different airports" not in text(same_done)


def test_country_codes_in_origin_and_destination(tmp_path):
    _, server = make(tmp_path)

    async def steps(client):
        country = await client.call_tool("estimate_search", {**TRIP, "origin": "GB", "destination": "gr"})
        started = await client.call_tool("start_search", {**TRIP, "destination": "SKG GR"})
        await client.call_tool("cancel_search", {"search_id": started.structured_content["search_id"]})
        await finish(client, started.structured_content["search_id"])
        unknown = await client.call_tool("estimate_search", {**TRIP, "destination": "QQ"})
        uk = await client.call_tool("estimate_search", {**TRIP, "origin": "UK"})
        no_airports = await client.call_tool("estimate_search", {**TRIP, "destination": "AQ"})
        return country, started, unknown, uk, no_airports

    country, started, unknown, uk, no_airports = run(server, steps)
    assert not country.is_error, text(country)
    est = country.structured_content
    assert est["origin_airports"] == expand_airports("GB") and est["destination_airports"] == expand_airports("GR")
    assert len(est["destination_airports"]) == 18 and "JMK" in est["destination_airports"]
    notes = "\n".join(est["notes"])
    assert f"The home list has {len(expand_airports('GB'))} airports" in notes
    assert "The destination list has 18 airports" in notes and "approximately 2 times" in notes
    assert "Note: The destination list has 18 airports" in text(country)
    assert not started.is_error and started.structured_content["destination_airports"] == expand_airports("SKG,GR")
    assert unknown.is_error and "QQ" in text(unknown) and "2-letter country codes" in text(unknown)
    assert uk.is_error and "GB = United Kingdom (country)" in text(uk)
    assert no_airports.is_error and "Bermuda knows no airports in AQ" in text(no_airports)


def test_zones(tmp_path):
    _, server = make(tmp_path)

    async def steps(client):
        default = await client.call_tool("estimate_search", TRIP)
        gulf = await client.call_tool("estimate_search", {**TRIP, "zone": "gulf"})
        old_name = await client.call_tool("estimate_search", {**TRIP, "any_hub": True})
        unknown = await client.call_tool("estimate_search", {**TRIP, "zone": "mars"})
        started = await client.call_tool("start_search", {**TRIP, "zone": "gulf"})
        done = await finish(client, started.structured_content["search_id"])
        return default, gulf, old_name, unknown, started, done

    default, gulf, old_name, unknown, started, done = run(server, steps)
    assert default.structured_content["zone"] == "schengen"
    assert not any("Caution" in n for n in default.structured_content["notes"])
    g = gulf.structured_content
    assert g["zone"] == "gulf" and g["hub_count"] < default.structured_content["hub_count"]
    assert any(n.startswith("Caution for the zone gulf:") and "passport control" in n for n in g["notes"])
    assert "Caution for the zone gulf" in text(gulf) and "in the zone gulf" in text(gulf)
    assert old_name.structured_content["zone"] == "any"  # any_hub is the old name for the zone any.
    assert any("Caution for the zone any" in n for n in old_name.structured_content["notes"])
    assert unknown.is_error
    assert started.structured_content["zone"] == "gulf"
    assert any("Caution for the zone gulf" in n for n in started.structured_content["notes"])
    r = done.structured_content["result"]
    assert r["query"]["zone"] == "gulf" and r["query"]["min_connection"] == 240
    assert any("The zone gulf has long flights" in w for w in r["warnings"])


def test_total_cost_uses_the_cost_file(tmp_path, monkeypatch):
    costs_file = tmp_path / "costs.json"
    costs_file.write_text(json.dumps({"currency": "GBP", "checked_bags": 1, "bag_fees": {"FR": 30}, "night_cost": 40}))
    _, server = make(tmp_path, costs_file=costs_file)

    async def steps(client):
        tools = {t.name: t for t in (await client.list_tools()).tools}
        est = await client.call_tool("estimate_search", {**TRIP, "total_cost": True})
        other_currency = await client.call_tool("estimate_search", {**TRIP, "total_cost": True, "currency": "EUR"})
        started = await client.call_tool("start_search", {**TRIP, "total_cost": True})
        done = await finish(client, started.structured_content["search_id"])
        jsonschema.validate(done.structured_content, tools["get_search"].output_schema)
        return est, other_currency, started, done

    est, other_currency, started, done = run(server, steps)
    assert any(str(costs_file) in n for n in est.structured_content["notes"])
    assert other_currency.is_error and "does not convert currencies" in text(other_currency)
    assert any(str(costs_file) in n for n in started.structured_content["notes"])
    r = done.structured_content["result"]
    assert r["ranked_by"] == "estimated_total" and DISCLAIMER in r["warnings"]
    out = r["outbound"][0]
    # 2 tickets on FR: 2 bag fees of £30. One night at VIE: £40.
    assert out["price"] == 242 and out["estimate"] == {
        "fare": 242,
        "bags": 60,
        "nights": 40,
        "airport_change": 0,
        "time": 0,
        "total": 342,
        "total_text": "£342",
        "no_bag_fee": [],
    }
    rt = r["lowest_round_trip"]
    assert rt["total"] == 346 and rt["estimated_total"] == 342 + 164 and rt["estimated_total_text"] == "£506"
    assert r["date_pairs"][0]["estimated_total"] == 506 and r["date_pairs"][0]["total"] == 346
    assert r["query"]["total_cost"]["file"] == str(costs_file) and r["query"]["total_cost"]["found"] is True
    summary = text(done)
    assert "Lowest estimated total for a round trip: £506 (price £346)" in summary
    assert "not prices" in done.structured_content["next_step"]
    assert "estimated total £342 (price £242, +£60 bags, +£40 1 night)" in summary

    # Without a cost file, all extra costs are 0. The notes tell the model.
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    _, server = make(tmp_path)
    missing = run(server, lambda client: client.call_tool("estimate_search", {**TRIP, "total_cost": True}))
    assert not missing.is_error
    assert any("found no cost file" in n and str(tmp_path / "config") in n for n in missing.structured_content["notes"])


def test_input_errors_tell_the_model_what_to_do(tmp_path):
    _, server = make(tmp_path)

    async def steps(client):
        cases = {
            "name": {**TRIP, "origin": "Thessaloniki"},
            "code": {**TRIP, "destination": "XQZ"},
            "hub": {**TRIP, "hubs": "VIE, Q9"},
            "past": {**TRIP, "depart_from": "2026-11-01"},
            "far": {**TRIP, "return_from": "2027-12-01", "return_to": "2027-12-02"},
            "order": {**TRIP, "return_from": "2026-12-10", "return_to": "2026-12-12"},
            "schema": {**TRIP, "depart_from": "soon"},
            "stay": {**TRIP, "max_days_at_hub": 30},
        }
        return {name: await client.call_tool("start_search", args) for name, args in cases.items()}

    results = run(server, steps)
    assert all(r.is_error for r in results.values())
    name = text(results["name"])
    assert "SKG = Thessaloniki, Greece" in name and "find_airports" in name
    assert "XQZ" in text(results["code"]) and "find_airports" in text(results["code"])
    assert "Q9" in text(results["hub"])
    assert "in the past" in text(results["past"]) and "Ask the user" in text(results["past"])
    assert "too far in the future" in text(results["far"])
    assert "Return dates must be after the outbound dates" in text(results["order"])
    assert "call start_search again" in text(results["order"])


def test_one_search_at_a_time_and_cancel(tmp_path):
    backend = SlowBackend()
    _, server = make(tmp_path, backend)

    async def steps(client):
        first = await client.call_tool("start_search", TRIP)
        first_id = first.structured_content["search_id"]
        assert await anyio.to_thread.run_sync(backend.started.wait, 5)
        running = await client.call_tool("get_search", {"search_id": first_id, "wait_seconds": 0})
        second = await client.call_tool("start_search", {**TRIP, "destination": "ATH"})
        cancelled = await client.call_tool("cancel_search", {"search_id": first_id})
        stopped = await finish(client, first_id)
        backend.stop.clear()
        backend.started.clear()
        third = await client.call_tool("start_search", {**TRIP, "destination": "ATH"})
        await client.call_tool("cancel_search", {"search_id": third.structured_content["search_id"]})
        return first_id, running, second, cancelled, stopped, third

    first_id, running, second, cancelled, stopped, third = run(server, steps)
    assert running.structured_content["status"] == "running"
    assert "get_search again" in running.structured_content["next_step"]
    assert second.is_error and first_id in text(second) and "cancel_search" in text(second)
    assert cancelled.structured_content["search_id"] == first_id
    assert stopped.structured_content["status"] == "cancelled" and stopped.structured_content["error"] is None
    assert not third.is_error


def test_request_limit_stops_the_search(tmp_path):
    backend = fake_backend()
    _, server = make(tmp_path, backend, max_requests=10)

    async def steps(client):
        tools = {t.name: t for t in (await client.list_tools()).tools}
        started = await client.call_tool("start_search", {**TRIP, "max_requests": 3000})
        done = await finish(client, started.structured_content["search_id"])
        jsonschema.validate(done.structured_content, tools["get_search"].output_schema)
        return started, done

    started, done = run(server, steps)
    assert started.structured_content["request_limit"] == 10  # The model cannot increase the limit of the user.
    d = done.structured_content
    assert d["status"] == "failed" and d["error"]["code"] == "request_limit" and d["result"] is None
    assert len(backend.queries) == 10 and d["requests_sent"] == 10
    assert "shorter" in d["next_step"] and "settings" in d["next_step"]


def test_model_can_lower_the_request_limit(tmp_path):
    _, server = make(tmp_path)

    async def steps(client):
        started = await client.call_tool("start_search", {**TRIP, "max_requests": 50})
        await finish(client, started.structured_content["search_id"])  # Do not leave the search to the next test.
        return started

    assert run(server, steps).structured_content["request_limit"] == 50


def test_rate_limit_pauses_new_searches(tmp_path):
    class Limited(FakeBackend):
        def search(self, *args, **kwargs):
            raise RateLimited("Google refused the requests again and again.")

    backend = Limited(FLIGHTS)
    backend.on_wait, backend.requests_made = None, 0
    now = [1_000_000.0]
    _, server = make(tmp_path, backend, clock=lambda: now[0])

    async def steps(client):
        started = await client.call_tool("start_search", TRIP)
        failed = await finish(client, started.structured_content["search_id"])
        refused = await client.call_tool("start_search", TRIP)
        now[0] += 11 * 60
        allowed = await client.call_tool("start_search", TRIP)
        await finish(client, allowed.structured_content["search_id"])
        return failed, refused, allowed

    failed, refused, allowed = run(server, steps)
    f = failed.structured_content
    assert f["status"] == "failed" and f["error"]["code"] == "rate_limited"
    assert "Wait 10 minutes" in f["next_step"] and "Do not start the search again now" in f["next_step"]
    assert (
        refused.is_error and "Wait 10 minutes" in text(refused) and "Do not start the search again now" in text(refused)
    )
    assert not allowed.is_error


def test_unknown_search_id(tmp_path):
    _, server = make(tmp_path)

    async def steps(client):
        return (
            await client.call_tool("get_search", {"search_id": "abc123", "wait_seconds": 0}),
            await client.call_tool("cancel_search", {"search_id": "abc123"}),
        )

    for result in run(server, steps):
        assert result.is_error and "start_search" in text(result) and "abc123" in text(result)


def test_progress_notifications(tmp_path):
    backend = SlowBackend()
    _, server = make(tmp_path, backend)
    seen = []

    async def on_progress(progress, total, message):
        seen.append((progress, total, message))

    async def steps(client):
        started = await client.call_tool("start_search", TRIP)
        search_id = started.structured_content["search_id"]
        await client.call_tool("get_search", {"search_id": search_id, "wait_seconds": 1}, progress_callback=on_progress)
        await client.call_tool("cancel_search", {"search_id": search_id})

    run(server, steps)
    assert seen and seen[0][1] > 0 and "outbound" in seen[0][2]


def test_request_budget_counts_and_forwards():
    backend = fake_backend()
    budget = RequestBudget(backend, limit=2)
    budget.on_wait = print
    assert backend.on_wait is print and budget.on_wait is print
    day = date(2026, 12, 19)
    assert budget.url_for(day, ["STN"], ["VIE"]) == backend.url_for(day, ["STN"], ["VIE"])
    budget.search(day, ["STN"], ["VIE"])
    budget.search(day, ["STN"], ["VIE"])
    with pytest.raises(Cancelled):
        budget.search(day, ["STN"], ["VIE"])
    assert budget.limit_reached and budget.requests_made == 2 and len(backend.queries) == 2


def test_command_line(monkeypatch, tmp_path):
    calls = []
    made = []
    real_build = mcp_server.build_server

    def build(searches):
        made.append(searches)
        return real_build(searches)

    monkeypatch.setattr(mcp_server, "build_server", build)
    monkeypatch.setattr(
        mcp_server.MCPServer, "run", lambda self, transport="stdio", **kw: calls.append((transport, kw))
    )
    monkeypatch.setenv("BERMUDA_MAX_REQUESTS", "120")
    monkeypatch.setenv("BERMUDA_CURRENCY", "eur")

    assert mcp_server.main(["--cache-file", str(tmp_path / "c.sqlite3"), "--costs", str(tmp_path / "costs.json")]) == 0
    assert calls[-1] == ("stdio", {})
    settings = made[-1].settings
    assert (settings.max_requests, settings.currency) == (120, "EUR")
    assert settings.costs_file == tmp_path / "costs.json" and made[-1].app.costs_file == tmp_path / "costs.json"

    assert mcp_server.main(["--http", "--port", "9100", "--allow-host", "trip.example.net", "--max-requests", "5"]) == 0
    transport, kwargs = calls[-1]
    assert transport == "streamable-http" and kwargs["host"] == "127.0.0.1" and kwargs["port"] == 9100
    security = kwargs["transport_security"]
    assert security.enable_dns_rebinding_protection and "trip.example.net" in security.allowed_hosts
    assert made[-1].settings.max_requests == 10  # The lowest limit.

    assert mcp_server.main(["--http"]) == 0
    assert calls[-1][1]["transport_security"] is None  # The SDK uses its own checks for 127.0.0.1.
