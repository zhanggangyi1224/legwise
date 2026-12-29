#!/usr/bin/env python3
"""Defect-injection tests: each mutation of a clean plan must produce its finding."""
import copy
import contextlib
import io
import json
import os
import re
import sys
import tempfile
import unittest
from datetime import date
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import verify_trip as vt  # noqa: E402

TODAY = date(2026, 11, 4)


def clean_plan():
    source = "test fixture"
    return {
        "vehicle": {"range_km": 350},
        "places": {
            "a": {"name": "A", "tz": "Australia/Adelaide", "lat": -34.93, "lon": 138.60},
            "b": {"name": "B", "tz": "Australia/Adelaide", "lat": -33.75, "lon": 138.10},
            "c": {"name": "C", "tz": "Australia/Perth", "lat": -33.60, "lon": 136.50},
        },
        "hard_constraints": [
            {"id": "c1", "nl": "max 200 km", "type": "max_daily_km", "params": {"km": 200}},
            {"id": "c2", "nl": "visit B", "type": "must_visit", "params": {"place": "b"}},
        ],
        "facts": [{"id": "f1", "claim": "x", "status": "verified", "source": source,
                   "checked": "2026-11-01"}],
        "days": [
            {"date": "2026-11-10", "depart": "08:00",
             "stops": [
                 {"place": "a", "kind": "start"},
                 {"place": "b", "kind": "overnight", "refuel": True, "hours": "always",
                  "leg": {"km": 150, "drive_min": 110, "source": source}}],
             "stay": {"name": "Seaview Motel", "place": "b", "status": "booked",
                      "check_in_until": "21:00", "cost": 100}},
            {"date": "2026-11-11", "depart": "08:00",
             "stops": [
                 {"place": "b", "kind": "start"},
                 {"place": "c", "kind": "airport", "be_by": "10:00",
                  "leg": {"km": 160, "drive_min": 115, "source": source}}]},
        ],
    }


def run(plan):
    return vt.Checker(plan, TODAY).run()


def has(result, level, check):
    return any(f["level"] == level and f["check"] == check for f in result["findings"])


def found(plan, check, today=TODAY):
    """The (level, where) of every finding of one check."""
    return [(f["level"], f["where"]) for f in vt.Checker(plan, today).run()["findings"]
            if f["check"] == check]


def gate(old, new, **options):
    return vt.compare((old, run(old)), (new, run(new)), **options)


def trip(*minutes, **more):
    """A day for each number, with that much driving to B and back. They start at 07:00."""
    days = [{"date": f"2026-11-{day}", "depart": "07:00", "stops": [
        {"place": "a", "kind": "start"},
        *({"place": pid, "kind": "pass", "dwell_min": 120,
           "leg": {"km": total / 2, "drive_min": total / 2, "source": "x"}} for pid in "ba")
    ]} for day, total in enumerate(minutes, 10)]
    return dict(clean_plan(), days=days, **more)


class CleanPlan(unittest.TestCase):
    def test_clean_plan_passes(self):
        result = run(clean_plan())
        self.assertEqual(result["verdict"], "PASS", result["findings"])
        self.assertEqual({f["level"] for f in result["findings"]}, {vt.WARN})


class Injected(unittest.TestCase):
    def test_after_sunset(self):
        plan = clean_plan()
        plan["days"][0]["depart"] = "19:00"
        self.assertTrue(has(run(plan), vt.FAIL, "daylight"))

    def test_before_sunrise(self):
        plan = clean_plan()
        plan["days"][0]["depart"] = "04:00"
        self.assertTrue(has(run(plan), vt.FAIL, "daylight"))

    def test_night_ok_is_visible_not_silent(self):
        plan = clean_plan()
        plan["days"][0]["depart"] = "19:00"
        plan["days"][0]["stops"][1]["leg"]["night_ok"] = True
        self.assertTrue(has(run(plan), vt.FAIL, "daylight"))  # 110 min is no short lit drive
        plan["rules"] = {"night_ok_max_min": 120}
        result = run(plan)
        self.assertFalse(has(result, vt.FAIL, "daylight"))
        self.assertTrue(has(result, vt.WARN, "daylight"))

    def test_night_ferry(self):
        plan = clean_plan()
        plan["days"][0]["depart"] = "19:00"
        leg = plan["days"][0]["stops"][1]["leg"]
        leg.update(km=0, drive_min=210)
        self.assertEqual(found(plan, "daylight") + found(plan, "breaks"), [])  # nobody is driving
        self.assertIsNone(run(plan)["days"][0]["sunset_slack_min"])

    def test_night_drive_split_by_waypoints(self):
        def night(*minutes, first="20:00", ferry=None):
            plan = clean_plan()
            del plan["days"][1]
            plan["days"][0].update(depart=first, stops=[{"place": "a", "kind": "start"}] + [
                {"place": "b", "kind": "pass", "dwell_min": 5,
                 "leg": {"km": 0 if n == ferry else 50, "drive_min": n, "night_ok": True,
                         "source": "x"}}
                for n in minutes])
            return [(f["level"], f["message"]) for f in run(plan)["findings"]
                    if f["check"] == "daylight"]
        (level, message), = night(40, 40, 40)
        self.assertEqual(level, vt.FAIL)
        self.assertIn("up to 60 min in a row; this is 120 min)", message)
        self.assertEqual([level for level, _ in night(30, 30)], [vt.WARN] * 2)
        (level, message), = night(40, 90, 40, ferry=90)  # a ferry is no rest from the dark
        self.assertEqual((level, "this is 80 min)" in message), (vt.FAIL, True))
        # Dark until 06:07 and again after 19:22, with a day's drive in between.
        self.assertEqual([level for level, _ in night(40, 700, 40, first="05:30")], [vt.WARN] * 2)

    def test_fuel_gap(self):
        plan = clean_plan()
        plan["days"][0]["stops"][1]["refuel"] = False
        self.assertTrue(has(run(plan), vt.FAIL, "fuel"))

    def test_broken_continuity(self):
        plan = clean_plan()
        plan["days"][1]["stops"][0]["place"] = "a"
        self.assertTrue(has(run(plan), vt.FAIL, "continuity"))

    def test_date_gap(self):
        plan = clean_plan()
        plan["days"][1]["date"] = "2026-11-13"
        self.assertTrue(has(run(plan), vt.FAIL, "dates"))

    def test_missing_lodging(self):
        plan = clean_plan()
        del plan["days"][0]["stay"]
        self.assertTrue(has(run(plan), vt.FAIL, "lodging"))

    def test_late_check_in(self):
        plan = clean_plan()
        plan["days"][0]["stay"]["check_in_until"] = "09:00"
        self.assertTrue(has(run(plan), vt.FAIL, "check_in"))

    def test_closed_on_arrival(self):
        plan = clean_plan()
        stop = plan["days"][0]["stops"][1]
        stop.update(kind="visit", dwell_min=60, hours=["08:00", "10:00"])
        self.assertTrue(has(run(plan), vt.FAIL, "hours"))

    def test_time_zone_is_applied(self):
        # West across zones: 2.5 h of clock time comes back in November.
        result = run(clean_plan())
        self.assertEqual(result["days"][1]["stops"][1]["arrive"], "07:36")

    def test_constraint_violated(self):
        plan = clean_plan()
        plan["hard_constraints"][0]["params"]["km"] = 155
        self.assertTrue(has(run(plan), vt.FAIL, "constraint"))

    def test_claimed_km_disagreement(self):
        plan = clean_plan()
        plan["days"][0]["claimed_km"] = 500
        self.assertTrue(has(run(plan), vt.WARN, "claimed_km"))


class LegNumbers(unittest.TestCase):
    def leg(self, check, **numbers):
        plan = clean_plan()
        plan["days"][0]["stops"][1]["leg"].update(numbers)
        return [level for level, _ in found(plan, check)]

    def test_implausibly_slow_long_leg(self):
        self.assertEqual(self.leg("leg_speed", drive_min=330), [vt.WARN])
        plan = clean_plan()
        plan["days"][0]["stops"][1]["leg"]["drive_min"] = 330
        self.assertIn("150 km in 5h30 is 27 km/h: a slow road, or a map point off the main road",
                      [f["message"] for f in run(plan)["findings"]])

    def test_leg_from_another_place(self):
        self.assertEqual(self.leg("stale_leg", **{"from": "c"}), [vt.UNKNOWN])
        self.assertEqual(self.leg("stale_leg", **{"from": "a"}), [])
        self.assertEqual(self.leg("stale_leg", **{"from": "a", "to": "c"}), [vt.UNKNOWN])
        self.assertEqual(self.leg("stale_leg", **{"from": "a", "to": "b"}), [])

    def test_leg_shorter_than_the_straight_line(self):
        self.assertEqual(self.leg("stale_leg", km=80), [vt.UNKNOWN])
        self.assertEqual(self.leg("stale_leg", km=0), [])  # a ferry crossing

    def test_stale_leg_names_both_ways_out(self):
        for change in ({"from": "c"}, {"to": "c"}, {"km": 80}, {"drive_min": 60}):
            plan = clean_plan()
            plan["days"][0]["stops"][1]["leg"].update(change)
            message, = (f["message"] for f in run(plan)["findings"] if f["check"] == "stale_leg")
            self.assertIn("; correct it if it was entered by hand, else delete the leg", message)

    def test_impossible_speed(self):
        for minutes in (0, 3.6, 60):
            self.assertEqual(self.leg("stale_leg", drive_min=minutes), [vt.UNKNOWN], minutes)

    def test_short_hop_rounded_to_no_time_is_fine(self):
        plan = clean_plan()
        plan["days"][1]["stops"].insert(1, {"place": "b", "kind": "pass",
                                            "leg": {"km": 0.4, "drive_min": 0, "source": "x"}})
        self.assertEqual(found(plan, "stale_leg"), [])


class Legs(unittest.TestCase):
    """Other ways to travel than driving, ferries on the way, and what the router says."""

    def leg(self, **fields):
        plan = clean_plan()  # 150 km in 110 min on day 1, 160 km in 115 min on day 2
        plan["days"][0]["stops"][1]["leg"].update(fields)
        return plan

    def test_only_driving_counts(self):
        for mode in ("ferry", "walk", "ride"):
            plan = self.leg(mode=mode, drive_min=600)
            plan["days"][0]["depart"] = "19:00"
            result = run(plan)
            day = result["days"][0]
            self.assertEqual((day["km"], day["drive_min"], day["sunset_slack_min"]), (0, 0, None))
            self.assertEqual(day["stops"][1]["arrive"], "05:00")  # no drive buffer
            # It counts as sleep too, so there is no `rest` finding.
            self.assertEqual({f["check"] for f in result["findings"]},
                             {"check_in", "departure_day"}, mode)

    def test_zero_km_is_a_ferry_unless_the_leg_says_otherwise(self):
        for fields, mode in [({}, "ferry"), ({"drive_min": 0}, "drive"),
                             ({"ferry_min": 0}, "drive"), ({"mode": "walk"}, "walk"),
                             ({"km": None}, "drive")]:
            leg = {"km": 0, "drive_min": 12, **fields}
            self.assertEqual(vt.leg_mode(leg), mode, leg)
        self.assertEqual(vt.driven({"km": 90, "drive_min": 100, "ferry_min": 45}), (90, 55))
        self.assertEqual(vt.driven({"km": 90, "drive_min": 100, "mode": "ride"}), (0, 0))
        self.assertEqual(vt.driven({}), (0, 0))

    def test_ferry_inside_a_drive(self):
        plan = self.leg(km=100, drive_min=190, ferry_min=100)
        day = run(plan)["days"][0]
        self.assertEqual((day["km"], day["drive_min"]), (100, 90))
        self.assertEqual(day["stops"][1]["arrive"], "11:19")  # only the driving gets the buffer
        self.assertEqual(found(plan, "stale_leg") + found(plan, "leg_speed"), [])
        self.assertEqual(found(self.leg(km=100, drive_min=90), "stale_leg"),
                         [(vt.UNKNOWN, "D1 B")])  # too short for the straight line
        self.assertEqual(found(self.leg(km=100, drive_min=130, ferry_min=100), "stale_leg"),
                         [(vt.UNKNOWN, "D1 B")])  # 100 km in half an hour
        self.assertEqual(found(self.leg(km=1.2, drive_min=11, ferry_min=11), "stale_leg"), [])

    def test_ferry_minutes_are_a_break_after_the_drive(self):
        for ferry_min, expected in [(15, []), (14, [(vt.WARN, "D1 B")])]:
            plan = self.leg()
            plan["days"][0]["stops"][1:1] = [{"place": "a", "kind": "pass", "leg": {
                "km": 90, "drive_min": 70 + ferry_min, "ferry_min": ferry_min, "source": "x"}}]
            self.assertEqual(found(plan, "breaks"), expected, ferry_min)

    def test_one_reminder_about_ferries(self):
        plan = self.leg(drive_min=155, ferry_min=45, ferry="Sealink")
        plan["days"][1]["stops"][1]["leg"].update(drive_min=135, ferry_min=20)
        self.assertEqual(found(plan, "ferry"), [(vt.WARN, "trip")])
        message, = (f["message"] for f in run(plan)["findings"] if f["check"] == "ferry")
        self.assertIn("Sealink (D1, 45 min), a ferry (D2, 20 min): check sailing times", message)
        plan["facts"].append(dict(plan["facts"][0], id="f2", topic="ferry"))
        self.assertEqual(found(plan, "ferry"), [])
        self.assertEqual(found(self.leg(mode="ferry"), "ferry"), [])  # a leg of its own

    def test_one_reminder_about_the_roads(self):
        roads = ["1 (117 km)", "939 (21 km)", "95 (44 km)", "West 6th Avenue Freeway (9 km)",
                 "Tioga Road (9 km)"]
        def message(plan):
            return [f["message"] for f in run(plan)["findings"] if f["check"] == "roads"]
        self.assertEqual(found(self.leg(via=roads), "roads"), [(vt.WARN, "trip")])
        text, = message(self.leg(via=roads))
        self.assertTrue(text.endswith("gravel on West 6th Avenue Freeway, Tioga Road, 939, 95, 1"),
                        text)
        text, = message(self.leg(via=[f"B{n} (9 km)" for n in range(12)]))
        self.assertTrue(text.endswith("B11, B0, B1, B2, B3, B4, B5 and 4 more"), text)
        self.assertEqual(message(self.leg(via=[])), [])
        plan = self.leg(via=roads)
        plan["facts"][0]["topic"] = "roads"
        self.assertEqual(message(plan), [])

    def test_closed_road_fails_while_it_is_in_the_plan(self):
        plan = self.leg(closed="landslide, example.com")
        self.assertEqual(found(plan, "closed_road"), [(vt.FAIL, "D1 B")])
        self.assertEqual(run(plan)["verdict"], "FAIL")
        plan["days"][0]["stops"][1]["leg"] = {"closed": "landslide"}  # not measured yet
        self.assertEqual(found(plan, "closed_road"), [(vt.FAIL, "D1 B")])
        for mode, text in [("drive", "this road is closed: x"), ("walk", "this walk is closed: x"),
                           ("ferry", "this ferry isn't running: x"),
                           ("ride", "this ride isn't running: x")]:
            self.assertEqual([f["message"] for f in run(self.leg(mode=mode, closed="x"))["findings"]
                              if f["check"] == "closed_road"], [text])

    def test_map_point_away_from_the_road(self):
        self.assertEqual(found(self.leg(off_road_km=8.0), "off_road"), [(vt.WARN, "D1 B")])
        self.assertEqual(found(self.leg(off_road_km=0.9), "off_road"), [])

    def test_router_estimate_just_over_the_limit(self):
        def detail(limit, source="OSRM demo server, 2026-11-04"):
            plan = self.leg(source=source)
            plan["days"][1]["stops"][1]["leg"]["source"] = source
            plan["hard_constraints"] = [{"id": "d", "nl": "short days", "type":
                                         "max_daily_drive_min", "params": {"minutes": limit}}]
            constraint, = run(plan)["constraints"]
            self.assertEqual(constraint["status"], vt.FAIL)
            return constraint["detail"]
        self.assertIn("D1 110, D2 115; a router estimate, often 10-25% long", detail(100))
        self.assertNotIn("estimate", detail(92))  # 115 is exactly 25% over
        self.assertNotIn("estimate", detail(100, source="map"))

    def test_claimed_figures(self):
        def messages(via=("1 (100 km)", "939 (50 km)"), **claims):
            plan = self.leg(via=list(via))
            plan["days"][0].update(claims)
            return {f["check"]: f["message"] for f in run(plan)["findings"]
                    if f["check"].startswith("claimed")}
        lower = messages(claimed_km=200)["claimed_km"]
        self.assertIn("(25% apart) via 1, 939: the router may have taken another road", lower)
        self.assertIn("(25% apart): the router may", messages([], claimed_km=200)["claimed_km"])
        self.assertNotIn("another road", messages(claimed_km=100)["claimed_km"])
        self.assertIn("says 60 min, routed legs total 110 min (83% apart)",
                      messages(claimed_drive_min=60)["claimed_drive_min"])
        self.assertEqual(messages(claimed_km=150, claimed_drive_min=105), {})
        self.assertEqual(messages(claimed_drive_min=140), {})  # more time than needed is margin

    def test_coordinates_and_time_zone(self):
        for tz, lat, lon, expected in [
                ("Australia/Adelaide", 138.6 - 90, -34.93, [vt.UNKNOWN]),  # as if swapped
                ("Africa/Johannesburg", 18.42, -33.92, [vt.UNKNOWN]),
                ("Pacific/Auckland", -38.14, 176.25, []), ("Pacific/Apia", -13.83, -171.76, []),
                ("Asia/Shanghai", 39.47, 75.99, []), ("America/Nome", 64.5, -165.4, []),
                ("Europe/Madrid", 42.88, -8.54, []), ("Asia/Tokyo", None, None, [])]:
            plan = clean_plan()
            plan["places"]["x"] = {"name": "X", "tz": tz, "lat": lat, "lon": lon}
            self.assertEqual([level for level, _ in found(plan, "tz")], expected, tz)


