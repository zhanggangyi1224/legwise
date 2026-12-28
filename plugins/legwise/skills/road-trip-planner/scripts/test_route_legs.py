#!/usr/bin/env python3
"""Tests for route_legs.py with a mocked network."""
import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
import urllib.error
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import route_legs as rl  # noqa: E402

NO_ROUTE = b'{"message":"Impossible route between points","code":"NoRoute"}'


def http_error(code, body=b"", **headers):
    headers = {name.replace("_", "-"): value for name, value in headers.items()}
    return urllib.error.HTTPError("https://example.com", code, "refused", headers,
                                  io.BytesIO(body))


class Network:
    """Answers geocoding with (index, index) and every route with 100 km in 60 min.

    `trouble` maps a piece of the URL to the errors it gives first, one for each request.
    """

    def __init__(self, **trouble):
        self.trouble, self.urls, self.waits = trouble, [], []

    def open(self, request, timeout):
        url = request.full_url
        self.urls.append(url)
        for piece, errors in self.trouble.items():
            if piece in url and errors:
                raise errors.pop(0)
        if "nominatim" in url:
            reply = [{"lat": "1.5", "lon": str(len(self.urls)), "display_name": "Somewhere"}]
        else:
            reply = {"code": "Ok", "routes": [{"distance": 100000, "duration": 3600}]}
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
                    mock.patch.object(rl.time, "sleep", self.network.waits.append), \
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

    def test_busy_service_is_asked_once_more_after_the_wait_it_asks_for(self):
        p = plan([("a", None), ("b", None)])
        network = Network(osrm=[http_error(429, Retry_After="7")])
        code, _, saved = self.run_main(p, network=network)
        self.assertEqual((code, len(network.urls), network.waits[0]), (0, 2, 7))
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

    def test_refused_lookup_is_followed_by_the_same_pause(self):
        p = plan([("a", None), ("b", None)], a={"name": "A"}, b={"name": "B"})
        network = Network(**{"q=A": [http_error(403)]})
        code, out, _ = self.run_main(p, network=network)
        self.assertEqual((code, network.waits[:2]), (1, [1.1, 1.1]))
        self.assertIn("FAILED     a: HTTP 403, so set ROAD_TRIP_UA", out)

    def test_progress_is_saved_when_the_run_breaks(self):
        p = plan([("a", None), ("b", None)], a={"name": "A"})
        with mock.patch.object(rl, "save_plan", wraps=rl.save_plan) as save:
            with self.assertRaises(KeyboardInterrupt):
                self.run_main(p, network=Network(osrm=[KeyboardInterrupt()]))
        self.assertIn("lat", save.call_args.args[0]["places"]["a"])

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


class DriveTable(unittest.TestCase):
    PLACES = {pid: {"lat": 0.0, "lon": lon} for pid, lon in (("a", 0.0), ("b", 1.0), ("c", 2.0))}

    def test_places_are_sent_once_and_no_road_is_infinite(self):
        rows = [[0, 9000, None], [9000, 0, None], [None, None, 0]]
        reply = json.dumps({"code": "Ok", "distances": rows, "durations": rows}).encode()
        with mock.patch.object(rl.urllib.request, "urlopen",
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
