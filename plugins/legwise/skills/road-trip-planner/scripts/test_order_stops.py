#!/usr/bin/env python3
"""Tests for order_stops.py, offline or with a mocked router."""
import contextlib
import io
import itertools
import json
import os
import random
import shlex
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import order_stops as osp  # noqa: E402
import route_legs as rl  # noqa: E402
import verify_trip as vt  # noqa: E402

PLACES = {
    "s": {"name": "Start", "tz": "UTC", "lat": 0.0, "lon": 0.0},
    "a": {"name": "A", "tz": "UTC", "lat": 0.0, "lon": 1.0},
    "b": {"name": "B", "tz": "UTC", "lat": 0.0, "lon": 2.0},
    "c": {"name": "C", "tz": "UTC", "lat": 0.0, "lon": 3.0},
    "e": {"name": "End", "tz": "UTC", "lat": 0.0, "lon": 4.0},
}


def day(order, **changes):
    """A day s ... e. Changes give a stop more fields, such as c={"be_by": "12:00"}."""
    stops = [{"place": "s", "kind": "start"}]
    stops += [{"place": pid, "kind": "visit", **changes.get(pid, {})} for pid in order]
    stops.append({"place": "e", "kind": "overnight"})
    return {"date": "2026-11-10", "stops": stops}


def with_legs(plan_day, **by_hand):
    """Give each stop an 80 km/h leg, or one entered by hand of so many minutes."""
    for prev, stop in zip(plan_day["stops"], plan_day["stops"][1:]):
        km = 1.3 * vt.straight_km(PLACES[prev["place"]], PLACES[stop["place"]])
        stop["leg"] = {"km": round(km), "drive_min": round(km / 80 * 60),
                       "source": "OSRM demo server"}
        if stop["place"] in by_hand:
            stop["leg"].update(drive_min=by_hand[stop["place"]], source="Park office, not OSRM")
    return plan_day


def places_of(stops):
    return [s["place"] for s in stops]


def reorder(order, places=PLACES, **changes):
    stops, before, after = osp.reorder_day(day(order, **changes), places, offline=True)
    return "".join(places_of(stops)[1:-1]), before, after


