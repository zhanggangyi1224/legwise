#!/usr/bin/env python3
"""Tests for render_report.py: fixed order, user-chosen options, privacy guard."""
import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from datetime import date, timedelta
from unittest import mock

try:
    import reportlab
except ImportError:  # not installed, or not for this Python
    reportlab = None

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import render_report as rr  # noqa: E402
import verify_trip as vt  # noqa: E402
from test_verify_trip import clean_plan  # noqa: E402

TODAY = date(2026, 11, 4)
HERE = os.path.dirname(os.path.abspath(__file__))
needs_reportlab = unittest.skipUnless(reportlab, "PDF tests need reportlab")


def blocks(plan, **opts):
    base = {"lang": "en", "detail": "full", "sections": rr.SECTIONS, "title": None,
            "today": TODAY}
    base.update(opts)
    return rr.build(plan, vt.Checker(plan, TODAY).run(), base)


def headings(bl, level="h2"):
    return [b[1] for b in bl if b[0] == level]


class Report(unittest.TestCase):
    def test_fixed_section_order(self):
        t = rr.TEXT["en"]
        self.assertEqual(headings(blocks(clean_plan())),
                         [t[s] for s in rr.SECTIONS if s != "overview"])

    def test_sections_can_be_chosen(self):
        bl = blocks(clean_plan(), sections=["bookings", "issues"])
        self.assertEqual(headings(bl), ["Bookings and tickets", "Open items"])
        self.assertEqual(headings(bl, "h1"), [])

    def test_place_labels_in_the_report_language(self):
        plan = clean_plan()
        plan["places"]["b"]["label"] = {"fr": "Lieu B"}
        self.assertIn("Lieu B B", rr.to_markdown(blocks(plan, lang="fr")))
        self.assertNotIn("Lieu B", rr.to_markdown(blocks(plan)))

    def test_phone_overview_lines_are_labelled(self):
        md = rr.to_markdown(blocks(clean_plan()), "phone")
        self.assertRegex(md, r"\*\*Day 1 · [^*]+\*\* A → B · 150 km · Driving 1 h 50 · Sunset \d\d:\d\d")
        self.assertIn("**10:01** B · Drive here 150 km 1 h 50", md)

    def test_brief_drops_long_notes(self):
        plan = clean_plan()
        plan["days"][0]["stops"][1]["note"] = "LONGNOTE"
        plan["days"][0]["stops"][1]["short"] = "SHORT"
        self.assertIn("LONGNOTE", rr.to_markdown(blocks(plan)))
        brief = rr.to_markdown(blocks(plan, detail="brief"))
        self.assertNotIn("LONGNOTE", brief)
        self.assertIn("SHORT", brief)

    def test_times_come_from_checker(self):
        md = rr.to_markdown(blocks(clean_plan()))
        self.assertIn("10:01", md)  # 08:00 + 110 min + 10 % buffer = 121 min

    def test_open_bookings_listed_by_book_by(self):
        plan = clean_plan()
        plan["bookings"] = [{"id": "x", "what": "Late", "date": "2026-11-10",
                             "book_by": "2026-11-09"},
                            {"id": "y", "what": "Early", "date": "2026-11-10",
                             "book_by": "2026-11-06"}]
        plan["bookings"].append({"id": "z", "what": "Done", "date": "2026-11-10",
                                 "status": "booked"})
        bl = blocks(plan, sections=["bookings"])
        rows = [b for b in bl if b[0] == "table"][0][2]
        self.assertEqual([r[1] for r in rows][:2], ["Early", "Late"])
        self.assertEqual({r[1] for r in rows[-2:]}, {"Done", "Seaview Motel"})

    def test_hotels_not_repeated_in_bookings(self):
        plan = clean_plan()
        bl = blocks(plan, sections=["bookings", "hotels"])
        tables = [b for b in bl if b[0] == "table"]
        self.assertEqual(len(tables), 1)
        self.assertEqual([b[0] for b in bl][-5:], ["break", "h2", "p", "h2", "table"])
        bl = blocks(plan, sections=["bookings"])
        self.assertIn("Motel", rr.to_markdown(bl))

    def test_booking_link_shown(self):
        plan = clean_plan()
        plan["bookings"] = [{"id": "x", "what": "Tour", "date": "2026-11-10",
                             "book_by": "2026-11-09", "source": "https://example.org/tour"}]
        self.assertIn("https://example.org/tour",
                      rr.to_markdown(blocks(plan, sections=["bookings"])))

    def test_plan_report_block_sets_defaults(self):
        plan = clean_plan()
        plan["report"] = {"lang": "fr", "sections": ["overview", "hotels"],
                          "labels": {"hotels": "Hôtels", "days": "Jour après jour"}}
        with tempfile.TemporaryDirectory() as tmp:
            path, out = os.path.join(tmp, "p.json"), os.path.join(tmp, "r.md")
            with open(path, "w", encoding="utf-8") as h:
                json.dump(plan, h)
            subprocess.run([sys.executable, os.path.join(HERE, "render_report.py"), path,
                            "--out", out, "--today", "2026-11-04"], check=True,
                           capture_output=True)
            with open(out, encoding="utf-8") as h:
                text = h.read()
        self.assertIn("## Hôtels", text)
        self.assertNotIn("Jour après jour", text)

    def test_contingencies_shown(self):
        plan = clean_plan()
        plan["contingencies"] = [{"risk": "Pass closed", "decide_by": "2027-02-20",
                                  "trigger": "convoys still running",
                                  "plan": "inland route, trip_v3_B.json"}]
        md = rr.to_markdown(blocks(plan, sections=["issues"]))
        self.assertIn("Backup plans", md)
        self.assertIn("Pass closed (decide by 2027-02-20)", md)

    def test_phone_layout_has_no_tables(self):
        md = rr.to_markdown(blocks(clean_plan()), layout="phone")
        self.assertNotIn("|---", md)
        self.assertIn("- **", md)

    def test_long_day_warns_in_phone_layout(self):
        plan = clean_plan()
        plan["report"] = {"max_words_per_day": 20}
        plan["days"][0]["stops"][1]["note"] = "word " * 60
        with tempfile.TemporaryDirectory() as tmp:
            path, out = os.path.join(tmp, "p.json"), os.path.join(tmp, "r.md")
            with open(path, "w", encoding="utf-8") as h:
                json.dump(plan, h)
            done = subprocess.run([sys.executable, os.path.join(HERE, "render_report.py"), path,
                                   "--out", out, "--today", "2026-11-04"], capture_output=True,
                                  text=True)
        self.assertEqual(done.returncode, 0)
        self.assertIn("phone budget", done.stderr)

    def test_brief_keeps_only_open_requirements(self):
        md = rr.to_markdown(blocks(clean_plan(), detail="brief", sections=["issues"]))
        self.assertIn("Requirements: 2 met, 0 to confirm, 0 not met", md)
        self.assertNotIn("[met]", md)

    def test_full_falls_back_to_short(self):
        plan = clean_plan()
        plan["days"][0]["stops"][1]["short"] = "ONLYSHORT"
        self.assertIn("ONLYSHORT", rr.to_markdown(blocks(plan)))

    def test_refuses_email(self):
        plan = clean_plan()
        plan["days"][0]["stops"][1]["note"] = "mail me at someone@example.com"
        with tempfile.TemporaryDirectory() as tmp:
            path, out = os.path.join(tmp, "p.json"), os.path.join(tmp, "r.md")
            with open(path, "w", encoding="utf-8") as h:
                json.dump(plan, h)
            done = subprocess.run([sys.executable, os.path.join(HERE, "render_report.py"),
                                   path, "--out", out], capture_output=True)
        self.assertEqual(done.returncode, 5)
        self.assertFalse(os.path.exists(out))

    def test_md_and_html_write(self):
        self.assert_written("md", "html")

    @needs_reportlab
    def test_pdf_writes(self):
        self.assert_written("pdf")

    def assert_written(self, *formats):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "p.json")
            with open(path, "w", encoding="utf-8") as h:
                json.dump(clean_plan(), h)
            for ext in formats:
                out = os.path.join(tmp, f"r.{ext}")
                subprocess.run([sys.executable, os.path.join(HERE, "render_report.py"), path,
                                "--out", out], check=True, capture_output=True)
                self.assertGreater(os.path.getsize(out), 300)


