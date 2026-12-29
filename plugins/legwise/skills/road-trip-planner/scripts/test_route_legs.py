#!/usr/bin/env python3
"""Tests for route_legs.py with a mocked network."""
import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
import urllib.error
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import route_legs as rl  # noqa: E402

SERVERS = {"NOMINATIM": "https://nominatim.openstreetmap.org",
           "OSRM": "https://router.project-osrm.org"}  # whatever the environment says
NO_ROUTE = b'{"message":"Impossible route between points","code":"NoRoute"}'


def http_error(code, body=b"", **headers):
    headers = {name.replace("_", "-"): value for name, value in headers.items()}
    return urllib.error.HTTPError("https://example.com", code, "refused", headers,
                                  io.BytesIO(body))


def found(name="Somewhere", lat="1.5", lon="2.5", **more):
    """Nominatim's reply with one match. It sends coordinates as text."""
    return [{"lat": lat, "lon": lon, "display_name": name, "class": "place", "type": "town",
             **more}]


def road(*steps, off=(5, 5), name="Main Street"):
    """OSRM's reply for steps of (km, minutes, ref, name), and "ferry" if it is one. `off` is how
    many metres each end is from the road, and `name` the road there."""
    return {"code": "Ok", "waypoints": [{"distance": metres, "name": name} for metres in off],
            "routes": [{"distance": sum(step[0] for step in steps) * 1000,
                        "duration": sum(step[1] for step in steps) * 60, "legs": [{"steps": [
                            {"distance": km * 1000, "duration": minutes * 60, "name": name,
                             "mode": mode[0] if mode else "driving", "ref": ref}
                            for km, minutes, ref, name, *mode in steps]}]}]}


class Network:
    """Answers geocoding with a point of its own and every route with 100 km in 60 min.

    `trouble` maps a piece of the URL to what it gives first, one for each request: an error, or
    another reply. Only sleeping and `latency` move the clock.
    """

    def __init__(self, latency=0, **trouble):
        self.trouble, self.urls, self.waits = trouble, [], []
        self.latency, self.now, self.times = latency, 0, []

    def sleep(self, seconds):
        self.waits.append(round(seconds, 6))
        self.now += seconds

    def open(self, request, timeout):
        url = request.full_url
        self.urls.append(url)
        self.times.append(self.now)
        self.now += self.latency
        reply = found(lon=str(len(self.urls))) if "nominatim" in url else road(
            (100, 60, "A1", ""))
        for piece, first in self.trouble.items():
            if piece in url and first:
                reply = first.pop(0)
                if isinstance(reply, BaseException):
                    raise reply
        return io.BytesIO(json.dumps(reply).encode())


def plan(*days, **places):
    """Stops as (place, leg) pairs. Places have coordinates unless given."""
    ids = {pid for day in days for pid, _ in day}
    return {"places": {pid: places.get(pid, {"name": f"Place {pid}", "lat": 0.0, "lon": i * 1.0})
                       for i, pid in enumerate(sorted(ids))},
            "days": [{"stops": [{"place": pid, **({} if leg is None else leg)}
                                for pid, leg in day]} for day in days]}


def routed(origin, **fields):
    return {"leg": {"km": 50, "drive_min": 40, "from": origin,
                    "source": "OSRM demo server (OSM data), 2026-11-04", **fields}}