class Ordering(unittest.TestCase):
    def test_zigzag_is_straightened(self):
        order, before, after = reorder("cab")
        self.assertEqual(order, "abc")
        self.assertLess(after, before)

    def test_fixed_stop_stays_put(self):
        self.assertEqual(reorder("cab", a={"be_by": "12:00"})[0], "cab")

    def test_already_best(self):
        order, before, after = reorder("abc")
        self.assertEqual(order, "abc")
        self.assertAlmostEqual(before, after)

    def test_heuristic_for_many_stops(self):
        ids = [f"p{i}" for i in range(1, 15)]
        places = {pid: {"lat": 0.0, "lon": float(i)} for i, pid in enumerate(ids, 1)}
        places.update(s={"lat": 0.0, "lon": 0.0}, e={"lat": 0.0, "lon": 15.0})
        stops, _, _ = osp.reorder_day(day(ids[::2] + ids[1::2]), places, offline=True)
        self.assertEqual(places_of(stops)[1:-1], ids)

    def test_nine_stops_are_ordered_exactly(self):
        rng, beaten = random.Random(1), 0
        for size in (6, 6, 6, *[9] * 20):
            spots = [(rng.random(), rng.random()) for _ in range(size + 2)]
            m = [[((a - c) ** 2 + (b - d) ** 2) ** 0.5 for c, d in spots] for a, b in spots]
            middle = list(range(1, size + 1))
            best, rough = osp.best_order(m), osp.rough_order(middle, m)
            cost = {name: osp.path_cost([0, *order, size + 1], m)
                    for name, order in (("best", best), ("rough", rough))}
            self.assertEqual(sorted(best), middle)
            self.assertLessEqual(cost["best"], cost["rough"] + 1e-9)
            beaten += cost["best"] < cost["rough"] - 1e-9
            if size == 6:
                self.assertAlmostEqual(cost["best"], min(
                    osp.path_cost([0, *order, size + 1], m)
                    for order in itertools.permutations(middle)))
        self.assertGreater(beaten, 0)  # so the old method was not good enough here

    def test_lunch_stays_in_place_unless_freed(self):
        self.assertEqual(reorder("cab", a={"kind": "meal"})[0], "cab")
        self.assertEqual(reorder("cab", a={"kind": "meal", "fixed": False})[0], "abc")

    def test_return_to_the_start_stays_in_place(self):
        # Collect the car at c, fetch the bags at the hotel, then drive on.
        self.assertEqual(reorder("csab")[0], "csab")
        self.assertEqual(reorder("cab", c={"fixed": True})[0], "cab")

    def test_both_ends_of_a_leg_nobody_drives_stay_in_place(self):
        # b is the terminal and a the island, so c can't come between them.
        for leg in ({"mode": "ferry"}, {"mode": "ride", "km": 9, "drive_min": 20},
                    {"km": 0, "drive_min": 45}):
            self.assertEqual(reorder("cbac", a={"leg": leg})[0], "cbac")
            # Before the terminal at b, from where the boat goes to c, stops still move.
            self.assertEqual(reorder("babc", c={"leg": leg})[0], "abbc")
        self.assertEqual(reorder("cba", a={"leg": {"mode": "drive"}})[0], "abc")
        self.assertEqual(reorder("cba", a={"leg": {"km": 0, "drive_min": 1, "ferry_min": 0}})[0],
                         "abc")

    def test_leg_entered_by_hand_beats_the_table(self):
        # c -> a -> b is a zigzag, but the shorter way uses the slow track between a and b too.
        stops, before, after = osp.reorder_day(with_legs(day("cab"), b=900), PLACES, offline=True)
        self.assertAlmostEqual(before, 325 + 217 + 900 + 217, delta=2)
        self.assertNotIn("ab", "".join(places_of(stops)))
        self.assertNotIn("ba", "".join(places_of(stops)))
        self.assertLess(after, before)

    def test_leg_entered_by_hand_counts_in_reverse_too(self):
        stops, before, after = osp.reorder_day(with_legs(day("ba"), a=900), PLACES, offline=True)
        self.assertEqual(places_of(stops), ["s", "a", "b", "e"])
        self.assertAlmostEqual(before, 217 + 900 + 325, delta=2)
        self.assertAlmostEqual(after, 108 + 900 + 217, delta=2)

    def test_routed_legs_give_the_plans_own_minutes(self):
        d = with_legs(day("cab"))
        d["stops"][1]["leg"]["drive_min"] += 7  # routed at another time
        minutes = sum(stop["leg"]["drive_min"] for stop in d["stops"][1:])
        estimate = rl.drive_table(PLACES, PLACES, offline=True)
        with mock.patch.object(osp, "drive_table", return_value=estimate):
            self.assertEqual(osp.reorder_day(d, PLACES)[1], minutes)
        # Offline everything is an estimate, or roads nobody measured would look faster.
        self.assertAlmostEqual(osp.reorder_day(d, PLACES, offline=True)[1], minutes - 7, delta=2)