def run_cli(plan, *args, out="r.md"):
    """Run the script on a plan, or on the raw text of one. Returns (result, report)."""
    with tempfile.TemporaryDirectory() as tmp:
        path, out = os.path.join(tmp, "p.json"), os.path.join(tmp, out)
        with open(path, "w", encoding="utf-8") as h:
            h.write(plan if isinstance(plan, str) else json.dumps(plan))
        done = subprocess.run([sys.executable, os.path.join(HERE, "render_report.py"), path,
                               "--out", out, "--today", "2026-11-04", *args],
                              capture_output=True, encoding="utf-8")
        text = ""
        if os.path.exists(out):
            with open(out, encoding="utf-8") as h:
                text = h.read()
        return done, text


def run_main(plan, *args, out="r.md"):
    """Run main() here, so a test can patch it. Returns (exit code, stderr, report bytes)."""
    with tempfile.TemporaryDirectory() as tmp:
        path, out = os.path.join(tmp, "p.json"), os.path.join(tmp, out)
        with open(path, "w", encoding="utf-8") as h:
            json.dump(plan, h)
        argv, err, data = ["render_report.py", path, "--out", out, *args], io.StringIO(), b""
        with mock.patch.object(sys, "argv", argv), contextlib.redirect_stderr(err), \
                contextlib.redirect_stdout(io.StringIO()):
            code = rr.main()
        if code == 0:
            with open(out, "rb") as h:
                data = h.read()
        return code, err.getvalue(), data