class Clock(unittest.TestCase):
    """Limits belong to the plan day, also when the arrival is after midnight."""

    def stop(self, check, depart, drive_min=110, **fields):
        """Findings of one check at B, 121 minutes after departure, with night driving on."""
        plan = clean_plan()
        plan["rules"] = {"no_drive_after_sunset": False, "no_drive_before_sunrise": False,
                         "min_rest_min": 0}
        plan["days"][0]["depart"] = depart
        day = plan["days"][0]
        day["stops"][1]["leg"]["drive_min"] = drive_min
        (day["stay"] if "check_in_until" in fields else day["stops"][1]).update(fields)
        return [level for level, _ in found(plan, check)]

    def test_check_in(self):
        for depart, until, expected in [
                ("22:00", "23:00", [vt.FAIL]), ("22:00", "24:00", [vt.FAIL]),
                ("22:00", "00:00", [vt.FAIL]), ("22:00", "01:00", []), ("22:00", "always", []),
                ("16:00", "01:00", []), ("16:00", "24:00", []), ("16:00", "18:00", [vt.FAIL]),
                ("09:00", "01:00", []), ("00:30", "01:00", [vt.FAIL]),
                ("23:45", "22:00", [vt.FAIL]), ("24:00", "22:00", [vt.FAIL]),
                ("00:15", "22:00", [vt.FAIL]), ("00:15", "05:00", []), ("04:00", "22:00", [])]:
            with self.subTest(depart=depart, until=until):
                self.assertEqual(self.stop("check_in", depart, check_in_until=until), expected)

    def test_be_by(self):
        for depart, be_by, expected in [
                ("22:00", "23:30", [vt.FAIL]), ("22:00", "00:30", []),
                ("04:30", "05:30", [vt.FAIL]), ("03:00", "05:30", []),
                ("08:00", "05:30", [vt.FAIL]), ("05:45", "05:30", [vt.FAIL]),
                ("06:00", "05:59", [vt.FAIL]), ("08:00", "07:00", [vt.FAIL]),
                ("22:00", "07:00", [vt.FAIL])]:
            with self.subTest(depart=depart, be_by=be_by):
                self.assertEqual(self.stop("be_by", depart, be_by=be_by), expected)

    def test_late_from_a_full_minute(self):
        for check, limit in [("be_by", "be_by"), ("check_in", "check_in_until"),
                             ("hours", "last_entry")]:  # arrives 10:03:12
            for text, expected in [("10:03", []), ("10:02", [vt.FAIL])]:
                self.assertEqual(self.stop(check, "08:00", 112, **{limit: text}), expected, check)

    def test_hours(self):
        lunch = [["09:00", "12:30"], ["14:00", "18:00"]]
        for depart, hours, expected in [
                ("16:00", ["17:00", "02:00"], []), ("16:00", ["06:00", "24:00"], []),
                ("22:00", ["17:00", "02:00"], []), ("22:00", ["17:00", "23:00"], [vt.FAIL]),
                ("08:00", lunch, []), ("10:00", lunch, [vt.WARN]),  # waits until 14:00
                ("15:30", lunch, [vt.FAIL]), ("08:00", "closed", [vt.FAIL]),
                ("22:28", ["00:00", "23:59"], []), ("22:28", ["00:00", "24:00"], []),
                ("22:28", ["00:00", "00:00"], []), ("22:28", ["09:00", "17:00"], [vt.FAIL]),
                ("22:11", ["00:30", "02:00"], [vt.WARN]),  # waits 18 min
                ("21:09", ["05:00", "23:00"], [vt.FAIL])]:
            with self.subTest(depart=depart, hours=hours):
                self.assertEqual(self.stop("hours", depart, hours=hours, dwell_min=60), expected)
        self.assertEqual(self.stop("hours", "22:00", 410, hours=["05:00", "23:00"]), [])  # 05:31

    def test_last_entry(self):
        for entry, expected in [("10:00", [vt.FAIL]), ("10:05", [])]:  # arrives 10:01
            self.assertEqual(self.stop("hours", "08:00", hours=["09:00", "17:00"], dwell_min=20,
                                       last_entry=entry), expected)
        self.assertEqual(self.stop("hours", "22:00", hours=["17:00", "02:00"],
                                   last_entry="01:00"), [])

    def test_last_entry_before_the_opening(self):
        for depart, hours, entry in [
                ("15:54", ["18:00", "21:00"], "17:50"), ("15:54", ["18:00", "24:00"], "17:50"),
                ("10:08", [["09:00", "12:30"], ["14:00", "18:00"]], "11:30")]:
            with self.subTest(hours=hours):
                self.assertEqual(self.stop("hours", depart, hours=hours, dwell_min=30,
                                           last_entry=entry), [vt.WARN, vt.FAIL])

    def test_fixed_session_starts_on_time(self):
        plan = clean_plan()
        plan["days"][0]["stops"][1].update(be_by="17:45", hours=["18:00", "19:30"], dwell_min=90)
        self.assertEqual(run(plan)["days"][0]["stops"][1]["leave"], "19:30")

    def test_waiting_for_a_booked_session_is_no_warning(self):
        session = dict(hours=["10:30", "11:15"], dwell_min=45)  # arrives 10:01
        self.assertEqual(self.stop("hours", "08:00", be_by="10:15", **session), [])
        self.assertEqual(self.stop("hours", "08:00", **session), [vt.WARN])
        self.assertEqual(self.stop("hours", "07:00", be_by="10:15", **session), [vt.WARN])

    def test_change_of_clocks_on_the_way(self):
        # Adelaide skips 02:00-03:00 on 4 Oct 2026 and repeats it on 4 Apr 2027.
        for day, depart, arrive in [("2026-10-04", "01:00", "04:01"),
                                    ("2027-04-04", "01:30", "02:31")]:
            plan = clean_plan()
            plan["days"][0].update(date=day, depart=depart)
            self.assertEqual(run(plan)["days"][0]["stops"][1]["arrive"], arrive)

    def test_next_day_needs_rest(self):
        plan = clean_plan()
        plan["days"][0]["depart"] = "22:00"  # arrives 00:01
        for depart, expected in [("00:00", vt.FAIL), ("06:00", vt.WARN), ("08:30", None)]:
            plan["days"][1]["depart"] = depart
            self.assertEqual(found(plan, "rest"), [(expected, "D2")] if expected else [])

    def test_night_on_a_ferry_is_rest(self):
        plan = clean_plan()
        for depart, minutes, leave, expected in [
                ("21:00", 540, "08:30", []),  # arrives 06:00
                ("21:00", 540, "05:30", [(vt.FAIL, "D2")]),
                ("22:00", 180, "08:30", [(vt.WARN, "D2")])]:  # arrives 01:00
            plan["days"][0].update(depart=depart)
            plan["days"][0]["stops"][1]["leg"].update(km=0, drive_min=minutes)
            plan["days"][1]["depart"] = leave
            self.assertEqual(found(plan, "rest"), expected, (depart, minutes, leave))


class OpeningDates(unittest.TestCase):
    def visit(self, **fields):
        plan = clean_plan()
        plan["days"][0]["stops"][1].update(kind="visit", dwell_min=30, hours=["09:00", "17:00"],
                                           booking="none", **fields)  # Tue 10 Nov 2026
        return found(plan, "hours")

    def test_hours_checked_for_another_day(self):
        self.assertEqual(self.visit(hours_for="2026-11-10"), [])
        self.assertEqual(self.visit(hours_for="2026-11-09"), [(vt.UNKNOWN, "D1 B")])

    def test_undated_hours_give_one_warning(self):
        self.assertEqual(self.visit(), [(vt.WARN, "trip")])

    def test_closed_on(self):
        for closed in ("Tue", ["Mon", "tuesday"], ["2026-11-10"]):
            self.assertIn((vt.FAIL, "D1 B"), self.visit(closed_on=closed))
        self.assertNotIn((vt.FAIL, "D1 B"), self.visit(closed_on=["Mon", "2026-12-25"]))
        with self.assertRaises(vt.PlanError):
            self.visit(closed_on=["Mo"])


class Fuel(unittest.TestCase):
    def long_way(self, refuel_at=(), **stop):
        """Ten 100 km legs to and fro on day 1, usable range 280 km."""
        plan = clean_plan()
        plan["days"][0]["stops"][1:1] = [
            {"place": "b", "kind": "pass", "refuel": n in refuel_at, **stop,
             "leg": {"km": 100, "drive_min": 70, "source": "x"}} for n in range(10)]
        for place in plan["places"].values():
            place.update(lat=-34, lon=138)
        return [f for f in run(plan)["findings"] if f["check"] == "fuel"]

    def test_one_gap_is_one_failure(self):
        fuel = self.long_way()
        self.assertEqual([f["level"] for f in fuel], [vt.FAIL])
        self.assertEqual((fuel[0]["place"], fuel[0]["amount"]), ("b", 870))  # 1150 km - 280

    def test_refuel_that_matters_needs_pump_hours(self):
        stops = (1, 3, 5, 7, 9)
        self.assertEqual({f["level"] for f in self.long_way(stops)}, {vt.UNKNOWN})
        self.assertEqual(self.long_way(stops, hours="always"), [])
        self.assertEqual(len(self.long_way(range(10))), 0)  # the next one is always in range

    def two_pumps(self, **at_b):
        """150 km to a pump at B, 160 to one at C and 200 more, usable range 280 km."""
        plan = clean_plan()
        del plan["days"][0]["stops"][1]["hours"]
        plan["days"][0]["stops"][1].update(at_b)
        plan["days"][1]["stops"][1].update(refuel=True, kind="pass")
        plan["days"][1]["stops"].append({"place": "a", "kind": "overnight", "leg": {
            "km": 200, "drive_min": 140, "source": "x"}})
        return plan

    def test_pumps_without_hours_are_one_question(self):
        for at_b, names in [({}, "B, C;"), ({"hours": "always"}, ": C;"),
                            ({"kind": "visit", "dwell_min": 30, "hours": "always"}, "B, C;")]:
            fuel, = (f for f in run(self.two_pumps(**at_b))["findings"] if f["check"] == "fuel")
            self.assertEqual((fuel["level"], fuel["where"]), (vt.UNKNOWN, "trip"))
            self.assertIn(names, fuel["message"])

    def test_pump_that_is_shut_on_arrival(self):
        plan = self.two_pumps(refuel=False)
        plan["days"][0]["depart"] = "16:30"  # arrives 18:31
        plan["days"][1]["stops"][0].update(refuel=True, hours=["06:00", "18:00"])
        plan["days"][1]["stops"][1]["refuel"] = False
        plan["vehicle"]["range_km"] = 460
        self.assertEqual(found(plan, "fuel") + found(plan, "hours"), [])
        del plan["days"][1]["stops"][0]["hours"]
        message, = (f["message"] for f in run(plan)["findings"] if f["check"] == "fuel")
        self.assertTrue(message.endswith(
            ": B; record them in `hours` on that stop, or on a visit or meal add a fuel stop. If "
            "you arrive after the pump closes, put `refuel` and `hours` on the next day's first "
            "stop"), message)

    def test_gate_counts_the_pumps(self):
        one, two = self.two_pumps(hours="always"), self.two_pumps()
        self.assertTrue(gate(two, one)[0])
        self.assertIn("increases UNKNOWN fuel", gate(one, two, user_requested=True)[1][0])
        self.assertIn("increases UNKNOWN fuel", gate(one, two, user_requested=True,
                                                     allow_new_unknowns=True)[2][0])

    def test_fuel_left_in_the_morning(self):
        def fuel(left, **first_stop):
            plan = clean_plan()  # 160 km on day 2, range 350 km and usable range 280 km
            plan["days"][1]["fuel_left_km"] = left
            plan["days"][1]["stops"][0].update(first_stop)
            return [f["message"] for f in run(plan)["findings"] if f["check"] == "fuel"]
        self.assertEqual(fuel(None) + fuel(200), [])  # 200 km left with 20% held back is 160
        self.assertEqual(fuel(190), ["160 km without refuelling after the start of D2 (190 km "
                                     "left), usable range is 152 km: refuel before here"])
        self.assertEqual(fuel(0, refuel=True, hours="always"), [])
        self.assertEqual(fuel(9999), [])

    def test_assumed_full_tank_is_said(self):
        first, second = self.long_way((5,), hours="always")
        self.assertIn("after the start (a full tank is assumed), usable", first["message"])
        self.assertNotIn("assumed", second["message"])

    def electric(self, km, after, **charger):
        """km to a charger on the way and after km to a hotel that charges. Range 400 km."""
        plan = clean_plan()
        plan["vehicle"] = {"range_km": 400, "charge_to_pct": 80}
        plan["days"][0]["stops"][1:] = [
            {"place": "b", "kind": "fuel", "refuel": True, "hours": "always", "dwell_min": 30,
             "leg": {"km": km, "drive_min": km, "source": "x"}, **charger},
            {"place": "a", "kind": "overnight", "refuel": True, "hours": "always",
             "leg": {"km": after, "drive_min": after, "source": "x"}}]
        return plan

    def test_electric_car_leaves_a_charger_on_the_way_with_less(self):
        def fuel(km, after, next_day=160, charge=80, in_the_morning=False):
            plan = self.electric(km, after)
            plan["vehicle"]["charge_to_pct"] = charge
            plan["days"][0]["stops"][2]["refuel"] = not in_the_morning
            plan["days"][1]["stops"][0].update(refuel=in_the_morning, hours="always")
            plan["days"][1]["stops"][1]["leg"]["km"] = next_day
            return [(f["level"], f["message"]) for f in run(plan)["findings"]
                    if f["check"] == "fuel"]
        self.assertEqual(fuel(150, 256), [])  # 80% of 400 km, with 20% of that held back
        self.assertEqual(fuel(150, 318), [(vt.FAIL, "318 km without charging after B, usable "
                                           "range is 256 km: charge before here")])
        self.assertEqual(fuel(330, 100), [(vt.FAIL, "330 km without charging after the start (a "
                                           "full battery is assumed), usable range is 320 km: "
                                           "charge before here")])
        self.assertEqual(fuel(150, 318, charge=100), [])
        for in_the_morning in (False, True):  # full after a night at the charger
            self.assertEqual(fuel(150, 200, 320, in_the_morning=in_the_morning), [])
            self.assertEqual(len(fuel(150, 200, 321, in_the_morning=in_the_morning)), 1)
        self.assertEqual(fuel(20, 300), [])  # a battery that holds 95% isn't emptied to 80%

    def test_second_charge_starts_from_the_first(self):
        plan = self.electric(10, 300)
        plan["days"][0]["stops"].insert(1, {
            "place": "c", "kind": "fuel", "refuel": True, "hours": "always", "dwell_min": 30,
            "leg": {"km": 150, "drive_min": 150, "source": "x"}})
        self.assertEqual(found(plan, "fuel"), [(vt.FAIL, "D1 A")])

    def test_charge_after_a_drive_nobody_measured(self):
        for leg in ({"km": 250, "drive_min": 180, "source": "x"}, {}):
            plan = self.electric(0, 100, leg=leg)
            plan["days"][0]["stops"][2]["refuel"] = False
            plan["days"][1]["stops"][1]["leg"]["km"] = 190
            self.assertEqual(found(plan, "fuel", date(2026, 11, 11)), [(vt.FAIL, "D2 C")], leg)

    def test_charging_takes_time(self):
        plan = self.electric(150, 200, dwell_min=0)
        self.assertEqual([(f["level"], f["where"], f["message"]) for f in run(plan)["findings"]
                          if f["check"] == "fuel"],
                         [(vt.UNKNOWN, "trip", "charging time not recorded: B")])
        self.assertEqual(found(plan, "fuel", date(2026, 11, 11)), [])  # that day is done
        del plan["vehicle"]["charge_to_pct"]
        self.assertEqual(found(plan, "fuel"), [])

    def test_gate_sees_each_new_charger_without_a_time(self):
        old = self.electric(150, 200)
        del old["days"][0]["stops"][2]["hours"]
        self.assertEqual(found(old, "fuel"), [(vt.UNKNOWN, "trip")])  # the hotel's hours
        new = self.electric(150, 150, dwell_min=None)
        text = "introduces UNKNOWN fuel at trip: charging time not recorded: B"
        self.assertEqual(gate(old, new)[:2], (False, [text]))
        self.assertIn(f"{text} (allowed; research this next)",
                      gate(old, new, allow_new_unknowns=True)[1])
        more = copy.deepcopy(new)
        more["days"][0]["stops"].insert(1, dict(new["days"][0]["stops"][1], place="c"))
        self.assertIn("increases UNKNOWN fuel at trip by 1: charging time not recorded: C, B",
                      gate(new, more)[1])

    def test_lunch_while_charging(self):
        def open_items(**charger):
            plan = self.electric(160, 170, **charger)
            return [check for check in ("fuel", "hours", "meal") if found(plan, check)]
        self.assertEqual(open_items(), ["meal"])
        self.assertEqual(open_items(kind="meal"), ["fuel"])  # those are the kitchen's hours
        self.assertEqual(open_items(meal=True), [])

    def test_run_without_a_break_is_one_warning(self):
        plan = clean_plan()
        leg = {"km": 100, "drive_min": 70, "source": "x"}
        plan["days"][0]["stops"][1:1] = [{"place": "a", "kind": "pass", "leg": leg}] * 4
        self.assertEqual(len(found(plan, "breaks")), 1)

    def test_ferry_is_a_break_from_driving(self):
        for crossing, expected in [(210, []), (15, []), (14, [(vt.WARN, "D1 B")])]:
            plan = clean_plan()
            plan["days"][0]["stops"][1:] = [
                {"place": pid, "kind": kind, "leg": {"km": km, "drive_min": minutes, "source": "x"}}
                for pid, kind, km, minutes in [("a", "pass", 90, 70), ("b", "pass", 0, crossing),
                                               ("b", "overnight", 80, 67)]]
            self.assertEqual(found(plan, "breaks"), expected, crossing)


class LongDays(unittest.TestCase):
    def said(self, check, plan, today=TODAY):
        return [f["message"] for f in vt.Checker(plan, today).run()["findings"]
                if f["check"] == check]

    def test_long_days_are_one_warning(self):
        plan = trip(480, 488, 494)
        warning, = (f for f in run(plan)["findings"] if f["check"] == "long_day")
        self.assertEqual((warning["level"], warning["where"], warning["amount"]),
                         (vt.WARN, "trip", 22))
        self.assertEqual(warning["message"], "D2 8h08, D3 8h14 of driving, more than 8h00")
        self.assertEqual(self.said("long_day", plan, date(2026, 11, 12)),
                         ["D3 8h14 of driving, more than 8h00"])

    def test_single_driver(self):
        plan = trip(420, 421, preferences={"drivers": 1})
        self.assertEqual(self.said("long_day", plan),
                         ["D2 7h01 of driving, more than 7h00; one person drives it all"])
        self.assertEqual(run(plan)["rules_changed"], [])  # the plan changed none
        for more in ({"preferences": {"drivers": 2}}, {"rules": {"long_day_drive_min": 480}}):
            self.assertEqual(self.said("long_day", {**plan, **more}), [], more)
        self.assertEqual(run({**plan, **more})["rules_changed"], [  # from what it is for them
            {"rule": "long_day_drive_min", "default": 420, "value": 480}])
        plan = trip(421, vehicle={"range_km": 350, "drivers": 1})  # where older plans have it
        self.assertEqual(len(self.said("long_day", plan)), 1)
        self.assertEqual(self.said("long_day", {**plan, "preferences": {"drivers": 2}}), [])

    def test_accepted_hours_are_no_warning(self):
        limit = {"id": "h", "nl": "9 h a day is fine", "type": "max_daily_drive_min",
                 "params": {"minutes": 540}}
        old = trip(500)
        self.assertEqual(len(self.said("long_day", old)), 1)
        limits = [*old["hard_constraints"], limit]
        accepted = trip(500, hard_constraints=limits)
        self.assertEqual(self.said("long_day", accepted), [])
        self.assertEqual(gate(old, accepted)[:2], (False, [  # only on the traveller's word
            "nothing measurably improved", "no longer checked: everywhere (long_day)"]))
        self.assertTrue(gate(old, accepted, user_requested=True)[0])
        self.assertTrue(gate(old, trip(490, hard_constraints=limits))[0])

    def test_day_without_lunch(self):
        def lunch(minutes=300, depart="07:00", **stop):
            plan = trip(299, minutes)
            plan["days"][1]["depart"] = depart
            plan["days"][1]["stops"][1].update(stop)
            self.assertEqual(found(plan, "fields"), [])
            return self.said("meal", plan)
        missing = ["5 h or more of driving and no lunch stop on D2"]
        self.assertEqual(lunch(), missing)
        self.assertEqual(lunch(dwell_min=91), missing)
        self.assertEqual(lunch(dwell_min=90), [])  # there at 14:00
        self.assertEqual(lunch(depart="11:59"), missing)
        self.assertEqual(lunch(depart="12:00"), [])
        self.assertEqual(lunch(700, depart="11:00"), missing)  # arrives after midnight
        self.assertEqual(lunch(kind="meal") + lunch(meal=True) + lunch(meal="café"), [])
        self.assertEqual(lunch(400, kind="meal", dwell_min=20), [])  # there from 10:40 to 11:00
        self.assertEqual(lunch(400, kind="meal", dwell_min=19), missing)  # breakfast
        self.assertEqual(lunch(700, "09:35", kind="meal"), [])  # there from 16:00
        self.assertEqual(lunch(700, "09:36", kind="meal"), missing)  # dinner
        self.assertEqual(lunch(depart=None), [])
        plan = trip(300, 310, 320)
        self.assertEqual(self.said("meal", plan, date(2026, 11, 11)), [
            "5 h or more of driving and no lunch stop on D2, D3"])
        plan["days"][1]["stops"][2]["place"] = "c"  # 14:41 in A is 12:11 there
        self.assertEqual(self.said("meal", plan), [
            "5 h or more of driving and no lunch stop on D1, D3"])
        plan = trip(300)
        plan["days"][0]["depart"] = "11:30"
        plan["days"][0]["stops"][0]["place"] = "c"  # 11:30 there is 14:00 in A
        self.assertEqual(len(self.said("meal", plan)), 1)


class Daylight(unittest.TestCase):
    def drive(self, day, depart, tz, a, b, **leg):
        plan = clean_plan()
        for pid, (lat, lon) in (("a", a), ("b", b)):
            plan["places"][pid].update(tz=tz, lat=lat, lon=lon)
        plan["days"] = plan["days"][:1]
        plan["days"][0].update(date=day, depart=depart)
        plan["days"][0]["stops"][1]["leg"].update({"km": 40, "drive_min": 40, **leg})
        return found(plan, "daylight")

    def test_buffer_before_sunset(self):
        plan = clean_plan()  # the sun sets at B at 19:52
        for depart, expected in [("17:15", []), ("17:25", [(vt.FAIL, "D1 B")])]:
            plan["days"][0]["depart"] = depart  # arrives 121 min later: 19:16 and 19:26
            self.assertEqual(found(plan, "daylight"), expected, depart)

    def test_clock_a_day_ahead_of_the_longitude(self):
        apia = ("Pacific/Apia", (-13.83, -171.76), (-14.0, -171.4))
        self.assertEqual(self.drive("2026-07-10", "10:00", *apia), [])
        self.assertEqual(self.drive("2026-07-10", "22:00", *apia), [(vt.FAIL, "D1 B")])

    def test_midnight_sun_and_polar_night(self):
        north = ("Europe/Oslo", (69.65, 18.96), (69.97, 23.27))
        self.assertEqual(self.drive("2026-06-20", "22:00", *north), [])
        self.assertEqual(self.drive("2026-12-20", "18:00", *north), [(vt.FAIL, "D1 B")])
        self.assertEqual(self.drive("2026-12-20", "18:00", *north, night_ok=True),
                         [(vt.WARN, "D1 B")])

    def test_sunrise_counts_where_the_drive_starts(self):
        denver, kansas_city = (39.74, -104.99), (39.10, -94.58)
        east = self.drive("2026-01-15", "07:10", "America/Denver", denver, kansas_city)
        west = self.drive("2026-01-15", "06:50", "America/Denver", kansas_city, denver)
        self.assertEqual((east, west), ([(vt.FAIL, "D1 B")], []))

    def test_no_coordinates_is_one_question(self):
        plan = clean_plan()
        del plan["places"]["b"]["lat"]
        self.assertEqual(found(plan, "daylight"), [(vt.UNKNOWN, "D1 B")])


