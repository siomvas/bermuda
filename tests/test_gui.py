import http.client
import json
import threading
import time
from dataclasses import replace
from datetime import date
from datetime import time as dtime

import pytest
from golden import sample_outcome
from test_cli import FLIGHTS

from bermuda.airports import HUB_AIRPORTS, SCHENGEN_AIRPORTS
from bermuda.gui import App, default_form, make_server, params_from_json, serialize
from bermuda.models import Option
from bermuda.service import InvalidSearch, resolve
from bermuda.zones import known_hubs
from helpers import leg
from test_search import FakeBackend

TIME_KEYS = ("out_leave_after", "out_land_by", "back_leave_after", "back_land_by")
FORM = {
    "origin": "LON", "dest": "SKG",
    "depart_from": "2026-12-18", "depart_to": "2026-12-20",
    "return_from": "2027-01-08", "return_to": "2027-01-10",
    "stay_min": "0", "stay_max": "2", "via": "", "exclude": "",
    "min_connection": "150", "airport_change_allowed": True, "airport_change": "120",
    "one_ticket": True, "arrive_by": "", "back_by": "", "max_price": "", "currency": "GBP", "adults": "1",
}  # fmt: skip


def test_default_form_targets_next_christmas():
    form = default_form(date(2026, 11, 25))
    assert form["origin"] == form["dest"] == ""  # The user enters the route. The page keeps it after a search.
    assert (form["depart_from"], form["depart_to"]) == ("2026-12-15", "2026-12-22")
    assert (form["return_from"], form["return_to"]) == ("2027-01-07", "2027-01-15")
    assert default_form(date(2026, 12, 20))["depart_from"] == "2027-12-15"
    # The form has no flight times: the time filters of the results replace them.
    assert not set(TIME_KEYS) & form.keys()


def test_params_from_json():
    params = params_from_json(FORM)
    assert params.depart == (date(2026, 12, 18), date(2026, 12, 20))
    assert params.ret == (date(2027, 1, 8), date(2027, 1, 10))
    assert params.stay == (0, 2) and params.airport_change == 120 and params.max_price is None
    assert params_from_json({**FORM, "airport_change_allowed": False}).airport_change is None
    assert params.cabin_bag is False and params_from_json({**FORM, "cabin_bag": True}).cabin_bag is True
    assert default_form()["cabin_bag"] is False
    assert params_from_json({**FORM, "return_from": "", "return_to": ""}).ret is None
    assert params.out_leave_after is None and params.back_land_by is None
    timed = params_from_json({**FORM, "out_leave_after": "07:00", "out_land_by": "23:00",
                              "back_leave_after": "10:00", "back_land_by": "22:00"})  # fmt: skip
    assert (timed.out_leave_after, timed.out_land_by) == (dtime(7), dtime(23))
    assert (timed.back_leave_after, timed.back_land_by) == (dtime(10), dtime(22))
    with pytest.raises(InvalidSearch, match="not a time"):
        params_from_json({**FORM, "back_land_by": "25:00"})
    for bad in ({"depart_from": "soon"}, {"via": "MUC; rm -rf"}, {"stay_max": "99"}, {"currency": "POUNDS"}):
        with pytest.raises(InvalidSearch):
            params_from_json({**FORM, **bad})


def test_params_from_json_hub_modes():
    default = params_from_json(FORM)
    assert default.zone == "schengen" and not default.allow_dest_country and default.via is None
    # The zone schengen (the default): the "Only these hubs" text applies, and Bermuda ignores the hub list.
    assert params_from_json({**FORM, "via": "DE", "hub_picks": ["IST"]}).via == "DE"
    # A form of version 1.2 with "Schengen hubs only" clear: the zone any. The hub list replaces the text.
    # If no hub is selected, Bermuda uses all hubs.
    picked = params_from_json({**FORM, "via": "DE", "schengen_only": False, "hub_picks": ["ist", "BEG"]})
    assert picked.zone == "any" and picked.via == "IST,BEG"
    everything = params_from_json({**FORM, "via": "DE", "schengen_only": False, "hub_picks": []})
    assert everything.zone == "any" and everything.via is None
    assert params_from_json({**FORM, "allow_dest_country": True}).allow_dest_country
    for bad in (["IST; rm"], "IST,BEG", [1], ["ISTANBUL"], ["IST"] * 501):
        with pytest.raises(InvalidSearch):
            params_from_json({**FORM, "schengen_only": False, "hub_picks": bad})