class Languages(unittest.TestCase):
    def labels(self, **changes):
        done = subprocess.run([sys.executable, os.path.join(HERE, "render_report.py"),
                               "--print-labels"], check=True, capture_output=True, text=True)
        labels = json.loads(done.stdout)
        labels.update(changes)
        return labels

    def french_labels(self):
        labels = self.labels(days="Jour après jour", day_head="Jour {i} · {wd} {day} {mon}",
                             weekdays=["lun", "mar", "mer", "jeu", "ven", "sam", "dim"])
        labels["checks"]["daylight"] = "Arrivée avant la nuit"
        return labels

    def test_day_headings_keep_their_format(self):
        self.assertTrue(headings(blocks(clean_plan()), "h3")[0].startswith("Day 1 · "))

    def test_day_heading_may_use_the_month_number(self):
        plan = clean_plan()
        plan["report"] = {"labels": {"day_head": "{month}/{day}"}}
        done, text = run_cli(plan)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("### 11/10", text)

    def test_any_language_from_plan_labels(self):
        plan = clean_plan()
        plan["report"] = {"labels": self.french_labels()}
        bl = blocks(plan, lang="fr")
        self.assertIn("Jour après jour", headings(bl))
        self.assertTrue(headings(bl, "h3")[0].startswith("Jour 1 · "))
        self.assertEqual(rr.texts(plan, "fr")[2], [])

    def test_labels_override_a_built_in_language(self):
        plan = clean_plan()
        plan["report"] = {"labels": {"days": "Itinerary"}}
        self.assertIn("Itinerary", headings(blocks(plan)))
        self.assertEqual(rr.texts(plan, "en")[2], [])

    def test_missing_labels_fall_back_to_english_with_warning(self):
        done, text = run_cli(clean_plan(), "--lang", "fr")
        self.assertEqual(done.returncode, 0)
        self.assertIn("no built-in labels for 'fr'", done.stderr)
        self.assertIn("Day by day", text)

    def test_language_comes_from_the_plan(self):
        plan = clean_plan()
        plan["report"] = {"lang": "fr", "labels": self.french_labels()}
        done, text = run_cli(plan)
        self.assertNotIn("WARN: no built-in labels", done.stderr)
        self.assertIn("Jour après jour", text)

    def test_word_count_for_unspaced_scripts(self):
        self.assertEqual(rr.word_count("Don't stop here"), 3)
        self.assertEqual(rr.word_count("こんにちは"), 2)
        self.assertEqual(rr.word_count("สวัสดีครับ"), 2)

    @needs_reportlab
    def test_non_latin_pdf_writes(self):
        plan = clean_plan()
        plan["report"] = {"labels": self.labels(days="일정", overview="개요")}
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "p.json")
            with open(path, "w", encoding="utf-8") as h:
                json.dump(plan, h)
            out = os.path.join(tmp, "r.pdf")
            subprocess.run([sys.executable, os.path.join(HERE, "render_report.py"), path,
                            "--out", out, "--lang", "ko"], check=True, capture_output=True)
            self.assertGreater(os.path.getsize(out), 300)



def tour(**changes):
    """The clean plan with some fields changed on the first day's last stop."""
    plan = clean_plan()
    plan["days"][0]["stops"][1].update(changes)
    return plan


def calm_plan():
    """The clean plan without its one warning, about a long drive before the flight."""
    plan = clean_plan()
    plan["days"][1]["stops"][1]["leg"].update(km=60, drive_min=60)
    plan["places"]["c"]["lon"] = 137.6
    return plan


def long_drive():
    """Passes every check, with a warning about 130 minutes without a break."""
    plan = calm_plan()
    plan["days"][0]["stops"][1]["leg"]["drive_min"] = 130
    return plan