class RouteLegs(unittest.TestCase):
    def run_main(self, p, *args, network=None):
        """(exit code, output, saved plan)"""
        self.network, out, self.errors = network or Network(), io.StringIO(), io.StringIO()
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "trip.json")
            rl.save_plan(p, path)
            with mock.patch.object(sys, "argv", ["route_legs.py", path, *args]), \
                    mock.patch.object(rl.urllib.request, "urlopen", self.network.open), \
                    mock.patch.object(rl.time, "sleep", self.network.sleep), \
                    mock.patch.object(rl.time, "monotonic", lambda: self.network.now), \
                    mock.patch.dict(rl.last_asked, clear=True), \
                    mock.patch.multiple(rl, STARTED=0, **SERVERS), \
                    contextlib.redirect_stdout(out), contextlib.redirect_stderr(self.errors):
                code = rl.main()
            self.assertEqual(os.listdir(folder), ["trip.json"])  # no temporary file left
            with open(path, encoding="utf-8") as handle:
                saved = json.load(handle)
        return code, out.getvalue(), saved

    def test_fills_what_is_missing_and_records_both_ends(self):
        p = plan([("a", None), ("b", None), ("c", {"leg": {"night_ok": True}})], a={"name": "A"})
        code, _, saved = self.run_main(p)
        self.assertEqual(code, 0)
        self.assertEqual(saved["places"]["a"]["lat"], 1.5)
        b, c = (stop["leg"] for stop in saved["days"][0]["stops"][1:])
        self.assertEqual((b["km"], b["drive_min"], b["from"]), (100.0, 60, "a"))
        self.assertEqual((c["from"], c["to"], c["night_ok"]), ("b", "c", True))
        self.assertIn("OSRM", b["source"])
        self.assertEqual(self.run_main(saved)[2], saved)
        self.assertEqual(self.network.urls, [])

    def test_leg_from_another_stop_is_routed_again(self):
        p = plan([("a", None), ("c", routed("b", night_ok=True))],
                 [("c", None), ("d", routed("c"))])
        code, out, saved = self.run_main(p)
        self.assertEqual(code, 0)
        self.assertIn("re-routed  D1 a -> c: 100.0 km", out)
        leg = saved["days"][0]["stops"][1]["leg"]
        self.assertEqual((leg["km"], leg["from"]), (100.0, "a"))
        self.assertNotIn("night_ok", leg)  # agreed for the old drive
        self.assertEqual(saved["days"][1], p["days"][1])

    def test_closed_road_that_is_no_longer_marked_is_named(self):
        p = plan([("a", None), ("e", {"leg": {}}),
                  ("b", routed("a", closed="bridge out until May"))])
        _, out, saved = self.run_main(p)
        self.assertNotIn("closed", saved["days"][0]["stops"][2]["leg"])  # it was for a -> b
        self.assertRegex(out, r"(?m)^re-routed  D1 e -> b: .*; no longer marked closed \(bridge "
                              r'out until May\): if this drive uses that road, set "closed" again$')
        self.assertEqual(out.count("closed ("), 1)

    def test_hand_entered_leg_is_kept_and_reported(self):
        for source in ("Ferry timetable", "OSRM says 40 min, but the park office says 3 h"):
            p = plan([("a", None), ("c", routed("b", km=0, source=source))])
            code, out, saved = self.run_main(p)
            self.assertEqual((code, saved), (1, p))
            self.assertIn("KEPT       D1 a -> c: entered by hand and measured from b", out)

    def test_leg_to_a_replaced_stop_is_routed_again_or_reported(self):
        p = plan([("a", None), ("c", routed("a", to="b")), ("d", routed("c", to="d"))])
        code, out, saved = self.run_main(p)
        self.assertEqual(code, 0)
        self.assertIn("re-routed  D1 a -> c: 100.0 km", out)
        leg = saved["days"][0]["stops"][1]["leg"]
        self.assertEqual((leg["km"], leg["to"]), (100.0, "c"))
        self.assertEqual(saved["days"][0]["stops"][2], p["days"][0]["stops"][2])
        p = plan([("a", None), ("c", routed("a", to="b", source="Park office"))])
        code, out, saved = self.run_main(p)
        self.assertEqual((code, saved), (1, p))
        self.assertIn("KEPT       D1 a -> c: entered by hand and measured from a to b", out)

    def test_ferry_is_named_and_its_way_is_no_road(self):
        reply = road((5.5, 9, "A2", "South Road"), (20.7, 13, "M2", "Expressway"),
                     (75.3, 65, "B23", "Main South Road"),
                     (18.7, 45, "B23", "Kangaroo Island Sealink", "ferry"),
                     (66.98, 55.3, "B23", "Hog Bay Road"))
        p = plan([("a", None), ("b", routed("x", ferry="Old Ferry"))])
        code, out, saved = self.run_main(p, network=Network(osrm=[reply]))
        self.assertEqual(code, 0)
        self.assertIn("re-routed  D1 a -> b: 168.5 km, 187 min via A2 (6 km), M2 (21 km), "
                      "B23 (142 km); FERRY 'Kangaroo Island Sealink' 45 min\n", out)
        leg = saved["days"][0]["stops"][1]["leg"]
        self.assertEqual((leg["km"], leg["drive_min"], leg["ferry_min"], leg["ferry"], leg["via"]),
                         (168.5, 187, 45, "Kangaroo Island Sealink",
                          ["A2 (6 km)", "M2 (21 km)", "B23 (142 km)"]))
        _, out, saved = self.run_main(saved, "--force")  # by land this time
        leg = saved["days"][0]["stops"][1]["leg"]
        self.assertEqual((leg["ferry_min"], leg["via"]), (0, ["A1 (100 km)"]))
        self.assertNotIn("ferry", leg)
        self.assertNotIn("FERRY", out)

    def test_two_ferries_and_one_without_a_name(self):
        for names, minutes, text in (
                (("Lavik - Oppedal", "Sykkylven - Magerholm"), 20,
                 "FERRY 'Lavik - Oppedal, Sykkylven - Magerholm' 40 min"),
                (("", ""), 0.2, "FERRY 'no name' 1 min")):  # never 0, which means no ferry
            reply = road((90, 80, "E 39", ""), *((4, minutes, "", name, "ferry") for name in names))
            _, out, saved = self.run_main(plan([("a", None), ("b", None)]),
                                          network=Network(osrm=[reply]))
            self.assertIn(f"via E 39 (90 km); {text}\n", out)
            self.assertEqual("ferry" in saved["days"][0]["stops"][1]["leg"], bool(names[0]))

    def test_roads_are_named_in_driving_order(self):
        reply = road((3, 3, "", "Station Road"), (75, 70, None, "Tioga Road"),
                     (12.1, 9, "E 16; E 39", "Highway"), (20.6, 30, "939", "Axarvegur"),
                     (4, 3, "E 39", ""), (3, 3, "E 16", ""), (2, 6, "", ""), (4, 9, None, ""))
        _, out, saved = self.run_main(plan([("a", None), ("b", None)]),
                                      network=Network(osrm=[reply]))
        self.assertEqual(saved["days"][0]["stops"][1]["leg"]["via"],
                         ["Tioga Road (75 km)", "E 16 (15 km)", "939 (21 km)",
                          "unnamed road (6 km)"])
        self.assertIn(" min via Tioga Road (75 km), E 16 (15 km), 939 (21 km), unnamed road "
                      "(6 km)\n", out)

    def test_map_point_off_the_road_is_reported(self):
        there, back = (road((80, 70, "SH 80", ""), off=off, name="Ball Hut Road")
                       for off in ((20, 7976.2), (7976.2, 20)))
        p = plan([("a", None), ("mtc", None), ("a", None)])
        code, out, saved = self.run_main(p, network=Network(osrm=[there, back]))
        self.assertEqual(code, 0)
        self.assertEqual(out.count("OFF ROAD"), 1)  # not once for each leg
        self.assertIn("OFF ROAD   mtc: the map point is 8.0 km from the nearest road (Ball Hut "
                      "Road); use the car park, visitor centre or trailhead\n", out)
        legs = [stop["leg"] for stop in saved["days"][0]["stops"][1:]]
        self.assertEqual([leg.get("off_road_km") for leg in legs], [8.0, None])
        _, out, saved = self.run_main(saved, "--force")
        self.assertNotIn("OFF ROAD", out)
        self.assertNotIn("off_road_km", saved["days"][0]["stops"][1]["leg"])

    def test_force_keeps_what_was_entered_by_hand(self):
        by_hand = [("b", routed("a", source="Official detour notice")),
                   ("c", {"leg": {"km": 0, "drive_min": 210, "source": "Timetable"}}),
                   ("d", routed("c", mode="ride"))]  # taken from the router, but no drive
        p = plan([("a", None), *by_hand, ("e", routed("d", night_ok=True, closed="Snow, says X"))])
        code, out, saved = self.run_main(p, "--force")
        self.assertEqual((code, len(self.network.urls)), (0, 1))
        self.assertIn("kept       D1 a -> b: entered by hand (Official detour notice): delete "
                      "the leg to route it\n", out)
        self.assertEqual(out.count("kept  "), 3)
        self.assertEqual(saved["days"][0]["stops"][:4], p["days"][0]["stops"][:4])
        leg = saved["days"][0]["stops"][4]["leg"]
        self.assertEqual((leg["km"], leg["night_ok"], leg["closed"]), (100.0, True, "Snow, says X"))
        del saved["days"][0]["stops"][1]["leg"]
        self.assertIn("routed     D1 a -> b", self.run_main(saved)[1])
        p = plan([("a", None), ("c", routed("b", source="Park office"))])
        code, out, saved = self.run_main(p, "--force")  # it fits this drive no better by force
        self.assertEqual((code, saved), (1, p))
        self.assertIn("KEPT       D1 a -> c", out)

    def test_leg_that_is_no_drive_is_never_routed(self):
        p = plan([("a", None), ("b", {"leg": {"mode": "ferry"}})])
        code, out, saved = self.run_main(p, "--force")
        self.assertEqual((code, saved, self.network.urls), (1, p, []))
        self.assertIn("SKIPPED    D1 a -> b: enter the ferry by hand: km, drive_min", out)

    def test_match_is_printed_and_saved(self):
        match = found("Te Puia Springs, Gisborne", "-38.0565542", "178.3033619", type="hamlet")
        p = plan([("tep", None)], tep={"name": "Te Puia", "query": "Te Puia, New Zealand"})
        _, out, saved = self.run_main(p, network=Network(nominatim=[match]))
        self.assertEqual(out, "geocoded   tep: Te Puia Springs, Gisborne (place/hamlet, -38.0566, "
                              "178.3034)\n")
        self.assertEqual(saved["places"]["tep"], {
            **p["places"]["tep"], "lat": -38.0565542, "lon": 178.3033619,
            "matched": "Te Puia Springs, Gisborne", "geocoded_from": "Te Puia, New Zealand"})

    def test_place_that_is_not_found_gets_a_hint(self):
        p = plan([("a", None)], a={"name": "Balanced Rock, Arches National Park"})
        code, out, saved = self.run_main(p, network=Network(nominatim=[[]]))
        self.assertEqual((code, saved), (1, p))
        self.assertIn('"<sight>, <county or nearest town>, <state or country>", not the park\'s '
                      "name", out)

    def test_id_of_a_place_is_never_sent(self):
        p = plan([("alex_example_house", None)], alex_example_house={})
        code, out, saved = self.run_main(p)
        self.assertEqual((code, saved, self.network.urls), (1, p, []))
        self.assertIn("NOT FOUND  alex_example_house: give the place a `name` or a `query`\n", out)

    def test_corrected_query_is_looked_up_again(self):
        def corrected():
            _, _, p = self.run_main(plan([("a", None), ("b", None), ("c", None)],
                                         [("c", None), ("a", None), ("b", routed("a", source="X"))],
                                         b={"name": "Green River"}))
            for leg in (p["days"][0]["stops"][n]["leg"] for n in (1, 2)):
                leg.update(km=453.2, night_ok=True)
            p["places"]["b"]["query"] = "Green River, Utah"
            return p
        p = corrected()
        code, out, saved = self.run_main(p, network=Network(nominatim=[found(lat="38.9953")]))
        self.assertEqual((code, len(self.network.urls)), (0, 3))  # the lookup and two legs
        self.assertRegex(out, r"^geocoded   b: .*\nrouted     D1 a -> b: .*\nrouted     D1 b -> c")
        self.assertEqual(saved["places"]["b"]["lat"], 38.9953)
        self.assertEqual(saved["places"]["b"]["geocoded_from"], "Green River, Utah")
        for stop in saved["days"][0]["stops"][1:]:
            self.assertEqual((stop["leg"]["km"], stop["leg"]["night_ok"]), (100.0, True))
        self.assertEqual(saved["days"][1], p["days"][1])  # far from b, or entered by hand
        self.assertEqual(self.run_main(saved)[1], "")
        code, out, saved = self.run_main(corrected(), network=Network(nominatim=[[]]))
        self.assertEqual((code, out.count("SKIPPED")), (1, 2))  # a gap, not the old numbers
        self.assertEqual({*saved["places"]["b"]}, {"name", "query"})
        self.assertEqual({*saved["days"][0]["stops"][1]["leg"]},
                         {"from", "to", "source", "night_ok"})

    def test_coordinates_set_by_hand_stay(self):
        p = plan([("a", routed("b"))], a={"name": "A", "query": "Better A", "lat": 1.0, "lon": 1.0})
        code, out, saved = self.run_main(p, "--force")
        self.assertEqual((code, out, saved), (0, "", p))

    def test_coordinates_that_are_no_numbers_are_never_sent(self):
        for lat, lon in (("-38.14", 144.36), (-38.14, "144.36;1,1"), (144.36, -38.14)):
            p = plan([("a", None), ("gee", None)], gee={"name": "Geelong", "lat": lat, "lon": lon})
            code, out, saved = self.run_main(p)
            self.assertEqual((code, out, saved, self.network.urls), (3, "", p, []))
            self.assertRegex(self.errors.getvalue(), "^place gee: (lat|lon) must be a number .*\n$")

    def test_leg_without_an_origin_is_left_alone(self):
        p = plan([("a", None), ("b", {"leg": {"km": 5, "drive_min": 5, "source": "OSRM"}})])
        self.assertEqual(self.run_main(p)[2], p)

    def test_no_route_is_an_answer_and_the_rest_goes_on(self):
        p = plan([("a", None), ("b", None), ("c", None)])
        network = Network(**{"0.0,0.0;1.0": [http_error(400, NO_ROUTE)]})
        code, out, saved = self.run_main(p, network=network)
        self.assertEqual(code, 1)
        self.assertIn("NO ROUTE   D1 a -> b", out)
        self.assertNotIn("leg", saved["days"][0]["stops"][1])
        self.assertEqual(saved["days"][0]["stops"][2]["leg"]["km"], 100.0)

    def test_error_that_breaks_off_is_a_failed_request(self):
        error = http_error(400)
        error.read = mock.Mock(side_effect=rl.http.client.IncompleteRead(b'{"mess'))
        code, out, _ = self.run_main(plan([("a", None), ("b", None), ("c", None)]),
                                     network=Network(osrm=[error]))
        self.assertEqual(code, 1)
        self.assertIn("FAILED     D1 a -> b: HTTP 400\nrouted     D1 b -> c", out)

    def test_busy_service_is_asked_once_more_after_the_wait_it_asks_for(self):
        p = plan([("a", None), ("b", None)])
        network = Network(osrm=[http_error(429, Retry_After="7")])
        code, _, saved = self.run_main(p, network=network)
        self.assertEqual((code, len(network.urls), network.waits), (0, 2, [1.1, 7]))
        self.assertIn("leg", saved["days"][0]["stops"][1])

    def test_failed_request_costs_only_its_own_item(self):
        p = plan([("a", None), ("b", None), ("c", None)], a={"name": "A"}, b={"name": "B"})
        network = Network(**{"q=B": [TimeoutError("timed out"), TimeoutError("timed out")]})
        code, out, saved = self.run_main(p, network=network)
        self.assertEqual(code, 1)
        self.assertIn("FAILED     b: timed out", out)
        self.assertIn("SKIPPED    D1 a -> b: no coordinates for b", out)
        self.assertIn("lat", saved["places"]["a"])
        self.assertNotIn("lat", saved["places"]["b"])

    def test_dead_service_ends_the_run_with_progress_saved(self):
        p = plan([(pid, None) for pid in "abcdefgh"], a={"name": "A"})
        network = Network(osrm=[urllib.error.URLError("no network")] * 99)
        code, out, saved = self.run_main(p, network=network)
        self.assertEqual((code, out.count("FAILED")), (1, 3))
        self.assertIn("stopped after 3 failures in a row", out)
        self.assertEqual(len(network.urls), 1 + 3 * 2)
        self.assertIn("lat", saved["places"]["a"])

    def test_malformed_plan_is_one_line_that_says_where(self):
        good, bad = plan([("a", None), ("b", None)], a={"name": "A"}), []
        for where, key, value in (("D1", "days", [{"date": "2026-11-10"}]),
                                  ("D2", "days", [*good["days"], {"stops": [{}, {}]}]),
                                  ("D1", "days", [{"stops": [{"place": "a"}, {"leg": {}}]}]),
                                  ("D1", "days", [{"stops": [{"place": "a"},
                                                             {"place": "b", "leg": "40 min"}]}]),
                                  ("place b", "places", {**good["places"], "b": "Town"})):
            bad.append((where, {**good, key: value}))
        for where, p in [("places", [good]), *bad]:
            with self.subTest(p):
                code, out, saved = self.run_main(p)
                self.assertEqual((code, out, saved, self.network.urls), (3, "", p, []))
                self.assertRegex(self.errors.getvalue(), rf"^INVALID PLAN: {where}: .*\n$")

    def test_stop_without_a_known_place_is_named(self):
        for pid in (None, "zz"):
            p = plan([("a", None), ("b", None)])
            p["days"][0]["stops"][1]["place"] = pid
            code, out, saved = self.run_main(p)
            self.assertEqual((code, out, saved), (3, "", p))
            self.assertEqual(self.errors.getvalue(),
                             f"INVALID PLAN: D1: stop uses undefined place {pid!r}\n")

    def test_each_service_is_asked_once_in_a_while(self):
        def gaps(network, service):
            times = [when for url, when in zip(network.urls, network.times) if service in url]
            return [round(b - a, 6) for a, b in zip(times, times[1:])]
        p = plan([(pid, None) for pid in "abcd"], **{pid: {"name": pid.upper()} for pid in "abc"})
        for latency, gap in ((0, 1.1), (0.4, 1.1), (3, 3)):  # a slow reply is pause enough
            network = Network(latency, **{"q=A": [http_error(403)]})
            code, out, _ = self.run_main(json.loads(json.dumps(p)), network=network)
            self.assertEqual((code, gaps(network, "nominatim")), (1, [gap, gap]))
            self.assertEqual(network.times[0], 1.1)  # the run before may have asked just now
            self.assertIn("FAILED     a: HTTP 403, so set ROAD_TRIP_UA", out)
            self.run_main(plan([(pid, None) for pid in "abcd"]), network=Network(latency))
            self.assertEqual(gaps(self.network, "osrm"), [gap, gap])
        network = Network(osrm=[http_error(429, Retry_After="0")])  # a retry is a request too
        self.run_main(plan([("a", None), ("b", None)]), network=network)
        self.assertEqual(gaps(network, "osrm"), [1.1])

    def test_progress_is_saved_when_the_run_breaks(self):
        p = plan([("a", None), ("b", None)], a={"name": "A"})
        with mock.patch.object(rl, "save_plan", wraps=rl.save_plan) as save:
            with self.assertRaises(KeyboardInterrupt):
                self.run_main(p, network=Network(osrm=[KeyboardInterrupt()]))
        self.assertIn("lat", save.call_args.args[0]["places"]["a"])

    def test_progress_is_saved_before_a_time_limit_ends_the_process(self):
        code = ("import io, os, route_legs as rl\n"
                "replies = [None, io.BytesIO(b'''%s''')]\n"
                "rl.time.sleep = lambda seconds: None\n"
                "rl.urllib.request.urlopen = lambda *_, **more: replies.pop() or os._exit(9)\n"
                "rl.main()") % json.dumps(found())
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "trip.json")
            rl.save_plan(plan([("a", None), ("b", None)], a={"name": "A"}), path)
            done = subprocess.run([sys.executable, "-c", code, path], capture_output=True,
                                  text=True, cwd=os.path.dirname(os.path.abspath(rl.__file__)))
            self.assertEqual((done.returncode, done.stderr), (9, ""))
            self.assertIn("geocoded   a: Somewhere", done.stdout)
            with open(path, encoding="utf-8") as handle:
                self.assertEqual(json.load(handle)["places"]["a"]["lat"], 1.5)

    def test_dry_run_writes_nothing(self):
        p = plan([("a", None), ("b", None)])
        network = Network(osrm=[http_error(500), http_error(500)])
        code, _, saved = self.run_main(p, "--dry-run", network=network)
        self.assertEqual((code, saved), (1, p))

    def test_leg_of_null_is_a_missing_leg(self):
        p = plan([("a", None), ("b", {"leg": None})])
        code, _, saved = self.run_main(p)
        self.assertEqual((code, saved["days"][0]["stops"][1]["leg"]["km"]), (0, 100.0))

    def test_place_with_half_a_position_is_looked_up_or_skipped(self):
        p = plan([("a", None), ("b", None)], b={"name": "B", "lat": 1.0})
        self.assertEqual(self.run_main(p)[0], 0)
        with mock.patch.object(rl, "geocode", return_value=None):
            code, out, _ = self.run_main(p)
        self.assertEqual(code, 1)
        self.assertIn("NOT FOUND  b", out)
        self.assertIn("SKIPPED    D1 a -> b: no coordinates for b", out)

    def test_private_plan_stays_private(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "trip.json")
            rl.save_plan({}, path)
            os.chmod(path, 0o600)
            mode = os.stat(path).st_mode
            rl.save_plan({"note": "new"}, path)
            self.assertEqual(os.stat(path).st_mode, mode)

    def test_failed_write_leaves_the_old_plan(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "trip.json")
            rl.save_plan({"note": "old"}, path)
            with self.assertRaises(UnicodeEncodeError):
                rl.save_plan({"note": "\ud800"}, path)
            with open(path, encoding="utf-8") as handle:
                self.assertEqual(json.load(handle), {"note": "old"})