@pytest.fixture
def server(tmp_path):
    backend = FakeBackend(FLIGHTS)
    backend.on_wait = None
    backend.requests_made = 0
    app = App(backend_factory=lambda params: backend, cache_file=tmp_path / "cache.sqlite3")
    srv = make_server(app, port=0)
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    yield srv
    srv.shutdown()
    srv.server_close()


def request(srv, method, path, body=None, headers=None):
    conn = http.client.HTTPConnection("127.0.0.1", srv.server_address[1], timeout=10)
    hdrs = {"Content-Type": "application/json"} if body is not None else {}
    hdrs.update(headers or {})
    conn.request(method, path, body=json.dumps(body) if body is not None else None, headers=hdrs)
    res = conn.getresponse()
    data = res.read()
    return res.status, res.getheader("Content-Type"), data


def test_page_and_defaults(server):
    status, ctype, body = request(server, "GET", "/")
    assert status == 200 and ctype.startswith("text/html") and b"Bermuda" in body
    assert b'type="time"' not in body  # The search form has no time fields.
    for name in TIME_KEYS:
        assert f'name="{name}"'.encode() not in body
    # The time filters of the results: two range inputs for each of the four times.
    assert b"const TIME_FILTERS" in body and b'<input type="range"' in body
    for name in ("out-leave", "out-land", "back-leave", "back-land"):
        assert f'id: "{name}"'.encode() in body
    status, _, body = request(server, "GET", "/api/defaults")
    data = json.loads(body)
    assert status == 200 and data["form"]["dest"] == "" and any(h["code"] == "MUC" for h in data["hubs"])


def test_defaults_list_every_hub_with_schengen_flag(server):
    data = json.loads(request(server, "GET", "/api/defaults")[2])
    hubs = {h["code"]: h for h in data["hubs"]}
    assert len(hubs) == len(known_hubs()) > len(HUB_AIRPORTS)
    assert hubs["MUC"]["schengen"] and hubs["SOF"]["schengen"] and hubs["OTP"]["schengen"]
    assert not hubs["IST"]["schengen"] and not hubs["LCA"]["schengen"] and not hubs["DUB"]["schengen"]
    assert hubs["IST"] == {"code": "IST", "city": "Istanbul", "country": "TR", "schengen": False}
    assert data["countries"]["TR"] == "Turkey" and data["countries"]["GR"] == "Greece"
    form = data["form"]
    assert form["zone"] == "schengen" and form["allow_dest_country"] is False and form["hub_picks"] == []


def test_hub_counts_per_mode(server):
    def hubs(**extra):
        return len(resolve(params_from_json({**FORM, **extra})).hubs)

    greek = sum(cc == "GR" for _, cc in HUB_AIRPORTS.values())
    assert hubs() == len(SCHENGEN_AIRPORTS) - greek  # The default: Schengen hubs, but no airports in Greece.
    assert hubs(schengen_only=False) == len(HUB_AIRPORTS) - greek
    assert hubs(schengen_only=False, allow_dest_country=True) == len(HUB_AIRPORTS) - 1  # All hubs, but not SKG.
    status, _, body = request(server, "POST", "/api/search", {**FORM, "schengen_only": False, "hub_picks": ["IST"]})
    assert status == 200 and json.loads(body)["hubs"] == 1
    status, _, body = request(server, "POST", "/api/search", {**FORM, "via": "TR"})
    assert status == 400 and "not a country in the zone schengen" in json.loads(body)["error"]