class NoVacuousPass(unittest.TestCase):
    """Missing data must never read as PASS."""

    def assert_unknown(self, plan, check):
        result = run(plan)
        self.assertNotEqual(result["verdict"], "PASS")
        self.assertTrue(has(result, vt.UNKNOWN, check), result["findings"])

    def test_no_constraints(self):
        plan = clean_plan()
        plan["hard_constraints"] = []
        self.assert_unknown(plan, "constraints")

    def test_no_facts(self):
        for facts in ([], None):
            self.assert_unknown(dict(clean_plan(), facts=facts), "fact")

    def test_leg_without_numbers(self):
        plan = clean_plan()
        plan["days"][0]["stops"][1]["leg"] = {}
        self.assert_unknown(plan, "leg")

    def test_leg_without_source(self):
        plan = clean_plan()
        del plan["days"][0]["stops"][1]["leg"]["source"]
        self.assert_unknown(plan, "grounding")

    def test_gaps_that_leave_a_question(self):
        def first_day(plan):
            return plan["days"][0]
        for change, level, check in [
                (lambda p: first_day(p).pop("depart"), vt.UNKNOWN, "timing"),
                (lambda p: first_day(p)["stops"][1].update(leg={}), vt.UNKNOWN, "fuel"),
                (lambda p: first_day(p)["stay"].update(place="a"), vt.FAIL, "lodging"),
                (lambda p: first_day(p)["stay"].update(status="held"), vt.UNKNOWN, "grounding"),
                (lambda p: first_day(p)["stay"].update(status=None, source="x"), vt.UNKNOWN,
                 "booking"),
                (lambda p: first_day(p)["stay"].update(date="10 Nov"), vt.UNKNOWN, "booking"),
                (lambda p: p["facts"][0].update(checked="2026-10-04"), vt.WARN, "fact")]:
            plan = clean_plan()
            change(plan)
            with self.subTest(check=check):
                self.assertTrue(has(run(plan), level, check))
        plan["facts"][0]["checked"] = "2026-10-05"  # 30 days old
        self.assertFalse(has(run(plan), vt.WARN, "fact"))

    def test_no_vehicle_range(self):
        plan = clean_plan()
        plan["vehicle"] = {}
        self.assert_unknown(plan, "fuel")

    def test_unverified_fact(self):
        plan = clean_plan()
        plan["facts"][0]["status"] = "unverified"
        self.assert_unknown(plan, "fact")

    def test_visit_without_hours(self):
        plan = clean_plan()
        plan["days"][0]["stops"][1].update(kind="visit", hours=None)
        self.assert_unknown(plan, "hours")

    def test_check_in_unknown(self):
        plan = clean_plan()
        del plan["days"][0]["stay"]["check_in_until"]
        self.assert_unknown(plan, "check_in")

    def test_manual_constraint_needs_confirmation(self):
        plan = clean_plan()
        plan["hard_constraints"].append({"id": "m", "nl": "y", "type": "manual"})
        self.assert_unknown(plan, "constraint")
        plan["hard_constraints"][-1]["confirmed"] = "yes"
        self.assertEqual(run(plan)["constraints"][-1]["status"], "PASS")

    def test_unsupported_type_fails(self):
        plan = clean_plan()
        plan["hard_constraints"].append({"id": "t", "nl": "y", "type": "max_dialy_km"})
        self.assertTrue(has(run(plan), vt.FAIL, "constraint"))

    def test_budget_with_missing_cost(self):
        plan = clean_plan()
        del plan["days"][0]["stay"]["cost"]
        plan["hard_constraints"].append(
            {"id": "b", "nl": "y", "type": "max_budget", "params": {"amount": 500}})
        self.assert_unknown(plan, "constraint")


class Preferences(unittest.TestCase):
    def constraint(self, plan, ctype, params):
        plan["hard_constraints"].append({"id": "p1", "nl": ctype, "type": ctype,
                                         "params": params})
        return next(c for c in run(plan)["constraints"] if c["id"] == "p1")

    def with_visit(self, tags):
        plan = clean_plan()
        if tags is not None:
            plan["places"]["b"]["tags"] = tags
        plan["days"][1]["stops"].insert(1, {"place": "b", "kind": "visit",
                                            "dwell_min": 30, "hours": "always"})
        return plan

    def test_avoid_tag_hit(self):
        c = self.constraint(self.with_visit(["boat"]), "avoid_tag", {"tag": "boat"})
        self.assertEqual(c["status"], vt.FAIL)

    def test_avoid_tag_clear(self):
        c = self.constraint(self.with_visit(["cave"]), "avoid_tag", {"tag": "beach"})
        self.assertEqual(c["status"], "PASS")

    def test_avoid_tag_untagged_is_unknown(self):
        c = self.constraint(self.with_visit(None), "avoid_tag", {"tag": "boat"})
        self.assertEqual(c["status"], vt.UNKNOWN)

    def test_no_ferries(self):
        for tag, fields, expected in [
                ("ferry", {"mode": "ferry"}, vt.FAIL), ("ferries", {"ferry_min": 45}, vt.FAIL),
                ("Boat", {"km": 0, "ferry_min": None}, vt.FAIL), ("boats", {}, "PASS"),
                ("ferry", {"ferry_min": None}, vt.UNKNOWN),
                ("ferry", {"mode": "walk", "ferry_min": None}, "PASS"),
                ("boat_tour", {"ferry_min": 45}, "PASS")]:
            plan = self.with_visit(["cave"])
            for day in plan["days"]:
                for stop in day["stops"][1:]:
                    stop["leg"] = {"km": 1, "drive_min": 2, "ferry_min": 0}
            plan["days"][0]["stops"][1]["leg"].update(fields)
            with self.subTest(tag=tag, **fields):
                self.assertEqual(self.constraint(plan, "avoid_tag", {"tag": tag})["status"],
                                 expected)

    def test_drives_that_are_not_measured_yet(self):
        plan = self.with_visit(["cave"])
        legs = [stop.setdefault("leg", {}) for day in plan["days"] for stop in day["stops"][1:]]
        legs[0].update(ferry_min=0)
        legs[2].update(km=None)
        def detail():
            c = self.constraint(copy.deepcopy(plan), "avoid_tag", {"tag": "ferry"})
            self.assertEqual(c["status"], vt.UNKNOWN)
            return c["detail"]
        self.assertEqual(detail(), "2 drive(s) are not measured yet")
        del legs[0]["ferry_min"]
        self.assertTrue(detail().startswith("1 drive(s) don't say if a ferry is part of them: run "
                                            "route_legs.py --force"))

    def test_nightly_cost_over(self):
        c = self.constraint(clean_plan(), "max_nightly_cost", {"amount": 90})
        self.assertEqual(c["status"], vt.FAIL)

    def test_nightly_cost_missing(self):
        plan = clean_plan()
        del plan["days"][0]["stay"]["cost"]
        c = self.constraint(plan, "max_nightly_cost", {"amount": 200})
        self.assertEqual(c["status"], vt.UNKNOWN)

    def test_missing_costs_are_named_in_words(self):
        for stay, expected in [(None, "no cost for D1"), ({"place": "b"}, "no cost for D1 B"),
                               ({"place": "b", "name": "Inn"}, "no cost for D1 Inn")]:
            for ctype in ("max_nightly_cost", "max_budget"):
                plan = clean_plan()
                plan["days"][0]["stay"] = stay
                c = self.constraint(plan, ctype, {"amount": 200})
                self.assertEqual((c["status"], c["detail"]), (vt.UNKNOWN, expected))
        plan = clean_plan()
        plan["bookings"] = [{"id": "k_car", "what": "Rental car", "status": "booked"},
                            {"id": "k_tour", "status": "booked"}]
        self.assertEqual(self.constraint(plan, "max_budget", {"amount": 200})["detail"],
                         "no cost for Rental car, k_tour")

    def test_no_visits_on(self):
        c = self.constraint(self.with_visit(["cave"]), "no_visits_on",
                            {"date": "2026-11-11"})
        self.assertEqual(c["status"], vt.FAIL)
        c = self.constraint(clean_plan(), "no_visits_on", {"date": "2026-11-11"})
        self.assertEqual(c["status"], "PASS")

    def test_brand_list(self):
        plan = clean_plan()
        plan["days"][0]["stay"]["brand"] = "Novotel"
        c = self.constraint(plan, "min_nights_brand",
                            {"brand": ["Novotel", "Mercure"], "nights": 1})
        self.assertEqual(c["status"], "PASS")


class Bookings(unittest.TestCase):
    def finding(self, item):
        plan = clean_plan()
        plan["bookings"] = [dict(id="k1", what="tour", **item)]
        return [f for f in run(plan)["findings"] if f["where"] == "k1"]

    def test_overdue_fails(self):
        self.assertEqual(self.finding({"book_by": "2026-11-01"})[0]["level"], vt.FAIL)

    def test_close_warns(self):
        self.assertEqual(self.finding({"book_by": "2026-11-08"})[0]["level"], vt.WARN)

    def test_far_is_quiet(self):
        self.assertEqual(self.finding({"book_by": "2026-12-30"}), [])

    def test_no_date_is_unknown(self):
        self.assertEqual(self.finding({})[0]["level"], vt.UNKNOWN)

    def test_booked_and_walk_up_are_quiet(self):
        self.assertEqual(self.finding({"status": "booked", "book_by": "2026-11-01"}), [])
        self.assertEqual(self.finding({"status": "walk_up"}), [])

    def test_pending_payment_warns(self):
        self.assertEqual(self.finding({"status": "pending"})[0]["level"], vt.WARN)


class EntryRulesAndBrand(unittest.TestCase):
    def with_visit(self, **stop):
        plan = clean_plan()
        plan["days"][1]["stops"].insert(1, {"place": "b", "kind": "visit", "dwell_min": 30,
                                            "hours": "always", **stop})
        return plan

    def levels(self, plan, check):
        return [f["level"] for f in run(plan)["findings"] if f["check"] == check]

    def test_unchecked_rule_is_unknown(self):
        self.assertEqual(self.levels(self.with_visit(), "booking_rule"), [vt.UNKNOWN])

    def test_required_but_not_listed_fails(self):
        self.assertEqual(self.levels(self.with_visit(booking="required"), "booking_rule"),
                         [vt.FAIL])

    def test_required_and_listed_passes(self):
        plan = self.with_visit(booking="required")
        plan["bookings"] = [{"id": "k", "what": "B entry", "place": "b", "status": "booked"}]
        self.assertEqual(self.levels(plan, "booking_rule"), [])

    def test_walk_up_is_fine(self):
        self.assertEqual(self.levels(self.with_visit(booking="walk_up"), "booking_rule"), [])

    def test_non_brand_night_needs_reason(self):
        plan = clean_plan()
        plan["preferences"] = {"hotel_brands": ["IHG"]}
        self.assertEqual(self.levels(plan, "brand"), [vt.UNKNOWN])
        plan["days"][0]["stay"]["brand_note"] = "no IHG within 30 km; checked trip_v2_ihg.json"
        self.assertEqual(self.levels(plan, "brand"), [])


class TestFindings(unittest.TestCase):
    """Problems a blind grader found in a test trip."""

    def findings(self, plan, check):
        return [f for f in run(plan)["findings"] if f["check"] == check]

    def test_long_drive_on_flight_day_warns(self):
        plan = clean_plan()  # day 2 drives 115 min to the airport
        self.assertEqual([f["level"] for f in self.findings(plan, "departure_day")], [vt.WARN])
        plan["rules"] = {"departure_day_max_drive_min": 150}
        self.assertEqual(self.findings(plan, "departure_day"), [])

    def test_no_flight_no_departure_check(self):
        plan = clean_plan()
        plan["days"][1]["stops"][1]["kind"] = "overnight"
        self.assertEqual(self.findings(plan, "departure_day"), [])

    def test_unnamed_stay_is_unknown(self):
        plan = clean_plan()
        plan["days"][0]["stay"]["name"] = "Motel or apartment (to choose)"
        self.assertEqual([f["level"] for f in self.findings(plan, "stay_name")], [vt.UNKNOWN])
        plan["days"][0]["stay"]["name"] = "Seaview Motel"
        self.assertEqual(self.findings(plan, "stay_name"), [])

    def test_stays_sharing_a_link_warn(self):
        plan = clean_plan()
        plan["days"].insert(1, json.loads(json.dumps(plan["days"][0])))
        plan["days"][1]["date"] = "2026-11-11"
        plan["days"][1]["stops"] = [{"place": "b", "kind": "start"},
                                    {"place": "b", "kind": "overnight"}]
        plan["days"][2]["date"] = "2026-11-12"
        for source, shared in [("https://example.com/brand-search", True), ("ihg.com", True),
                               ("the owner's email, 3 Nov", False)]:
            for n, day in enumerate(plan["days"][:2]):
                day["stay"].update(name=f"Hotel {n}", source=source)
            self.assertEqual("share one source link" in " ".join(
                f["message"] for f in self.findings(plan, "grounding")), shared, source)

    def test_early_visit_with_unknown_hours_is_called_out(self):
        plan = clean_plan()
        plan["days"][1]["stops"].insert(1, {"place": "b", "kind": "visit", "dwell_min": 30,
                                            "leg": {"km": 1, "drive_min": 2, "source": "x"}})
        message = " ".join(f["message"] for f in self.findings(plan, "hours"))
        self.assertIn("outside the usual 09:00–17:00", message)  # visit starts about 08:02