class Honest(unittest.TestCase):
    """The report never looks better than the checker's result."""

    def test_failures_open_the_report_whatever_the_options(self):
        plan = tour(refuel=False)
        plan["report"] = {"open_items": ["Book dinner"]}
        for args in ((), ("--detail", "brief"), ("--sections", "days,bookings,hotels")):
            done, text = run_cli(plan, *args)
            self.assertEqual(done.returncode, 0)
            self.assertIn("WARN: this plan FAILS 1 checks", done.stderr)
            top = text.split("## Day by day")[0]
            self.assertIn("1 item(s) must be fixed", top)
            self.assertRegex(top, "Must fix\n\n- Fuel range .*310 km without refuelling")

    def test_failed_requirement_says_where_and_by_how_much(self):
        plan = clean_plan()
        plan["hard_constraints"].append({"id": "c3", "nl": "short days", "params": {"minutes": 60},
                                         "type": "max_daily_drive_min"})
        md = rr.to_markdown(blocks(plan))
        self.assertIn("- short days (limit 1 h 00: Day 1 · Tue 10 Nov: 1 h 50, "
                      "Day 2 · Wed 11 Nov: 1 h 55)", md)

    def test_warnings_change_the_headline(self):
        self.assertIn(": Every check passes.\n", rr.to_markdown(blocks(calm_plan())))
        for detail in ("full", "brief"):
            self.assertIn("Every check passes, with 1 thing worth knowing.",
                          rr.to_markdown(blocks(long_drive(), detail=detail)))

    def test_open_questions_change_the_headline(self):
        plan = calm_plan()
        plan["facts"][0]["status"] = "unverified"
        plan["hard_constraints"].append({"id": "m", "nl": "quiet rooms", "type": "manual"})
        md = rr.to_markdown(blocks(plan))
        self.assertIn(": Everything checked fits. 2 details still need confirming.\n", md)
        for line in ("[met] max 200 km", "[to confirm] quiet rooms", "Facts to check: x"):
            self.assertIn(f"- {line}\n", md)
        self.assertIn("- test fixture (2026-11-01)\n", md)

    def test_days_without_a_departure_time_do_not_fit(self):
        plan = calm_plan()
        del plan["days"][0]["depart"]
        one = ("1 day has no departure time, so times, sunset and opening hours were not "
               "checked.\n")
        self.assertIn(f"Checked 2026-11-04: {one}", rr.to_markdown(blocks(plan)))
        plan["days"][1]["stops"][1]["leg"] = {}
        self.assertIn("Checked 2026-11-04: 1 drive has no distance, so times, sunset and fuel were "
                      f"not checked. {one}", rr.to_markdown(blocks(plan)))
        del plan["days"][1]["depart"]
        self.assertIn("2 days have no departure time", rr.to_markdown(blocks(plan)))

    def test_requirement_that_is_not_met_is_listed(self):
        plan = clean_plan()
        plan["hard_constraints"][0]["params"]["km"] = 100
        for detail in ("full", "brief"):
            self.assertIn("- [NOT met] max 200 km\n", rr.to_markdown(blocks(plan, detail=detail)))

    def test_what_open_items_replaces_is_counted(self):
        plan = calm_plan()
        plan["report"] = {"open_items": ["Pack a hat"]}
        plan["facts"].append({"id": "f2", "claim": "y"})
        plan["days"][0]["stay"]["paid"] = "pending"
        plan["hard_constraints"].append({"id": "m", "nl": "quiet rooms", "type": "manual"})
        md = rr.to_markdown(blocks(plan, sections=["issues"]))
        self.assertIn("- Pack a hat\n", md)
        self.assertIn("Worth knowing\n\n- Booking status (1) · Facts to check (1)\n", md)
        self.assertNotIn("Requirements (", md)  # listed above the open items

    def test_headline_never_counts_what_nobody_lists(self):
        plan = calm_plan()
        plan["facts"].append({"id": "f2", "claim": "y"})
        plan["hard_constraints"].append({"id": "m", "nl": "quiet rooms", "type": "manual"})
        md = rr.to_markdown(blocks(plan, sections=["overview", "days"]))
        self.assertIn("2 details still need confirming.\n\n#### Worth knowing\n\n"
                      "- Facts to check (1) · Requirements (1)\n", md)

    def test_stale_drives_and_missing_positions_always_shown(self):
        plan = calm_plan()
        plan["report"] = {"open_items": ["Pack a hat"]}
        plan["days"][0]["stops"][1]["leg"]["from"] = "c"
        plan["places"]["c"].update(lat=None)
        for sections in (rr.SECTIONS, ["days"]):
            md = rr.to_markdown(blocks(plan, sections=sections))
            self.assertIn("- Drive numbers to measure again: Day 1 · Tue 10 Nov B\n", md)
            self.assertIn("- Daylight (Day 2 · Wed 11 Nov C): place has no coordinates\n", md)

    def test_warnings_are_worded_for_the_traveller(self):
        plan = clean_plan()
        plan["days"][0]["depart"] = "18:30"
        plan["days"][0]["stops"][1]["leg"].update(km=60, drive_min=55, night_ok=True)
        plan["places"]["a"].update(lat=-34.2)
        plan["days"][0]["stay"]["check_in_until"] = "always"
        md = rr.to_markdown(blocks(plan))
        self.assertIn("limit is 30 min before sunset (accepted as a short lit drive)\n", md)
        self.assertIn("1 h 55 of driving on the day you fly (more than 90)\n", md)
        leg = {"km": 45, "drive_min": 40, "night_ok": True, "source": "x"}
        first = plan["days"][0]
        first.update(depart="19:30", stops=[
            first["stops"][0], {"place": "b", "kind": "visit", "dwell_min": 0, "leg": leg},
            {**first["stops"][1], "leg": leg}])
        md = rr.to_markdown(blocks(plan))
        self.assertIn("(only short lit drives in the dark are accepted, up to 1 h 00 in a row; "
                      "this is 1 h 20)\n", md)
        self.assertNotIn("night_ok", md)
        md = rr.to_markdown(blocks(tour(hours=None)))
        self.assertIn("the next fuel is out of range if the pump is shut: B\n", md)

    def test_safety_warnings_always_shown_with_their_message(self):
        written = long_drive()
        written["report"] = {"open_items": ["Book dinner"]}
        for md in (rr.to_markdown(blocks(long_drive(), detail="brief")),
                   rr.to_markdown(blocks(written)),
                   rr.to_markdown(blocks(long_drive(), sections=["days"]))):
            self.assertIn("Long drive without a break (Day 1 · Tue 10 Nov B): "
                          "2 h 10 of driving without a 15 min break", md)

    def test_brief_counts_routine_warnings(self):
        plan = clean_plan()
        plan["days"][0]["stay"].update(status="unbooked", source="https://example.org/motel")
        md = rr.to_markdown(blocks(plan, detail="brief", sections=["issues"]))
        self.assertIn("- Booking status (1)", md)

    def test_unmeasured_drives_are_not_zero(self):
        plan = clean_plan()
        plan["report"] = {"open_items": ["Book dinner"]}
        plan["days"][0]["stops"][1]["leg"] = {}
        md = rr.to_markdown(blocks(plan))
        self.assertIn("1 drive has no distance, so times, sunset and fuel were not checked.", md)
        self.assertNotIn("Everything checked fits", md)
        self.assertIn("Total ≥ 160 km · longest day ≥ 1 h 55", md)
        self.assertIn("depart 08:00 · -- km · Driving --", md)
        self.assertIn("- Drive not routed: Day 1 · Tue 10 Nov B", md)
        plan["days"][1]["stops"][1]["leg"] = {}
        self.assertIn("Total -- km · longest day --", rr.to_markdown(blocks(plan)))

    def test_changed_limits_are_listed(self):
        plan = clean_plan()
        plan["rules"] = {"no_drive_after_sunset": False, "fuel_reserve_pct": 0}
        plan["report"] = {"open_items": ["Book dinner"]}
        line = ("Checked with changed limits: no drive after sunset on → off, "
                "fuel reserve pct 20 → 0")
        for sections in (rr.SECTIONS, ["days"]):
            self.assertIn(line, rr.to_markdown(blocks(plan, detail="brief", sections=sections)))

    def test_missing_lists_are_not_an_all_clear(self):
        plan = clean_plan()
        plan["facts"] = []
        md = rr.to_markdown(blocks(plan, sections=["bookings", "hotels", "sources"]))
        self.assertIn("No bookings recorded in this plan.", md)
        self.assertIn("No sources recorded.", md)
        self.assertNotIn("Nothing open.", md)

    def test_open_items_name_days_and_bookings_in_words(self):
        plan = clean_plan()
        plan["days"][0].update(claimed_km=100)
        plan["days"][0]["stay"].update(source="https://example.org/", check_in_until=None)
        plan["days"][1]["stay"] = {**plan["days"][0]["stay"], "place": "c", "name": "Hilltop Inn"}
        plan["bookings"] = [{"id": "k_1", "what": "Boat trip", "status": "pending"}]
        md = rr.to_markdown(blocks(plan, sections=["issues"]))
        self.assertIn("Hotel check-in time: Day 1 · Tue 10 Nov B; Day 2 · Wed 11 Nov C", md)
        self.assertIn("Distance differs from source: Day 1 · Tue 10 Nov (100 → 150 km)", md)
        self.assertIn("Hotels sharing one link: Hilltop Inn, Seaview Motel", md)
        self.assertIn("Booking status: Boat trip", md)
        self.assertNotIn("k_1", md)

    def test_open_items_name_bookings_without_an_id(self):
        plan = clean_plan()
        plan["bookings"] = [{"what": "Kayak tour", "status": "pending"},
                            {"what": "Museum entry", "status": "booked"}]
        self.assertIn("- Booking status: Kayak tour\n",
                      rr.to_markdown(blocks(plan, sections=["issues"])))

    def test_check_date_shown(self):
        for sections in (rr.SECTIONS, ["days"]):
            self.assertIn("Checked 2026-11-04: ",
                          rr.to_markdown(blocks(clean_plan(), sections=sections)))

    def test_today_is_the_local_date(self):
        class Today(date):
            @classmethod
            def today(cls):
                return cls(2026, 11, 4)
        plan = clean_plan()
        plan["bookings"] = [{"id": "x", "what": "Tour", "book_by": "2026-11-04"}]
        with mock.patch.object(rr, "date", Today):
            code, err, text = run_main(plan)
        self.assertEqual(code, 0)
        self.assertNotIn("FAILS", err)
        self.assertIn(b"Checked 2026-11-04", text)