class Services(unittest.TestCase):
    def settings(self, **env):
        clean = {key: value for key, value in os.environ.items() if "ROAD_TRIP" not in key}
        code = "import route_legs as rl; print(rl.NOMINATIM, rl.OSRM, rl.USER_AGENT, sep='|')"
        folder = os.path.dirname(os.path.abspath(rl.__file__))
        return subprocess.run([sys.executable, "-c", code], cwd=folder, env={**clean, **env},
                              check=True, capture_output=True, text=True).stdout.strip().split("|")

    def test_servers_can_be_replaced(self):
        self.assertEqual(self.settings(ROAD_TRIP_NOMINATIM="http://localhost:8080/",
                                       ROAD_TRIP_OSRM="http://localhost:5000")[:2],
                         ["http://localhost:8080", "http://localhost:5000"])
        places = {"a": {"lat": 0.0, "lon": 0.0}, "b": {"lat": 0.0, "lon": 1.0}}
        network = Network(table=[{"code": "Ok", "distances": [[0]], "durations": [[0]]}])
        with mock.patch.object(rl.urllib.request, "urlopen", network.open), \
                mock.patch.object(rl.time, "sleep"), \
                mock.patch.object(rl, "NOMINATIM", "http://nominatim.local"), \
                mock.patch.object(rl, "OSRM", "http://localhost:5000"):
            rl.geocode("Geelong, Victoria")
            rl.route(places["a"], places["b"])
            rl.drive_table(places, ["a"])
        self.assertEqual([url.split("?")[0] for url in network.urls], [
            "http://nominatim.local/search",
            "http://localhost:5000/route/v1/driving/0.0,0.0;1.0,0.0",
            "http://localhost:5000/table/v1/driving/0.0,0.0"])

    def test_default_names_the_application_and_nobody(self):
        *_, agent = self.settings()
        self.assertIn("legwise", agent)
        self.assertNotRegex(agent, r"@|http|\d")
        with open(rl.__file__, encoding="utf-8") as handle:
            self.assertNotIn("@example.com", handle.read())


class DriveTable(unittest.TestCase):
    PLACES = {pid: {"lat": 0.0, "lon": lon} for pid, lon in (("a", 0.0), ("b", 1.0), ("c", 2.0))}

    def test_places_are_sent_once_and_no_road_is_infinite(self):
        rows = [[0, 9000, None], [9000, 0, None], [None, None, 0]]
        reply = json.dumps({"code": "Ok", "distances": rows, "durations": rows}).encode()
        with mock.patch.object(rl.time, "sleep"), \
                mock.patch.object(rl.urllib.request, "urlopen",
                                  return_value=io.BytesIO(reply)) as opened:
            table = rl.drive_table(self.PLACES, ["a", "b", "a", "c", "b"])
        self.assertIn("/0.0,0.0;1.0,0.0;2.0,0.0?", opened.call_args.args[0].full_url)
        self.assertEqual(table["a", "b"], (9.0, 150.0))
        self.assertEqual(table["a", "c"], (rl.math.inf, rl.math.inf))

    def test_missing_coordinates_name_the_place(self):
        with self.assertRaisesRegex(rl.vt.PlanError, "no coordinates for x"):
            rl.drive_table({"x": {"lat": 1.0}}, ["x"], offline=True)


if __name__ == "__main__":
    unittest.main()