class CommandLine(unittest.TestCase):
    def run_order(self, plan_day, *args, places=PLACES, router=None, new="new trip.json"):
        plan = {"places": places, "days": [plan_day]}
        out, err = io.StringIO(), io.StringIO()
        with tempfile.TemporaryDirectory() as folder:
            path, new = (os.path.join(folder, name) for name in ("trip.json", new))
            rl.save_plan(plan, path)
            argv = ["order_stops.py", path, "--write", new, "--offline", *args]
            if router:
                argv.remove("--offline")
            with mock.patch.object(sys, "argv", argv), \
                    mock.patch.object(rl.urllib.request, "urlopen", router), \
                    mock.patch.object(rl.time, "sleep"), \
                    contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = osp.main()
            saved = None
            if os.path.exists(new):
                with open(new, encoding="utf-8") as handle:
                    saved = json.load(handle)
        return code, out.getvalue(), err.getvalue(), saved

    def test_moved_stops_lose_their_leg(self):
        d = day("acb")
        for stop in d["stops"][1:]:
            stop["leg"] = {"km": 1, "drive_min": 1, "source": "OSRM demo server"}
        code, _, _, saved = self.run_order(d, "--day", "1")
        self.assertEqual(code, 0)
        self.assertEqual([("leg" in s) for s in saved["days"][0]["stops"]],
                         [False, True, False, False, False])  # only s -> a is unchanged

    def test_leg_entered_by_hand_stays_and_is_reported(self):
        d = {**with_legs(day("cab"), a=600), "depart": "07:00"}
        code, out, _, saved = self.run_order(d, "--day", "1")
        self.assertEqual(code, 0)
        plan_minutes = sum(stop["leg"]["drive_min"] for stop in d["stops"][1:])
        self.assertIn(f"movable driving: {plan_minutes} min now", out)
        legs = {stop["place"]: stop.get("leg") for stop in saved["days"][0]["stops"]}
        self.assertEqual(legs["a"], {**d["stops"][2]["leg"], "from": "c"})
        findings = vt.Checker(saved, vt.date(2026, 11, 1)).run()["findings"]
        self.assertEqual([f["place"] for f in findings if f["check"] == "stale_leg"], ["a"])

    def test_closed_road_that_is_no_longer_marked_is_named(self):
        def order(stop, **leg):
            d = with_legs(day("acb"))
            d["stops"][stop]["leg"].update(closed="bridge out until May", **leg)
            _, out, _, saved = self.run_order(d, "--day", "1")
            return out, sum("closed" in stop.get("leg", {}) for stop in saved["days"][0]["stops"])
        out, marked = order(2)  # A to C, and the new order is A, B, C
        self.assertEqual(marked, 0)
        self.assertIn("closed road no longer marked: A to C (bridge out until May). If a new leg "
                      'uses it, either way, set "closed" there too\n', out)
        for stop, leg in ((1, {}), (2, {"source": "Park office"})):  # it stays, or is kept
            out, marked = order(stop, **leg)
            self.assertEqual(marked, 1)
            self.assertNotIn("no longer marked", out)

    def test_nothing_to_write_is_said(self):
        code, out, _, saved = self.run_order(day("abc"), "--day", "1")
        self.assertEqual((code, saved), (0, None))
        self.assertIn("already the shortest order, nothing written", out)

    def test_path_that_cannot_be_written(self):
        code, _, err, _ = self.run_order(day("cab"), "--day", "1", new="none/new.json")
        self.assertEqual((code, err.count("\n")), (3, 1))
        self.assertIn("cannot write", err)

    def test_plan_itself_is_never_overwritten(self):
        for new in ("trip.json", "../{}/trip.json"):
            with tempfile.TemporaryDirectory() as folder:
                path = os.path.join(folder, "trip.json")
                rl.save_plan({"places": PLACES, "days": [day("cab")]}, path)
                new, err = os.path.join(folder, new.format(os.path.basename(folder))), io.StringIO()
                argv = ["order_stops.py", path, "--day", "1", "--offline", "--write", new]
                with mock.patch.object(sys, "argv", argv), contextlib.redirect_stderr(err):
                    self.assertEqual(osp.main(), 3)
                with open(path, encoding="utf-8") as handle:
                    self.assertEqual(json.load(handle)["days"], [day("cab")])
            self.assertIn("is the plan itself: choose a new file name", err.getvalue())

    def test_printed_command_can_be_pasted(self):
        _, out, _, _ = self.run_order(day("cab"), "--day", "1")
        words = shlex.split(out.split("verify_trip.py ")[1])
        self.assertEqual([os.path.basename(word) for word in words],
                         ["new trip.json", "--baseline", "trip.json"])

    def test_place_without_a_name_goes_by_its_id(self):
        places = {**PLACES, "c": {**PLACES["c"], "name": None}}
        code, out, _, _ = self.run_order(day("cab"), "--day", "1", places=places)
        self.assertEqual(code, 0)
        self.assertIn("current:   Start -> c -> A -> B -> End", out)

    def test_value_no_script_can_use_is_one_line(self):
        code, _, err, saved = self.run_order(day("cab", a={"kind": []}), "--day", "1")
        self.assertEqual((code, err.count("\n"), saved), (3, 1, None))
        self.assertIn("INVALID PLAN: TypeError: ", err)

    def test_day_must_exist(self):
        for number in ("0", "-1", "2"):
            code, _, err, saved = self.run_order(day("cab"), "--day", number)
            self.assertEqual((code, saved), (3, None))
            self.assertIn("choose 1 to 1", err)

    def test_small_saving_is_called_small(self):
        near = {**PLACES, "b": {**PLACES["b"], "lon": 1.01}}
        _, out, _, _ = self.run_order(day("ba"), "--day", "1", places=near)
        self.assertIn("saves less than 5 min", out)
        _, out, _, _ = self.run_order(day("cab"), "--day", "1")
        self.assertNotIn("saves less", out)

    def test_many_stops_are_not_called_shortest(self):
        ids = [f"p{i}" for i in range(1, 14)]
        places = {pid: {"tz": "UTC", "lat": 0.0, "lon": float(i)} for i, pid in enumerate(ids, 1)}
        places.update(s=PLACES["s"], e={**PLACES["e"], "lon": 14.0})
        _, out, _, _ = self.run_order(day(ids), "--day", "1", places=places)
        self.assertIn("approximate: too many stops", out)
        self.assertIn("no shorter order found", out)
        _, out, _, saved = self.run_order(day(ids[::2] + ids[1::2]), "--day", "1", places=places)
        self.assertIn("approximate: too many stops", out)  # also for an order that did change
        self.assertTrue(saved)
        self.assertIn("already the shortest", self.run_order(day("abc"), "--day", "1")[1])

    def test_pinned_lunch_is_mentioned(self):
        _, out, _, _ = self.run_order(day("cab", a={"kind": "meal"}), "--day", "1")
        self.assertIn('kept in place: A. Set "fixed": false there to let it move', out)

    def test_place_without_a_road_is_named(self):
        minutes = [[0 if i == j else None if 1 in (i, j) else 600 for j in range(5)]
                   for i in range(5)]
        reply = json.dumps({"code": "Ok", "durations": minutes, "distances": minutes}).encode()
        for name in ("C", None):
            places = {**PLACES, "c": {**PLACES["c"], "name": name}}
            code, _, err, saved = self.run_order(day("cab"), "--day", "1", places=places,
                                                 router=mock.Mock(return_value=io.BytesIO(reply)))
            self.assertEqual((code, saved), (3, None))
            self.assertIn(f"no road route between Start and {name or 'c'}:", err)

    def test_shorter_order_passes_the_gate(self):
        d = {**day("cab"), "depart": "07:00"}
        new_stops, before, after = osp.reorder_day(d, PLACES, offline=True)
        self.assertGreater(before - after, osp.WORTHWHILE_MIN)
        table = rl.drive_table(PLACES, PLACES, offline=True)
        results = []
        for stops in (d["stops"], new_stops):
            stops = [dict(s, hours="always", booking="none", dwell_min=10) for s in stops]
            for prev, stop in zip(stops, stops[1:]):
                km, minutes = table[prev["place"], stop["place"]]
                stop["leg"] = {"km": km, "drive_min": minutes, "source": "table"}
            plan = {"places": PLACES, "days": [{**d, "stops": stops}]}
            results.append((plan, vt.Checker(plan, vt.date(2026, 11, 1)).run()))
        self.assertTrue(vt.compare(*results)[0])


if __name__ == "__main__":
    unittest.main()