class Gate(unittest.TestCase):
    def late(self, depart="19:00"):
        plan = clean_plan()
        plan["days"][0]["depart"] = depart
        return plan

    def rejects(self, new, word, old=None, **options):
        accepted, reasons, _ = gate(old or clean_plan(), new, **options)
        self.assertFalse(accepted)
        self.assertIn(word, " ".join(reasons))

    def test_rejects_new_failure(self):
        self.rejects(self.late(), "daylight")
        self.rejects(self.late(), "daylight", user_requested=True)
        self.rejects(self.late(), "daylight", allow_new_unknowns=True)

    def test_rejects_no_improvement(self):
        self.rejects(clean_plan(), "nothing regressed, but nothing measurably improved")
        self.assertEqual(gate(clean_plan(), clean_plan(), user_requested=True),
                         (True, ["requested by the traveller, and nothing regressed"], []))

    def test_accepts_real_fix(self):
        self.assertTrue(gate(self.late(), clean_plan())[0])

    def test_growing_failure_is_rejected(self):
        self.rejects(self.late("22:00"), "increases FAIL daylight", old=self.late(),
                     user_requested=True)
        self.assertTrue(gate(self.late("22:00"), self.late())[0])  # less late is progress
        self.assertTrue(gate(self.late(), self.late("19:03"), user_requested=True)[0])

    def base_town(self, *departures):
        """Days that all end in B, after dark when they leave late."""
        plan = clean_plan()
        first, last = plan["days"]
        last["stops"][1].update(place="b", kind="pass", be_by=None, refuel=True, hours="always")
        plan["days"][1:1] = [dict(last, stay=first["stay"]) for _ in departures[2:]]
        for n, depart in enumerate(departures):
            plan["days"][n].update(date=f"2026-11-{10 + n}", depart=depart)
        return plan

    def test_growing_failure_is_not_paid_for_by_another_day(self):
        old = self.base_town("21:00", "19:00")
        # The first day gets better, stays the same, or is repaired.
        for depart in ("19:00", "21:00", "08:00"):
            new = self.base_town(depart, "20:00")
            for requested in (False, True):
                self.rejects(new, "increases FAIL daylight at D2 B by 60: arrives 22:06", old=old,
                             user_requested=requested)
        self.assertIn("reduces FAIL daylight at D2 B by 60",
                      gate(self.base_town("21:00", "20:00"), old)[1])
        self.assertIn("reduces FAIL daylight at D1 B by 120",
                      gate(old, self.base_town("19:00", "19:03"))[1])
        self.assertIn("reduces FAIL daylight at D1 B by 30",
                      gate(old, self.base_town("20:30", "18:30"))[1])
        # The same two failures a day later or earlier are no growth.
        new = copy.deepcopy(old)
        new["days"].insert(0, {"date": "2026-11-09", "depart": "10:00",
                               "stops": [{"place": "a", "kind": "start"}],
                               "stay": {"name": "Home", "place": "a", "status": "booked",
                                        "check_in_until": "always"}})
        self.assertEqual(gate(old, new, user_requested=True),
                         (True, ["requested by the traveller, and nothing regressed"], []))
        self.assertTrue(gate(new, old, dropped=["stay:a"])[0])

    def test_failure_is_compared_with_its_own_day(self):
        old = self.base_town("19:00", "21:00", "08:00")
        # Only the late arrival of day 1 is on day 3 now. Day 2 did not change.
        self.assertEqual(gate(old, self.base_town("08:00", "21:00", "18:57"), user_requested=True),
                         (True, ["requested by the traveller"],
                          ["FAIL moved: daylight at b from D1 to D3"]))
        self.rejects(self.base_town("08:00", "21:00", "20:00"),
                     "increases FAIL daylight at D3 B by", old=old, user_requested=True)
        # With another number of days, no day can be compared with itself.
        old = self.base_town("19:00", "21:00")
        self.assertTrue(gate(old, self.base_town("08:00", "08:00", "21:00"))[0])

    def test_a_few_minutes_later_on_every_day(self):
        old, new = (self.base_town(*[depart] * 3) for depart in ("19:00", "19:04"))
        self.assertTrue(gate(old, new, user_requested=True)[0])
        new["days"][2]["depart"] = "18:54"  # later in total
        self.assertNotIn("reduces FAIL daylight", " ".join(gate(old, new)[1]))

    def test_new_failure_is_named_with_its_own_day(self):
        old, new = clean_plan(), clean_plan()
        for plan in (old, new):
            plan["days"][1]["stops"][1].update(place="b", kind="pass", be_by=None)
            plan["days"][1]["depart"] = "19:00"
        new["days"][0]["depart"] = "19:00"
        self.rejects(new, "introduces FAIL daylight at D1 B", old=old)

    def test_new_unknown_needs_the_flag(self):
        new = clean_plan()
        del new["days"][0]["stay"]["check_in_until"]
        self.rejects(new, "check_in", old=self.late())
        accepted, reasons, _ = gate(self.late(), new, allow_new_unknowns=True)
        self.assertTrue(accepted)
        self.assertIn("check_in", " ".join(reasons))

    def test_dropping_a_requirement_needs_the_travellers_word(self):
        new = clean_plan()
        del new["hard_constraints"][1]
        self.rejects(new, "c2", user_requested=True)
        accepted, reasons, _ = gate(clean_plan(), new, dropped=["c2"])
        self.assertTrue(accepted)
        self.assertIn("removes requirement c2", " ".join(reasons))

    def test_moving_the_yardstick_is_not_a_fix(self):
        def rule(plan, **rules):
            plan["rules"] = rules

        def night_ok(plan):
            plan["days"][0]["stops"][1]["leg"]["night_ok"] = True
        cases = [
            ("no_drive_after_sunset", lambda p: rule(p, no_drive_after_sunset=False)),
            ("sunset_buffer_min", lambda p: rule(p, sunset_buffer_min=-600)),
            ("night_ok_max_min", lambda p: rule(p, night_ok_max_min=600)),
            ("unknown_hours_window", lambda p: rule(p, unknown_hours_window=["09:00", "22:00"])),
            ("night_ok:b", night_ok),
            ("long_day_drive_min", lambda p: rule(p, long_day_drive_min=480)),
            ("long_day_drive_min", lambda p: p["preferences"].update(drivers=2)),
            ("charge_to_pct", lambda p: p["vehicle"].update(charge_to_pct=90)),
            ("charge_to_pct", lambda p: p["vehicle"].pop("charge_to_pct")),
            ("range_km", lambda p: p["vehicle"].update(range_km=900)),
            ("range_km", lambda p: p["vehicle"].clear()),
            ("c1", lambda p: p["hard_constraints"][0]["params"].update(km=900)),
            ("c1", lambda p: p["hard_constraints"].pop(0)),
        ]
        old = self.late()
        old["hard_constraints"][0]["params"]["km"] = 155  # fails, so it was not "PASS before"
        old.update(vehicle={"range_km": 350, "charge_to_pct": 80}, preferences={"drivers": 1})
        for item, change in cases:
            new = copy.deepcopy(old)
            change(new)
            with self.subTest(item):
                self.rejects(new, f"--dropped {item}", old=old, user_requested=True)

    def test_requirement_that_can_no_longer_be_checked(self):
        new = clean_plan()  # "max 200 km" passed, and would now be a question
        new["days"][1]["stops"][1]["leg"] = {}
        self.rejects(new, "UNKNOWN constraint", allow_new_unknowns=True, user_requested=True)
        old = clean_plan()
        old["hard_constraints"].append({"id": "p", "nl": "no night drives",
                                        "type": "no_drive_after_dark"})
        for gap in (lambda p: p["days"][0].pop("depart"), lambda p: p["places"]["b"].pop("lat")):
            new = copy.deepcopy(old)
            gap(new)
            self.rejects(new, "UNKNOWN constraint at p: no night drives", old=old,
                         allow_new_unknowns=True, user_requested=True)

    def test_loosened_requirements(self):
        for before, after in [
                (("min_daily_km", {"km": 100}), ("min_daily_km", {"km": 50})),
                (("avoid_tag", {"tag": ["boat", "bus"]}), ("avoid_tag", {"tag": ["boat"]})),
                (("must_stay", {"place": "b"}), ("must_visit", {"place": "b"}))]:
            plans = clean_plan(), clean_plan()
            for plan, (ctype, params) in zip(plans, (before, after)):
                plan["hard_constraints"].append({"id": "x", "nl": "x", "type": ctype,
                                                 "params": params})
            self.rejects(plans[1], "--dropped x", old=plans[0], user_requested=True)

    def test_answered_question_does_not_pay_for_a_new_one(self):
        old, new = clean_plan(), clean_plan()
        old["facts"][0]["status"] = "unverified"
        self.assertTrue(gate(old, new)[0])
        self.rejects(new, "nothing measurably improved", old=old, allow_new_unknowns=True)

    def test_tightening_is_allowed(self):
        new = clean_plan()
        new["rules"] = {"sunset_buffer_min": 60, "max_continuous_drive_min": 118}
        new["hard_constraints"][0]["params"]["km"] = 180
        self.assertTrue(gate(clean_plan(), new, user_requested=True)[0])

    def test_bookings_are_fixed_points(self):
        old = clean_plan()
        old["bookings"] = [{"id": "k", "what": "Tour", "date": "2026-11-10", "status": "booked"}]
        for change in (lambda p: p["bookings"].clear(),
                       lambda p: p["bookings"][0].update(date="2026-11-11")):
            new = copy.deepcopy(old)
            change(new)
            self.rejects(new, "booking k", old=old, user_requested=True)
            self.assertTrue(gate(old, new, dropped=["k"])[0])
        placed = copy.deepcopy(old)
        placed["bookings"][0]["place"] = "b"
        self.assertTrue(gate(old, placed, user_requested=True)[0])
        for pid in (None, "c"):
            new = copy.deepcopy(placed)
            new["bookings"][0]["place"] = pid
            self.rejects(new, f"moves booking k b -> {pid}", old=placed, user_requested=True)
            self.assertTrue(gate(placed, new, dropped=["k"])[0])
        new["bookings"] = [dict(old["bookings"][0], status="cancelled")]
        accepted, _, worse = gate(old, new, user_requested=True)
        self.assertTrue(accepted)
        self.assertIn("now cancelled", " ".join(worse))

    def test_booked_stay_moved_with_the_trip(self):
        new = clean_plan()
        for day, moved in zip(new["days"], ("2026-11-11", "2026-11-12")):
            day["date"] = moved
        self.rejects(new, "booked stay Seaview Motel (2026-11-10)", user_requested=True)
        new = clean_plan()
        new["days"][0]["stay"].update(name="Other Motel", status="unbooked", source="x")
        self.rejects(new, "booked stay", user_requested=True)
        new = clean_plan()
        new["days"][0]["stay"]["name"] = "Seaview Motel, room 4"
        accepted, _, worse = gate(clean_plan(), new, user_requested=True)
        self.assertEqual((accepted, worse), (True, []))

    def test_held_room_given_up_is_said(self):
        old = clean_plan()
        old["days"][0]["stay"].update(status="held", source="x")
        text = "gives up the held room Seaview Motel (2026-11-10)"
        for change, given_up in [({"name": "Hillside Motel"}, True),
                                 ({"status": "unbooked"}, True), ({"place": "a"}, True),
                                 ({"status": "booked"}, False), ({"cost": 90}, False)]:
            new = copy.deepcopy(old)
            new["days"][0]["stay"].update(change)
            _, reasons, worse = gate(old, new, user_requested=True)
            with self.subTest(change):
                self.assertEqual(text in worse, given_up)
                self.assertEqual("nothing regressed" in " ".join(reasons), not given_up)

    def test_what_got_worse_is_said(self):
        new = clean_plan()
        new["days"][1]["stops"][1]["leg"]["drive_min"] = 160
        accepted, reasons, worse = gate(clean_plan(), new, user_requested=True)
        self.assertTrue(accepted)
        self.assertNotIn("nothing regressed", " ".join(reasons))
        for word in ("introduces WARN breaks", "longest driving day", "total driving"):
            self.assertIn(word, " ".join(worse))

    def test_renamed_or_moved_stop_is_not_new(self):
        old = clean_plan()
        del old["days"][0]["stay"]["check_in_until"]
        new = copy.deepcopy(old)
        new["places"]["b"]["name"] = "B, 12 Main Street"
        new["days"].insert(0, {"date": "2026-11-09", "depart": "10:00",
                               "stops": [{"place": "a", "kind": "start"}],
                               "stay": {"name": "Home", "place": "a", "status": "booked",
                                        "check_in_until": "always"}})
        accepted, _, worse = gate(old, new, user_requested=True)
        self.assertEqual((accepted, worse), (True, []))

    def test_another_hotel_does_not_inherit_the_old_question(self):
        old = clean_plan()
        old["days"][0]["stay"].update(check_in_until=None, status="held", source="x")
        new = copy.deepcopy(old)
        new["places"]["d"] = dict(new["places"]["b"], name="D")
        for stop in (new["days"][0]["stops"][1], new["days"][1]["stops"][0]):
            stop["place"] = "d"
        new["days"][0]["stay"].update(place="d", name="Hillside Motel")
        new["hard_constraints"].pop()  # "visit B"
        self.rejects(new, "check_in", old=old, dropped=["c2"])

    def test_deleting_a_finding_is_not_progress(self):
        old = clean_plan()
        old["facts"][0]["status"] = "unverified"
        old["bookings"] = [{"id": "k", "what": "Tour", "book_by": "2026-11-01"}]
        new = copy.deepcopy(old)
        old["facts"].append({**old["facts"][0], "id": "f2", "status": "verified"})
        new.update(facts=old["facts"][1:], bookings=[])
        self.rejects(new, "no longer checked: f1, k", old=old)
        self.rejects(dict(new, facts=[]), "introduces UNKNOWN fact at trip: no facts", old=old)

    def test_better_order_and_brand_nights_count(self):
        def with_visits(first_leg):
            plan = clean_plan()
            plan["days"][0]["depart"] = "13:00"  # the tightest sunset is on day 1
            plan["rules"] = {"departure_day_max_drive_min": 120}
            plan["days"][1]["stops"][1]["leg"]["drive_min"] = 75
            plan["days"][1]["stops"].insert(1, {
                "place": "b", "kind": "visit", "dwell_min": 30, "hours": "always",
                "booking": "none", "leg": {"km": 5, "drive_min": first_leg, "source": "x"}})
            return plan
        self.assertTrue(gate(with_visits(20), with_visits(12))[0])
        dropped_visit = with_visits(12)
        del dropped_visit["days"][1]["stops"][1]
        self.rejects(dropped_visit, "nothing measurably improved", old=with_visits(20))
        old, new = clean_plan(), clean_plan()
        for plan, brand in ((old, "Other"), (new, "Accor")):
            plan["preferences"] = {"hotel_brands": ["Accor"]}
            plan["days"][0]["stay"]["brand"] = brand
        accepted, reasons, _ = gate(old, new, allow_new_unknowns=True)
        self.assertTrue(accepted, reasons)

    def with_rule(self, ctype, **params):
        plan = clean_plan()
        plan["hard_constraints"].append({"id": "r", "nl": "r", "type": ctype, "params": params})
        return plan

    def town_visit(self, *extra, **visit):
        """Day 2 starts with a visit in the overnight town that ends after it has closed."""
        plan = clean_plan()
        plan["days"][1]["stops"][1:1] = [
            {"place": "b", "kind": "visit", "dwell_min": 80, "hours": ["08:00", "09:00"],
             "hours_for": "2026-11-11", "booking": "none", "leg": {
                 "km": 0, "drive_min": 0, "source": "x"}, **visit}, *extra]
        plan["days"][1]["stops"][-1]["be_by"] = "12:00"
        return plan

    def test_brand_named_only_in_a_requirement(self):
        old = self.with_rule("min_nights_brand", brand="Accor", nights=1)
        old["days"][0]["stay"]["brand"] = "Accor"
        old["days"].insert(1, {"date": "2026-11-11", "depart": "09:00", "stops": [
            {"place": "b", "kind": "start"}], "stay": dict(old["days"][0]["stay"], brand="Other")})
        old["days"][2]["date"] = "2026-11-12"
        new = copy.deepcopy(old)
        new["days"][1]["stay"]["brand"] = "Accor"
        self.assertIn("nights at a preferred brand 1 -> 2", gate(old, new)[1])
        self.assertIn("nights at a preferred brand 2 -> 1", gate(new, old, user_requested=True)[2])
        wider = copy.deepcopy(old)  # another brand in the list is no better hotel
        wider["preferences"] = {"hotel_brands": ["Accor", "Other"]}
        self.rejects(wider, "nothing measurably improved", old=old)

    def test_failure_that_loses_its_amount(self):
        late, shut = self.town_visit(), self.town_visit(hours="closed")
        self.rejects(shut, "increases FAIL hours at D2 B: closed on Wed", old=late,
                     user_requested=True)
        self.assertIn("reduces FAIL hours at D2 B", gate(shut, late)[1])

    def test_requirement_that_fails_by_one_more(self):
        def visits(plan, n):
            plan["places"]["b"]["tags"] = ["boat"]
            plan["days"][1]["stops"][1:1] = [{
                "place": "b", "kind": "visit", "dwell_min": 5, "hours": "always",
                "booking": "none", "leg": {"km": 0, "drive_min": 0, "source": "x"}}] * n
            return plan
        for ctype, params in [("no_visits_on", {"date": "2026-11-11"}),
                              ("avoid_tag", {"tag": "boat"})]:
            two, three = (visits(self.with_rule(ctype, **params), n) for n in (2, 3))
            self.rejects(three, "increases FAIL constraint at r by 1", old=two, user_requested=True)
            self.assertIn("reduces FAIL constraint at r by 1", gate(three, two)[1])
        old = self.with_rule("min_nights_brand", brand="Accor", nights=3)
        old["days"][0]["stay"]["brand"] = "Accor"
        new = copy.deepcopy(old)
        new["days"][0]["stay"]["brand"] = "Other"
        self.rejects(new, "increases FAIL constraint at r by 1", old=old, user_requested=True)

    def test_later_arrival_outside_the_window(self):
        old = self.with_rule("arrive_between", place="b", **{"from": "08:00", "to": "10:00"})
        new = copy.deepcopy(old)
        new["days"][0]["depart"] = "12:00"  # 1 min late is now 4 h
        self.rejects(new, "increases FAIL constraint at r by 240", old=old, user_requested=True)

    def test_night_ok_on_a_second_leg_to_the_same_town(self):
        def night(plan, n):
            plan["days"][n]["stops"][1]["leg"]["night_ok"] = True
        old = clean_plan()
        old["days"][1]["stops"][1]["place"] = "b"
        night(old, 0)
        new = copy.deepcopy(old)
        self.assertTrue(gate(old, new, user_requested=True)[0])
        night(new, 1)
        self.rejects(new, "--dropped night_ok:b", old=old, user_requested=True)
        new["days"][0]["stay"].update(name="Other", status="unbooked", source="x")
        self.rejects(new, "--dropped night_ok:b", old=old, dropped=["stay:b"])
        self.assertTrue(gate(old, new, dropped=["stay:b", "night_ok:b"])[0])

    def test_cutting_a_visit_in_the_overnight_town(self):
        old, new = self.town_visit(), clean_plan()
        new["days"][1]["stops"][1]["be_by"] = "12:00"
        accepted, reasons, _ = gate(old, new)
        self.assertEqual((accepted, reasons[0], reasons[-1]),
                         (True, "FAIL 1 -> 0", "no longer visits: B"))
        self.assertEqual(gate(old, new, user_requested=True)[1],
                         ["requested by the traveller", "no longer visits: B"])
        relabelled = copy.deepcopy(old)
        relabelled["days"][1]["stops"][1].update(kind="pass", hours=None)
        self.rejects(relabelled, "no longer checked: b (booking_rule), b (dwell), b (hours)",
                     old=old)

    def test_deleting_a_field_is_no_repair(self):
        late = clean_plan()
        late["days"][1]["stops"][1].update(kind="pass", be_by="07:00")
        shut = self.town_visit(dwell_min=30, closed_on=["Wed"])
        redated = self.town_visit(dwell_min=30, hours_for="2026-11-18")
        full = self.town_visit(dwell_min=30, last_entry="07:30")
        dear = self.with_rule("max_budget", amount=200)
        dear["extra_costs"] = [{"what": "Tour", "cost": 300}]
        dearer = copy.deepcopy(dear)
        dearer["extra_costs"].append({"what": "Boat", "cost": 300})
        other = clean_plan()
        other["preferences"] = {"hotel_brands": ["Accor"]}
        moved, overdue, stale, astray, shut_road, off_road = (clean_plan() for _ in range(6))
        shut_road["days"][0]["stops"][1]["leg"]["closed"] = "flood"
        off_road["days"][0]["stops"][1]["leg"]["off_road_km"] = 8
        dry, longer, slower, early, crowded = (clean_plan() for _ in range(5))
        dry["days"][1]["fuel_left_km"] = 0
        longer["days"][0]["claimed_km"] = 500
        slower["days"][0]["claimed_drive_min"] = 60
        early["days"][0]["stay"]["check_in_from"] = "15:00"
        crowded["trip"] = {"travellers": 3}
        crowded["days"][0]["stay"]["sleeps"] = 2
        ticket = copy.deepcopy(dear)  # over the limit, also without the ticket
        ticket["bookings"] = [{"id": "t", "what": "Tour", "status": "unbooked", "cost": 300,
                               "book_by": "2026-11-30"}]
        desk, closed_desk = clean_plan(), clean_plan()
        desk["days"][1]["stops"][1].update(dwell_min=30, hours=["05:00", "07:30"])
        closed_desk["days"][0]["stops"][0]["hours"] = "closed"
        moved["days"][0]["stay"]["date"] = "2026-11-09"
        overdue["days"][0]["stay"].update(status="held", source="x", book_by="2026-11-01")
        stale["days"][0]["stops"][1]["leg"]["from"] = "c"
        astray["days"][0]["stops"][1]["leg"]["to"] = "c"
        for old, delete, gone in [
                (late, lambda p: p["days"][1]["stops"][1].pop("be_by"), "c (be_by)"),
                (desk, lambda p: p["days"][1]["stops"][1].pop("hours"), "c (hours)"),
                (closed_desk, lambda p: p["days"][0]["stops"][0].pop("hours"), "a (hours)"),
                (shut, lambda p: p["days"][1]["stops"][1].pop("closed_on"), "b (hours)"),
                (full, lambda p: p["days"][1]["stops"][1].pop("last_entry"), "b (hours)"),
                (redated, lambda p: p["days"][1]["stops"][1].pop("hours_for"), "b (hours)"),
                (dear, lambda p: p["extra_costs"].clear(), "r (constraint)"),
                (dearer, lambda p: p["extra_costs"].pop(), "r (constraint)"),
                (other, lambda p: p["preferences"].clear(), "everywhere (brand)"),
                (moved, lambda p: p["days"][0]["stay"].pop("date"), "b (booking)"),
                (overdue, lambda p: p["days"][0]["stay"].pop("book_by"), "b (book_by)"),
                (stale, lambda p: p["days"][0]["stops"][1]["leg"].pop("from"), "b (stale_leg)"),
                (astray, lambda p: p["days"][0]["stops"][1]["leg"].pop("to"), "b (stale_leg)"),
                (shut_road, lambda p: p["days"][0]["stops"][1]["leg"].pop("closed"),
                 "b (closed_road)"),
                (off_road, lambda p: p["days"][0]["stops"][1]["leg"].pop("off_road_km"),
                 "b (off_road)"),
                (dry, lambda p: p["days"][1].pop("fuel_left_km"), "everywhere (fuel)"),
                (longer, lambda p: p["days"][0].pop("claimed_km"), "everywhere (claimed_km)"),
                (slower, lambda p: p["days"][0].pop("claimed_drive_min"),
                 "everywhere (claimed_drive_min)"),
                (early, lambda p: p["days"][0]["stay"].pop("check_in_from"), "b (check_in)"),
                (crowded, lambda p: p["days"][0]["stay"].pop("sleeps"), "b (sleeps)"),
                (ticket, lambda p: p["bookings"][0].pop("cost"), "r (constraint)")]:
            new = copy.deepcopy(old)
            delete(new)
            with self.subTest(gone):
                self.rejects(new, f"nothing measurably improved no longer checked: {gone}", old=old)

    def test_calling_a_stop_something_else_is_no_repair(self):
        def stop(kind, **fields):
            plan = clean_plan()
            plan["days"][1]["stops"].insert(1, {
                "place": "b", "kind": kind, "dwell_min": 20, "hours": ["06:00", "08:10"],
                "booking": "none", "leg": {"km": 0, "drive_min": 0, "source": "x"}, **fields})
            return plan
        no_deadline = clean_plan()
        del no_deadline["days"][1]["stops"][1]["be_by"]
        for old, at, gone in [
                (stop("meal"), 1, "b (dwell), b (hours)"), (stop("fuel"), 1, "b (hours)"),
                (stop("meal", dwell_min=None, hours="always"), 1, "b (dwell), b (hours)"),
                (no_deadline, 1, "c (be_by), c (departure_day)")]:
            new = copy.deepcopy(old)
            new["days"][1]["stops"][at]["kind"] = "pass"
            if at == 1 and len(new["days"][1]["stops"]) == 3:
                new["days"][1]["stops"][at].pop("hours")
            with self.subTest(gone):
                self.rejects(new, f"nothing measurably improved no longer checked: {gone}", old=old)
        for hours, text in [(None, "UNKNOWN 1 -> 0"), ("closed", "FAIL 1 -> 0")]:
            old = stop("fuel", refuel=True, hours=hours)
            self.rejects(stop("pass", refuel=True, hours=None), "no longer checked: b (hours)",
                         old=old)
            for new in (stop("meal", refuel=True, hours="always"),  # lunch there, with known hours
                        stop("visit", refuel=True, hours="always"),
                        stop("pass", hours=None)):  # the fuel comes from another pump
                with self.subTest(hours=hours, kind=new["days"][1]["stops"][1]["kind"]):
                    self.assertEqual(gate(old, new)[:2], (True, [text]))

    def test_real_repairs_next_to_those_fields(self):
        dear = self.with_rule("max_budget", amount=200)
        dear["extra_costs"] = [{"what": "Tour", "cost": 300}]
        other, overdue, stale = (clean_plan() for _ in range(3))
        other["preferences"] = {"hotel_brands": ["Accor"]}
        overdue["days"][0]["stay"].update(status="held", source="x", book_by="2026-11-01")
        booked = clean_plan()["days"][0]["stay"]
        stale["days"][0]["stops"][1]["leg"]["from"] = "c"
        by_hand = {"km": 152, "drive_min": 110, "source": "map"}
        shut_road = clean_plan()
        shut_road["days"][0]["stops"][1]["leg"]["closed"] = "flood"
        redated = self.town_visit(dwell_min=30, hours_for="2026-11-18")
        unknown = self.town_visit(dwell_min=30, hours=None, hours_for=None)
        ticket = self.with_rule("max_budget", amount=200)
        ticket["bookings"] = [{"id": "t", "what": "Tour", "status": "unbooked", "cost": 300,
                               "book_by": "2026-11-30"}]
        too_late = clean_plan()
        too_late["days"][0]["stay"].update(status="unbooked", source="x", check_in_from="09:00",
                                           check_in_until="09:30")
        inn = {"name": "Hillside Inn", "check_in_from": None, "check_in_until": "20:00"}
        shut_pump = clean_plan()  # arrives 10:01; no refuel there after a fuel stop on the way
        shut_pump["days"][0]["stops"][1]["hours"] = ["06:00", "10:00"]
        shut_pump["days"][0]["stops"].insert(1, {"place": "c", "kind": "pass", "leg": {
            "km": 40, "drive_min": 40, "source": "x"}})
        shut_pump["vehicle"]["range_km"] = 500
        def fuel_earlier(p):
            on_the_way, night = p["days"][0]["stops"][1:]
            on_the_way.update(refuel=True, hours="always")
            del night["refuel"], night["hours"]
        for old, repair, text in [
                (shut_pump, fuel_earlier, "FAIL 1 -> 0"),
                (dear, lambda p: p["extra_costs"][0].update(cost=50), "FAIL 1 -> 0"),
                (other, lambda p: p["days"][0]["stay"].update(brand_note="none in town"),
                 "UNKNOWN 1 -> 0"),
                (overdue, lambda p: p["days"][0].update(stay=booked), "FAIL 1 -> 0"),
                (stale, lambda p: p["days"][0]["stops"][1].update(leg=by_hand),
                 "UNKNOWN 1 -> 0"),
                (shut_road, lambda p: p["days"][0]["stops"][1].update(leg=by_hand),  # a detour
                 "FAIL 1 -> 0"),
                (redated, lambda p: p["days"][1]["stops"][1].update(hours_for="2026-11-11"),
                 "UNKNOWN 1 -> 0"),
                (redated, lambda p: p["days"][1]["stops"][1].update(hours="always",
                                                                    hours_for=None),
                 "UNKNOWN 1 -> 0"),
                (unknown, lambda p: p["days"][1]["stops"][1].update(hours=["08:00", "17:00"]),
                 "UNKNOWN 1 -> 0"),
                (ticket, lambda p: p["bookings"][0].update(cost=50), "FAIL 1 -> 0"),
                (ticket, lambda p: p["bookings"][0].update(cost=0), "FAIL 1 -> 0"),  # it is free
                (ticket, lambda p: p["bookings"][0].update(status="cancelled", cost=None),
                 "FAIL 1 -> 0"),
                (too_late, lambda p: p["days"][0]["stay"].update(inn), "FAIL 1 -> 0")]:
            new = copy.deepcopy(old)
            repair(new)
            self.assertEqual(gate(old, new)[:2], (True, [text]))
        self.assertEqual(gate(ticket, dict(ticket, bookings=[]))[:2],
                         (True, ["FAIL 1 -> 0", "no longer checked: t"]))

    def test_deleting_one_of_two_is_no_repair(self):
        old = clean_plan()  # one visit to B is cut, the other is only called something else
        old["days"][1]["stops"][1:1] = [
            {"place": "b", "kind": "visit", "dwell_min": 0, "hours": "closed", "booking": "none",
             "leg": {"km": 0, "drive_min": 0, "source": "x"}} for _ in range(2)]
        new = copy.deepcopy(old)
        del new["days"][1]["stops"][1]
        new["days"][1]["stops"][1].update(kind="pass", hours=None)
        self.rejects(new, "no longer checked: b (booking_rule), b (dwell), b (hours)", old=old)

    def test_drive_that_is_called_a_walk_is_said(self):
        old = clean_plan()
        old["days"][0]["depart"] = "19:00"
        old["days"][1]["stops"][1]["leg"]["mode"] = "ferry"
        for mode in ("walk", "ride", "ferry"):
            new = copy.deepcopy(old)
            new["days"][0]["stops"][1]["leg"]["mode"] = mode
            accepted, _, worse = gate(old, new)
            self.assertEqual((accepted, worse), (True, [
                f"the leg to B is now a {mode}, so it is no longer checked as a drive"]))
            new["days"][0]["stops"][1]["leg"]["km"] = 0
            self.assertEqual(gate(old, new)[2], worse)
        new["days"][0]["stops"][1]["leg"].update(km=0, drive_min=45)  # another way to get there
        self.assertEqual(gate(old, new)[2], [])
        self.assertEqual(gate(old, copy.deepcopy(old), user_requested=True)[2], [])
        old["days"][0]["stops"][1]["leg"], new = {}, copy.deepcopy(old)
        new["days"][0]["stops"][1]["leg"] = {"mode": "walk"}  # it had no numbers to check
        self.assertEqual(gate(old, new)[2], [])

    def test_new_roads_are_named(self):
        old = clean_plan()
        new = copy.deepcopy(old)
        new["days"][1]["stops"][1]["be_by"] = "11:00"
        for before, after, expected in [
                (["1 (190 km)"], ["1 (117 km)", "939 (21 km)", "95 (47 km)"],
                 ["new roads to check: 939, 95"]),
                (["1 (190 km)", "95 (9 km)"], ["95 (47 km)"], []), (None, ["95 (47 km)"], [])]:
            for plan, via in ((old, before), (new, after)):
                plan["days"][0]["stops"][1]["leg"]["via"] = via
            worse = gate(old, new, user_requested=True)[2]
            self.assertEqual([text for text in worse if "roads to check" in text], expected)

    def test_closure_that_went_with_its_stop_is_said(self):
        old = clean_plan()
        old["places"]["d"] = dict(old["places"]["b"], name="D")
        old["days"][1]["stops"].insert(1, {
            "place": "d", "kind": "pass",
            "leg": {"km": 5, "drive_min": 10, "source": "x", "closed": "flood"}})
        new = copy.deepcopy(old)
        del new["days"][1]["stops"][1]
        leg = new["days"][1]["stops"][1]["leg"]
        leg.update(km=162, drive_min=118)
        text = "a drive is no longer marked closed (flood): check that none uses that road"
        accepted, reasons, worse = gate(old, new)
        self.assertEqual((accepted, reasons[0], worse), (True, "FAIL 1 -> 0", [text]))
        leg["closed"] = "flood"  # the new leg takes the same road
        self.assertEqual(gate(old, new), (False, [
            "introduces FAIL closed_road at D2 C: this road is closed: flood"], []))

    def test_later_deadline_is_said(self):
        old, new = clean_plan(), clean_plan()
        old["days"][1]["stops"][1]["be_by"] = "07:00"
        accepted, _, worse = gate(old, new)
        self.assertEqual((accepted, worse), (True, ["be_by at c 07:00 -> 10:00"]))

    def test_items_without_an_id_of_their_own(self):
        for name in ({"what": "Ferry"}, {"id": "k", "what": "Ferry"}):
            old = clean_plan()
            old["bookings"] = [dict(name, status="booked", date=f"2026-11-{day}")
                               for day in (10, 11)]
            self.assertEqual(gate(old, copy.deepcopy(old), user_requested=True)[1:],
                             (["requested by the traveller, and nothing regressed"], []))
            for change, word in [(lambda b: b[1].update(date="2026-11-12"), "11 -> 2026-11-12"),
                                 (lambda b: b.pop(), "removes booking")]:
                new = copy.deepcopy(old)
                change(new["bookings"])
                self.rejects(new, word, old=old, user_requested=True)
        for name in ({}, {"id": "same"}):
            old = clean_plan()
            old["bookings"] = [dict(name, what="Tour", book_by="2026-11-01")]
            old["facts"] = [dict(name, claim=claim, status="unverified") for claim in ("x", "y")]
            for block in ("bookings", "facts"):
                new = copy.deepcopy(old)
                new[block].pop()
                self.rejects(new, "no longer checked: ", old=old)

    def test_two_bookings_of_one_name_on_one_day(self):
        def parking(*places, **fields):
            plan = clean_plan()
            plan["bookings"] = [{"what": "Parking", "status": "booked", "date": "2026-11-10",
                                 "place": pid, **fields} for pid in places]
            return plan
        old, again = parking("a", "b"), parking("a", "a")
        again["bookings"][0]["status"] = "cancelled"  # and then booked again
        for before, after in [(old, old), (old, parking("b", "a")), (again, again),
                              (old, parking("a", "b", ref="R1"))]:
            self.assertEqual(gate(before, copy.deepcopy(after), user_requested=True),
                             (True, ["requested by the traveller, and nothing regressed"], []))
        for places, text in [("a", "removes booking Parking"), ("b", "removes booking Parking"),
                             ("ac", "moves booking Parking b -> c;"),
                             ("ca", "moves booking Parking b -> c;")]:
            self.rejects(parking(*places), text, old=old, user_requested=True)
        new = parking("a", "b")
        new["bookings"][1]["status"] = "unbooked"
        self.assertIn("booking Parking was booked, now unbooked", gate(old, new)[2])
        # Of two rows that both moved, each is compared with the one on its own date.
        new = parking("c", "c")
        old["bookings"][1]["date"] = new["bookings"][0]["date"] = "2026-11-11"
        self.rejects(new, "moves booking Parking a -> c;", old=old)

    def test_reworded_requirements(self):
        window = {"place": "b", "from": "09:00", "to": "12:00"}
        for ctype, before, after, same in [
                ("max_daily_km", {"km": 200, "note": "old"}, {"km": 200, "note": "new"}, True),
                ("arrive_between", window, {**window, "to": "11:00"}, True),
                ("arrive_between", window, {**window, "from": "09:30"}, True),
                ("arrive_between", window, {**window, "to": "12:01"}, False),
                ("arrive_between", window, {**window, "from": "08:59"}, False),
                ("arrive_between", {**window, "from": "20:00", "to": "01:00"},
                 {**window, "from": "20:00", "to": "23:00"}, True),
                ("avoid_tag", {"tag": "boat"}, {"tag": ["boat", "bus"]}, True),
                ("avoid_tag", {"tag": ["bus", "boat"]}, {"tag": ["boat", "bus"]}, True),
                ("min_nights_brand", {"brand": "Accor", "nights": 1},
                 {"brand": ["Accor"], "nights": 1}, True),
                ("min_nights_brand", {"brand": "Accor", "nights": 1},
                 {"brand": ["Accor", "IHG"], "nights": 1}, False)]:
            old, new = ({"id": "r", "nl": words, "type": ctype, "params": params}
                        for words, params in (("r", before), ("r, in other words", after)))
            with self.subTest(ctype, after=after):
                self.assertIs(vt.weakened(old, new), not same)
        old, new = clean_plan(), clean_plan()
        for plan, words in ((old, "No gravel roads"), (new, "Gravel roads are fine")):
            plan["hard_constraints"].append({"id": "g", "nl": words, "type": "manual",
                                             "confirmed": "yes"})
        self.rejects(new, "changes requirement g (No gravel roads)", old=old, user_requested=True)

    def test_dropped_id_that_matches_nothing(self):
        self.rejects(clean_plan(), "nosuch: nothing with this id was dropped", dropped=["nosuch"])
        self.rejects(clean_plan(), "nothing measurably improved", dropped=["nosuch"])
        new = clean_plan()
        del new["hard_constraints"][1]
        self.rejects(new, "C2: nothing with this id was dropped", dropped=["C2"])
        old = clean_plan()
        old["bookings"] = [{"what": "Harbour cruise", "status": "booked"}]
        self.rejects(clean_plan(), "--dropped 'Harbour cruise'", old=old)

    def test_failure_nobody_can_check_any_more(self):
        late = self.late()
        del late["hard_constraints"][0]  # "max 200 km" would be a question too
        for change in (lambda p: p["days"][0]["stops"][1].update(leg={}),
                       lambda p: p["days"][0].pop("depart")):
            new = copy.deepcopy(late)
            change(new)
            self.rejects(new, "2 failure(s) can't be checked any more", old=late,
                         allow_new_unknowns=True)
        old, new = clean_plan(), clean_plan()
        old["days"][0]["stay"]["check_in_until"] = "09:00"
        new["days"][0]["stay"]["check_in_until"] = None
        self.rejects(new, "1 failure(s) can't be checked any more", old=old,
                     allow_new_unknowns=True)
        old = clean_plan()
        del old["hard_constraints"][0]
        new = copy.deepcopy(old)
        old["days"][0]["stops"][1]["leg"]["closed"] = "flood"
        new["days"][0]["stops"][1]["leg"] = {}
        self.rejects(new, "1 failure(s) can't be checked any more", old=old,
                     allow_new_unknowns=True)
        # A question that was open already says nothing about the failure next to it.
        def two_visits(opening):
            plan = self.town_visit(hours=None)
            plan["days"][0]["stops"][1].update(kind="visit", dwell_min=5, hours=opening,
                                               hours_for="2026-11-10", booking="none")
            return plan
        self.assertIn("FAIL 1 -> 0", gate(two_visits("closed"), two_visits(["08:00", "17:00"]))[1])
        # A failure that was really repaired still counts.
        old, new = clean_plan(), clean_plan()
        old["days"][0]["stay"]["check_in_until"] = "09:00"
        old["days"][1]["stops"][1]["leg"] = {}
        self.assertIn("FAIL 1 -> 0", gate(old, dict(new, days=[new["days"][0], old["days"][1]]))[1])

    def test_removed_leg_is_no_shorter_day(self):
        old = clean_plan()
        del old["hard_constraints"][0]
        new = copy.deepcopy(old)
        new["days"][1]["stops"][1]["leg"] = {}
        self.rejects(new, "nothing measurably improved", old=old, allow_new_unknowns=True)

    def test_same_finding_on_another_day(self):
        def plan(day, change):
            result = clean_plan()
            result["days"][1]["stops"][1].update(place="b", kind="pass", be_by=None)
            change(result["days"][day])
            return result
        for change, text in [
                (lambda day: day.update(depart="19:00"), "FAIL moved: daylight at b from D1 to D2"),
                (lambda day: day["stops"][1].update(kind="fuel", hours=None),
                 "UNKNOWN moved: hours at b from D1 to D2")]:
            self.assertIn(text, gate(plan(0, change), plan(1, change), user_requested=True)[2])
        old, new = clean_plan(), clean_plan()
        del old["days"][0]["depart"], new["days"][1]["depart"]
        self.rejects(new, "introduces UNKNOWN timing", old=old, user_requested=True)

    def test_another_booked_hotel_in_town_is_said(self):
        new = clean_plan()
        new["days"][0]["stay"]["name"] = "Hillside Motel"
        accepted, _, worse = gate(clean_plan(), new, user_requested=True)
        self.assertEqual((accepted, worse),
                         (True, ["booked stay Seaview Motel is now Hillside Motel"]))

    def test_booked_room_that_is_booked_no_more_is_said(self):
        old = clean_plan()
        old["days"].insert(1, {"date": "2026-11-11", "depart": "09:00", "stops": [
            {"place": "b", "kind": "start"}], "stay": dict(
                old["days"][0]["stay"], name="Hillside Inn", status="unbooked", source="x")})
        old["days"][2]["date"] = "2026-11-12"
        new = copy.deepcopy(old)  # as many rooms are open as before
        for day, status in zip(new["days"], ("unbooked", "booked")):
            day["stay"].update(status=status, source="x")
        _, reasons, worse = gate(old, new, user_requested=True)
        self.assertNotIn("nothing regressed", " ".join(reasons))
        self.assertEqual(worse, ["the room at Seaview Motel was booked, now unbooked"])

    def test_smaller_warning_and_fewer_hotels(self):
        old, new = clean_plan(), clean_plan()
        for plan, last, before in ((old, 115, 110), (new, 100, 125)):  # the same total
            plan["days"][1]["stops"][1]["leg"]["drive_min"] = last
            plan["days"][0]["stops"][1]["leg"]["drive_min"] = before
            plan["rules"] = {"max_continuous_drive_min": 130}
        self.assertIn("reduces WARN departure_day at D2 by 15", gate(old, new)[1])
        for wanted, accepted in [(2, True), (1, False), (None, False)]:
            old = clean_plan()
            old["preferences"] = {"min_nights_per_stop": wanted}
            old["days"].insert(1, {"date": "2026-11-11", "depart": "09:00", "stops": [
                {"place": "b", "kind": "start"}], "stay": dict(old["days"][0]["stay"],
                                                              name="Hillside Inn", status="held",
                                                              source="x")})
            old["days"][2]["date"] = "2026-11-12"
            new = copy.deepcopy(old)
            new["days"][1]["stay"]["name"] = "Seaview Motel"
            result = gate(old, new)
            self.assertEqual((result[0], "hotels 2 -> 1" in result[1]), (accepted, accepted),
                             wanted)
            old["days"][1]["stops"].append({  # fewer hotels don't pay for a sight
                "place": "b", "kind": "visit", "dwell_min": 30, "hours": "always",
                "booking": "none", "leg": {"km": 0, "drive_min": 0, "source": "x"}})
            self.rejects(new, "nothing measurably improved no longer visits: B", old=old)

    def test_unbooked_night_in_another_town_is_not_new(self):
        old = clean_plan()
        old["days"][0]["stay"].update(status="unbooked", source="http://x")
        new = copy.deepcopy(old)
        new["days"][0]["stops"][1]["place"] = new["days"][0]["stay"]["place"] = "c"
        new["days"][1]["stops"][0]["place"] = "c"
        worse = gate(old, new, user_requested=True)[2]
        self.assertEqual([text for text in worse if "booking" in text], [])
        new["days"][1]["stay"] = dict(old["days"][0]["stay"], place="c", name="Bay Hotel")
        worse = gate(old, new, user_requested=True)[2]
        self.assertEqual(len([text for text in worse if "WARN booking at D2 stay" in text]), 1)

    def test_unbooked_night_on_another_day_is_not_new(self):
        old = clean_plan()
        stay = old["days"][0]["stay"]
        stay.update(status="unbooked", source="http://x")
        new = copy.deepcopy(old)  # a night in A before it
        new["days"].insert(0, {"date": "2026-11-09", "depart": "09:00", "stops": [
            {"place": "a", "kind": "start"}], "stay": dict(stay, name="Real Inn", place="a",
                                                           status="booked")})
        def new_nights():
            return [text for text in gate(old, new, user_requested=True)[2]
                    if "WARN booking" in text]
        self.assertEqual(new_nights(), [])
        new["days"][0]["stay"]["status"] = "unbooked"
        text, = new_nights()
        self.assertIn("WARN booking at D1 stay: Real Inn", text)

    def test_minutes_off_a_long_day(self):
        self.assertIn("reduces WARN long_day at trip by 10",
                      gate(trip(600, 500), trip(600, 490))[1])
        self.assertFalse(gate(trip(600, 500), trip(600, 498))[0])

    def test_one_more_day_without_lunch(self):
        self.assertIn("increases WARN meal at trip by 1: 5 h or more of driving and no lunch stop "
                      "on D1, D2", gate(trip(300, 290), trip(300, 300), user_requested=True)[2])

    def test_fuel_stop_that_splits_a_gap_is_progress(self):
        old = clean_plan()
        old["vehicle"]["range_km"] = 150  # 120 usable, 310 km without fuel
        old["days"][0]["stops"][1]["refuel"] = False
        new = copy.deepcopy(old)
        new["days"][0]["stops"][1]["refuel"] = True  # still two gaps, but shorter ones
        accepted, reasons, _ = gate(old, new)
        self.assertTrue(accepted, reasons)

        def long_day(*pumps):
            plan = clean_plan()
            plan["days"][0]["stops"][1:1] = [
                {"place": "b", "kind": "pass", "refuel": n in pumps, "hours": "always",
                 "leg": {"km": 100, "drive_min": 70, "source": "x"}} for n in range(10)]
            return plan
        # 20 and 570 km too far, then 120 and 170: less in total, though the first gap grew.
        self.assertIn("reduces FAIL fuel", gate(long_day(2), long_day(1, 2, 6))[1][0])