class Driver(unittest.TestCase):
    """What the plan holds and a driver needs is printed."""

    def test_stop_facts(self):
        plan = tour(kind="visit", booking="none", dwell_min=45, hours=["10:15", "11:00"],
                    be_by="10:05")
        md = rr.to_markdown(blocks(plan, sections=["days"], detail="brief"), "phone")
        self.assertIn("**10:01–11:00** B · Drive here 150 km 1 h 50 · refuel here · "
                      "be there by 10:05 · starts 10:15", md)
        self.assertIn("Overnight Seaview Motel · check-in until 21:00", md)

    def test_hotel_facts(self):
        plan = clean_plan()
        stay = plan["days"][0]["stay"]

        def row():
            return rr.to_markdown(blocks(plan, sections=["hotels"]))
        self.assertIn("| booked | check-in until 21:00 |", row())
        for paid in ("pending", "Pending", "deposit only"):
            stay["paid"] = paid
            self.assertIn("| payment pending |", row())
        stay["paid"] = False
        self.assertIn("| booked · pay on arrival |", row())
        stay.update(status="unbooked", paid=None, book_by="2026-11-09")
        self.assertIn("| not booked · Book by 2026-11-09 |", row())

    def test_stay_with_its_own_booking_listed_once(self):
        plan = clean_plan()
        for what, status, rows in [
                ("Seaview Motel, room 5", "booked", 1), ("Dinner at the pub", "booked", 2),
                ("Harbour Hotel", "cancelled", 2), ("Seaview Motel", "cancelled", 2)]:
            plan["bookings"] = [{"id": "x", "what": what, "place": "b", "date": "2026-11-10",
                                 "status": status}]
            table = blocks(plan, sections=["bookings"])[-1]
            self.assertEqual([row[1] for row in table[2]], [what, "Seaview Motel"][:rows], what)

    def test_dinner_at_the_hotel_does_not_hide_the_unbooked_room(self):
        plan = clean_plan()
        plan["days"][0]["stay"].update(status="unbooked", book_by="2026-11-08")
        row = {"id": "x", "place": "b", "date": "2026-11-10", "book_by": "2026-11-08"}
        for what, status, rooms in [("Seaview Motel Christmas dinner", "booked", 1),
                                    ("Seaview Motel, room 5", "unbooked", 0)]:
            plan["bookings"] = [{**row, "what": what, "status": status}]
            md = rr.to_markdown(blocks(plan, sections=["bookings"]))
            self.assertIn(f"| {what} |", md)
            self.assertEqual(md.count("| 2026-11-08 | Seaview Motel | 2026-11-10 | not booked |"),
                             rooms, what)

    def test_night_or_place_without_a_name(self):
        plan = clean_plan()
        plan["days"][0]["stay"]["name"] = plan["places"]["b"]["name"] = None
        md = rr.to_markdown(blocks(plan))
        self.assertIn("| A → b |", md)
        self.assertIn(" · Overnight — · ", md)
        self.assertRegex(md, r"Day 1 [^\n]* \| — \|\n")

    def test_clock_changes_and_buffer_explained(self):
        md = rr.to_markdown(blocks(clean_plan(), sections=["days"]))
        self.assertIn("Times are local and include a 10% margin on driving.", md)
        self.assertRegex(md, r"07:36 \| C .*clocks go back 2 h 30")
        self.assertEqual(md.count("clocks go"), 1)

    def test_clocks_changing_overnight(self):
        plan = clean_plan()
        for place in plan["places"].values():
            place["tz"] = "Australia/Adelaide"
        for day, text in zip(plan["days"], ("2026-10-03", "2026-10-04")):
            day["date"] = text
        md = rr.to_markdown(blocks(plan, sections=["days"]))
        self.assertIn("| 08:00 depart | B |  | clocks go forward 1 h 00 |", md)

    def test_arrival_after_midnight_marked(self):
        plan = clean_plan()
        plan["days"][0]["depart"] = "22:30"
        self.assertIn("| 00:31+1 | B |", rr.to_markdown(blocks(plan, sections=["days"])))