def test_search_round_trip_and_exports(server):
    status, _, body = request(server, "POST", "/api/search", FORM)
    assert status == 200, body
    job = json.loads(body)["job"]
    for _ in range(100):
        status, _, body = request(server, "GET", f"/api/job/{job}")
        data = json.loads(body)
        if data["state"] != "running":
            break
        time.sleep(0.05)
    assert data["state"] == "done", data
    result = data["result"]
    assert [o["p"] for o in result["outbound"]] == [242]
    assert [o["p"] for o in result["return"]] == [104]
    ret = result["return"][0]
    assert ret["h"] == "BGY/MXP" and ret["hc"] == "Milan" and result["places"]["Milan"] == "Milan"
    assert [result["legs"][i]["segs"][0][4] for i in ret["l"]] == ["FR 412", "FR 8317"]
    site = result["legs"][ret["l"][0]]["airline_link"]
    assert site["airline"] == "Ryanair" and "originIata=SKG&destinationIata=BGY" in site["url"]
    assert data["phases"] and all(p["done"] == p["total"] for p in data["phases"])

    status, ctype, body = request(server, "GET", f"/api/job/{job}/trips.csv")
    assert status == 200 and ctype.startswith("text/csv") and body.count(b"\n") == 3
    assert b"leg1_airline_link" in body.split(b"\n")[0] and b"https://www.ryanair.com/" in body
    status, _, body = request(server, "GET", f"/api/job/{job}/trips.json")
    assert json.loads(body)["cheapest_round_trip"]["total"] == 346


def test_bad_input_and_request_guards(server):
    status, _, body = request(server, "POST", "/api/search", {**FORM, "depart_from": "nope"})
    assert status == 400 and "not a date" in json.loads(body)["error"]
    status, _, _ = request(server, "POST", "/api/search", FORM, headers={"Content-Type": "text/plain"})
    assert status == 415
    status, _, _ = request(server, "GET", "/", headers={"Host": "evil.example:8765"})
    assert status == 403
    status, _, _ = request(server, "GET", "/api/job/abc123")
    assert status == 404


def test_cancel_marks_job_cancelled(tmp_path):
    started = threading.Event()

    class Slow(FakeBackend):
        def __init__(self):
            super().__init__(FLIGHTS)
            self.on_wait, self.requests_made = None, 0
            self.stop = threading.Event()

        def cancel(self):
            self.stop.set()

        def search(self, *a, **kw):
            started.set()
            self.stop.wait(5)
            from bermuda.google import Cancelled

            raise Cancelled()

    app = App(backend_factory=lambda p: Slow(), cache_file=tmp_path / "c.sqlite3")
    job = app.start(FORM)
    assert started.wait(5)
    assert app.cancel(job.id)
    for _ in range(100):
        if job.finished:
            break
        time.sleep(0.05)
    assert job.state == "cancelled"
    job.thread.join(5)  # The thread of a cancelled search can stop a short time after the cancel.
    assert not job.thread.is_alive()


def _result(srv, form):
    status, _, body = request(srv, "POST", "/api/search", form)
    assert status == 200, body
    job = json.loads(body)["job"]
    for _ in range(100):
        data = json.loads(request(srv, "GET", f"/api/job/{job}")[2])
        if data["state"] != "running":
            break
        time.sleep(0.05)
    assert data["state"] == "done", data
    return data["result"]


def test_result_has_what_the_page_filters_read(server):
    """The page makes the home-airport list and the airline list from these compact fields."""
    result = _result(server, FORM)
    assert result["query"]["from"] == ["LHR", "LGW", "STN", "LTN", "LCY", "SEN"]  # More than 1 airport: the list is on.
    assert result["query"]["excluded_airlines"] == []
    out, ret = result["outbound"][0], result["return"][0]
    out_segs = [s for i in out["l"] for s in result["legs"][i]["segs"]]
    ret_segs = [s for i in ret["l"] for s in result["legs"][i]["segs"]]
    assert out_segs[0][0] == "STN" and ret_segs[-1][1] == "STN"  # leave from / land back at
    assert {(s[4].split(" ")[0], s[5]) for s in out_segs + ret_segs} == {("FR", "Ryanair")}  # code, name

    assert _result(server, {**FORM, "origin": "STN"})["query"]["from"] == ["STN"]  # One airport: the list is off.

    page = request(server, "GET", "/")[2].decode()
    assert page.count('aria-describedby="tip-one-ticket"') == 2  # The check box and its info button.
    assert 'role="tooltip" id="tip-one-ticket"' in page and "const PICKERS" in page