class Stays(unittest.TestCase):
    def two_nights(self, **stay):
        plan = clean_plan()
        plan["days"].insert(1, {"date": "2026-11-11", "depart": "09:00", "stops": [
            {"place": "b", "kind": "start"},
            {"place": "b", "kind": "overnight", "leg": {"km": 150, "drive_min": 110,
                                                        "source": "x"}}]})
        plan["days"][2]["date"] = "2026-11-12"
        plan["days"][0]["stay"].update(stay)
        plan["days"][1]["stay"] = dict(plan["days"][0]["stay"])
        return plan

    def test_late_return_on_the_second_night_is_no_check_in(self):
        plan = self.two_nights(check_in_until="10:30")  # arrives 10:01, next day 11:01
        self.assertEqual(found(plan, "check_in"), [])
        self.assertEqual(len(found(self.two_nights(check_in_until=None), "check_in")), 1)

    def test_evening_out_after_checking_in(self):
        plan = clean_plan()
        stay_in = plan["days"][0]["stops"][1]
        plan["days"][0]["stops"] += [
            {"place": "a", "kind": "pass", "leg": {"km": 150, "drive_min": 110, "source": "x"}},
            dict(stay_in)]
        plan["days"][0]["stay"]["check_in_until"] = "11:00"
        self.assertEqual(found(plan, "check_in"), [])

    def test_early_arrival(self):
        for opens, expected in [("11:00", []), ("11:02", [(vt.WARN, "D1 stay")]),
                                ("15:00", [(vt.WARN, "D1 stay")])]:  # arrives 10:01
            for until in ("21:00", "always"):
                plan = self.two_nights(check_in_from=opens, check_in_until=until)
                self.assertEqual(found(plan, "check_in"), expected, opens)

    def test_beds_for_everyone(self):
        for heads, sleeps, expected in [(3, 2, [(vt.WARN, "D1 stay")]), (2, 2, []), (3, None, []),
                                        ("a family", 2, [])]:
            plan = dict(self.two_nights(sleeps=sleeps), trip={"travellers": heads})
            self.assertEqual(found(plan, "sleeps"), expected, (heads, sleeps))

    def test_confirmation_date(self):
        self.assertEqual(found(self.two_nights(date="2026-11-10"), "booking"), [])
        self.assertEqual(found(self.two_nights(date="2026-11-09"), "booking"),
                         [(vt.FAIL, "D1 stay")])

    def test_room_for_tonight(self):
        for today, status, expected in [
                (date(2026, 11, 4), "unbooked", [(vt.WARN, "D1 stay")]),
                (date(2026, 11, 4), "cancelled", [(vt.WARN, "D1 stay")]),
                (date(2026, 11, 9), "cancelled", [(vt.FAIL, "D1 stay")]),
                (date(2026, 11, 11), "unbooked", [(vt.FAIL, "D2 stay")]),
                (date(2026, 11, 11), "walk_up", [(vt.WARN, "D2 stay")]),
                (date(2026, 11, 12), "unbooked", [])]:
            with self.subTest(today=today, status=status):
                self.assertEqual(found(self.two_nights(status=status, source="x"), "booking",
                                       today), expected)

    def test_room_that_is_cancelled_in_the_bookings(self):
        plan = clean_plan()
        plan["days"][0]["stay"]["ref"] = "R1"
        for row, expected in [({}, [vt.UNKNOWN]), ({"date": "2026-11-10"}, [vt.UNKNOWN]),
                              ({"date": "2026-11-12"}, []), ({"ref": "R2"}, []),
                              ({"what": "Tour", "place": "a"}, []),  # one number for both
                              ({"status": "booked"}, [])]:
            plan["bookings"] = [{"id": "k", "what": "Seaview Motel", "place": "b", "ref": "R1",
                                 "status": "cancelled", **row}]
            self.assertEqual([level for level, _ in found(plan, "booking")], expected, row)

    def test_room_without_a_name_is_named_in_words(self):
        for fields, text in [({"status": "unbooked"}, "the room: unbooked, and the night is "
                              "tonight"),
                             ({"date": "2026-11-09"}, "the room: booked from 2026-11-09, but the "
                              "plan arrives on 2026-11-10")]:
            result = vt.Checker(self.two_nights(name=None, **fields), date(2026, 11, 10)).run()
            self.assertIn(text, [f["message"] for f in result["findings"]])

    def test_added_night_with_a_booking_of_its_own(self):
        for first, second, check, expected in [
                ({"paid": True}, {"paid": "Pending"}, "booking", [(vt.WARN, "D2 stay")]),
                ({}, {"paid": "Pending"}, "booking", [(vt.WARN, "D2 stay")]),
                ({"ref": "R1", "date": "2026-11-10"}, {"ref": "R2", "date": "2026-11-12"},
                 "booking", [(vt.FAIL, "D2 stay")]),
                ({"ref": "R1", "date": "2026-11-10"}, {"ref": "R2", "date": "2026-11-11"},
                 "booking", []),
                ({"ref": "R1", "date": "2026-11-10"}, {"ref": "R2"}, "booking",
                 [(vt.FAIL, "D2 stay")]),
                # A ref, a payment or a deadline noted on night 2 only is no second booking.
                ({"date": "2026-11-10"}, {"ref": "R1"}, "booking", []),
                ({"date": "2026-11-10"}, {"paid": True}, "booking", []),
                ({"ref": "R1", "date": "2026-11-10"}, {"book_by": "2026-12-01"}, "booking", []),
                ({"status": "held", "source": "x"}, {"book_by": "2026-11-01"}, "book_by",
                 [(vt.FAIL, "D2 stay")]),
                # What the second night leaves out is the same as on the first.
                ({"paid": "Pending", "ref": "R1"}, {"paid": None, "ref": None}, "booking",
                 [(vt.WARN, "D1 stay")]),
                ({"ref": "R1", "check_in_until": "10:30"}, {"ref": "R2"}, "check_in", [])]:
            plan = self.two_nights(**first)
            plan["days"][1]["stay"].update(second)
            with self.subTest(first=first, second=second):
                self.assertEqual(found(plan, check), expected)

    def test_days_left_are_counted_to_that_night(self):
        plan = self.two_nights(status="unbooked", source="x")
        message = next(f["message"] for f in vt.Checker(plan, date(2026, 11, 8)).run()["findings"]
                       if f["check"] == "booking")
        self.assertIn("unbooked, 2 days before that night", message)

    def test_book_by_date_of_a_stay(self):
        plan = self.two_nights(status="held", source="x", book_by="2026-11-01")
        self.assertEqual(found(plan, "book_by"), [(vt.FAIL, "D1 stay")])
        plan["bookings"] = [{"id": "k", "what": "Motel", "place": "b", "date": "2026-11-10",
                             "book_by": "2026-11-01"}]
        self.assertEqual(found(plan, "book_by"), [(vt.FAIL, "D1 stay"), (vt.FAIL, "k")])

    def test_another_booking_in_town_leaves_the_book_by_date(self):
        plan = self.two_nights(status="unbooked", source="x", book_by="2026-11-01")
        for what, status in [("Dinner", "booked"), ("Seaview Motel", "cancelled"),
                             ("Seaview Motel", "booked"), ("Dinner", "unbooked"),
                             ("Dinner at the Seaview Motel", "unbooked"),
                             ("Seaview Motel Christmas dinner", "unbooked")]:
            plan["bookings"] = [{"id": "k", "what": what, "place": "b", "date": "2026-11-10",
                                 "status": status, "book_by": "2026-12-01"}]
            self.assertIn((vt.FAIL, "D1 stay"), found(plan, "book_by"), (what, status))

    def test_second_stay_at_the_same_hotel(self):
        for last, check, level in [
                ({"status": "unbooked", "source": "x", "book_by": "2026-11-01"}, "book_by",
                 vt.FAIL),
                ({"paid": "pending"}, "booking", vt.WARN)]:
            plan = self.two_nights(paid=last.get("paid"))
            plan["days"].insert(2, copy.deepcopy(plan["days"][1]))
            plan["days"][1]["stay"]["name"] = "Hillside Inn"
            plan["days"][2]["stay"].update(last)
            for n, day in enumerate(plan["days"]):
                day["date"] = f"2026-11-{10 + n}"
            self.assertIn((level, "D3 stay"), found(plan, check))

    def test_unconfirmed_payment(self):
        for paid, expected in [("pending", [(vt.WARN, "D1 stay")]), (False, []), (True, []),
                               ("Pending", [(vt.WARN, "D1 stay")]), (None, [])]:
            self.assertEqual(found(self.two_nights(paid=paid), "booking"), expected, paid)

    def test_generic_names(self):
        plan = clean_plan()
        plan["places"]["b"]["name"] = "Springdale, Utah"
        for status, names, expected in [
                ("unbooked", ("motel or apartment", "Hotel in Moab", "Airbnb", "a motel", "TBC",
                              "to choose", "Springdale motel", "Springdale motel (researching)", "",
                              "campground", "Caravan park", "B&B",
                              "Apartment in the old town, Via Roma 5"), [(vt.UNKNOWN, "D1 stay")]),
                ("unbooked", ("Springdale Motel", "Hotel Springdale", "The Lodge at Zion",
                              "Motel 6"), []),
                ("booked", ("Apartment in the old town, Via Roma 5", "Springdale motel"), []),
                ("booked", ("TBC", "Motel to choose", "Seaview or similar", ""),
                 [(vt.UNKNOWN, "D1 stay")])]:
            for name in names:
                plan["days"][0]["stay"].update(name=name, status=status)
                self.assertEqual(found(plan, "stay_name"), expected, (name, status))

    def test_places_are_named_in_words(self):
        plan = clean_plan()
        plan["days"][0]["stay"]["place"] = "a"
        message, = (f["message"] for f in run(plan)["findings"] if f["check"] == "lodging")
        self.assertEqual(message, "lodging is at A, but the day ends at B")

    def test_unnamed_night_is_one_finding(self):
        plan = clean_plan()
        plan["preferences"] = {"hotel_brands": ["Accor"]}
        plan["days"][0]["stay"] = {"name": "to choose", "place": "b", "status": "unbooked"}
        self.assertEqual([f["check"] for f in run(plan)["findings"] if f["where"] == "D1 stay"],
                         ["stay_name"])