class Formats(unittest.TestCase):
    HOSTILE = ("<img src=x onerror=alert(1)><script>alert(2)</script> [map](javascript:alert(3)) "
               "![](https://tracker.example/p.gif) <15 min R&B")

    def test_markdown_keeps_pasted_text_as_text(self):
        plan = tour(note=self.HOSTILE)
        for layout in ("phone", "print"):
            md = rr.to_markdown(blocks(plan), layout)
            for live in ("<img", "<script", "](javascript", "![]("):
                self.assertNotIn(live, md)
            self.assertIn("<15 min R&B", md)
        self.assertNotIn("<img", rr.to_html(blocks(plan), "t"))

    def test_markdown_lines_start_only_where_the_report_starts_them(self):
        pasted = "Park here\n# Big\n[1]: javascript:alert(1)"
        plan = clean_plan()
        plan["days"][0].update(title=pasted, intro=pasted, tips=[pasted, "[2]: javascript:x"])
        md = rr.to_markdown(blocks(plan))
        self.assertEqual(md.count("Park here # Big"), 4)
        self.assertNotIn("]: javascript", md)

    def test_markdown_table_characters(self):
        plan = tour(note="left | right https://example.org/a|b")
        plan["places"]["b"]["name"] = "North *2* _x_"
        md = rr.to_markdown(blocks(plan, sections=["days"]))
        self.assertIn(r"North \*2\* \_x\_", md)
        self.assertIn(r"left \| right https://example.org/a%7Cb", md)

    def test_phone_labels_drives_and_leaves_names_alone(self):
        plan = tour(leg={"km": 110, "drive_min": 80, "source": "x"})
        plan["places"]["b"]["name"] = "Highway 1"
        plan["days"][0]["stay"]["name"] = "Motel 6"
        md = rr.to_markdown(blocks(plan), "phone")
        self.assertIn("** Highway 1 · Drive here 110 km 1 h 20", md)
        self.assertRegex(md, r"Sunset \d\d:\d\d · Motel 6\n")

    def test_html_works_on_a_phone(self):
        plan = tour(note='See (https://example.org/a?b=1&c="2) or javascript:alert(1).')
        done, text = run_cli(plan, out="r.html")
        self.assertIn('<meta name=viewport content="width=device-width,initial-scale=1">', text)
        self.assertIn('(<a href="https://example.org/a?b=1&amp;c=">https://example.org/a?b=1&amp;c='
                      "</a>&quot;2) or javascript:alert(1).", text)
        self.assertEqual(text.count("<a "), 1)
        self.assertIn('<html lang="en">', text)

    def test_html_keeps_times_and_distances_on_one_line(self):
        text = rr.to_html(blocks(clean_plan(), sections=["days"]), "t")
        self.assertIn(".n{white-space:pre}", text)
        self.assertIn("<td class=n>10:01</td><td>B</td><td class=n>150 km\n1 h 50</td><td>", text)

    def test_html_has_the_verdict_and_what_must_be_fixed(self):
        _, text = run_cli(tour(refuel=False), out="r.html")
        for part in ("<h2>Open items</h2>", "1 item(s) must be fixed", "<h4>Must fix</h4>",
                     "<li>Fuel range (Day 2 · Wed 11 Nov C): 310 km without refuelling"):
            self.assertIn(part, text)

    def test_right_to_left_html(self):
        _, text = run_cli(clean_plan(), "--lang", "ar", out="r.html")
        self.assertIn('<html lang="ar" dir=rtl>', text)
        self.assertNotIn("text-align:left", text)

    def test_one_day_trip(self):
        plan = clean_plan()
        plan["days"] = plan["days"][1:]
        md = rr.to_markdown(blocks(plan))
        self.assertIn("2026-11-11 · 1 day · ", md)
        self.assertNotIn("## Hotels", md)

    def test_word_count_skips_links(self):
        self.assertEqual(rr.word_count("See https://example.org/a-b-c/d.html now"), 2)

    def test_total_budget_grows_with_the_trip(self):
        plan = tour(short="word " * 130)
        first, last = plan["days"]
        there, back = first["stops"][1], {**first["stops"][1], "place": "a"}
        plan["days"] = []
        for n in range(12):
            start, end = ("a", there) if n % 2 == 0 else ("b", back)
            plan["days"].append({"date": str(date(2026, 11, 10) + timedelta(days=n)),
                                 "depart": "08:00", "stops": [{"place": start}, end],
                                 "stay": {**first["stay"], "place": end["place"]}})
        done, _ = run_cli(plan)
        self.assertNotIn("phone budget", done.stderr)
        plan["report"] = {"max_words_total": 1000}
        self.assertIn("phone budget is 1000", run_cli(plan)[0].stderr)