def test_page_search_keeps_all_flight_times(server):
    """The page filters the flight times of the results itself. Thus its search has no time limits."""
    page_form = {**default_form(), **FORM}  # The form of the page sends these keys only.
    assert not set(TIME_KEYS) & page_form.keys()
    params = params_from_json(page_form)
    assert all(getattr(params, key) is None for key in TIME_KEYS)
    result = _result(server, page_form)
    assert result["query"]["times"] == dict.fromkeys(TIME_KEYS)
    # The page reads the first takeoff ("segs"[0][2]) and the last landing ("a") of each option.
    outbound = result["outbound"][0]
    first_leg = result["legs"][outbound["l"][0]]
    assert first_leg["segs"][0][2] == "2026-12-19T19:40" and outbound["a"] == "2026-12-20T21:25"
    assert [o["p"] for o in result["return"]] == [104]


def test_search_with_time_limits(server):
    """Other clients of /api/search can still send the flight times. The page does not send them."""
    result = _result(server, {**FORM, "out_leave_after": "20:00", "back_land_by": "19:00"})
    assert result["outbound"] == []  # The only outbound flight leaves STN at 19:40.
    assert [o["p"] for o in result["return"]] == [104]  # Lands at STN at 19:00.


def test_params_from_json_zones():
    gulf = params_from_json({**FORM, "zone": "Gulf", "via": "DE", "hub_picks": ["DOH", "dxb"], "min_connection": ""})
    assert gulf.zone == "gulf" and gulf.via == "DOH,DXB" and gulf.min_connection is None
    assert params_from_json({**FORM, "zone": "gulf", "min_connection": "300"}).min_connection == 300
    # An explicit zone has priority over the old schengen_only value.
    assert params_from_json({**FORM, "zone": "schengen", "schengen_only": False}).zone == "schengen"
    for bad in ("gulf; rm", 7, "-x", "a" * 40):
        with pytest.raises(InvalidSearch, match="not a zone name"):
            params_from_json({**FORM, "zone": bad})
    assert default_form()["zone"] == "schengen" and default_form()["min_connection"] == ""


def test_defaults_list_the_zones(server):
    data = json.loads(request(server, "GET", "/api/defaults")[2])
    zones = {z["name"]: z for z in data["zones"]}
    assert list(zones) == ["schengen", "non-schengen", "any", "gulf"] and data["default_zone"] == "schengen"
    assert data["zone_error"] is None
    # The sections of the hub list follow the zone.
    assert [s["title"] for s in zones["any"]["sections"]] == ["Schengen area", "Not in the Schengen area"]
    assert [s["title"] for s in zones["gulf"]["sections"]] == ["Istanbul and the Gulf (long haul)"]
    assert "DOH" in zones["gulf"]["sections"][0]["hubs"] and zones["gulf"]["hubs"] == 13
    assert zones["schengen"]["caution"] is None and "Verifying" in zones["gulf"]["caution"]
    assert (zones["schengen"]["min_connection"], zones["gulf"]["min_connection"]) == (150, 240)
    assert data["countries"]["QA"] == "Qatar"
    assert {h["code"]: h["city"] for h in data["hubs"]}["DXB"] == "Dubai"
    page = request(server, "GET", "/")[2].decode()
    assert '<select name="zone"' in page and 'id="zone-caution"' in page and 'name="schengen_only"' not in page