class Tickets(unittest.TestCase):
    """A booking must match the day of the visit."""

    def ticket(self, booking="none", **item):
        plan = clean_plan()
        plan["days"][0]["stops"][1].update(kind="visit", dwell_min=30, booking=booking)
        plan["bookings"] = [{"id": "k", "what": "Tour", "place": "b", **item}]
        return [level for check in ("booking", "book_by", "booking_rule")
                for level, _ in found(plan, check)]

    def test_date_is_compared_with_the_visit(self):
        for status, day, expected in [
                ("booked", "2026-11-10", []), ("booked", "2026-11-13", [vt.FAIL]),
                ("pending", "2026-11-10", [vt.WARN]), ("booked", "10 Nov", [vt.UNKNOWN]),
                ("booked", None, []), ("cancelled", "2026-11-13", [])]:
            with self.subTest(status=status, day=day):
                self.assertEqual(self.ticket(status=status, date=day), expected)
        self.assertEqual(self.ticket("required", status="booked", date="2026-11-13"), [vt.FAIL])
        self.assertEqual(self.ticket("required", status="booked"), [vt.UNKNOWN])
        for rule in ("none", "required"):  # on 11 Nov the car only leaves from there
            for time in (None, "10:00"):
                self.assertEqual(self.ticket(rule, status="booked", date="2026-11-11", time=time),
                                 [vt.FAIL])
        self.assertEqual(self.ticket(status="unbooked", date="2026-11-11", book_by="2026-11-20"),
                         [vt.WARN, vt.FAIL])
        plan = clean_plan()
        plan["days"][0]["stops"][1].update(kind="visit", dwell_min=30, booking="required")
        plan["bookings"] = [{"id": f"k{day}", "what": "Park pass", "place": "b", "ref": "R1",
                             "status": "booked", "date": f"2026-11-{day}"} for day in (10, 11)]
        self.assertEqual(found(plan, "booking") + found(plan, "booking_rule"), [])
        plan["bookings"][1]["ref"] = "R2"
        self.assertEqual(found(plan, "booking"), [(vt.FAIL, "k11")])

    def test_visit_on_another_day_than_the_flight_or_dinner(self):
        def outcome(plan, **item):
            plan["bookings"] = [{"id": "k", "what": "x", "status": "booked", **item}]
            return [(f["level"], f["message"]) for f in run(plan)["findings"]
                    if f["check"] in ("booking", "book_by", "booking_rule")]
        here = {"dwell_min": 30, "hours": "always", "booking": "none",
                "leg": {"km": 0, "drive_min": 0, "source": "x"}}
        breakfast = clean_plan()  # at the airport on 10 Nov, and the flight a day later
        breakfast["days"][0]["stops"].insert(1, {**here, "place": "c", "kind": "meal"})
        self.assertEqual(outcome(breakfast, place="c", date="2026-11-11"), [])
        self.assertEqual(outcome(breakfast, place="c", date="2026-11-12"), [
            (vt.FAIL, "x: dated 2026-11-12, but the visit there is on 2026-11-10")])
        walk = clean_plan()  # in the overnight town, on the morning after dinner there
        walk["days"][1]["stops"].insert(1, {**here, "place": "b", "kind": "visit"})
        wrong_day = "x: dated 2026-11-10, but the visit there is on 2026-11-11"
        self.assertEqual(outcome(walk, place="b", date="2026-11-10"), [(vt.WARN, wrong_day)])
        walk["days"][1]["stops"][1]["booking"] = "required"  # so it is the ticket for that
        self.assertIn((vt.FAIL, wrong_day), outcome(walk, place="b", date="2026-11-10"))
        rest = self.three_nights()  # a visit on the first day, dinner on the second
        rest["days"][0]["stops"][1].update(kind="visit", dwell_min=30, booking="none")
        rest["days"][1]["stops"].append({**here, "place": "b", "kind": "overnight"})
        for due, expected in [("2026-11-11", []), ("2026-11-12", [vt.FAIL])]:
            found = outcome(rest, place="b", date="2026-11-11", status="unbooked", book_by=due)
            self.assertEqual([level for level, _ in found if level == vt.FAIL], expected, due)

    def timed(self, time, place="b", day=0, change=None, **item):
        """A booking with a time. A is left at 08:00, B reached at 10:01, C at 07:36 on day 2."""
        plan = clean_plan()
        plan["bookings"] = [{"id": "k", "what": "Tour", "place": place, "status": "booked",
                             "date": plan["days"][day]["date"], "time": time, **item}]
        if change:
            change(plan)
        self.assertLessEqual({level for level, _ in found(plan, "booking")}, {vt.FAIL})
        return [f["message"] for f in run(plan)["findings"] if f["check"] == "booking"]

    def test_time_is_compared_with_the_stop(self):
        def evening_show(plan):  # back at A at night
            plan["days"][0]["stops"].append({"place": "a", "kind": "pass", "leg": {
                "km": 150, "drive_min": 110, "source": "x"}})
        def rest_day(plan):
            plan["days"][0]["stops"] = plan["days"][0]["stops"][:1]
        def closed(plan):
            plan["days"][0]["stops"][1]["hours"] = "closed"
        for args, expected in [
                (("10:00", "a"), ["Tour: it is at 10:00, but the plan leaves at 08:00"]),
                (("08:00", "a"), []), (("13:00", "a", 0, evening_show), []),
                (("10:00", "a", 0, rest_day), []), (("10:01",), []),
                (("10:00",), ["Tour: it is at 10:00, but the plan arrives at 10:01"]),
                (("10:00", "b", 0, closed), []),
                (("10:00", "b", 0, lambda p: p["days"][0]["stops"][1].update(be_by="11:00")), []),
                (("10:00", "b", 0, lambda p: p["days"][0].pop("depart")), []),
                (("10:30", "c", 1), []),
                (("09:00", "c", 1), ["Tour: it is at 09:00, but the plan allows arriving until "
                                     "10:00 (be_by)"])]:
            with self.subTest(args):
                self.assertEqual(self.timed(*args), expected)
        self.assertEqual(self.timed("10:00", status="unbooked", book_by="2026-11-30"), [])
        self.assertEqual(self.timed("10:00", what="Seaview Motel"), [])  # its check-in time

    def test_time_after_the_plan_has_left(self):
        def onward(kind="visit", dwell_min=60, leg=None, **stop):
            """B from 10:01 to 11:01, and then on to A."""
            def change(plan):
                plan["days"][0]["stops"][1].update(kind=kind, dwell_min=dwell_min, **stop)
                plan["days"][0]["stops"].append({"place": "a", "kind": "pass", "leg": {
                    "km": 150, "drive_min": 110, "source": "x"} if leg is None else leg})
                plan["days"][0]["stay"]["place"] = "a"
            return change
        def late_car(plan):  # collected at 23:45, and left at 00:30
            plan["days"][0].update(depart="23:30")
            plan["days"][0]["stops"][0]["dwell_min"] = 60
        def landing(plan):
            plan["days"][0]["stops"][0]["kind"] = "airport"
        def sailing(**leg):
            return onward("pass", be_by="13:00", hours=["13:00", "14:00"],
                          leg={"km": 0, "drive_min": 90, "source": "x", **leg})
        ferry = {"km": 0, "drive_min": 20, "source": "x", "mode": "ferry"}
        left = "Tour: it is at {}, but the plan leaves at {}".format
        open_until = "Tour: it is at {}, but the plan allows arriving until 13:00 (be_by)".format
        for time, place, change, expected in [
                ("16:00", "b", onward(), [left("16:00", "11:01")]), ("11:01", "b", onward(), []),
                ("16:00", "b", None, []),  # dinner in the overnight town
                ("10:00", "b", onward(be_by="11:00"), []),  # a timed entry may allow an hour
                ("16:00", "b", onward(be_by="16:30"), [left("16:00", "11:01")]),
                ("23:45", "a", late_car, []), ("07:00", "a", None, []),
                ("10:00", "a", landing, [left("10:00", "08:00")]),
                ("14:00", "b", sailing(mode="ferry"), []), ("14:00", "b", sailing(), []),
                ("12:00", "b", sailing(mode="ferry"), [open_until("12:00")]),
                ("16:30", "b", sailing(mode="ferry"), [left("16:30", "14:00")]),
                ("12:00", "b", sailing(mode="ride"), [open_until("12:00")]),
                ("12:00", "b", sailing(mode="ferry", km=None), []),  # not measured yet
                ("10:00", "b", onward(be_by="11:00", leg=ferry), []),  # a visit, not the terminal
                ("10:00", "b", onward(be_by="11:00", leg=dict(ferry, mode="ride")), []),
                ("14:00", "b", onward("airport", 20), []),  # someone else's flight
                ("14:00", "b", onward("airport", 20, be_by="13:00"), []),
                ("12:30", "b", onward("airport", 20, be_by="13:00"), [open_until("12:30")])]:
            with self.subTest(time=time, expected=expected):
                self.assertEqual(self.timed(time, place, 0, change), expected)

    def test_moved_time_needs_the_travellers_word(self):
        old, new = clean_plan(), clean_plan()
        old["bookings"] = [{"id": "k", "what": "Tour", "place": "b", "status": "booked",
                            "date": "2026-11-10", "time": "10:00"}]
        new["bookings"] = [{**old["bookings"][0], "time": "14:00"}]
        accepted, reasons, _ = gate(old, new)
        self.assertFalse(accepted)
        self.assertIn("moves booking k 10:00 -> 14:00", reasons[0])
        self.assertTrue(gate(old, new, dropped=["k"])[0])

    def test_unconfirmed_payment_of_a_booking(self):
        for paid, expected in [("pending", [vt.WARN]), (True, []), (False, []), (None, [])]:
            self.assertEqual(self.ticket(status="booked", date="2026-11-10", paid=paid), expected)

    def test_ticket_for_a_dropped_stop(self):
        self.assertEqual(self.ticket(status="booked", place="museum"), [vt.WARN])

    def test_date_is_compared_at_every_kind_of_stop(self):
        for kind in ("pass", "fuel", "overnight"):
            plan = clean_plan()
            plan["days"][0]["stops"][1].update(kind=kind, booking="required")
            plan["bookings"] = [{"id": "k", "what": "Permit", "place": "b", "status": "booked",
                                 "date": "2026-11-13"}]
            self.assertEqual(found(plan, "booking"), [(vt.FAIL, "k")], kind)
            self.assertEqual(found(plan, "booking_rule"), [], kind)

    def test_room_and_flight_for_another_day(self):
        room = {"what": "Seaview Motel, two nights", "place": "b"}  # the night of 10 Nov
        flight = {"what": "Flight home", "place": "c"}  # on 11 Nov
        for item, status, day, expected in [
                (room, "booked", "2026-11-10", []), (room, "booked", "2026-11-11", [vt.FAIL]),
                (room, "unbooked", "2026-11-11", [vt.WARN]),
                (flight, "booked", "2026-11-11", []), (flight, "booked", "2026-11-10", [vt.WARN])]:
            plan = clean_plan()
            plan["bookings"] = [dict(item, id="k", status=status, date=day, book_by="2026-11-09")]
            with self.subTest(item, status=status, day=day):
                self.assertEqual([level for level, _ in found(plan, "booking")], expected)

    def test_dinner_at_the_hotel_is_no_room(self):
        plan = clean_plan()
        plan["bookings"] = [{"id": "k", "what": "Dinner at the Seaview Motel", "place": "b",
                             "status": "booked", "date": "2026-11-11"}]  # the check-out day
        self.assertEqual(found(plan, "booking"), [])
        plan = self.three_nights(11)
        plan["bookings"][0]["what"] = "Seaview Motel dinner"  # on the second night
        self.assertEqual(found(plan, "booking"), [])

    def test_room_named_by_its_beds(self):
        for first, expected in [(10, []), (9, [(vt.FAIL, "k10")])]:
            plan = self.three_nights(10, first=first)
            plan["bookings"][0]["what"] = "Twin room at Seaview Motel"
            self.assertEqual(found(plan, "booking"), expected)

    def three_nights(self, *rows, first=10, **stays):
        """Nights from that day of November in one hotel, and a booking for each row's day."""
        plan = clean_plan()
        night = plan["days"][0]
        for _ in range(2):
            plan["days"].insert(1, {"date": None, "depart": "09:00", "stops": [
                {"place": "b", "kind": "start"}], "stay": dict(night["stay"])})
        for n, day in enumerate(plan["days"]):
            day["date"] = f"2026-11-{first + n:02d}"
            if f"night{n + 1}" in stays:
                day["stay"].update(stays[f"night{n + 1}"])
        plan["bookings"] = [{"id": f"k{day}", "what": "Seaview Motel", "place": "b",
                             "status": "booked", "date": f"2026-11-{day}"} for day in rows]
        return plan

    def test_room_must_cover_the_first_night(self):
        for first, expected in [(10, []), (11, [vt.FAIL]), (9, [vt.FAIL]), (8, [vt.FAIL])]:
            plan = self.three_nights(10, first=first)
            self.assertEqual([level for level, _ in found(plan, "booking")], expected, first)
        message, = (f["message"] for f in run(plan)["findings"] if f["check"] == "booking")
        self.assertEqual(message, "Seaview Motel: booked from 2026-11-10, but the plan arrives on "
                                  "2026-11-08")

    def test_room_that_need_not_cover_the_first_night(self):
        for rows, stays, expected in [
                ((10, 11, 12), {}, []), ((11,), {"night1": {"date": "2026-11-10"}}, []),
                ((11,), {"night1": {"date": "2026-11-11"}}, [(vt.FAIL, "D1 stay")]),
                ((11,), {"night1": {"ref": "R1"}, "night2": {"ref": "R2"}}, []),
                ((12,), {"night2": {"name": "Hillside Inn"}}, []),
                ((11,), {"night1": {"status": "unbooked", "source": "x"}}, [(vt.WARN, "D1 stay")])]:
            with self.subTest(rows=rows, stays=stays):
                self.assertEqual(found(self.three_nights(*rows, **stays), "booking"), expected)

    def test_required_sight_that_is_not_booked(self):
        plan = clean_plan()
        plan["rules"] = {"book_by_warn_days": 0}
        plan["days"][0]["stops"][1]["booking"] = "required"
        plan["bookings"] = [{"id": "k", "what": "Tour", "place": "b", "book_by": "2026-11-10"}]
        self.assertEqual(found(plan, "book_by"), [(vt.WARN, "k")])
        for item, expected in [
                ({"book_by": "2026-12-01", "date": "2026-11-10"}, [vt.FAIL]),  # after the visit
                ({"book_by": "2026-11-11"}, [vt.FAIL]), ({"book_by": "2026-11-10"}, [vt.WARN]),
                ({"book_by": "2026-11-11", "date": "2026-12-20"}, [vt.WARN, vt.FAIL]),
                ({"book_by": "2026-11-10", "date": "2026-11-09"}, [vt.WARN, vt.FAIL]),
                ({"status": "walk_up"}, [vt.UNKNOWN]),
                ({"status": "cancelled"}, [vt.FAIL])]:
            with self.subTest(item):
                self.assertEqual(self.ticket("required", **item), expected)

    def test_each_visit_needs_its_own_ticket(self):
        plan = clean_plan()
        plan["days"][0]["stops"][1].update(kind="visit", dwell_min=30, booking="required")
        plan["days"][1]["stops"][0].update(kind="visit", dwell_min=30, booking="required")
        first, second = ({"id": f"k{day}", "what": "Tour", "place": "b", "status": "booked",
                          "ref": "R1", "date": f"2026-11-{day}"} for day in (10, 11))
        for bookings, expected in [
                ([first], [(vt.UNKNOWN, "D2 B")]),  # it may be a pass for several days
                ([first, second], []), ([second], [(vt.FAIL, "D1 B")]),
                ([dict(first, status="unbooked")], [(vt.FAIL, "D2 B")])]:
            plan["bookings"] = bookings
            self.assertEqual(found(plan, "booking_rule"), expected)