class Privacy(unittest.TestCase):
    def test_hidden_email_forms_refused(self):
        for text in ("name＠example.com", "name@example.com", "name%40example.com",
                     "https://booking.example/manage?email=name%40example.com&x=1"):
            done, report = run_cli(tour(note=text))
            self.assertEqual((done.returncode, report), (5, ""), text)
            self.assertIn("days[0].stops[1].note", done.stderr)

    def test_email_in_the_title_refused(self):
        done, report = run_cli(clean_plan(), "--title", "Plan for name@example.com",
                               "--sections", "days", out="r.html")
        self.assertEqual((done.returncode, report), (5, ""))

    def test_other_personal_data_warns(self):
        for kind, text in (("spaced email address", "name @ example.com"),
                           ("phone number", "call +61 400 000 000"),
                           ("card number", "card 4111 1111 1111 1111"),
                           ("passport number", "passport N1234567"),
                           ("date of birth", "born 1 Jan 1990"),
                           ("link that opens a booking", "https://b.example/x?id=1&pin=0000")):
            done, report = run_cli(tour(note=text))
            self.assertEqual(done.returncode, 0, text)
            self.assertIn(f"seems to contain a {kind}, from days[0].stops[1].note", done.stderr)
            self.assertNotIn(text, done.stderr)

    def test_harmless_text_accepted(self):
        note = ("Tour check-in@9.30am, ref 4111111111111112, passport valid for 6 months, "
                "Dinner @ St.Kilda, Check in @ reception.Bring ID, "
                "Cook was born in 1728, 10 Nov 2026 09:00-17:00, dial 111, "
                "https://maps.example/@-38.6857,176.0702,15z?id=1234567890123")
        done, report = run_cli(tour(note=note))
        self.assertIn("Tour check-in@9.30am", report)
        self.assertEqual(done.stderr, "")


class Errors(unittest.TestCase):
    def assert_not_written(self, plan, *args, says, out="r.md"):
        done, report = run_cli(plan, *args, out=out)
        self.assertEqual((done.returncode, report), (3, ""))
        self.assertIn(says, done.stderr)
        self.assertEqual(len(done.stderr.strip().splitlines()), 1, done.stderr)

    def test_bad_input_gives_one_line(self):
        self.assert_not_written("{broken", says="INVALID PLAN: cannot read")
        self.assert_not_written(tour(leg={"km": "70", "drive_min": 60}), says="km must be a number")
        self.assert_not_written(clean_plan(), "--today", "soon", says="expected YYYY-MM-DD")
        self.assert_not_written(clean_plan(), out="missing/r.md", says="missing/r.md")
        for label, value in (("day_head", "Tag {nr}"), ("months", ["Jan"]), ("tips", 3)):
            plan = clean_plan()
            plan["report"] = {"labels": {label: value}}
            self.assert_not_written(plan, says=f"report.labels.{label}")

    def test_wrong_type_in_a_report_field_is_named(self):
        for block, change, path in [
                ("days", [{**clean_plan()["days"][0], "title": 5}], "days[0].title"),
                ("days", [{**clean_plan()["days"][0], "intro": ["x"]}], "days[0].intro"),
                ("prep", ["Fill the tank"], "prep"),
                ("contingencies", ["Road closed"], "contingencies[0]"),
                ("places", {**clean_plan()["places"],
                            "b": {**clean_plan()["places"]["b"], "label": "B"}}, "places.b.label"),
                ("report", {"max_words_per_day": "200"}, "report.max_words_per_day")]:
            self.assert_not_written({**clean_plan(), block: change},
                                    says=f"INVALID PLAN: {path}: expected ")

    def test_empty_blocks_and_single_texts(self):
        plan = clean_plan()
        plan["trip"] = None
        plan["days"][0]["tips"] = "Bring water"
        plan["prep"] = {"checklist": "Fill the tank"}
        done, text = run_cli(plan)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("- Bring water\n", text)
        self.assertIn("- Fill the tank\n", text)

    def test_missing_reportlab_explained(self):
        with mock.patch.dict(sys.modules, {"reportlab": None, "reportlab.lib": None}):
            code, err, _ = run_main(clean_plan(), out="r.pdf")
        self.assertEqual(code, 3)
        self.assertIn('pip install reportlab (on Python 3.9: "reportlab<5.1"), or use --format '
                      "html", err)
        with mock.patch.object(rr, "to_pdf", side_effect=ImportError("too old\n  or\ntoo new")):
            err = run_main(clean_plan(), out="r.pdf")[1]
        self.assertEqual(err.count("\n"), 1, err)
        self.assertIn("NOT WRITTEN: too old or too new. ", err)


