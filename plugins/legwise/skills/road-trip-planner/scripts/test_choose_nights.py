#!/usr/bin/env python3
"""Tests for choose_nights.py on a straight east-west line, offline or with a mocked router.

One degree of longitude at the equator is about 144 km here (111 km x 1.3)."""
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
from datetime import date, timedelta
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import choose_nights as cn  # noqa: E402
import route_legs as rl  # noqa: E402
import verify_trip as vt  # noqa: E402

DEGREE_KM = vt.straight_km({"lat": 0, "lon": 0}, {"lat": 0, "lon": 1}) * 1.3


def place(lon, name):
    return {"name": name, "tz": "UTC", "lat": 0.0, "lon": lon}


def plan(max_km=350):
    return {
        "places": {"s": place(0, "Start"), "v1": place(1, "Sight 1"), "t1": place(2, "Town 1"),
                   "v2": place(3, "Sight 2"), "t2": place(4, "Town 2"),
                   "v3": place(5, "Sight 3"), "e": place(6, "End"),
                   "b1": place(2.2, "Brand 1"), "b2": place(4.3, "Brand 2")},
        "preferences": {"hotel_brands": ["IHG"]},
        "hard_constraints": [{"id": "c", "nl": "km", "type": "max_daily_km",
                              "params": {"km": max_km}}],
        "overnight_candidates": [{"place": "b1", "after": "t1", "brand": "IHG", "refuel": True},
                                 {"place": "b2", "after": "t2", "brand": "IHG"}],
        "days": [
            {"date": "2026-11-10", "depart": "08:00",
             "stops": [{"place": "s", "kind": "start"},
                       {"place": "v1", "kind": "visit", "dwell_min": 30, "leg": {"km": 1}},
                       {"place": "t1", "kind": "overnight", "leg": {"km": 2}}],
             "stay": {"name": "Motel 1", "place": "t1", "status": "unbooked"}},
            {"date": "2026-11-11", "depart": "08:00",
             "stops": [{"place": "t1", "kind": "start"},
                       {"place": "v2", "kind": "visit", "dwell_min": 30, "leg": {"km": 3}},
                       {"place": "t2", "kind": "overnight", "leg": {"km": 4}}],
             "stay": {"name": "Motel 2", "place": "t2", "status": "unbooked"}},
            {"date": "2026-11-12", "depart": "08:00",
             "stops": [{"place": "t2", "kind": "start"},
                       {"place": "v3", "kind": "visit", "dwell_min": 30, "leg": {"km": 5}},
                       {"place": "e", "kind": "airport", "be_by": "16:00", "leg": {"km": 6}}]},
        ],
    }


def trip(days, **fields):
    """A plan from one list of (place, kind) per day, sleeping where each day ends."""
    p = plan()
    p["overnight_candidates"], p["days"] = [], []
    for n, stops in enumerate(days):
        last = stops[-1][0]
        p["days"].append({"date": str(date(2026, 11, 10) + timedelta(days=n)), "depart": "08:00",
                          "stops": [{"place": pid, "kind": kind} for pid, kind in stops]})
        if n < len(days) - 1:
            p["days"][-1]["stay"] = {"name": f"Motel {last}", "place": last, "status": "unbooked"}
    p.update(fields)
    return p


def require(p, ctype, **params):
    p["hard_constraints"].append({"id": ctype, "nl": ctype, "type": ctype, "params": params})


def choose(p, limits=None, **more):
    line = cn.build_line(p)
    table = cn.drive_table(p["places"], [item["place"] for item in line], offline=True)
    return cn.Chooser(p, line, table, limits or (p["hard_constraints"][0]["params"]["km"], None),
                      **more)


def priced(*costs, **preferences):
    """The first plan with a cost for Motel 1, Motel 2, Brand 1 and Brand 2."""
    p = plan()
    p["preferences"].update(preferences)
    for block, cost in zip([*(day["stay"] for day in p["days"][:2]), *p["overnight_candidates"]],
                           costs):
        block["cost"] = cost
    return p


def towns(found, option):
    return [found.line[i]["place"] for i in option.nights]


def listed(found):
    return [towns(found, option) for option in found.options]


def written(found, pick=0):
    return cn.build_plan(found.plan, found.line, found.options[pick].nights)


def with_nights(p, *nights):
    """The plan written with these overnight towns, and the notes."""
    found = choose(p, (5000, None))
    chosen = next(c for c in found.arrangements(0) if [found.line[i]["place"] for i in c]
                  == list(nights))
    return cn.build_plan(p, found.line, chosen)


def places_of(day):
    return [stop["place"] for stop in day["stops"]]


def ten_days(**fields):
    """Ten days of 150 km with 14 candidate towns, more than 500,000 arrangements at 400 km."""
    spots = {"s": place(0, "Start"), **{f"t{i}": place(i + 1, f"T{i}") for i in range(10)},
             **{f"c{i}": place((i + 0.6) / 1.4, f"C{i}") for i in range(14)}}
    line = ["s", *(f"t{i}" for i in range(10))]
    return trip([[(a, "start"), (b, "overnight")] for a, b in zip(line, line[1:])], places=spots,
                hard_constraints=[{"id": "c", "nl": "km", "type": "max_daily_km",
                                   "params": {"km": 385}}],
                overnight_candidates=[
                    {"place": f"c{i}", "after": line[int(spots[f"c{i}"]["lon"])],
                     **({} if i % 3 else {"brand": "IHG"})} for i in range(14)], **fields)


def run(*args, router=None, script=cn):
    """Exit code, output and errors of the command line."""
    out, err = io.StringIO(), io.StringIO()
    with mock.patch.object(sys, "argv", [script.__name__, *args]), \
            mock.patch.object(rl.time, "sleep"), \
            mock.patch.object(rl.urllib.request, "urlopen", router or mock.Mock(
                side_effect=AssertionError("no network in tests"))), \
            contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = script.main()
    return code, out.getvalue(), err.getvalue()


def road(a, b):
    """What the router measures between two places."""
    km = vt.straight_km(a, b) * 1.3
    return {"km": round(km, 1), "drive_min": round(km / 80 * 60), "via": [], "ferry_min": 0}, [
        {"distance": 0}] * 2