class ConstraintParams(unittest.TestCase):
    def check(self, plan, ctype, **params):
        plan["hard_constraints"] = [{"id": "p", "nl": ctype, "type": ctype, "params": params}]
        return run(plan)["constraints"][0]["status"]

    def tagged(self, *tags, kind="visit"):
        plan = clean_plan()
        plan["places"]["b"]["tags"] = list(tags)
        plan["days"][0]["stops"][1].update(kind=kind, dwell_min=30)
        return plan

    def test_met_and_just_missed(self):
        plan = clean_plan()  # 150 km in 110 min, then 160 km in 115 min
        plan["days"][0]["stops"][1]["dwell_min"] = 45
        plan["days"][0]["stay"]["brand"] = "Accor"
        for ctype, met, missed in [
                ("must_visit", {"place": "b"}, {"place": "d"}),  # d is not on the route
                ("must_stay", {"place": "b"}, {"place": "c"}),
                ("must_stay", {"place": "b", "date": "2026-11-10"},
                 {"place": "b", "date": "2026-11-11"}),
                ("max_daily_km", {"km": 160}, {"km": 159}),
                ("min_daily_km", {"km": 150}, {"km": 151}),
                ("max_daily_drive_min", {"minutes": 115}, {"minutes": 114}),
                ("min_dwell", {"place": "b", "minutes": 45}, {"place": "b", "minutes": 46}),
                ("min_nights_brand", {"brand": "Accor", "nights": 1},
                 {"brand": "Accor", "nights": 2}),
                ("max_nightly_cost", {"amount": 100}, {"amount": 99}),
                ("max_budget", {"amount": 100}, {"amount": 99})]:
            with self.subTest(ctype):
                self.assertEqual(self.check(plan, ctype, **met), "PASS")
                self.assertEqual(self.check(plan, ctype, **missed), vt.FAIL)

    def test_day_without_a_distance_is_unknown(self):
        plan = clean_plan()
        plan["days"][0]["stops"][1]["leg"] = {}
        for ctype, params in [("max_daily_km", {"km": 200}),
                              ("max_daily_drive_min", {"minutes": 120}),
                              ("arrive_between", {"place": "b", "from": "09:00", "to": "11:00"})]:
            self.assertEqual(self.check(plan, ctype, **params), vt.UNKNOWN, ctype)

    def test_avoid_tag_spellings(self):
        for tag, expected in [(["ferry", "boat"], vt.FAIL), ("Boat", vt.FAIL),
                              ("boats", vt.UNKNOWN), ("scenic_flight", "PASS")]:
            self.assertEqual(self.check(self.tagged("boat"), "avoid_tag", tag=tag), expected, tag)
        self.assertEqual(self.check(self.tagged("boat", kind="pass"), "avoid_tag", tag="boat"),
                         vt.FAIL)
        plan = self.tagged()
        plan["places"]["b"]["tags"] = "long_walk, Boat"  # one text instead of a list
        for tag, expected in [("boat", vt.FAIL), ("beach,boat", vt.FAIL), ("beach, ", "PASS")]:
            self.assertEqual(self.check(plan, "avoid_tag", tag=tag), expected, tag)

    def test_params_that_cannot_match(self):
        for ctype, params, expected in [
                ("no_visits_on", {"date": "28 Dec"}, vt.FAIL),
                ("no_visits_on", {"date": "2025-01-06"}, vt.UNKNOWN),
                ("no_visits_on", {"date": "2026-11-11"}, "PASS"),
                ("must_stay", {"place": "b", "on": "2026-11-11"}, vt.FAIL),
                ("max_daily_km", {"km": "200"}, vt.FAIL),
                ("avoid_tag", {"tag": [1]}, vt.FAIL),
                ("min_nights_brand", {"brand": 5, "nights": 1}, vt.FAIL),
                ("max_daily_km", {}, vt.FAIL)]:
            with self.subTest(ctype, **params):
                self.assertEqual(self.check(clean_plan(), ctype, **params), expected)

    def test_arrive_between(self):
        loop = clean_plan()  # leaves A at 08:00 on day 1, is back there at 10:06 on day 2
        loop["days"][1]["stops"][1].update(place="a")
        for window, expected in [(("07:00", "09:00"), vt.FAIL), (("9:30", "11:00"), "PASS"),
                                 (("08:00", "9:30"), vt.FAIL), (("9:00", "12:00"), "PASS")]:
            params = {"place": "a", "from": window[0], "to": window[1]}
            self.assertEqual(self.check(loop, "arrive_between", **params), expected, window)
        self.assertEqual(self.check(loop, "arrive_between", **params, date="2026-11-10"), vt.FAIL)
        with self.assertRaises(vt.PlanError):
            self.check(loop, "arrive_between", **{**params, "to": "noon"})

    def test_arrive_between_around_midnight(self):
        plan = clean_plan()
        for depart, window, expected in [  # arrives 00:29 the next day, or 21:33
                ("22:28", ("00:00", "10:00"), vt.FAIL), ("22:28", ("20:00", "01:00"), "PASS"),
                ("19:32", ("20:00", "01:00"), "PASS"), ("19:32", ("22:00", "01:00"), vt.FAIL),
                ("22:28", ("20:00", "24:00"), vt.FAIL), ("19:32", ("20:00", "00:00"), "PASS")]:
            plan["days"][0]["depart"] = depart
            for day in ({}, {"date": "2026-11-10"}):
                with self.subTest(depart=depart, window=window, **day):
                    self.assertEqual(self.check(plan, "arrive_between", place="b", **day,
                                                **dict(zip(("from", "to"), window))), expected)

    def test_no_drive_after_dark(self):
        """The traveller's word counts, whatever the rules and night_ok allow."""
        def outcome(plan, **params):
            plan["hard_constraints"] = [{"id": "p", "nl": "no night drives", "params": params,
                                         "type": "no_drive_after_dark"}]
            result = run(plan)
            return result["constraints"][0]["status"], sum(
                f["level"] == vt.FAIL for f in result["findings"])
        late = clean_plan()
        late["days"][0]["depart"] = "19:00"  # arrives 21:01, sunset 19:52
        late["days"][0]["stay"]["check_in_until"] = "always"
        allowed, off, early = (copy.deepcopy(late) for _ in range(3))
        allowed["days"][0]["stops"][1]["leg"]["night_ok"] = True
        allowed["rules"] = {"night_ok_max_min": 240}
        off["rules"] = {"no_drive_after_sunset": False, "no_drive_before_sunrise": False}
        early["days"][0]["depart"] = "04:00"
        early["rules"] = {"no_drive_before_sunrise": False}
        for plan in (late, allowed, off, early):
            self.assertEqual(outcome(plan), (vt.FAIL, 1))  # one drive, one finding
        self.assertEqual(outcome(clean_plan()), ("PASS", 0))
        self.assertEqual(outcome(clean_plan(), buffer_min=593), (vt.FAIL, 1))  # D1 has 592
        self.assertEqual(outcome(clean_plan(), buffer_min="1 h"), (vt.FAIL, 1))  # what does it say?
        for gap in (lambda p: p["days"][0].pop("depart"), lambda p: p["places"]["b"].pop("lat")):
            plan = clean_plan()
            gap(plan)
            self.assertEqual(outcome(plan), (vt.UNKNOWN, 0))
        plan["days"][0]["stops"][1]["leg"]["mode"] = "ride"
        plan["days"][1]["stops"][1]["leg"]["mode"] = "ferry"
        self.assertEqual(outcome(plan), ("PASS", 0))  # nobody drives

    def test_budget(self):
        plan = clean_plan()  # one night at 100
        for extras, expected in [([], "PASS"), ([{"what": "car", "cost": 300}], "PASS"),
                                 ([{"what": "car", "cost": 500}], vt.FAIL),
                                 ([{"what": "car", "amount": 300}], vt.UNKNOWN),
                                 ([{"what": "car", "cost": 1, "currency": "USD"}], vt.UNKNOWN)]:
            plan["extra_costs"] = extras
            self.assertEqual(self.check(plan, "max_budget", amount=500, currency="AUD"), expected)
        plan["extra_costs"] = [{"what": "car", "cost": 300}]
        for row, expected in [
                ({"cost": 100}, "PASS"), ({"cost": 101}, vt.FAIL), ({"cost": 0}, "PASS"),
                ({}, vt.UNKNOWN),
                ({"cost": 101, "status": "unbooked", "book_by": "2026-11-30"}, vt.FAIL),
                ({"status": "unbooked", "book_by": "2026-11-30"}, vt.UNKNOWN),
                ({"status": "walk_up"}, vt.UNKNOWN), ({"status": "cancelled"}, "PASS"),
                ({"cost": 101, "status": "cancelled"}, "PASS"),
                ({"cost": 101, "what": "Seaview Motel"}, "PASS"),  # the stay's own room
                ({"cost": 1, "currency": "USD"}, vt.UNKNOWN)]:
            plan["bookings"] = [{"what": "Tour", "place": "b", "status": "booked", **row}]
            self.assertEqual(self.check(plan, "max_budget", amount=500, currency="AUD"), expected,
                             row)
        plan["days"][0]["stay"]["currency"] = "USD"
        self.assertEqual(self.check(plan, "max_nightly_cost", amount=350, currency="AUD"),
                         vt.UNKNOWN)


class Names(unittest.TestCase):
    """A misspelt name must not switch a check off in silence."""

    def fields(self, change):
        plan = clean_plan()
        change(plan)
        return [(f["level"], f["message"]) for f in run(plan)["findings"]
                if f["check"] == "fields"]

    def test_unknown_names_are_one_warning(self):
        def change(plan):
            plan["rules"] = {"sunset_buffer": 240}
            plan["days"][0]["stops"][1].update(arrive_by="06:00", photo="x", x_mine=1)
            plan["preferences"] = {"hotel_brand": "Accor", "pace": "slow"}
        (level, message), = self.fields(change)
        self.assertEqual(level, vt.WARN)
        for text in ("sunset_buffer (did you mean sunset_buffer_min?)", "arrive_by (did you mean "
                     "be_by?)", "photo", "hotel_brand (did you mean hotel_brands?)"):
            self.assertIn(text, message)
        def swapped(plan):
            plan["bookings"] = [{"id": "k", "what": "Tour", "palce": "b", "dtae": "2026-11-13",
                                 "status": "booked"}]
            plan["days"][0]["stops"][1]["leg"]["form"] = "c"
        (_, letters), = self.fields(swapped)
        for text in ("palce (did you mean place?)", "dtae (did you mean date?)",
                     "leg.form (did you mean from?)"):
            self.assertIn(text, letters)
        self.assertNotIn("x_mine", message)
        self.assertNotIn("pace", message)

    def test_field_nobody_reads_can_have_any_type(self):
        (level, message), = self.fields(
            lambda p: p["days"][0]["stops"][1].update(closed=["Mon"], cost="free"))
        self.assertEqual((level, "stops.closed, stops.cost" in message), (vt.WARN, True))

    def test_harmless_extras_are_quiet(self):
        self.assertEqual(self.fields(lambda p: p["vehicle"].update(drivers=2)), [])

    def test_number_in_the_wrong_block_is_named(self):
        (level, message), = self.fields(lambda p: p["vehicle"].update(fuel_left_km=150))
        self.assertEqual((level, "vehicle.fuel_left_km" in message), (vt.WARN, True))

    def test_unknown_stop_kind_is_unknown(self):
        for kind in ("sight", "Visit", None):
            found_ = self.fields(lambda p: p["days"][0]["stops"][1].update(kind=kind))
            self.assertEqual([level for level, _ in found_], [vt.UNKNOWN])


class UnderWay(unittest.TestCase):
    """Days before today are done, once the trip has started."""

    def plan(self):
        """Out to B, a day around it and two more, each with 150 km."""
        plan = clean_plan()
        plan["days"][0]["stops"][1].update(refuel=True)
        loop = {"depart": "08:00", "stay": dict(plan["days"][0]["stay"]), "stops": [
            {"place": "b", "kind": "start"},
            {"place": "a", "kind": "visit", "dwell_min": 30, "hours": "always", "booking": "none",
             "leg": {"km": 150, "drive_min": 110, "source": "x"}},
            {"place": "b", "kind": "overnight", "refuel": True, "hours": "always",
             "leg": {"km": 150, "drive_min": 110, "source": "x"}}]}
        plan["days"][1:1] = [dict(copy.deepcopy(loop), date=f"2026-11-{day}") for day in (11, 12)]
        plan["days"][3]["date"] = "2026-11-13"
        return plan

    def on(self, plan, day):
        return vt.Checker(plan, date(2026, 11, day)).run()

    def test_only_while_the_trip_lasts(self):
        plan = self.plan()
        plan["days"][0]["stay"]["check_in_until"] = "09:00"
        for day, done, late in [(9, 0, True), (10, 0, True), (11, 1, False), (13, 3, False),
                                (14, 0, True)]:
            result = self.on(plan, day)
            self.assertEqual((result["days_done"], has(result, vt.FAIL, "check_in")), (done, late))

    def test_trip_level_lists_start_today(self):
        plan = self.plan()
        plan["hard_constraints"] = [
            {"id": "km", "nl": "x", "type": "max_daily_km", "params": {"km": 200}},
            {"id": "tag", "nl": "x", "type": "avoid_tag", "params": {"tag": "cave"}},
            {"id": "off", "nl": "x", "type": "no_visits_on", "params": {"date": "2026-11-12"}},
            {"id": "see", "nl": "x", "type": "must_visit", "params": {"place": "a"}}]
        plan["places"]["a"]["tags"] = ["cave"]
        for stop in (stop for day in plan["days"][1:3] for stop in day["stops"][1:]):
            stop["leg"].update(via=["95 (44 km)"], drive_min=125, ferry_min=5)
        plan["days"][1]["stops"][1]["hours"] = ["08:00", "17:00"]
        before, after = self.on(plan, 12), self.on(plan, 13)
        def status(result):
            return {c["id"]: c["status"] for c in result["constraints"]}
        self.assertEqual(status(before), {"km": vt.FAIL, "tag": vt.FAIL, "off": vt.FAIL,
                                          "see": "PASS"})
        self.assertEqual(status(after), dict.fromkeys(("km", "tag", "off", "see"), "PASS"))
        self.assertEqual({f["check"] for f in before["findings"]} & {"ferry", "roads", "hours"},
                         {"ferry", "roads"})
        self.assertEqual({f["check"] for f in after["findings"]} & {"ferry", "roads", "hours"},
                         set())
        self.assertEqual([result["metrics"]["longest_day_drive_min"]
                          for result in (before, after)], [240, 115])
        self.assertEqual(before["metrics"]["total_km"], after["metrics"]["total_km"])

    def test_question_about_a_place_is_asked_again(self):
        plan = self.plan()
        del plan["places"]["b"]["lat"]
        self.assertEqual([(f["check"], f["day"]) for f in self.on(plan, 11)["findings"]
                          if f["level"] == vt.UNKNOWN], [("daylight", 2)])

    def test_bookings_that_are_over(self):
        plan = self.plan()
        plan["places"]["m"] = dict(plan["places"]["a"], name="M")
        plan["days"][0]["stops"].insert(1, {"place": "m", "kind": "pass", "leg": {
            "km": 1, "drive_min": 1, "source": "x"}})
        for place, day, today, expected in [
                ("m", "2026-11-10", 10, 1), ("m", "2026-11-10", 11, 0), ("b", "2026-11-09", 11, 1),
                ("m", "2026-11-11", 11, 1), ("m", "2026-11-12", 11, 1), ("m", None, 11, 1)]:
            plan["bookings"] = [{"id": "k", "what": "Tour", "place": place, "date": day,
                                 "status": "unbooked", "book_by": "2026-11-01"}]
            count = sum(f["check"] == "book_by" for f in self.on(plan, today)["findings"])
            self.assertEqual(count, expected, (place, day, today))

    def test_used_ticket_with_the_days_done_given(self):
        plan = clean_plan()
        plan["bookings"] = [{"id": "k", "what": "Tour", "place": "a", "status": "booked",
                             "date": "2026-11-09"}]
        plan["days"][0]["stops"][0]["kind"] = "visit"
        for done, expected in [(0, [(vt.FAIL, "k")]), (1, [])]:
            checker = vt.Checker(plan, date.min)  # as choose_nights.py does
            checker.days_done = done
            self.assertEqual([(f["level"], f["where"]) for f in checker.run()["findings"]
                              if f["item"] == "k"], expected)

    def test_fuel_counts_every_day(self):
        plan = self.plan()  # usable range 280 km
        for day in plan["days"]:
            for stop in day["stops"]:
                stop.pop("refuel", None)
        def fuel():
            return [(f["level"], f["day"]) for f in self.on(plan, 12)["findings"]
                    if f["check"] == "fuel"]
        self.assertEqual(fuel(), [(vt.FAIL, 3)])  # dry since day 2, and still not refuelled
        plan["days"][2]["fuel_left_km"] = 350
        self.assertEqual(fuel(), [(vt.FAIL, 3)])
        plan["days"][2]["stops"][1].update(kind="pass", refuel=True)
        self.assertEqual(fuel(), [(vt.FAIL, 4)])
        plan["days"][3]["stops"][0].update(refuel=True, hours="always")
        self.assertEqual(fuel(), [])
        plan["days"][1]["stops"][1]["leg"] = {}  # nobody knows how far that was
        self.assertEqual(fuel(), [])
        del plan["days"][2]["fuel_left_km"]
        self.assertEqual(fuel(), [(vt.UNKNOWN, 3)])

    def test_gate_measures_what_is_left(self):
        old = self.plan()
        old["days"][1]["stops"][1]["leg"]["drive_min"] = 130  # the longest day, and it is over
        new = copy.deepcopy(old)
        new["days"][2]["stops"][1]["leg"]["drive_min"] = 107
        for day, expected in [(11, False), (12, True)]:
            results = [(plan, self.on(plan, day)) for plan in (old, new)]
            self.assertIs(vt.compare(*results)[0], expected, day)


class Backups(unittest.TestCase):
    def check(self, backup=None, today=TODAY, plan=None, **item):
        """The findings and the result for a plan with one backup plan next to it."""
        plan = plan or clean_plan()
        plan["contingencies"] = ["a loose note", {"risk": "Pass closed", **item}]
        with tempfile.TemporaryDirectory() as tmp:
            for name, content in (("trip.json", plan), ("b.json", backup)):
                if content is not None:
                    with open(os.path.join(tmp, name), "w", encoding="utf-8") as handle:
                        json.dump(content, handle)
            _, result = vt.evaluate(os.path.join(tmp, "trip.json"), today)
        self.assertNotIn(tmp, json.dumps(result))
        return [(f["level"], f["message"]) for f in result["findings"]
                if f["check"] == "backup"], result

    def test_backup_file_is_checked(self):
        late, unsure = clean_plan(), clean_plan()
        late["days"][0]["depart"] = "19:00"
        unsure["facts"][0]["status"] = "unverified"
        late["contingencies"] = [{"plan_file": "b.json"}]  # its own backups don't count
        unseen = clean_plan()
        unseen["days"][0]["stops"][1]["leg"]["via"] = ["C149 (40 km)"]
        for backup, level, text, verdict in [
                (clean_plan(), None, "", "PASS"),
                (late, vt.WARN, "backup plan b.json fails: B: arrives 21:01, sunset 19:52, limit "
                 "is 30 min before sunset and 1 more", "FAIL"),
                (unsure, vt.WARN, "backup plan b.json leaves open: not verified: x", "UNVERIFIED"),
                (unseen, vt.WARN, "backup plan b.json leaves open: no road check recorded for "
                 "these dates: look for seasonal closures, roadworks and gravel on C149",
                 "UNVERIFIED"),
                (None, vt.UNKNOWN, "b.json can't be read", None),
                ({"days": []}, vt.UNKNOWN, "b.json can't be read", None)]:
            findings, result = self.check(backup, plan_file="b.json")
            with self.subTest(text):
                self.assertEqual([f[0] for f in findings], [level] if level else [])
                self.assertTrue(all(message.endswith(text) for _, message in findings), findings)
                self.assertEqual(result["backups"],
                                 [{"index": 1, "file": "b.json", "verdict": verdict}])

    def test_open_items_of_the_plan_itself_are_not_repeated(self):
        plan, backup = clean_plan(), clean_plan()
        for each in (plan, backup):
            each["facts"][0]["status"] = "unverified"
            del each["days"][0]["stay"]["check_in_until"]
        findings, result = self.check(backup, plan=plan, plan_file="b.json")
        self.assertEqual((findings, result["backups"][0]["verdict"]), ([], "UNVERIFIED"))
        backup["days"][0]["stops"][1]["kind"] = "visit"
        del backup["places"]["b"]["name"]
        (level, message), = self.check(backup, plan=plan, plan_file="b.json")[0]
        self.assertEqual((level, message), (vt.WARN, "backup plan b.json leaves open: b: no time "
                                            "allowed for this stop (dwell_min) and 2 more"))

    def test_open_item_about_no_place_in_particular(self):
        def unsure_pump(name):
            plan = clean_plan()
            plan["vehicle"]["range_km"] = 320
            plan["places"]["b"]["name"] = name
            del plan["days"][0]["stops"][1]["hours"]
            return plan
        self.assertEqual(self.check(unsure_pump("B"), plan=unsure_pump("B"),
                                    plan_file="b.json")[0], [])
        (level, message), = self.check(unsure_pump("Z"), plan=unsure_pump("B"),
                                       plan_file="b.json")[0]
        self.assertEqual((level, "leaves open: pump hours" in message, ": Z; " in message),
                         (vt.WARN, True, True), message)

        def untimed_charger(name):
            plan = clean_plan()
            plan["vehicle"]["charge_to_pct"] = 80
            plan["places"]["c"]["name"] = name
            plan["days"][0]["stops"].insert(1, {
                "place": "c", "kind": "fuel", "refuel": True, "hours": "always",
                "leg": {"km": 30, "drive_min": 30, "source": "x"}})
            return plan
        (_, message), = self.check(untimed_charger("Z"), plan=untimed_charger("C"),
                                   plan_file="b.json")[0]
        self.assertIn("leaves open: charging time not recorded: Z", message)

    def test_plan_is_no_backup_of_itself(self):
        for name in ("trip.json", "./trip.json"):
            findings, result = self.check(plan_file=name)
            self.assertEqual(findings, [(vt.UNKNOWN, "plan_file is this plan itself")])
            self.assertEqual(result["backups"], [{"index": 1, "file": name, "verdict": None}])

    def test_gate_sees_a_repaired_backup(self):
        plan = dict(clean_plan(), contingencies=[{"risk": "Pass closed", "plan_file": "b.json"}])
        late, unsure = clean_plan(), clean_plan()
        late["days"][0]["depart"] = "19:00"
        unsure["facts"][0]["status"] = "unverified"
        failing, unverified = ((plan, self.check(backup, plan_file="b.json")[1])
                               for backup in (late, unsure))
        self.assertEqual(vt.compare(failing, unverified),
                         (True, ["reduces WARN backup at Pass closed"], []))
        accepted, _, (worse,) = vt.compare(unverified, failing)
        self.assertFalse(accepted)
        self.assertIn("increases WARN backup at Pass closed: backup plan b.json fails: ", worse)
        gone = self.check()[1]
        for items, expected in [([], False), ([{"risk": "Pass closed"}], False),
                                ([{"risk": "Pass closed", "plan_file": "b2.json"}], True)]:
            accepted, reasons, _ = vt.compare(failing, (dict(plan, contingencies=items), gone))
            self.assertEqual((accepted, "no longer checked: Pass closed (backup)" in reasons),
                             (expected, not expected), items)
        self.assertTrue(vt.compare(failing, (dict(plan, contingencies=5), gone),
                                   user_requested=True)[0])

    def test_date_to_decide_by(self):
        for decide_by, expected in [("2026-11-03", [vt.WARN]), ("2026-11-04", []),
                                    ("the evening before", []), (None, [])]:
            findings, result = self.check(decide_by=decide_by)
            self.assertEqual([level for level, _ in findings], expected, decide_by)
            self.assertEqual(result["backups"], [])

    def test_bad_file_name(self):
        with self.assertRaisesRegex(vt.PlanError, r"contingencies\[1\]: plan_file"):
            self.check(plan_file=5)