@needs_reportlab
class Pdf(unittest.TestCase):
    def bare_computer(self):
        """No font files, as on a computer the renderer doesn't know."""
        return mock.patch.object(rr.os.path, "exists", lambda path: False)

    def test_characters_the_font_lacks_are_named(self):
        with self.bare_computer():
            code, err, _ = run_main(tour(note="Taupō → Ōrākei"), out="r.pdf")
            self.assertEqual(code, 0)
            self.assertIn("no shape for 3 characters", err)
            self.assertIn(": ā Ō ō.", err)
            self.assertNotIn("no shape", run_main(tour(note="Café → 5 €"), out="r.pdf")[1])

    def test_font_follows_the_language_first(self):
        plan = tour(note="在ニセコ停留二十分钟，检查油量。")
        with self.bare_computer():
            _, err, pdf = run_main(plan, "--lang", "zh", out="r.pdf")
        self.assertIn(b"STSong-Light", pdf)
        self.assertNotIn("no shape", err)

    def test_dashes_print_as_hyphens_in_fonts_without_them(self):
        plan = tour(dwell_min=30, note="Lunch — a picnic")
        with self.bare_computer(), mock.patch.object(rr, "linked", wraps=rr.linked) as printed:
            for lang in ("ja", "ko"):
                self.assertNotIn("no shape", run_main(plan, "--lang", lang, out="r.pdf")[1])
        texts = [call.args[0] for call in printed.call_args_list]
        self.assertIn("10:01-10:31", texts)
        self.assertFalse([text for text in texts if "–" in text or "—" in text])

    def test_first_font_of_each_system_has_a_bold(self):
        first = {}
        for regular, bold, _ in rr.FONTS:
            first.setdefault(regular[:4], (regular, bold))
        for regular, bold in first.values():
            self.assertNotEqual(regular, bold)

    def test_heading_stays_with_its_list(self):
        with self.bare_computer(), mock.patch("reportlab.rl_config.pageCompression", 0), \
                tempfile.TemporaryDirectory() as tmp:
            for lines in range(44, 50):  # a page holds about 48
                path = os.path.join(tmp, "r.pdf")
                rr.to_pdf([("bullets", ["x"] * lines), ("h4", "Packing"), ("bullets", ["Tent"])],
                          path, "t")
                with open(path, "rb") as handle:
                    page, = (p for p in handle.read().split(b"endstream") if b"Packing" in p)
                self.assertIn(b"Tent", page, lines)

    def test_broken_custom_font_warns(self):
        plan = clean_plan()
        plan["report"] = {"font": {"regular": "/nope/x.ttf"}}
        code, err, _ = run_main(plan, out="r.pdf")
        self.assertEqual(code, 0)
        self.assertIn("report.font did not load", err)

    def test_long_note_flows_over_pages(self):
        code, err, pdf = run_main(tour(note="word " * 1500), "--layout", "print", out="r.pdf")
        self.assertEqual(code, 0, err)
        self.assertGreater(len(pdf), 300)

    def test_pdf_has_the_verdict_and_what_must_be_fixed(self):
        with self.bare_computer(), mock.patch("reportlab.rl_config.pageCompression", 0):
            _, _, pdf = run_main(tour(refuel=False), "--today", "2026-11-04", out="r.pdf")
        for part in (b"must be fixed", b"Must fix", b"310 km without refuelling",
                     b"Day by day", b"Checked 2026-11-04"):
            self.assertIn(part, pdf)

    def test_right_to_left_pdf_warns(self):
        self.assertIn("cannot lay out right-to-left",
                      run_main(clean_plan(), "--lang", "ar", out="r.pdf")[1])

    def test_links_can_be_tapped(self):
        _, _, pdf = run_main(tour(note="https://example.org/tour"), out="r.pdf")
        self.assertIn(b"/URI (https://example.org/tour)", pdf)
        self.assertNotIn(b"/URI", run_main(clean_plan(), out="r.pdf")[2])


class Translated(unittest.TestCase):
    def test_english_checker_sentences_are_quoted(self):
        labels = {**rr.TEXT["en"], "checks": rr.CHECKS["en"]}
        labels["st"] = {k: v for k, v in labels["st"].items() if k}
        plan = long_drive()
        plan["report"] = {"lang": "fr", "labels": labels}
        done, _ = run_cli(plan)
        sentence = "2h10 of driving without a 15 min break"
        self.assertIn(f"sentences from the checker are in English: {sentence}", done.stderr)
        labels["messages"] = {sentence: "2h10 de route sans pause de 15 min"}
        done, text = run_cli(plan)
        self.assertEqual(done.stderr, "")
        self.assertIn("B): 2 h 10 de route sans pause de 15 min", text)

    def test_missing_status_label_warns(self):
        plan = clean_plan()
        plan["report"] = {"labels": {"st": {"booked": "réservé"}}}
        self.assertIn("st.cancelled", rr.texts(plan, "fr")[2])


if __name__ == "__main__":
    unittest.main()