class Files(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = folder.name

    def save(self, p, name="trip.json"):
        path = os.path.join(self.folder, name)
        rl.save_plan(p, path)
        return path


class Nights(unittest.TestCase):
    def test_most_brand_nights_within_limit(self):
        found = choose(plan())
        self.assertEqual(listed(found)[0], ["b1", "b2"])
        self.assertEqual(found.options[0].brand_nights, 2)

    def test_limit_rules_out_brand(self):
        found = choose(plan(max_km=300))
        self.assertEqual(listed(found)[0], ["t1", "t2"])
        self.assertEqual(found.options[0].brand_nights, 0)

    def test_booked_night_is_kept(self):
        p = plan()
        p["days"][0]["stay"]["status"] = "booked"
        found = choose(p)
        self.assertTrue(all(names[0] == "t1" for names in listed(found)))
        self.assertEqual(listed(found)[0], ["t1", "b2"])

    def test_booked_sight_stays_on_its_day(self):
        p = plan(max_km=1000)
        p["bookings"] = [{"id": "k", "what": "v2 tour", "place": "v2", "date": "2026-11-10",
                          "status": "booked"}]
        found = choose(p)
        self.assertTrue(found.options)
        for pick in range(len(found.options)):
            self.assertIn("v2", places_of(written(found, pick)[0]["days"][0]))

    def test_quiet_day_has_no_sights(self):
        p = plan(max_km=1000)
        p["overnight_candidates"].append({"place": "b2", "after": "v3"})
        require(p, "no_visits_on", date="2026-11-12")
        found = choose(p)
        self.assertTrue(found.options)
        for pick in range(len(found.options)):
            self.assertEqual(places_of(written(found, pick)[0]["days"][2]), ["b2", "e"])

    def test_quiet_day_may_have_fuel_and_lunch(self):
        p = trip([[("s", "start"), ("v1", "visit"), ("t1", "overnight")],
                  [("t1", "start"), ("v2", "fuel"), ("t2", "meal"), ("v3", "pass"),
                   ("e", "airport")]])
        require(p, "no_visits_on", date="2026-11-11")
        self.assertEqual(listed(choose(p, (700, None))), [["t1"]])

    def test_near_miss_reported_not_chosen(self):
        p = plan(max_km=300)   # b1 night needs 317 km on day 1: about 6% over
        found = choose(p)
        self.assertEqual(found.options[0].brand_nights, 0)
        self.assertTrue(found.near)
        self.assertGreater(found.near[0].brand_nights, 0)
        self.assertLessEqual(found.near[0].over, 0.10)

    def test_less_flight_day_driving_ranks_first(self):
        p = plan(max_km=1000)
        del p["preferences"]
        p["rules"] = {"departure_day_max_drive_min": 60}
        found = choose(p)
        self.assertEqual(listed(found)[0][-1], "b2")  # closest to the airport
        self.assertGreater(found.options[0].depart_over, 0)

    def test_flight_day_limit_is_the_checkers(self):
        p, short = plan(max_km=1000), {**vt.DEFAULT_RULES, "departure_day_max_drive_min": 0}
        with mock.patch.object(vt, "DEFAULT_RULES", short):
            option = choose(p).options[0]
        self.assertAlmostEqual(option.depart_over, option.days[-1][1])

    def test_towns_without_brand_candidate_listed(self):
        p = plan()
        self.assertEqual(cn.towns_without_brand(p, cn.build_line(p)), ["Town 1", "Town 2"])
        del p["preferences"]
        self.assertEqual(cn.towns_without_brand(p, cn.build_line(p)), [])

    def test_brand_can_come_from_the_requirement(self):
        p = plan()
        del p["preferences"]
        require(p, "min_nights_brand", brand=["IHG", "Accor"], nights=2)
        found = choose(p)
        self.assertEqual((listed(found)[0], found.options[0].brand_nights), (["b1", "b2"], 2))
        self.assertEqual(cn.towns_without_brand(p, found.line), ["Town 1", "Town 2"])

    def test_must_stay_is_kept(self):
        for params in ({"place": "t1"}, {"place": "t1", "date": "2026-11-10"}):
            p = plan()
            require(p, "must_stay", **params)
            found = choose(p)
            self.assertTrue(found.options)
            self.assertTrue(all("t1" in names for names in listed(found)))

    def test_same_towns_are_listed_once(self):
        p = plan(max_km=1000)
        p["overnight_candidates"] = [{"place": "t1", "after": "t1"}, {"place": "t1", "after": "v1"},
                                     {"place": "t2", "after": "v2"}, {"place": "t2", "after": "v3"}]
        found = choose(p)
        self.assertEqual(sorted(listed(found)), [["t1", "t1"], ["t1", "t2"], ["t2", "t2"]])
        self.assertEqual(found.count, 3)

    def test_split_of_the_stops_that_passes_the_checker_is_chosen(self):
        p = plan(max_km=1000)
        p["days"][1]["stops"][1]["be_by"] = "11:00"  # v2, in the morning of day 2
        p["overnight_candidates"] = [{"place": "t1", "after": "v2"}]  # v2 on day 1 is shorter
        p["places"]["t1"] = place(3.5, "Town 1")
        for most in (cn.SPLITS, 1):  # the plan's own split is always one of those checked
            with mock.patch.object(cn, "SPLITS", most):
                found = choose(p)
            self.assertEqual(listed(found)[0], ["t1", "t2"])
            self.assertEqual(found.options[0].nights, found.now)
            self.assertEqual(found.failures(found.now), [])

    def test_fewer_hotels_only_when_asked(self):
        p = trip([[("s", "start"), ("t1", "overnight")],
                  [("t1", "start"), ("v2", "visit"), ("t1", "overnight")],
                  [("t1", "start"), ("e", "airport")]],
                 overnight_candidates=[{"place": "t2", "after": "v2"}], preferences={})
        found = choose(p, (700, None))
        self.assertEqual(listed(found)[:2], [["t1", "t2"], ["t1", "t1"]])
        self.assertEqual([o.hotels for o in found.options[:2]], [2, 1])
        self.assertEqual(found.current, 2)
        p["preferences"]["min_nights_per_stop"] = 2
        self.assertEqual(listed(choose(p, (700, None)))[0], ["t1", "t1"])

    def test_recorded_leg_beats_the_router(self):
        p = plan()
        p["overnight_candidates"] = []
        p["days"][1]["stops"][1]["leg"] = {"km": 145, "drive_min": 360, "source": "gravel road"}
        found = choose(p, (None, 240))
        self.assertEqual(found.options, [])
        self.assertEqual(found.problems, ["D2 468 min against 240 min"])

    def test_only_a_much_slower_recorded_leg_is_noted(self):
        p = plan()
        table = cn.drive_table(p["places"], p["places"], offline=True)
        for usual, recorded, noted in ((0, 6, False), (100, 114, False), (100, 160, True)):
            table["t1", "v2"] = (100, usual)
            p["days"][1]["stops"][1]["leg"] = {"km": 100, "drive_min": recorded, "source": "x"}
            for offline, says in ((True, "the estimate is"), (False, "the router says")):
                notes = list(cn.drive_notes(p, cn.build_line(p), table, offline))
                self.assertEqual(notes, [
                    f"Town 1 to Sight 2 is recorded as 160 min, {says} 100: a night on that road "
                    "needs its own leg times"] if noted else [])

    def test_leg_of_another_drive_is_not_used(self):
        p = plan()
        for end in ({"from": "s"}, {"to": "e"}):
            p["days"][1]["stops"][1]["leg"] = {"km": 1, "drive_min": 1, "source": "x", **end}
            line = cn.build_line(p)
            self.assertIsNone(cn.own_leg(line, 2, 4))  # t1 -> v2, with b1 between them

    def test_nobody_drives_on_a_ferry_or_a_ride(self):
        p, leg = plan(), {"km": 145, "drive_min": 360, "source": "timetable"}
        p["overnight_candidates"] = []
        for more, day in (({"mode": "ride"}, (145, 108)), ({"km": 0}, (145, 108)),
                          ({"ferry_min": 200}, (290, 268))):  # and 145 km of road after it
            p["days"][1]["stops"][1]["leg"] = {**leg, **more}
            found = choose(p, (None, 1000))
            self.assertEqual(tuple(round(x) for x in found.options[0].days[1]), day)

    def test_price_first_ranks_by_the_total_cost(self):
        costs = (90, 90, 80, 200)
        self.assertEqual(listed(choose(priced(*costs)))[0], ["b1", "b2"])
        self.assertEqual(listed(choose(priced(*costs, brand_rule="as many as possible")))[0],
                         ["b1", "b2"])
        for rule in ("price_first", "Price first"):
            found = choose(priced(*costs, brand_rule=rule))
            self.assertEqual(listed(found),
                             [["b1", "t2"], ["t1", "t2"], ["b1", "b2"], ["t1", "b2"]])
            self.assertTrue(found.all_seen)
            self.assertEqual(found.near, [])
        found = choose(priced(90, 90, None, 200, brand_rule="price_first"))
        self.assertEqual(listed(found), [["t1", "t2"], ["t1", "b2"], ["b1", "t2"], ["b1", "b2"]])

    def test_price_first_looks_at_every_arrangement(self):
        with mock.patch.object(cn, "TOP", 1):  # a full list doesn't end the search
            found = choose(priced(90, 90, 200, 200, brand_rule="price_first"))
        self.assertEqual((listed(found), found.count, found.all_seen), ([["t1", "t2"]], 4, True))

    def test_cheaper_hotel_in_the_same_town_counts_if_the_price_comes_first(self):
        p = plan()
        p["days"][0]["stay"]["cost"] = p["days"][1]["stay"]["cost"] = 90
        p["overnight_candidates"] = [{"place": "t1", "after": "t1", "name": "Hostel", "cost": 40},
                                     {"place": "t2", "after": "t2", "name": "Palace", "cost": 400}]
        self.assertEqual(written(choose(p))[0], p)
        p["preferences"]["brand_rule"] = "price_first"
        found = choose(p)
        new, _ = written(found)
        self.assertEqual([day["stay"]["name"] for day in new["days"][:2]], ["Hostel", "Motel 2"])
        self.assertEqual({c["name"] for c in new["overnight_candidates"]}, {"Motel 1", "Palace"})
        self.assertEqual((found.count, found.options[0].price), (1, (0, 130)))
        p["days"][0]["stay"]["status"] = "booked"
        self.assertEqual(written(choose(p))[0], p)

    def test_nights_before_today_stay(self):
        p = plan()
        self.assertEqual(listed(choose(p))[0], ["b1", "b2"])
        found = choose(p, done=1)
        self.assertEqual(listed(found), [["t1", "b2"], ["t1", "t2"]])
        self.assertEqual(choose(p, done=2).options[0].nights, found.now)
        p["days"][0]["stops"][1]["be_by"] = "06:00"  # what went wrong then is no news
        for done, failures in ((0, 1), (1, 0)):
            self.assertEqual(len(choose(p, done=done).failures(found.now)), failures)
        p["places"]["v1"]["lat"] = 2.0  # nor is a day that was too long
        self.assertEqual(choose(p).options, [])
        for done, first in ((1, ["t1", "b2"]), (2, ["t1", "t2"])):
            found = choose(p, done=done)
            self.assertEqual((listed(found)[0], found.problems), (first, []))
            self.assertEqual(found.options[0].over, 0)
            self.assertEqual(found.failures(found.options[0].nights), [])

    def test_many_candidates_are_searched_from_the_most_brand_nights(self):
        found = choose(ten_days())
        self.assertEqual([option.brand_nights for option in found.options], [5] * 5)
        self.assertFalse(found.all_seen or found.cut_short or found.problems)
        self.assertIsNone(found.current)  # no brand nights, so not among the best

    def test_search_that_is_cut_short_still_gives_options(self):
        with mock.patch.object(cn, "MAX_ARRANGEMENTS", 50):
            found = choose(ten_days(preferences={}))
        self.assertTrue(found.cut_short)
        self.assertEqual(len(found.options), 5)
        self.assertTrue(found.current)  # the plan's own nights are always looked at


class Line(unittest.TestCase):
    """What a line of nights can represent."""

    def assert_current_fits(self, p, *nights):
        found = choose(p, (5000, None))
        self.assertEqual([found.line[i]["place"] for i in found.now], list(nights))
        self.assertTrue(found.current)
        return found

    def test_rest_day(self):
        p = trip([[("s", "start"), ("t1", "overnight")], [("t1", "start"), ("t1", "overnight")],
                  [("t1", "start"), ("e", "airport")]])
        for day in p["days"][:2]:
            day["stay"]["status"] = "booked"
        self.assert_current_fits(p, "t1", "t1")

    def test_rest_day_recorded_as_one_stop(self):
        self.assert_current_fits(trip([
            [("s", "start"), ("t1", "overnight")], [("t1", "start")],
            [("t1", "start"), ("e", "airport")]]), "t1", "t1")

    def test_flight_on_a_last_day_of_one_stop_is_kept(self):
        p = trip([[("s", "start"), ("v1", "visit"), ("e", "overnight")], [("e", "airport")]],
                 overnight_candidates=[{"place": "b1", "after": "v1", "brand": "IHG"}])
        flight = p["days"][1]["stops"][0]
        flight.update(be_by="16:00", note="Flight at 18:00")
        self.assert_current_fits(p, "e")
        new, _ = with_nights(p, "b1")
        self.assertEqual(new["days"][1]["stops"], [{"place": "b1", "kind": "start"}, flight])
        spare = choose(dict(p, overnight_candidates=[{"place": "e", "after": "e"}]), (5000, None))
        for nights in spare.arrangements(0):  # the same town, also by its other entry
            stops = cn.build_plan(spare.plan, spare.line, nights)[0]["days"][1]["stops"]
            self.assertEqual([stop["kind"] for stop in stops].count("airport"), 1)
        flight["be_by"] = "09:00"  # too early to sleep that far away
        p["hard_constraints"] = []
        found = choose(p, (5000, None))
        first = next(option for option in found.options if towns(found, option) == ["b1"])
        self.assertEqual([f["check"] for f in found.failures(first.nights)], ["be_by"])
        flight.update(kind="start", be_by=None)  # no flight: the trip ends there
        self.assertEqual(with_nights(p, "b1")[0]["days"][1]["stops"][1]["kind"], "pass")
        p["days"], p["overnight_candidates"] = p["days"][1:], []  # one day with one stop
        self.assert_current_fits(p)

    def test_rest_day_is_not_lost_to_a_spare_town(self):
        p = trip([[("s", "start"), ("t1", "overnight")], [("t1", "start"), ("t1", "overnight")],
                  [("t1", "start"), ("e", "airport")]],
                 overnight_candidates=[{"place": "b1", "after": "t1"}])
        self.assertIn(["t1", "t1"], listed(self.assert_current_fits(p, "t1", "t1")))

    def test_visit_then_sleep_in_the_same_town(self):
        p = trip([[("s", "start"), ("t1", "visit"), ("t1", "overnight")],
                  [("t1", "start"), ("e", "airport")]])
        self.assert_current_fits(p, "t1")

    def test_first_night_where_the_trip_starts(self):
        p = trip([[("s", "start"), ("s", "overnight")], [("s", "start"), ("e", "airport")]])
        self.assert_current_fits(p, "s")

    def test_plan_that_does_not_connect_is_refused(self):
        p = plan()
        p["days"][1]["stops"][0]["place"] = "v1"
        with self.assertRaisesRegex(vt.PlanError, "D2 doesn't start where D1 ended"):
            cn.build_line(p)

    def test_candidate_goes_after_every_pass_of_its_anchor(self):
        base = trip([[("s", "start"), ("t1", "overnight")],
                     [("t1", "start"), ("v1", "visit"), ("t1", "overnight")],
                     [("t1", "start"), ("e", "airport")]],
                    overnight_candidates=[{"place": "b1", "after": "t1", "brand": "IHG"}])
        found = choose(base, (5000, None))
        self.assertEqual([item["place"] for item in found.line],
                         ["s", "t1", "b1", "v1", "t1", "b1", "e"])
        self.assertEqual(listed(found)[0], ["b1", "b1"])

    def test_candidate_by_the_end_of_a_loop_is_the_last_night(self):
        loop = trip([[("s", "start"), ("t1", "overnight")], [("t1", "start"), ("t2", "overnight")],
                     [("t2", "start"), ("s", "airport")]],
                    overnight_candidates=[{"place": "b1", "after": "s", "brand": "IHG"}])
        self.assertEqual([item["place"] for item in cn.build_line(loop)],
                         ["s", "b1", "t1", "t2", "b1", "s"])

    def test_candidates_with_one_anchor_keep_their_order(self):
        p = plan()
        p["overnight_candidates"] = [{"place": "t1", "after": "v1"}, {"place": "b1", "after": "t1"},
                                     {"place": "t2", "after": "v1"}]
        p["days"] = trip([[("s", "start"), ("v1", "visit"), ("e", "overnight")],
                          [("e", "start"), ("e", "airport")]])["days"]
        self.assertEqual([item["place"] for item in cn.build_line(p)][:5],
                         ["s", "v1", "t1", "b1", "t2"])

    def test_airport_on_the_way_is_no_town_and_keeps_its_day(self):
        p = plan(max_km=1000)
        p["days"][1]["stops"][1].update(kind="airport", be_by="11:00")  # collect someone at v2
        found = choose(p)
        self.assertGreater(found.count, 1)
        for pick in range(len(found.options)):
            self.assertNotIn("v2", listed(found)[pick])
            self.assertIn("v2", places_of(written(found, pick)[0]["days"][1]))

    def test_fixed_stop_keeps_its_day(self):
        towns = [{"place": "b1", "after": "s"}, {"place": "v1", "after": "v1"}]
        for today in ([("s", "start"), ("v1", "pass"), ("t1", "overnight")],
                      [("s", "start"), ("v1", "pass")]):  # v1 is where the car is now
            p = trip([today, [(today[-1][0], "start"), ("t2", "overnight")],
                      [("t2", "start"), ("e", "airport")]], overnight_candidates=towns)
            for fixed in (False, True):
                p["days"][0]["stops"][1]["fixed"] = fixed
                found = choose(p, (5000, None))
                plans = [cn.build_plan(p, found.line, c)[0] for c in found.arrangements(0)]
                on_its_day = ["v1" in places_of(new["days"][0]) for new in plans]
                self.assertIn(True, on_its_day)
                self.assertEqual(all(on_its_day), fixed)


class Written(Files):
    def test_unchanged_nights_give_the_same_plan(self):
        p = plan(max_km=300)
        p["days"][0]["stops"][0].update(dwell_min=90, note="Rental counter", refuel=True)
        p["days"][1].update(title="T", stops=[*p["days"][1]["stops"]])
        found = choose(p)
        self.assertEqual(found.options[0].nights, found.now)
        self.assertEqual(written(found), (p, []))
        path, new = self.save(p), os.path.join(self.folder, "new.json")
        code, out, _ = run(path, "--offline", "--write", new)
        self.assertEqual((code, os.path.exists(new)), (0, False))
        self.assertIn("option 1 is the plan as it is, nothing to save", out)
        self.assertNotIn("verify_trip.py", out)

    def test_written_plan_is_consistent(self):
        p = plan()
        days = written(choose(p))[0]["days"]
        self.assertEqual([places_of(d)[-1] for d in days], ["b1", "b2", "e"])
        self.assertEqual(days[0]["stay"]["place"], "b1")
        self.assertEqual(days[0]["stay"]["brand"], "IHG")
        self.assertTrue(days[0]["stops"][-1].get("refuel"))
        self.assertEqual(days[1]["stops"][0], {"place": "b1", "kind": "start"})
        self.assertEqual(days[2]["stops"][-1]["kind"], "airport")
        self.assertEqual(days[2]["stops"][-1]["be_by"], "16:00")
        self.assertIn("leg", days[0]["stops"][1])      # s -> v1 unchanged
        self.assertNotIn("leg", days[0]["stops"][2])   # v1 -> b1 is new
        self.assertNotIn("leg", days[2]["stops"][1])   # b2 -> v3 is new
        for d in days:
            for st in d["stops"]:
                self.assertIn(st["place"], p["places"])

    def test_first_stop_keeps_its_time_when_the_nights_change(self):
        p = plan()
        p["days"][0]["stops"][0]["dwell_min"] = 90
        self.assertEqual(with_nights(p, "b1", "b2")[0]["days"][0]["stops"][0]["dwell_min"], 90)

    def test_booking_is_not_copied_to_another_date(self):
        there_and_back = trip([[("s", "start"), ("t1", "overnight")],
                               [("t1", "start"), ("t2", "overnight")],
                               [("t2", "start"), ("t1", "overnight")],
                               [("t1", "start"), ("s", "airport")]],
                              overnight_candidates=[{"place": "t1", "after": "t1"}])
        there_and_back["days"][2]["stay"].update(status="booked", ref="REF", paid=True, cost=90)
        new, _ = with_nights(there_and_back, "t1", "t1", "t1")
        self.assertEqual(new["days"][1]["stay"], {"name": "Motel t1", "place": "t1", "cost": 90,
                                                  "status": "unbooked"})
        self.assertEqual(new["days"][2]["stay"]["ref"], "REF")

    def test_held_room_that_lost_its_night_is_named(self):
        p = plan()
        p["days"][0]["stay"].update(status="held", ref="HOLD")
        new, notes = with_nights(p, "b1", "t2")
        self.assertNotIn("HOLD", json.dumps(new))
        self.assertIn("held rooms that lost their night, to move or cancel: "
                      "Motel 1 on 2026-11-10", notes)

    def test_same_town_on_the_same_night_keeps_its_stay(self):
        p = plan(max_km=1000)
        p["overnight_candidates"] = [{"place": "t1", "after": "v2"}]
        p["days"][0]["stay"].update(status="held", ref="HOLD")
        found = choose(p)
        other = next(c for c in found.arrangements(0) if c[0] != found.now[0])
        new, _ = cn.build_plan(p, found.line, other)
        self.assertEqual(places_of(new["days"][0]), ["s", "v1", "v2", "t1"])
        self.assertEqual(new["days"][0]["stay"]["ref"], "HOLD")

    def test_candidate_without_a_source_gives_a_valid_plan(self):
        path, out = self.save(plan()), os.path.join(self.folder, "new.json")
        self.assertEqual(run(path, "--offline", "--write", out)[0], 0)
        new, result = vt.evaluate(out, date(2026, 11, 1))
        self.assertNotIn(None, new["days"][0]["stay"].values())
        self.assertFalse([f for f in result["findings"] if f["check"] == "lodging"])

    def test_brand_hotel_in_the_same_town_is_written(self):
        p = plan()
        p["overnight_candidates"] = [
            {"place": "t1", "after": "t1", "name": "Crown", "brand": "IHG"},
            {"place": "t2", "after": "t2", "name": "Regal", "brand": "IHG"}]
        found = choose(p)
        new, _ = written(found)
        self.assertEqual(found.options[0].brand_nights, 2)
        self.assertEqual([d["stay"]["name"] for d in new["days"][:2]], ["Crown", "Regal"])
        self.assertEqual(new["days"][0]["stops"], p["days"][0]["stops"])  # the drive is the same
        p["days"][0]["stay"]["status"] = "booked"
        self.assertEqual(choose(p).options[0].brand_nights, 1)
        for night in p["days"][:2]:  # what was written about the hotel is about another one now
            night["intro"] = "Motel is quiet"
            night["stops"][-1]["note"] = "Motel: reception closes at 20:00"
        new, notes = written(choose(p))
        self.assertEqual(new["days"][0], p["days"][0])
        self.assertNotIn("note", new["days"][1]["stops"][-1])
        self.assertIn("write title, intro and tips again, and check the departure time, for: D2",
                      notes)
        p["overnight_candidates"].append({"place": "b1", "after": "v1", "brand": "IHG"})
        p["days"][0]["stay"]["status"] = "unbooked"
        found, slept = choose(p, (5000, None)), set()
        for nights in found.arrangements(0):  # also when a day starts somewhere else now
            for day in cn.build_plan(p, found.line, nights)[0]["days"][:2]:
                name = day["stay"]["name"]
                self.assertEqual("note" in day["stops"][-1], name.startswith("Motel"), name)
                slept.add(name)
        self.assertEqual(slept, {"Motel 1", "Motel 2", "Crown", "Regal", "Brand 1"})

    def test_no_researched_hotel_is_lost(self):
        p = plan()
        p["days"][0]["stay"].update(source="https://example.com/1", cost=90)
        p["overnight_candidates"] = [
            {"place": "t1", "after": "v1", "name": "Town 1", "refuel": True},
            {"place": "b1", "after": "t1", "name": "Crown", "brand": "IHG", "cost": 80},
            {"place": "b1", "after": "t1", "name": "Regal", "brand": "IHG", "cost": 70},
            {"place": "t2", "after": "v2", "name": "Inn", "cost": 60}]
        new, _ = with_nights(p, "b1", "t2")
        self.assertEqual([day["stay"]["name"] for day in new["days"][:2]], ["Crown", "Motel 2"])
        self.assertEqual({(c["name"], c.get("cost"), c.get("refuel"), c.get("source"))
                          for c in new["overnight_candidates"]},
                         {("Motel 1", 90, True, "https://example.com/1"),
                          ("Regal", 70, None, None), ("Inn", 60, None, None)})

    def test_booked_activity_in_a_town_stays_on_its_date(self):
        p = plan()
        p["bookings"] = [{"id": "k", "what": "Night show", "place": "t1", "date": "2026-11-10",
                          "status": "booked"}]
        found = choose(p)
        self.assertEqual(listed(found)[0], ["b1", "b2"])
        for pick in range(len(found.options)):
            self.assertIn("t1", places_of(written(found, pick)[0]["days"][0]))
        p["bookings"][0]["date"] = "2026-11-12"
        found = choose(p)
        self.assertEqual(found.options, [])
        self.assertEqual(found.problems, ["D3 misses Night show at Town 1"])

    def test_booked_place_may_be_passed_on_another_day(self):
        p = trip([[("s", "start"), ("v1", "fuel"), ("t1", "overnight")],
                  [("t1", "start"), ("v1", "visit"), ("e", "airport")]],
                 bookings=[{"id": "k", "what": "Tour", "place": "v1", "date": "2026-11-11",
                            "status": "booked"}])
        self.assertEqual(listed(choose(p, (900, None))), [["t1"]])

    def test_town_with_fuel_stays_on_the_route(self):
        p = plan()
        p["days"][0]["stops"][-1].update(refuel=True, note="Sleep here")
        self.assertNotIn("t1", places_of(with_nights(p, "b1", "b2")[0]["days"][0]))
        del p["overnight_candidates"][0]["refuel"]  # now the night in b1 has no fuel
        new, notes = with_nights(p, "b1", "b2")
        self.assertEqual(new["days"][0]["stops"][2], {"place": "t1", "kind": "pass", "refuel": True,
                                                      "leg": {"km": 2}})
        self.assertIn("no night there, but still a stop on the way: Town 1", notes)
        self.assertIn("no longer on the route: Town 2", notes)

    def test_must_visit_town_stays_on_the_route(self):
        p = plan()
        require(p, "must_visit", place="t2")
        self.assertIn("t2", places_of(with_nights(p, "b1", "b2")[0]["days"][1]))

    def test_visit_that_ended_a_day_stays_when_the_next_day_ends_there(self):
        for last in ({"kind": "visit", "dwell_min": 150, "note": "Evening show"},
                     {"kind": "overnight", "be_by": "18:00", "note": "Evening show"},
                     {"kind": "overnight"}):
            p = trip([[("s", "start"), ("t1", "visit")],
                      [("t1", "start"), ("v2", "visit"), ("t1", "overnight")],
                      [("t1", "start"), ("e", "airport")]],
                     overnight_candidates=[{"place": "v1", "after": "s", "brand": "IHG"}])
            p["days"][0]["stops"][-1].update(last)
            p["days"][1]["stay"]["status"] = "booked"
            new, notes = written(choose(p, (900, None)))
            days = [places_of(day) for day in new["days"]]
            if last == {"kind": "overnight"}:  # only a night, so no extra stop
                self.assertEqual(days, [["s", "v1"], ["v1", "v2", "t1"], ["t1", "e"]])
                continue
            self.assertEqual(days, [["s", "v1"], ["v1", "t1", "v2", "t1"], ["t1", "e"]])
            kept = {**last, "kind": "visit" if last["kind"] == "visit" else "pass"}
            self.assertEqual(new["days"][1]["stops"][1], {"place": "t1", **kept})
            self.assertNotIn("no night there", " ".join(notes))

    def test_visit_that_ends_a_day_is_not_copied_to_another_hotel(self):
        for shows in ([0], [1], [0, 1]):
            p = trip([[("s", "start"), ("t1", "overnight")],
                      [("t1", "start"), ("v2", "visit"), ("t1", "overnight")],
                      [("t1", "start"), ("e", "airport")]],
                     overnight_candidates=[{"place": "t1", "after": "t1", "name": "Crown",
                                            "brand": "IHG"}])
            for n in shows:
                p["days"][n]["stops"][-1].update(kind="visit", dwell_min=150)
            new, _ = written(choose(p, (900, None)))
            self.assertEqual([day["stay"]["name"] for day in new["days"][:2]], ["Crown", "Crown"])
            self.assertEqual([n for n, day in enumerate(new["days"]) for stop in day["stops"]
                              if stop.get("dwell_min") == 150], shows)

    def test_what_is_known_of_a_hotel_goes_with_it(self):
        p = plan()
        known = {"sleeps": 2, "check_in_from": "15:00", "check_out_by": "10:00"}
        p["overnight_candidates"][0].update(known)
        new, _ = with_nights(p, "b1", "t2")
        self.assertEqual({key: new["days"][0]["stay"].get(key) for key in known}, known)

    def test_fuel_left_belongs_to_where_the_day_starts(self):
        p = plan()
        for day in p["days"]:
            day["fuel_left_km"] = 300
        new, _ = with_nights(p, "t1", "b2")
        self.assertEqual([day.get("fuel_left_km") for day in new["days"]], [300, 300, None])

    def test_days_that_changed_lose_their_text(self):
        p = plan()
        for day in p["days"]:
            day.update(title="Old", intro="Old", tips=["Old"], claimed_km=230, claimed_drive_min=60)
        new, notes = with_nights(p, "t1", "b2")
        self.assertEqual(new["days"][0], p["days"][0])
        for day in new["days"][1:]:
            self.assertFalse({"title", "intro", "tips", "claimed_km", "claimed_drive_min"}
                             & set(day))
        self.assertIn("write title, intro and tips again, and check the departure time, for: "
                      "D2, D3", notes)

    def test_written_plan_can_be_read_again(self):
        p = plan()
        del p["overnight_candidates"][0]["refuel"]
        p["days"][0]["stay"].update(source="https://example.com/1", cost=90)
        new, _ = with_nights(p, "b1", "b2")
        self.assertEqual(new["overnight_candidates"], [
            {"place": "t1", "after": "v1", "name": "Motel 1", "cost": 90,
             "source": "https://example.com/1"},
            {"place": "t2", "after": "v2", "name": "Motel 2"}])
        self.assertEqual(listed(choose(new)), listed(choose(p)))
        back, _ = with_nights(new, "t1", "t2")
        self.assertEqual([places_of(d) for d in back["days"]], [places_of(d) for d in p["days"]])
        self.assertEqual({c["place"] for c in back["overnight_candidates"]}, {"b1", "b2"})

    def test_candidates_do_not_pile_up_over_many_versions(self):
        p = trip([[("s", "start"), ("t1", "overnight")],
                  [("t1", "start"), ("v2", "visit"), ("t1", "overnight")],
                  [("t1", "start"), ("e", "airport")]],
                 overnight_candidates=[{"place": "b1", "after": "t1", "brand": "IHG"}])
        for nights in [("b1", "t1"), ("t1", "b1"), ("b1", "b1"), ("t1", "t1")] * 3:
            p, _ = with_nights(p, *nights)
            self.assertLessEqual(len(p["overnight_candidates"]), 4)
        self.assertEqual([places_of(d) for d in p["days"]],
                         [["s", "t1"], ["t1", "v2", "t1"], ["t1", "e"]])

    def test_town_kept_for_fuel_can_be_slept_in_again(self):
        p = plan()
        p["days"][0]["stops"][-1]["refuel"] = True
        del p["overnight_candidates"][0]["refuel"]
        back, _ = with_nights(with_nights(p, "b1", "t2")[0], "t1", "t2")
        self.assertEqual(places_of(back["days"][0]), ["s", "v1", "t1"])
        self.assertEqual(back["days"][0]["stops"][-1]["kind"], "overnight")


class CommandLine(Files):
    def test_printed_command_accepts_more_brand_nights(self):
        p = trip([[("s", "start"), ("t1", "overnight")], [("t1", "start"), ("t2", "overnight")],
                  [("t2", "start"), ("e", "airport")]], preferences={},
                 overnight_candidates=[{"place": "b2", "after": "t2", "brand": "IHG"}])
        p["days"][0]["stay"].update(name="Crown", brand="IHG")
        p["days"][2]["stops"][-1]["be_by"] = "16:00"
        require(p, "min_nights_brand", brand="IHG", nights=1)  # met now, and nothing else wrong
        path, new = self.save(p, "NZ trip.json"), os.path.join(self.folder, "NZ trip 2.json")

        with mock.patch.object(rl, "route", road):
            self.assertEqual(run(path, script=rl)[0], 0)
            code, out, _ = run(path, "--offline", "--write", new)
            self.assertEqual(code, 0)
            self.assertIn("1. brand nights 2", out)
            self.assertEqual(run(new, script=rl)[0], 0)
        code, out, err = run(*shlex.split(out.split("verify_trip.py ")[1]), script=vt)
        self.assertEqual((code, err), (0, ""), out)
        self.assertIn("ACCEPTED", out)

    def test_closed_road_that_is_no_longer_marked_is_named(self):
        new = os.path.join(self.folder, "new.json")
        for day, named in ((1, True), (0, False)):  # Town 1 to Sight 2 goes, Start to Sight 1 stays
            p = plan()
            p["days"][day]["stops"][1]["leg"]["closed"] = "bridge out until May"
            _, out, _ = run(self.save(p), "--offline", "--write", new)
            self.assertEqual("closed road no longer marked: Town 1 to Sight 2 (bridge out until "
                             'May). If a new leg uses it, either way, set "closed" there too\n'
                             in out, named)
            self.assertEqual("no longer marked" in out, named)

    def test_plan_without_stays_or_brands(self):
        p = plan()
        for block, key in ((p, "preferences"), (p["days"][0], "stay"), (p["days"][1], "stay")):
            del block[key]
        _, out, _ = run(self.save(p), "--offline")
        self.assertRegex(out, r"(?m)^1\. 2 hotels, cost unknown for 2 nights: ")
        self.assertRegex(out, r"(?m)^\d\. .*: Town 1 \| Town 2$")
        self.assertNotIn("brand nights", out)
        self.assertNotIn("the checker finds", out)

    def test_total_cost_is_shown_and_never_guessed(self):
        _, out, _ = run(self.save(priced(90, 1000, 80, 200)), "--offline")
        self.assertRegex(out, r"(?m)^1\. brand nights 2, 2 hotels, cost 280: Brand 1 \| Brand 2$")
        self.assertRegex(out, r"(?m)^\d\. .*, cost 1,090: Town 1 \| Town 2$")
        p = priced(90, None, 80, 200)
        for block in (p["days"][0]["stay"], *p["overnight_candidates"]):
            block["currency"] = "nzd"
        p["overnight_candidates"][1]["currency"] = "AUD"
        _, out, _ = run(self.save(p), "--offline")
        self.assertRegex(out, r"(?m)^\d\. .*, costs in AUD and NZD: Brand 1 \| Brand 2$")
        self.assertRegex(out, r"(?m)^\d\. .*, cost unknown for 1 night: Town 1 \| Town 2$")
        self.assertNotIn("price_first", out)
        p["preferences"]["brand_rule"] = "price_first"
        _, out, _ = run(self.save(p), "--offline")
        self.assertIn("note: price_first can't rank stays in two currencies", out)
        self.assertRegex(out, r"(?m)^1\. brand nights 2")

    def test_cheaper_plan_gets_a_command_that_lets_it_pass(self):
        p, new = priced(90, 90, 80, 200), os.path.join(self.folder, "new.json")
        self.assertNotIn("--user-requested", run(self.save(p), "--offline", "--write", new)[1])
        p["preferences"]["brand_rule"] = "price_first"
        p["days"][0]["stay"]["brand"] = "IHG"
        path = self.save(p)
        with mock.patch.object(rl, "route", road):
            self.assertEqual(run(path, "--force", script=rl)[0], 0)
            out = run(path, "--offline", "--write", new)[1]
            self.assertEqual(run(new, script=rl)[0], 0)
        self.assertRegex(out, r"(?m)^1\. brand nights 1, 2 hotels, cost 170: Brand 1 \| Town 2 "
                              r"\(Motel 2\)$")
        self.assertNotIn("probably not worth changing", out)
        words = shlex.split(out.split("verify_trip.py ")[1])
        self.assertEqual(words, [new, "--baseline", path, "--allow-new-unknowns",
                                 "--user-requested"])
        self.assertIn("ACCEPTED", run(*words, script=vt)[1])
        self.assertIn("REJECTED", run(*words[:-1], script=vt)[1])  # it saves only money

    def test_plan_itself_is_never_overwritten(self):
        path = self.save(plan())
        code, out, err = run(path, "--offline", "--write", path)
        self.assertEqual((code, out), (3, ""))
        self.assertIn("is the plan itself: choose a new file name", err)
        with open(path, encoding="utf-8") as handle:
            self.assertEqual(json.load(handle), plan())

    def test_trip_under_way(self):
        class OnTheTrip(date):
            @classmethod
            def today(cls):
                return date(2026, 11, 11)
        path, new = self.save(plan()), os.path.join(self.folder, "new.json")
        with mock.patch.object(cn, "date", OnTheTrip):
            _, out, _ = run(path, "--offline", "--write", new)
        self.assertRegex(out, r"(?m)^1\. .*: Town 1 \| Brand 2$")
        self.assertRegex(out, r"--allow-new-unknowns\n$")
        for today, nights in (("2026-11-10", "Brand 1"), ("2026-11-11", "Town 1")):
            _, out, _ = run(path, "--offline", "--today", today, "--write", new)
            self.assertRegex(out, rf"(?m)^1\. .*: {nights} \| Brand 2$")
            self.assertRegex(out, rf"--allow-new-unknowns --today {today}\n$")
        self.assertEqual(run(path, "--offline", "--today", "soon"),
                         (3, "", "--today: expected YYYY-MM-DD, got 'soon'\n"))

    def test_held_room_on_another_date_is_shown(self):
        p = trip([[("s", "start"), ("t1", "overnight")],
                  [("t1", "start"), ("v2", "visit"), ("t1", "overnight")],
                  [("t1", "start"), ("t2", "overnight")], [("t2", "start"), ("e", "airport")]],
                 overnight_candidates=[{"place": "b1", "after": "s", "brand": "IHG"}])
        for day in p["days"]:
            day["date"] = day["date"].replace("2026", "2126")  # nights that are still to come
        for day in p["days"][:2]:
            day["stay"].update(status="held", date="2126-11-10")
        p["days"][2]["stay"]["book_by"] = "2020-01-01"  # overdue, whatever the nights are
        _, out, _ = run(self.save(p), "--offline", "--max-km", "700")
        self.assertRegex(out, r"1\. .*: Brand 1 \| Town 1 \| Town 2\n.*\n.*\n   the checker finds "
                              "1 FAIL, first: D2 stay: Motel t1: booked from 2126-11-10")
        self.assertNotIn("the checker finds", out[out.index("3. brand nights 0"):])  # as it is

    def test_small_saving_is_called_small(self):
        p = plan(max_km=300)
        p["overnight_candidates"] = [{"place": "b1", "after": "v1"}]
        p["places"].update(b1=place(2, "Nearby"), e=place(6.03, "End"))  # day 3 is the longest
        p["places"]["t1"].update(lat=0.1, tags=["noisy"])
        path, new = self.save(p), os.path.join(self.folder, "new.json")
        small = "saves less than 5 min: probably not worth changing"
        code, out, _ = run(path, "--offline", "--write", new)
        self.assertEqual((code, os.path.exists(new)), (0, True))
        self.assertRegex(out, r"(?m)^1\. .*: Nearby \| Town 2$")
        self.assertIn(small, out)
        require(p, "avoid_tag", tag="noisy")  # now it also mends a FAIL
        self.assertNotIn(small, run(self.save(p), "--offline", "--write", new)[1])
        self.assertNotIn(small, run(self.save(plan()), "--offline", "--write", new)[1])

    def test_long_list_is_called_incomplete(self):
        path = self.save(ten_days())
        code, out, _ = run(path, "--offline")
        self.assertEqual(code, 0)
        self.assertRegex(out, r"^at least \d+ night arrangements fit")
        self.assertRegex(out, r"The plan's own towns are not among the best \d+\n")
        self.assertNotIn("cut short", out)
        with mock.patch.object(cn, "MAX_ARRANGEMENTS", 50):
            code, out, _ = run(self.save(ten_days(preferences={})), "--offline")
        self.assertEqual(code, 0)
        self.assertIn("the search was cut short after 50 arrangements", out)

    def test_one_day_has_no_near_misses(self):
        p = trip([[("s", "start"), ("t1", "airport")]])
        for limit in ("300", "280"):
            _, out, _ = run(self.save(p), "--offline", "--max-km", limit)
            self.assertNotIn("traveller decides", out)

    def test_bad_candidate_is_named(self):
        for key, value in (("cost", "120 NZD"), ("brand", ["IHG"]), ("check_in_until", "late")):
            p = plan()
            p["overnight_candidates"][0][key] = value
            code, _, err = run(self.save(p), "--offline")
            self.assertEqual((code, err.count("\n")), (3, 1))
            self.assertIn(f"candidate b1{' ' if key == 'check_in_until' else ': '}{key}", err)

    def test_candidates_that_are_no_list_are_refused(self):
        for value in (7, True, {"place": "b1"}):
            code, _, err = run(self.save({**plan(), "overnight_candidates": value}), "--offline")
            self.assertEqual((code, err), (
                3, f"overnight_candidates: expected a list, got {value!r}\n"))

    def test_place_without_a_name_goes_by_its_id(self):
        p = plan(max_km=300)
        p["places"]["t1"]["name"] = None
        code, out, _ = run(self.save(p), "--offline")
        self.assertEqual(code, 0)
        self.assertRegex(out, r"(?m)^1\. .*: t1 \| Town 2$")

    def test_value_no_script_can_use_is_one_line(self):
        p = plan()
        require(p, "must_stay", place=[])
        code, _, err = run(self.save(p), "--offline")
        self.assertEqual((code, err.count("\n")), (3, 1))
        self.assertIn("INVALID PLAN: TypeError: ", err)

    def test_path_that_cannot_be_written(self):
        new = os.path.join(self.folder, "none", "new.json")
        code, _, err = run(self.save(plan()), "--offline", "--write", new)
        self.assertEqual((code, err.count("\n")), (3, 1))
        self.assertIn("cannot write", err)

    def test_written_brand_nights_pass_the_gate(self):
        path, out = self.save(plan()), os.path.join(self.folder, "new.json")
        code, text, _ = run(path, "--offline", "--write", out)
        self.assertEqual(code, 0)
        self.assertIn("--allow-new-unknowns", text)
        today = date(2026, 11, 1)
        accepted, reasons, _ = vt.compare(vt.evaluate(path, today), vt.evaluate(out, today),
                                          allow_new_unknowns=True)
        self.assertTrue(accepted, reasons)

    def test_checker_failures_are_shown(self):
        p = plan(max_km=1000)
        p["days"][2]["stops"][-1]["be_by"] = "08:30"
        code, out, _ = run(self.save(p), "--offline")
        self.assertEqual(code, 0)
        self.assertIn("the checker finds 1 FAIL, first: D3 End: arrives", out)

    def test_no_daily_limit_is_refused(self):
        p = plan()
        p["hard_constraints"][0].update(type="manual", params={})
        code, out, err = run(self.save(p), "--offline")
        self.assertEqual((code, out), (3, ""))
        self.assertIn("no daily limit recorded", err)
        self.assertEqual(run(self.save(p), "--offline", "--max-km", "350")[0], 0)

    def test_pick_must_be_on_the_list(self):
        path, out = self.save(plan()), os.path.join(self.folder, "new.json")
        for pick in ("0", "-1", "99"):
            code, _, err = run(path, "--offline", "--write", out, "--pick", pick)
            self.assertEqual(code, 3)
            self.assertRegex(err, "choose 1 to [1-5]")
            self.assertFalse(os.path.exists(out))

    def test_near_miss_names_the_day_and_limit(self):
        p = plan(max_km=300)
        p["places"]["v3"]["lat"] = 0.2  # day 3 takes longest, but day 1 is the one over 300 km
        code, out, _ = run(self.save(p), "--offline")
        self.assertIn("Near misses: more brand nights", out)
        self.assertIn("day 1: 318 km against 300 km (allowed by --max-km 319)", out)

    def test_near_misses_without_a_brand(self):
        p = plan(max_km=270)
        del p["preferences"]
        code, out, _ = run(self.save(p), "--offline")
        self.assertEqual(code, 1)
        self.assertIn("The plan's own nights don't fit: D1 289 km against 270 km", out)
        self.assertIn("Slightly over a limit (traveller decides)", out)
        self.assertNotIn("more brand nights", out)

    def test_after_place_that_is_gone_is_one_line(self):
        p = plan()
        p["overnight_candidates"][0]["after"] = "b2"
        code, _, err = run(self.save(p), "--offline")
        self.assertEqual((code, err.count("\n")), (3, 1))
        self.assertIn("candidate b1: 'after' place b2 is not on the route", err)

    def table_reply(self, p, cut_off=()):
        """A router that knows the straight-line distances, but no road to some places."""
        def reply(request, timeout):
            spots = [spot.split(",") for spot in
                     request.full_url.split("/")[-1].split("?")[0].split(";")]
            gone = {str(p["places"][pid]["lon"]) for pid in cut_off}
            rows = [[None if (a[0] in gone) != (b[0] in gone)
                     else abs(float(a[0]) - float(b[0])) * 144550 for b in spots] for a in spots]
            return io.BytesIO(json.dumps({"code": "Ok", "distances": rows, "durations": [
                [None if m is None else m / 22 for m in row] for row in rows]}).encode())
        return reply

    def test_town_without_a_road_is_never_chosen(self):
        p = plan()
        for limits in ((), ("--max-km", "5000")):
            code, out, _ = run(self.save(p), *limits, router=self.table_reply(p, cut_off=["b1"]))
            self.assertEqual(code, 0)
            self.assertIn("no road route between Town 1 and Brand 1", out)
            self.assertRegex(out, r"(?m)^1\. .*: Town 1 \| Brand 2$")
            self.assertNotRegex(out, r"(?m)^\d\. .*Brand 1")
        new = os.path.join(self.folder, "new.json")  # or the plan's own town is the one
        code, _, err = run(self.save(p), "--write", new,
                           router=self.table_reply(p, cut_off=["t1"]))
        self.assertEqual((code, err, os.path.exists(new)), (0, "", True))

    def test_router_refusal_is_explained(self):
        body = io.BytesIO(b'{"message":"Too many table coordinates","code":"TooBig"}')
        refused = rl.urllib.error.HTTPError("url", 400, "Bad Request", {}, body)
        code, _, err = run(self.save(plan()), router=mock.Mock(side_effect=refused))
        self.assertEqual((code, err.count("\n")), (3, 1))
        self.assertIn("Too many table coordinates (9 places). Use --offline", err)


class BruteForce(unittest.TestCase):
    """The day-by-day search against every combination, measured on the plans it would write."""

    def random_plan(self, rng):
        spots = {f"p{i}": place(rng.uniform(0, 8), f"P{i}") for i in range(9)}
        nights = rng.randint(1, 3)
        days, here = [], "p0"
        for n in range(nights + 1):
            stops = [(here, "start")]
            stops += [(rng.choice(list(spots)), rng.choice(["visit", "fuel", "pass"]))
                      for _ in range(rng.randint(0, 2))]
            here = rng.choice(list(spots))
            days.append([*stops, (here, "overnight" if n < nights else "airport")])
        p = trip(days, places=spots)
        on_route = sorted({pid for day in days for pid, _ in day})
        p["overnight_candidates"] = [
            {"place": rng.choice(list(spots)), "after": rng.choice(on_route),
             "brand": rng.choice(["IHG", None])} for _ in range(rng.randint(1, 4))]
        for day in p["days"][:-1]:
            day["stops"][-1]["refuel"] = rng.random() < 0.3
            if rng.random() < 0.2:
                day["stay"]["status"] = "booked"
        if rng.random() < 0.3:
            require(p, "no_visits_on", date=rng.choice(p["days"])["date"])
        if rng.random() < 0.3:
            require(p, "must_stay", place=rng.choice(p["days"][:-1])["stay"]["place"])
        return p

    def score(self, found, nights):
        """(longest day in km, rank, towns) by the written plan, or None if it breaks a rule."""
        p, new = found.plan, cn.build_plan(found.plan, found.line, nights)[0]
        km = [sum(found.table[a, b][0] for a, b in zip(places_of(day), places_of(day)[1:]))
              for day in new["days"]]
        for old, day in zip(p["days"], new["days"]):
            if (old.get("stay") or {}).get("status") == "booked" and day["stay"] != old["stay"]:
                return None
            quiet = [c for c in p["hard_constraints"] if c["params"].get("date") == day["date"]]
            if quiet and any(stop["kind"] == "visit" for stop in day["stops"]):
                return None
        stays = [day["stay"] for day in new["days"][:-1]]
        wanted = {c["params"]["place"] for c in p["hard_constraints"] if c["type"] == "must_stay"}
        if wanted - {stay["place"] for stay in stays}:
            return None
        brand = [stay.get("brand") == "IHG" for stay in stays]
        rank = (-sum(brand), 0, max(0, km[-1] / 80 * 60 - 90), max(km) / 80 * 60,
                sum(km) / 80 * 60)
        return max(km), tuple(round(x, 3) for x in rank), tuple(
            (stay["place"], b) for stay, b in zip(stays, brand))

    def test_same_options_as_trying_everything(self):
        rng, compared, near = random.Random(7), 0, 0
        for _ in range(400):
            p, limit = self.random_plan(rng), rng.uniform(300, 900)
            found = choose(p, (limit, None))
            best, close = {}, {}
            for nights in itertools.combinations(found.towns, len(found.now)):
                if any(p["days"][n]["stay"]["status"] == "booked" and i != found.now[n]
                       for n, i in enumerate(nights)):
                    continue
                scored = self.score(found, nights)
                if scored and scored[0] <= limit * 1.1:
                    longest, rank, names = scored
                    group, value = (best, rank) if longest <= limit else (
                        close, (rank[0], round(longest / limit - 1, 4)))
                    group[names] = min(group.get(names, value), value)
            every = {}
            self.assertTrue(found.search(every, 0))
            self.assertEqual(every.keys(), best.keys())
            for names, (rank, _) in every.items():
                for mine, other in zip(rank, best[names]):
                    self.assertAlmostEqual(mine, other, places=2)
            self.assertEqual({found.towns_of(option.nights) for option in found.options},
                             set(sorted(every, key=every.get)[:cn.TOP]))
            self.assertEqual(found.count, len(best) if found.all_seen else sum(
                rank[0] <= -found.options[-1].brand_nights for rank in best.values()))
            most = min(best.values(), default=(1,))[0]
            self.assertEqual([(-o.brand_nights, round(o.over, 4)) for o in found.near],
                             sorted(value for value in close.values() if value[0] < most)[:3])
            compared, near = compared + len(best), near + len(found.near)
        self.assertGreater(compared, 200)
        self.assertGreater(near, 20)

    def test_two_weeks_with_many_towns(self):
        spots = {f"t{i}": place(i * 0.8 + i % 2 * 0.1, f"T{i}") for i in range(29)}
        p = trip([[(f"t{i}", "start"), (f"t{i + 2}", "overnight")] for i in range(0, 28, 2)],
                 places=spots, overnight_candidates=[{"place": f"t{i}", "after": f"t{i - 1}"}
                                                     for i in range(1, 28, 2)])
        found = choose(p, (335, None))  # 20 million combinations, one at a time
        self.assertGreater(found.count, 1000)
        self.assertTrue(found.current)


if __name__ == "__main__":
    unittest.main()