class Result(unittest.TestCase):
    """What render_report.py reads."""

    def test_findings_say_where_and_how_much(self):
        plan = clean_plan()
        plan["days"][0]["stay"]["check_in_until"] = "09:00"
        plan["facts"][0]["status"] = "unverified"
        result = run(plan)
        late, fact = (next(f for f in result["findings"] if f["check"] == check)
                      for check in ("check_in", "fact"))
        self.assertEqual((late["day"], late["place"], late["item"], late["amount"]),
                         (1, "b", None, 61))
        self.assertEqual((fact["day"], fact["place"], fact["item"]), (None, None, "f1"))

    def test_metrics_and_changed_rules(self):
        plan = clean_plan()
        plan["rules"] = {"sunset_buffer_min": 60, "fuel_reserve_pct": 20}
        plan["days"][1]["stops"][1]["leg"] = {}
        result = run(plan)
        self.assertEqual(result["rules_changed"],
                         [{"rule": "sunset_buffer_min", "default": 30, "value": 60}])
        self.assertEqual(result["metrics"]["legs_missing"], 1)
        self.assertEqual(result["metrics"]["total_drive_min"], 110)
        self.assertIsNone(result["metrics"]["brand_nights"])


class Helpers(unittest.TestCase):
    """Used by the other scripts too."""

    def test_is_room(self):
        stay = {"name": "Seaview Motel", "place": "b", "ref": "R1"}
        for booking, expected in [
                ({"what": "seaview motel, 2 nights"}, True), ({"what": "Seaview"}, True),
                ({"what": "Room", "ref": "r1"}, True), ({"what": "Dinner"}, False),
                ({"what": "Dinner", "ref": ""}, False), ({}, False),
                ({"what": "Dinner at the Seaview Motel"}, False),
                ({"what": "Christmas dinner, Seaview Motel"}, False),
                ({"what": "Room at the Seaview Motel"}, True),
                ({"what": "Hotel: Seaview Motel"}, True),
                ({"what": "2 nights, Seaview Motel"}, True),
                ({"what": "Twin room at Seaview Motel"}, True),
                ({"what": "Family room, Seaview Motel, 2 nights"}, True),
                ({"what": "Two nights at the Seaview Motel"}, True),
                ({"what": "1 room, 3 nights, Seaview Motel"}, True),
                ({"what": "Seaview Motel (2 nights)"}, True),
                ({"what": "Seaview Motel, 2x queen"}, True),
                ({"what": "Seaview Motel dinner"}, False),
                ({"what": "Seaview Motel parking"}, False),
                ({"what": "Seaview Motel spa"}, False),
                ({"what": "Seaview Motel Christmas dinner"}, False),
                ({"what": "Parking, 2 nights, Seaview Motel"}, False),
                ({"what": "Seaview Motel", "place": "c"}, False),
                ({"what": "Seaview Motel", "status": "cancelled"}, False)]:
            with self.subTest(booking):
                self.assertIs(vt.is_room({"place": "b", **booking}, stay), expected)
        self.assertFalse(vt.is_room({"place": "b", "what": "Room"}, {"place": "b", "name": ""}))
        self.assertFalse(vt.is_room({"place": "b", "what": "The Inner Harbour cruise"},
                                    {"place": "b", "name": "The Inn"}))

    def test_brands_of(self):
        plan = clean_plan()
        self.assertEqual(vt.brands_of(plan), [])
        plan["preferences"] = {"hotel_brands": "Accor"}
        plan["hard_constraints"] += [
            {"id": str(n), "nl": "x", "type": "min_nights_brand", "params": params}
            for n, params in enumerate([{"brand": ["IHG", "Accor"]}, {"brand": 5}, None])]
        self.assertEqual(vt.brands_of(plan), ["Accor", "IHG"])

    def test_check_coordinates(self):
        vt.check_coordinates("a", {"lat": -90, "lon": 180})
        vt.check_coordinates("a", {})
        for key, value in [("lat", "-38.14"), ("lat", 90.1), ("lon", -180.1), ("lon", True)]:
            with self.assertRaisesRegex(vt.PlanError, f"place gee: {key}"):
                vt.check_coordinates("gee", {"lat": 1, "lon": 1, key: value})

    def test_is_session(self):
        for hours, dwell, expected in [(["10:40", "11:25"], 45, True), ("always", 45, False),
                                       (["23:30", "00:15"], 45, True),
                                       (["09:00", "17:00"], 45, False),
                                       ([["10:40", "11:25"]], 45, False)]:
            self.assertIs(vt.is_session({"hours": hours, "dwell_min": dwell}), expected)


class Documented(unittest.TestCase):
    """plan-format.md says what the checker does, and SKILL.md which version it is."""

    def read(self, *path):
        skill = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        with open(os.path.join(skill, *path), encoding="utf-8") as handle:
            return handle.read()

    def test_version_of_the_skill(self):
        try:
            plugin = json.loads(self.read("..", "..", ".claude-plugin", "plugin.json"))
        except OSError:
            self.skipTest("the skill was copied without the plugin")
        self.assertIn(f'\n  version: "{plugin["version"]}"\n', self.read("SKILL.md"))

    def rows(self, heading):
        """{first cell: second cell} of the table that starts with this heading."""
        table = self.read("references", "plan-format.md").split(heading)[1].split("\n\n")[0]
        cells = [line.split(" | ") for line in table.splitlines()[2:]]
        return {name: row[1] for row in cells for name in re.findall(r"`(\w+)`", row[0])}

    def test_defaults_of_the_rules(self):
        documented = self.rows("| Rule | Default |")
        self.assertEqual({name: json.loads(value) for name, value in documented.items()},
                         vt.DEFAULT_RULES)

    def test_constraint_types(self):
        documented = {name: set(re.findall(r"`(\w+)`", params))
                      for name, params in self.rows("| Type | Params |").items()}
        self.assertEqual(documented, {name: {*needed, *optional}
                                      for name, (needed, optional) in vt.PARAMS.items()})
        for name in documented:
            self.assertTrue(hasattr(vt.Checker, f"c_{name}"), name)


class CommandLine(unittest.TestCase):
    def call(self, plan, *args, baseline=None):
        with tempfile.TemporaryDirectory() as tmp:
            paths = []
            for n, content in enumerate(p for p in (plan, baseline) if p is not None):
                paths.append(os.path.join(tmp, f"{n}.json"))
                with open(paths[-1], "w", encoding="utf-8") as handle:
                    json.dump(content, handle)
            argv = ["verify_trip.py", paths[0], "--today", "2026-11-04", *args]
            if baseline is not None:
                argv += ["--baseline", paths[1]]
            out, err = io.StringIO(), io.StringIO()
            with mock.patch.object(sys, "argv", argv), contextlib.redirect_stdout(out), \
                    contextlib.redirect_stderr(err):
                code = vt.main()
        return code, out.getvalue(), err.getvalue()

    def test_exit_code_says_the_verdict(self):
        for depart, code, verdict in [("08:00", 0, "PASS"), ("19:00", 1, "FAIL"),
                                      (None, 2, "UNVERIFIED")]:
            plan = clean_plan()
            plan["days"][0]["depart"] = depart
            got, out, _ = self.call(plan)
            self.assertEqual((got, f"VERDICT: {verdict}" in out), (code, True), depart)
            self.assertEqual("[daylight] D1 B: arrives 21:01" in out, code == 1)
            self.assertEqual(json.loads(self.call(plan, "--json")[1])["verdict"], verdict)

    def test_a_finding_of_each_level_is_printed(self):
        plan = clean_plan()
        plan["days"][0]["stay"].update(check_in_until=None, paid="pending")
        plan["days"][1]["stops"][1]["be_by"] = "07:00"
        out = self.call(plan)[1]
        for level, line in [("FAIL", "[be_by] D2 C: arrives 07:36, must be there by 07:00"),
                            ("UNKNOWN", "[check_in] D1 stay: Seaview Motel: latest check-in not "
                             "confirmed"),
                            ("WARN", "[booking] D1 stay: Seaview Motel: booked, but payment is not "
                             "confirmed")]:
            self.assertIn(f"\n{level}\n   {line}\n", out)

    def test_done_days_and_other_modes_are_printed(self):
        plan = clean_plan()
        plan["days"][1]["stops"][1]["leg"]["mode"] = "ferry"
        out = self.call(plan, "--today", "2026-11-11")[1]
        self.assertIn("\nD1 is done and was not checked\n", out)
        self.assertRegex(out, r"C  ferry\n")
        plan["days"][1]["stops"][1]["place"] = "b"
        plan["days"].append(dict(copy.deepcopy(plan["days"][0]), date="2026-11-12"))
        self.assertIn("\nD1-D2 are done and were not checked\n",
                      self.call(plan, "--today", "2026-11-12")[1])

    def test_sunset_is_printed(self):
        plan = clean_plan()
        plan["days"][0]["depart"] = "17:15"
        out = self.call(plan)[1]
        self.assertIn("tightest sunset margin 7 min (to the limit, 30 min before sunset)\n", out)
        self.assertIn("\nD1 2026-11-10: 150 km, 1h50 driving, sunset 19:52\n", out)
        plan["rules"] = {"sunset_buffer_min": 0}
        self.assertIn("margin 37 min (to the limit, 0 min before sunset)\n", self.call(plan)[1])
        for place in plan["places"].values():
            del place["lat"]
        out = self.call(plan)[1]
        self.assertIn("tightest sunset margin unknown\n", out)
        self.assertIn("\nD1 2026-11-10: 150 km, 1h50 driving\n", out)

    def test_plan_is_no_baseline_of_itself(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "trip.json")
            with open(path, "w", encoding="utf-8") as handle:
                json.dump(clean_plan(), handle)
            argv = ["verify_trip.py", path, "--baseline", os.path.join(tmp, ".", "trip.json")]
            err = io.StringIO()
            with mock.patch.object(sys, "argv", argv), contextlib.redirect_stderr(err):
                self.assertEqual(vt.main(), 3)
        self.assertIn("--baseline is the plan itself", err.getvalue())

    def test_changed_rules_are_printed(self):
        plan = clean_plan()
        plan["rules"] = {"fuel_reserve_pct": 0}
        self.assertIn("fuel_reserve_pct 20 -> 0", self.call(plan)[1])

    def test_gate_prints_the_verdict(self):
        late = clean_plan()
        late["days"][0]["depart"] = "19:00"
        code, out, _ = self.call(late, baseline=clean_plan())
        self.assertEqual(code, 4)
        self.assertTrue(out.startswith("REJECTED\n   introduces FAIL daylight"))
        self.assertIn("VERDICT: FAIL", out)
        self.assertIn("only corrects a wrong fact", out)
        early = clean_plan()
        early["days"][0]["depart"] = "18:00"
        out = self.call(late, "--user-requested", baseline=early)[1]
        self.assertIn("increases FAIL daylight", out)
        self.assertIn("only corrects a wrong fact", out)
        early["days"][1]["stops"][1]["be_by"] = "11:00"
        code, out, _ = self.call(early, baseline=late)
        self.assertEqual(code, 0)
        self.assertRegex(out, r"^ACCEPTED\n   reduces FAIL daylight at D1 B by 60\n")
        self.assertIn("\ngot worse:\n   be_by at c 10:00 -> 11:00\nVERDICT: FAIL", out)
        self.assertNotIn("only corrects a wrong fact", out)
        code, out, _ = self.call(late, "--user-requested", "--json", baseline=late)
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out), {
            "accepted": True, "reasons": ["requested by the traveller, and nothing regressed"],
            "worse": [], "verdict": "FAIL", "counts": {"FAIL": 2, "UNKNOWN": 0, "WARN": 1}})

    def test_bad_input_is_never_a_verdict(self):
        code, _, err = self.call(clean_plan(), "--today", "tomorrow")
        self.assertEqual((code, "--today" in err), (3, True))
        code, _, err = self.call([])
        self.assertEqual((code, "INVALID PLAN" in err), (3, True))
        plan = clean_plan()
        for window in (["09:00"], [], [9, 17]):
            plan["rules"] = {"unknown_hours_window": window}
            code, _, err = self.call(plan, baseline=clean_plan())
            self.assertEqual((code, "unknown_hours_window" in err), (3, True), window)

    def test_any_place_name_can_be_printed(self):
        raw = io.BytesIO()
        console = io.TextIOWrapper(raw, encoding="cp1252")
        with mock.patch.object(sys, "stdout", console):
            vt.utf8_output()
            print("Taupō → 東京", flush=True)
        self.assertEqual(raw.getvalue().decode("utf-8").strip(), "Taupō → 東京")


class InvalidPlans(unittest.TestCase):
    def check_invalid(self, plan):
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as handle:
            json.dump(plan, handle)
        self.addCleanup(os.unlink, handle.name)
        with self.assertRaises(vt.PlanError) as raised:
            vt.evaluate(handle.name, TODAY)
        return str(raised.exception)

    def test_no_days(self):
        self.check_invalid({"places": {}, "days": []})

    def test_undefined_place(self):
        plan = clean_plan()
        plan["days"][0]["stops"][0]["place"] = "nowhere"
        self.check_invalid(plan)

    def test_bad_time_zone(self):
        plan = clean_plan()
        plan["places"]["a"]["tz"] = "Mars/Olympus"
        self.assertIn("Mars/Olympus", self.check_invalid(plan))

    def test_computer_without_time_zone_data(self):
        with mock.patch.object(vt, "ZoneInfo", side_effect=vt.ZoneInfoNotFoundError):
            self.assertIn("pip install tzdata", self.check_invalid(clean_plan()))

    def test_bad_values_name_their_field(self):
        stop, leg, stay = (lambda p: p["days"][0]["stops"][1],
                           lambda p: p["days"][0]["stops"][1]["leg"],
                           lambda p: p["days"][0]["stay"])
        for block, field, value in [
                (leg, "drive_min", -60), (leg, "km", "70"), (leg, "km", float("nan")),
                (leg, "night_ok", "no"), (stop, "dwell_min", -5), (stop, "be_by", "25:00"),
                (stop, "hours", ["9am", "17:00"]), (stop, "hours", ["09:00", "09:60"]),
                (stop, "hours", []), (stop, "refuel", "no"), (stop, "last_entry", "late"),
                (stop, "hours", [["09:00", "12:00"], ["14:00"]]), (stop, "booking", "maybe"),
                (lambda p: p["days"][0], "date", "10 Nov"), (lambda p: p["days"][0], "stops", []),
                (stay, "check_in_until", "24h"), (stay, "status", "confirmed"),
                (stay, "status", ["booked"]), (stop, "closed_on", [3]),
                (lambda p: p["places"]["a"], "name", 5), (lambda p: p["places"]["a"], "tags", [1]),
                (stay, "cost", "100"), (lambda p: p["places"]["a"], "lat", 138.6),
                (lambda p: p["days"][0], "depart", "8am"),
                (lambda p: p["rules"], "sunset_buffer_min", "60"),
                (lambda p: p["rules"], "no_drive_after_sunset", 0),
                (leg, "mode", "flight"), (leg, "closed", True), (leg, "via", [939]),
                (leg, "ferry_min", "45"), (lambda p: p["days"][0], "fuel_left_km", -1),
                *((lambda p: p["vehicle"], "charge_to_pct", value) for value in (0, 101, "80")),
                (lambda p: p, "preferences", ["x"]), (lambda p: p, "rules", ["x"]),
                (stay, "check_in_from", "3pm"), (stay, "sleeps", "two"), (stay, "source", ["x"]),
                (lambda p: p["bookings"][0], "time", "noon"),
                (lambda p: p["bookings"][0], "status", "confirmed")]:
            plan = dict(clean_plan(), rules={}, bookings=[{"id": "k", "what": "x",
                                                           "status": "walk_up"}])
            block(plan)[field] = value
            with self.subTest(field=field, value=value):
                self.assertIn(field, self.check_invalid(plan))

    def test_bad_requirements_are_named(self):
        rule = clean_plan()["hard_constraints"][0]
        for items, name in [(["max 200 km"], "max 200 km"), ([dict(rule, params="200 km")], "c1"),
                            ([dict(rule, type=["max_daily_km"])], "c1"),
                            ([rule, dict(rule, nl="max 300 km")], "'c1'")]:
            self.assertIn(name, self.check_invalid(dict(clean_plan(), hard_constraints=items)))

    def test_numbers_beyond_the_calendar(self):
        plan = clean_plan()
        plan["days"][0]["stops"][1]["leg"]["drive_min"] = 1e12
        self.check_invalid(plan)
        plan = clean_plan()
        plan["days"][0]["date"] = "0001-01-01"
        self.check_invalid(plan)

    def test_loose_check_date_is_unknown(self):
        plan = clean_plan()
        plan["facts"][0]["checked"] = "Nov 2026"
        self.assertEqual(found(plan, "fact"), [(vt.UNKNOWN, "f1")])

    def test_missing_deadline_and_dwell_are_unknown(self):
        plan = clean_plan()
        del plan["days"][1]["stops"][1]["be_by"]
        plan["days"][0]["stops"][1].update(kind="visit")
        self.assertEqual(found(plan, "be_by"), [(vt.UNKNOWN, "D2 C")])
        self.assertEqual(found(plan, "dwell"), [(vt.UNKNOWN, "D1 B")])
        plan["days"][0]["stops"][1]["dwell_min"] = 0
        self.assertEqual(found(plan, "dwell"), [])


class Sun(unittest.TestCase):
    """Expected values from api.sunrise-sunset.org, checked 2026-11-04."""

    def assert_sunset(self, day, lat, lon, tz, expected):
        from zoneinfo import ZoneInfo
        _, sunset = vt.sun_times_utc(day, lat, lon)
        local = sunset.astimezone(ZoneInfo(tz))
        minutes = local.hour * 60 + local.minute
        hour, minute = expected
        self.assertLessEqual(abs(minutes - (hour * 60 + minute)), 2, local)

    def test_adelaide(self):
        self.assert_sunset(date(2026, 11, 27), -34.93, 138.60, "Australia/Adelaide", (20, 10))

    def test_caiguna_on_eucla_time(self):
        self.assert_sunset(date(2026, 11, 29), -32.27, 125.49, "Australia/Eucla", (19, 13))

    def test_perth(self):
        self.assert_sunset(date(2026, 12, 4), -31.95, 115.86, "Australia/Perth", (19, 10))


if __name__ == "__main__":
    unittest.main(verbosity=1)