def test_defaults_with_a_bad_user_zone_file(server, tmp_path, monkeypatch):
    path = tmp_path / "zones.json"
    path.write_text("{not json")
    monkeypatch.setenv("BERMUDA_ZONES", str(path))
    data = json.loads(request(server, "GET", "/api/defaults")[2])
    assert [z["name"] for z in data["zones"]] == ["schengen", "non-schengen", "any", "gulf"]
    assert "not valid JSON" in data["zone_error"] and str(path) in data["zone_error"]
    status, _, body = request(server, "POST", "/api/search", FORM)
    assert status == 400 and "not valid JSON" in json.loads(body)["error"]


def test_search_in_the_gulf_zone(server):
    status, _, body = request(server, "POST", "/api/search", {**FORM, "dest": "BKK", "zone": "gulf", "hub_picks": []})
    assert status == 200 and json.loads(body)["hubs"] == 13
    # An empty minimum connection: the default of the zone. The form of the other tests sends 150.
    result = _result(server, {**FORM, "zone": "gulf", "hub_picks": ["IST", "DOH"], "min_connection": ""})
    assert result["query"]["zone"] == "gulf" and result["query"]["hubs"] == ["IST", "DOH"]
    assert result["query"]["min_connection"] == 240
    assert _result(server, {**FORM, "zone": "gulf"})["query"]["min_connection"] == 150


def test_result_gives_the_local_times_that_the_page_shows(server):
    """The page shows when each flight leaves and lands from these fields, as local times at the airports.

    It does not change time zones. A landing after midnight keeps its own date, thus the page can show "+1".
    "m" is the time between the flights at the hub, also for a stay with nights.
    """
    late = Option("outbound", (leg("STN", "BGY", "2026-12-18 22:35", "2026-12-19 01:30", 17, "FR 2289"),
                               leg("BGY", "SKG", "2026-12-19 15:10", "2026-12-19 18:20", 42, "FR 6418")))  # fmt: skip
    result = json.loads(json.dumps(serialize(replace(sample_outcome(), outbound=[late], inbound=[]))))
    out = result["outbound"][0]
    segs = [s for i in out["l"] for s in result["legs"][i]["segs"]]
    assert [(s[2], s[3]) for s in segs] == [
        ("2026-12-18T22:35", "2026-12-19T01:30"),  # Lands on the next date: "+1" on the page.
        ("2026-12-19T15:10", "2026-12-19T18:20"),
    ]
    assert (out["d"], out["a"]) == ("2026-12-18", "2026-12-19T18:20")  # The first takeoff and the last landing.
    assert out["s"] == 1  # The landing at 01:30 counts as the night before.
    assert out["m"] == 13 * 60 + 40  # "13h40 between the flights"

    page = request(server, "GET", "/")[2].decode()
    assert "All times are local times at the airports." in page and 'class="nd"' in page


def test_share_a_trip_as_text_and_calendar_file(server):
    status, _, body = request(server, "POST", "/api/search", FORM)
    job = json.loads(body)["job"]
    for _ in range(100):
        data = json.loads(request(server, "GET", f"/api/job/{job}")[2])
        if data["state"] != "running":
            break
        time.sleep(0.05)
    res = data["result"]
    assert res["outbound"] and res["return"]
    status, ctype, text = request(server, "GET", f"/api/job/{job}/trip.txt?out=0&back=0")
    assert status == 200 and ctype == "text/plain; charset=utf-8"
    assert text.decode().startswith("Round trip:") and "Book the tickets:" in text.decode()
    status, ctype, ics = request(server, "GET", f"/api/job/{job}/trip.ics?out=0")
    assert status == 200 and ctype == "text/calendar; charset=utf-8" and ics.startswith(b"BEGIN:VCALENDAR\r\n")
    assert request(server, "GET", f"/api/job/{job}/trip.txt?out=x")[0] == 400
    assert request(server, "GET", f"/api/job/{job}/trip.txt?out=0&back=99999")[0] == 400
    assert request(server, "GET", "/api/job/abc123/trip.ics?out=0")[0] == 404
