#!/usr/bin/env python3
"""Render a checked plan as a traveller-facing report in a fixed section order.

    render_report.py trip.json --out trip.pdf
    render_report.py trip.json --out trip.md --lang en --detail brief
    render_report.py trip.json --out trip.html --sections overview,days,bookings
    render_report.py trip.json --out trip.md --from 2026-12-26

Sections, always in this order: overview, days, bookings, hotels, issues, prep,
sources. Times, distances and sunset come from verify_trip.py, so the report cannot
disagree with the checker. Everything written in words (day titles, stop notes,
tips, the checklist) comes from the plan file. Defaults come from the plan's
`report` block; command-line options override them. Formats: md, html, pdf (pdf
needs reportlab).

Whatever the options, the verdict and everything that must be fixed come first, and
safety warnings, drives without a distance, figures that differ from an imported itinerary
and changed limits are always shown.

`--from` is for a trip under way: it leaves out the days, nights, bookings and backup plans
with an earlier date, and says which days are missing. `--hide-refs` is for a copy that goes
to someone outside the trip: it leaves out the booking references.

`--lang` takes any language code. Labels are built in for English; for another
language, put translations of the labels from `--print-labels` in the plan's
`report.labels`, and the renderer warns about any it leaves in English.

Exit codes: 0 written (also when the plan fails a check), 3 not written because of an
invalid plan or another error, 5 refused because the report would contain an email address.
"""
import argparse
import copy
import html
import json
import os
import re
import sys
import unicodedata
from datetime import date, datetime
from urllib.parse import unquote

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import verify_trip as vt  # noqa: E402

SECTIONS = ["overview", "days", "bookings", "hotels", "issues", "prep", "sources"]

# A label ending in _1 is the wording for exactly one.
TEXT = {
    "en": {
        "overview": "Overview", "days": "Day by day", "bookings": "Bookings and tickets",
        "hotels": "Hotels", "issues": "Open items", "prep": "Before you go",
        "sources": "Sources",
        "day_head": "Day {i} · {wd} {day} {mon}", "n_days": "{n} days", "n_days_1": "{n} day",
        "date": "Date", "route": "Route", "km": "km", "mi": "mi", "drive": "Driving",
        "sunset": "Sunset", "stay": "Overnight", "time": "Time", "place": "Place",
        "leg": "Drive here", "ferry": "Ferry", "walk": "Walk", "ride": "Ride",
        "incl_ferry": "incl. ferry {time}", "via": "via {roads}",
        "notes": "Notes", "depart": "depart", "item": "Item",
        "status": "Status", "ref": "Ref", "book_by": "Book by", "terms": "Terms / notes",
        "hotel": "Hotel", "brand": "Brand", "room": "Room", "cost": "Cost",
        "tips": "Tips", "met_count": "Requirements: {met} met, {unknown} to confirm, {failed} not met", "checklist": "Checklist", "packing": "Packing",
        "requirements": "Your requirements", "met": "met", "not_met": "NOT met",
        "to_confirm": "to confirm", "must_fix": "Must fix", "confirm": "To confirm",
        "note": "Worth knowing", "plans": "Backup plans", "decide_by": "decide by",
        "backup_ok": "{file}: checked, passes every check",
        "none": "Nothing open.", "not_ready": "Not prepared yet.",
        "no_bookings": "No bookings to show.", "no_sources": "No sources recorded.",
        "travellers": "travellers", "total": "Total", "longest": "longest day",
        "verdict_fail": "{n} item(s) must be fixed before this plan works.",
        "verdict_unrouted": "{n} drives have no distance, so times, sunset and fuel were not "
                            "checked.",
        "verdict_unrouted_1": "{n} drive has no distance, so times, sunset and fuel were not "
                              "checked.",
        "verdict_untimed": "{n} days have no departure time, so times, sunset and opening hours "
                           "were not checked.",
        "verdict_untimed_1": "{n} day has no departure time, so times, sunset and opening hours "
                             "were not checked.",
        "verdict_unknown": "Everything checked fits. {n} details still need confirming.",
        "verdict_unknown_1": "Everything checked fits. {n} detail still needs confirming.",
        "also_warn": "{n} more things are worth knowing.",
        "also_warn_1": "{n} more thing is worth knowing.",
        "verdict_warn": "Every check passes, with {n} things worth knowing.",
        "verdict_warn_1": "Every check passes, with {n} thing worth knowing.",
        "verdict_pass": "Every check passes.", "checked_on": "Checked {date}",
        "days_done": "Days 1–{n} are over and were not checked.",
        "days_done_1": "Day 1 is over and was not checked.",
        "left_out": "This report leaves out days 1–{n}.",
        "left_out_1": "This report leaves out day 1.",
        "changed_limits": "Checked with changed limits: {rules}",
        "other_road": "maybe by another road",
        "times_note": "Times are local and include a {pct}% margin on driving.",
        "clocks_forward": "clocks go forward {time}", "clocks_back": "clocks go back {time}",
        "refuel": "refuel here", "charge": "charge here",
        "be_by": "be there by {time}", "starts": "starts {time}",
        "check_in_from": "check-in from {time}", "check_in": "check-in until {time}",
        "check_out": "check-out by {time}", "sleeps": "sleeps {n}",
        "due": "due on arrival: {amount}", "paid": "paid", "pay_later": "pay on arrival",
        "weekdays": ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"],
        "months": ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct",
                   "Nov", "Dec"],
        "credit": "Distances and drive times: © OpenStreetMap contributors, routed with OSRM.",
        "hm": "{h} h {m:02d}", "m_only": "{m} min",
        "st": {"booked": "booked", "pending": "payment pending", "unbooked": "not booked",
               "held": "held", "walk_up": "buy on site", "cancelled": "cancelled", None: "?"},
    },
}

CHECKS = {
    "en": {"timing": "Departure time missing", "leg": "Drive not routed",
           "grounding": "No source yet", "daylight": "Daylight", "hours": "Opening hours",
           "be_by": "Arrive-by time", "fuel": "Fuel range", "breaks": "Long drive without a break",
           "long_day": "Long day of driving", "meal": "Lunch stop missing",
           "booking": "Booking status", "check_in": "Hotel check-in time", "fact": "Facts to check",
           "lodging": "Lodging", "continuity": "Days don't connect", "dates": "Dates",
           "claimed_km": "Distance differs from source",
           "claimed_drive_min": "Driving time differs from source",
           "leg_speed": "Slow road, allow extra time", "closed_road": "Closed road",
           "off_road": "Map point away from the road", "ferry": "Ferry on the route",
           "roads": "Roads not checked", "tz": "Map point and time zone don't match",
           "backup": "Backup plan", "sleeps": "Room too small for the party",
           "book_by": "Book-by date", "constraints": "Requirements",
           "booking_rule": "Booking or timed entry not checked", "brand": "Non-brand night, reason missing",
           "departure_day": "Long drive on the day you fly", "stay_name": "Lodging not named",
           "stale_leg": "Drive numbers to measure again", "dwell": "Time at the stop not set",
           "fields": "Plan entries the checker could not use", "rest": "Short night",
           "hours_for": "Visits with opening hours not checked for the date",
           "shared_link": "Hotels sharing one link"},
}

# Findings no option leaves out: warnings about safety, and gaps that leave a day unchecked.
SAFETY = {"daylight", "breaks", "long_day", "departure_day", "leg_speed", "rest"}
UNTIMED = {"leg", "timing", "stale_leg"}
CLAIMED = {"claimed_km", "claimed_drive_min"}

# Names for findings about the whole trip, where the usual one says too little.
TRIP_WIDE = {"hours": "hours_for", "grounding": "shared_link", "constraint": "constraints"}

# The checker writes for whoever edits the plan. These words are not for a traveller.
PLANNER_WORDS = {
    "allowed by night_ok": "accepted as a short lit drive",
    "night_ok covers short lit drives": "only short lit drives in the dark are accepted",
    " (be_by)": "",
    ": run route_legs.py --force, or add ferry_min (0 for none) to legs entered by hand": "",
    "; sleep closer to the airport the night before unless the traveller agreed to this": "",
    "; record them in `hours` on that stop, or on a visit or meal add a fuel stop. If you arrive "
    "after the pump closes, put `refuel` and `hours` on the next day's first stop": ""}

MILES = 0.621371  # in a km
RIGHT_TO_LEFT = {"ar", "he", "fa", "ur"}


def check_label(key, value):
    """Stop on a label that would break the report, such as one with a misspelt placeholder."""
    default = {} if key in ("checks", "messages") else TEXT["en"].get(key)
    fits = default is None or isinstance(value, type(default))
    if fits and isinstance(default, list):
        fits = len(value) == len(default)
    elif fits and isinstance(default, str):
        allowed = default + "{month}" * (key == "day_head")  # as a number, for other languages
        try:
            value.format(**dict.fromkeys(re.findall(r"\{(\w+)", allowed), 0))
        except (KeyError, IndexError, ValueError, AttributeError):
            fits = False
    if not fits:
        raise vt.PlanError(f"report.labels.{key}: cannot use {value!r}"
                           + (f" for {default!r}" if default else ""))


def texts(plan, lang):
    """Labels for `lang` as (text, check names, missing keys). Built in for English;
    the plan's report.labels overrides any of them and supplies other languages, with
    English for whatever it leaves out."""
    custom = (plan.get("report") or {}).get("labels") or {}
    t = copy.deepcopy(TEXT.get(lang, TEXT["en"]))
    names = dict(CHECKS.get(lang, CHECKS["en"]))
    for key, value in custom.items():
        check_label(key, value)
        if key == "st":
            t["st"].update(value)
        elif key == "checks":
            names.update(value)
        else:
            t[key] = value
    missing = []
    if lang not in TEXT:
        missing = [k for k in TEXT["en"] if k not in custom]
        for group, keys in (("st", filter(None, TEXT["en"]["st"])), ("checks", CHECKS["en"])):
            missing += [f"{group}.{k}" for k in keys if k not in custom.get(group, {})]
    return t, names, missing


URL_CHAR = r"[^\s<>\"'()\u3000-\u303f\uff00-\uffef]"
URL = re.compile(rf"https?://(?:{URL_CHAR}|\({URL_CHAR}*\))*"
                 rf"(?:\({URL_CHAR}*\)|(?![.,;:!?\]]){URL_CHAR})")
CJK = r"[\u3040-\u30ff\u4e00-\u9fff]"
THAI = r"[\u0e00-\u0e7f]"


def word_count(text):
    """Words in spaced scripts, plus CJK and kana characters at two per word and Thai
    characters at four per word, since those scripts don't put spaces between words.
    Web addresses don't count: a traveller taps them, and the plan needs them. Nor do the
    roads of a drive, "via A82 (117 km)": the report adds those itself."""
    text = re.sub(r"(?:\S+ ){1,2}\(\d+ (?:km|mi)\)", " ", URL.sub(" ", text))
    spaced = re.sub(f"{CJK}|{THAI}", " ", text)
    return (len(re.findall(r"[^\W_]+(?:['’][^\W_]+)*", spaced))
            + len(re.findall(CJK, text)) // 2 + len(re.findall(THAI, text)) // 4)


def day_lengths(blocks):
    """Words per day section (from one h3 to the next h3 or h2)."""
    sizes, current = [], None
    for b in blocks:
        if b[0] == "h3":
            current = [b[1], 0]
            sizes.append(current)
        elif b[0] in ("h2", "h1", "small"):
            current = None
        elif current is not None:
            current[1] += word_count(to_markdown([b], "phone"))
    return sizes


PERSONAL = {
    "email address": r"[\w.+-]+@[\w-]+(?:\.[\w-]+)*\.[^\W\d_]{2,}(?!\w)",
    "spaced email address": r"[\w.+-](?: @ ?|@ )[\w-]+(?:\.[\w-]+)*\.[a-z]{2,6}(?!\w)",
    "phone number": r"(?:(?<![\w+])\+|(?i:\b(?:phone|mobile|tel)\b)\W{0,3})\d[\d ().-]{7,}\d",
    "card number": r"(?<![\w-])[3-6]\d{3}(?:[ -]?\d{2,6}){2,4}(?![\w-])",
    "passport number": r"(?i:\bpassport\b\W{0,3}(?:no|number)?\W{0,3})[A-Z]{0,2}\d{6,9}\b",
    "date of birth": r"(?i:\b(?:born|dob|date of birth)\b)\W{0,3}(?:on )?"
                     r"(?:\d\d?[ ./-]\w+[ ./-])?(?:19|20)\d\d\b",
    "link that opens a booking": r"(?i:[?&](?:e?mail|pin(?:code)?|auth\w*|\w*token)=)[^&\s]",
}


def luhn(text):
    """True if the digits pass the check every payment card number passes."""
    digits = [int(c) for c in text if c.isdigit()][::-1]
    doubled = [sum(divmod(2 * d, 10)) for d in digits[1::2]]
    return 13 <= len(digits) <= 19 and (sum(digits[::2]) + sum(doubled)) % 10 == 0


def personal_data(text):
    """The kinds of personal data a text seems to hold, also when hidden in a web address."""
    text = unquote(unicodedata.normalize("NFKC", text))
    return {kind for kind, pattern in PERSONAL.items()
            if any(kind != "card number" or luhn(m[0]) for m in re.finditer(pattern, text))}


def strings(value, path=""):
    """Every text and number in a JSON value, as (path to it, text)."""
    if isinstance(value, dict):
        for key, item in value.items():
            yield from strings(item, f"{path}.{key}".lstrip("."))
    elif isinstance(value, (list, tuple)):
        for index, item in enumerate(value):
            yield from strings(item, f"{path}[{index}]")
    elif value is not None:
        yield path, str(value)


def fmt_drive(minutes, t):
    minutes = int(round(minutes))
    h, m = divmod(minutes, 60)
    return t["hm"].format(h=h, m=m) if h else t["m_only"].format(m=m)


def label(plan, pid, lang):
    place = plan["places"][pid]
    name = place.get("name") or pid
    local = (place.get("label") or {}).get(lang)
    return f"{local} {name}" if local and local != name else name


def sunset_at(plan, pid, day_date):
    place = plan["places"][pid]
    if place.get("lat") is None or place.get("lon") is None:
        return "--"
    tz = vt.ZoneInfo(place["tz"])
    _, sunset = vt.sun_times_utc(day_date, place["lat"], place["lon"], tz)
    return "--" if sunset is None else vt.hhmm(sunset, tz)


class Report:
    """The report as `blocks`: headings, paragraphs, bullets and tables for any format."""

    def __init__(self, plan, result, opts):
        self.plan, self.result = plan, result
        self.sections, self.full = opts["sections"], opts["detail"] == "full"
        self.lang, self.today, self.start = opts["lang"], opts["today"], opts.get("start")
        self.title = opts.get("title") or (plan.get("trip") or {}).get("name") or "Road trip"
        self.hide_refs = opts.get("hide_refs")
        self.t, self.names, self.missing = texts(plan, self.lang)
        self.miles = (plan.get("report") or {}).get("units") == "mi"
        self.per_km = MILES if self.miles else 1
        if self.miles:
            self.t["km"] = self.t["mi"]
        self.left_out = sum(self.is_past(day["date"]) for day in plan["days"])
        self.listed = set()  # backup plans shown with what the checker says about them
        self.english = []  # checker sentences nobody translated
        self.utc_offset = None  # of the clocks at the last stop
        self.blocks = []
        self.write_top()
        for section in self.sections:
            getattr(self, f"write_{section}")()
        if any(str((stop.get("leg") or {}).get("source")).startswith(vt.ROUTED)
               for day in plan["days"] for stop in day["stops"]):
            self.add("small", self.t["credit"])

    def add(self, kind, *content):
        self.blocks.append((kind, *content))

    def bullets(self, head, lines):
        if lines:
            self.add("h4", self.t[head])
            self.add("bullets", [str(line) for line in lines])

    def table(self, columns, rows, widths):
        """The label keys of the columns go along, so a layout knows a name from a number."""
        rows = [["" if x is None else x for x in row] for row in rows]
        self.add("table", [self.t[c] for c in columns], rows, widths, columns)

    def count(self, key, n):
        return self.t[f"{key}_1" if n == 1 else key].format(n=n)

    def is_past(self, day):
        """True for a date before the one the report starts from."""
        day = vt.iso_date(day)
        return bool(self.start and day and day < self.start)

    def day_head(self, i):
        t, day = self.t, date.fromisoformat(self.plan["days"][i - 1]["date"])
        return t["day_head"].format(i=i, wd=t["weekdays"][day.weekday()], day=day.day,
                                    month=day.month, mon=t["months"][day.month - 1])

    def each_day(self):
        """Every day as (heading, day, summary, km, driving time, sunset). The sunset is the
        checker's, or the one at the last stop on a day without a timed drive."""
        for i, (day, summary) in enumerate(zip(self.plan["days"], self.result["days"]), 1):
            if self.is_past(day["date"]):
                continue
            sunset = summary["sunset"] or sunset_at(self.plan, day["stops"][-1]["place"],
                                                    date.fromisoformat(day["date"]))
            yield (self.day_head(i), day, summary,
                   *self.figures(summary["km"], summary["drive_min"], summary["km_complete"]),
                   sunset)

    def figures(self, km, minutes, complete):
        """(km, driving time), marked when some of the drives have no distance."""
        shown = f"{km * self.per_km:.0f}", fmt_drive(minutes, self.t)
        return shown if complete else [f"≥ {x}" for x in shown] if km else ("--", "--")

    def in_unit(self, text, mi):
        """A text from the checker or the router, with "12 km" and "64 km/h" in miles if needed."""
        def miles(m):
            return (f"{round(float(m[1]) * MILES, 1 if '.' in m[1] else None):g} "
                    + ("mph" if m[2] else mi))
        return text if not self.miles else re.sub(
            r"(?a)(?<![\d.,–-])(\d+(?:\.\d+)?) km(/h)?\b", miles, text)

    def say(self, sentence, check=None):
        """A checker sentence for a traveller: day numbers as dates and minutes as hours, and
        translated if report.labels.messages has it. (?a): Chinese may touch a number."""
        for words, instead in PLANNER_WORDS.items():
            sentence = sentence.replace(words, instead)
        text = self.t.get("messages", {}).get(sentence, sentence)
        if text == sentence and self.lang not in TEXT:
            self.english.append(sentence)
        unit = re.search(r"\blimit \S+ (km|min): ", sentence)
        if unit:
            text = re.sub(r"(?a)\b(D\d+) (\d+)", rf"\1: \2 {unit[1]}", text)
        text = self.in_unit(text, self.t["mi"])
        text = re.sub(r"(?a)\b(?:(\d+)h(\d\d)|(\d+) min)\b",
                      lambda m: fmt_drive(int(m[1] or 0) * 60 + int(m[2] or m[3]), self.t), text)
        if check in ("roads", "closed_road", "backup"):  # there, D1 is a road or part of a name
            return text
        return re.sub(r"(?a)\bD(\d+)\b", lambda m: self.day_head(int(m[1])) if 0 < int(m[1]) <= len(
            self.plan["days"]) else m[0], text)

    def name(self, finding):
        check = finding["check"]
        if not finding["day"]:
            check = TRIP_WIDE.get(check, check)
        return self.names.get(check, check)

    def place(self, finding):
        pid = finding.get("place")
        return label(self.plan, pid, self.lang) if pid in self.plan["places"] else ""

    def stay_name(self, stay):
        """The lodging, or its town while it has no name."""
        return stay.get("name") or self.place(stay) or "—"

    def where(self, finding):
        return f"{self.day_head(finding['day'])} {self.place(finding)}".strip()

    def about(self, finding):
        """What a finding is about, in a few words."""
        check, message = finding["check"], finding["message"]
        if check in CLAIMED:
            return f"{self.where(finding)} ({self.compared(finding)})"
        if finding["day"]:
            return self.where(finding)
        if check == "tz":
            return self.place(finding)
        if check == "backup":
            return f"{finding['item']}: {self.say(message, check)}"
        if check == "fact" and finding["item"]:
            return message.split(": ", 1)[-1]
        if check == "book_by":
            names = {vt.item_id(b): b.get("what") for b in self.plan["bookings"]}
            return names.get(finding["item"]) or message
        if check in TRIP_WIDE:  # the number of visits, or the names of the hotels
            return re.split(r" visit| share ", message)[0]
        return self.say(message, check)

    def compared(self, finding):
        """The source's figure and the router's, which can be shorter because of its road."""
        day, summary = (x["days"][finding["day"] - 1] for x in (self.plan, self.result))
        if finding["check"] == "claimed_drive_min":
            return " → ".join(fmt_drive(x, self.t) for x in (
                day["claimed_drive_min"], summary["drive_min"]))
        text = " → ".join(f"{x * self.per_km:.0f}" for x in (day["claimed_km"], summary["km"]))
        text += f" {self.t['km']}"
        if summary["km"] < day["claimed_km"]:
            roads = vt.roads_of(stop.get("leg") or {} for stop in day["stops"][1:])
            text += f", {self.t['other_road']}" + (": " + ", ".join(roads) if roads else "")
        return text

    def in_full(self, finding):
        """A finding with what the checker measured."""
        if finding["check"] == "constraint":
            item = next(c for c in self.result["constraints"] if c["id"] == finding["item"])
            return f"{item['nl']} ({self.say(item['detail'])})"
        where = f" ({self.where(finding)})" if finding["day"] else ""
        return (f"{self.name(finding)}{where}: "
                + self.say(finding["message"], finding["check"]))

    def grouped(self, findings):
        """One line for each check, naming each day once."""
        groups, last = {}, None
        for f in findings:
            again = f["day"] and last == (f["check"], f["day"])
            groups.setdefault(self.name(f), []).append(
                self.place(f) if again else str(self.about(f)))
            last = f["check"], f["day"]
        return [f"{name}: " + "; ".join(group) for name, group in groups.items()]

    def open_items(self):
        """(what to confirm, what is worth knowing). Drives nobody measured, safety warnings,
        other figures than the source's, changed limits and tickets that don't fit the plan are
        listed whatever the options, and what an option leaves out is counted."""
        def value(x):
            if isinstance(x, bool):
                return "on" if x else "off"
            return "–".join(x) if isinstance(x, list) else x
        findings = [f for f in self.result["findings"] if f["level"] != vt.FAIL]
        confirm = self.grouped(f for f in findings if f["check"] in UNTIMED)
        notes = [self.in_full(f) for f in findings if f["check"] in SAFETY]
        notes += self.grouped(f for f in findings if f["check"] in CLAIMED)
        changed = [self.say(f"{r['rule'].replace('_', ' ')} {value(r['default'])} → "
                            f"{value(r['value'])}") for r in self.result["rules_changed"]]
        if changed:
            notes.append(self.t["changed_limits"].format(rules=", ".join(changed)))

        rest = [f for f in findings if f["check"] not in UNTIMED | SAFETY | CLAIMED
                and (f["check"], f["item"]) not in self.listed]
        written = vt.as_list((self.plan.get("report") or {}).get("open_items"))
        if "issues" in self.sections:
            rest = [f for f in rest if f["check"] != "constraint"]  # listed as a requirement
            if written:
                confirm += written
            else:
                confirm += self.grouped(f for f in rest if f["level"] == vt.UNKNOWN)
                rest = [f for f in rest if f["level"] == vt.WARN]
                if self.full:
                    notes += self.grouped(rest)
                    rest = []
        tickets = [f for f in rest if (f["check"], f["level"], f["day"]) == (
            "booking", vt.WARN, None)]
        notes += self.grouped(tickets)
        names = [self.name(f) for f in rest if f not in tickets]
        if names:
            notes.append(" · ".join(f"{n} ({names.count(n)})" for n in dict.fromkeys(names)))
        return confirm, notes

    def write_top(self):
        """The verdict and everything that must be fixed, whatever the options."""
        t, counts, metrics = self.t, self.result["counts"], self.result["metrics"]
        missing = metrics["legs_missing"]
        untimed = sum(f["check"] == "timing" for f in self.result["findings"])
        if "overview" in self.sections:
            self.add("h1", self.title)
            dates = [day["date"] for day in self.plan["days"]]
            travellers = (self.plan.get("trip") or {}).get("travellers")
            km, longest = self.figures(metrics["total_km"], metrics["longest_day_drive_min"],
                                       not missing)
            self.add("p", " · ".join(filter(None, (
                " → ".join(dict.fromkeys((dates[0], dates[-1]))),
                self.count("n_days", len(dates)),
                travellers and f"{travellers} {t['travellers']}",
                f"{t['total']} {km} {t['km']}", f"{t['longest']} {longest}"))))
        verdict = [t["verdict_fail"].format(n=counts["FAIL"])] if counts["FAIL"] else []
        if missing:
            verdict.append(self.count("verdict_unrouted", missing))
        if untimed:
            verdict.append(self.count("verdict_untimed", untimed))
        if not verdict and counts["UNKNOWN"]:
            verdict = [self.count(key, counts[level]) for key, level in (
                ("verdict_unknown", "UNKNOWN"), ("also_warn", "WARN")) if counts[level]]
        elif not verdict:
            verdict = [self.count("verdict_warn", counts["WARN"]) if counts["WARN"] else
                       t["verdict_pass"]]
        self.add("p", f"{self.checked()}: {' '.join(verdict)}")
        days = [self.count(key, n) for key, n in (
            ("days_done", self.result["days_done"]), ("left_out", self.left_out)) if n]
        if days:
            self.add("p", " ".join(days))
        self.bullets("must_fix", [self.in_full(f) for f in self.result["findings"]
                                  if f["level"] == vt.FAIL])
        if "issues" not in self.sections:
            confirm, notes = self.open_items()
            self.bullets("note", confirm + notes)

    def checked(self):
        return self.t["checked_on"].format(date=self.today)

    def write_overview(self):
        if self.blocks[-1][0] == "bullets":
            self.add("h2", self.t["overview"])
        rows = []
        for head, day, _, km, driving, sunset in self.each_day():
            start, end = (label(self.plan, day["stops"][n]["place"], self.lang) for n in (0, -1))
            rows.append([head, day.get("title") or f"{start} → {end}", km, driving, sunset,
                         self.stay_name(day.get("stay") or {})])
        self.table(["date", "route", "km", "drive", "sunset", "stay"], rows,
                   [2.2, 4.2, 0.9, 1.6, 1.0, 2.6])

    def write_days(self):
        t = self.t
        self.add("h2", t["days"])
        self.add("p", t["times_note"].format(pct=vt.rules_of(self.plan)["drive_buffer_pct"]))
        if self.left_out:  # the clocks of the evening before
            day, summary = (x["days"][self.left_out - 1] for x in (self.plan, self.result))
            self.stop_row(day, day["stops"][-1], summary["stops"][-1])
        for head, day, summary, km, driving, sunset in self.each_day():
            stay = day.get("stay") or {}
            self.add("h3", " · ".join(filter(None, (head, day.get("title")))))
            self.add("p", " · ".join(filter(None, (
                f"{t['depart']} {day.get('depart') or '--'}", f"{km} {t['km']}",
                f"{t['drive']} {driving}", f"{t['sunset']} {sunset}",
                stay and f"{t['stay']} {self.stay_name(stay)}", *self.check_in(stay)))))
            if self.full and day.get("intro"):
                self.add("p", day["intro"])
            self.table(["time", "place", "leg", "notes"],
                       [self.stop_row(day, stop, row)
                        for stop, row in zip(day["stops"], summary["stops"])],
                       [1.7, 3.2, 1.6, 7.0] if self.full else [1.7, 4.5, 1.6, 5.7])
            if self.full:
                self.bullets("tips", vt.as_list(day.get("tips")))

    def stop_row(self, day, stop, row):
        """[time, place, leg, notes]. The notes start with what the driver must act on."""
        t, when, leg, notes = self.t, row["arrive"] or "--", "", []
        if row["arrive"]:
            local = datetime.fromisoformat(row["arrive_utc"]).astimezone(
                vt.ZoneInfo(self.plan["places"][stop["place"]]["tz"]))
            notes.append(self.clock_change(local.utcoffset()))
            if stop.get("kind") == "start":
                when = f"{row['leave']} {t['depart']}"
            else:
                when += "+1" if local.date().isoformat() > day["date"] else ""
                when += f"–{row['leave']}" if row["leave"] != row["arrive"] else ""
        if row.get("leg_km") is not None:
            leg = self.travel(row, stop["leg"])
        if stop.get("refuel"):
            electric = (self.plan.get("vehicle") or {}).get("charge_to_pct")
            notes.append(t["charge" if electric else "refuel"])
        if stop.get("be_by"):
            notes.append(t["be_by"].format(time=stop["be_by"]))
        if vt.is_session(stop) and stop.get("kind") != "pass":  # there, hours start with check-in
            notes.append(t["starts"].format(time=stop["hours"][0]))
        roads = vt.as_list((stop.get("leg") or {}).get("via")) if leg and self.full else None
        notes.append(roads and t["via"].format(roads=self.in_unit(", ".join(roads), "mi")))
        notes.append(self.full and stop.get("note") or stop.get("short"))
        return [when, label(self.plan, stop["place"], self.lang), leg,
                " · ".join(filter(None, notes))]

    def travel(self, row, leg):
        """Distance and time of a leg, and how it is travelled when nobody drives all of it."""
        t, km, lines = self.t, row["leg_km"] * self.per_km, [fmt_drive(row["leg_min"], self.t)]
        if row["mode"] != "drive":
            way = t[row["mode"]] + (f" {round(km, 1):g} {t['km']}" if km else "")
        else:
            way = f"{km:.0f} {t['km']}"
            if leg.get("ferry_min"):
                lines.append(t["incl_ferry"].format(time=fmt_drive(leg["ferry_min"], t)))
        return "\n".join([way, *lines])

    def clock_change(self, offset):
        """A note when clocks differ from those at the stop before, also overnight."""
        was, self.utc_offset = self.utc_offset, offset
        minutes = (offset - (was if was is not None else offset)).total_seconds() / 60
        if minutes:
            return self.t["clocks_forward" if minutes > 0 else "clocks_back"].format(
                time=fmt_drive(abs(minutes), self.t))
        return None

    def check_in(self, stay):
        return [self.t[key].format(time=stay[field]) for key, field in (
            ("check_in_from", "check_in_from"), ("check_in", "check_in_until"))
            if stay.get(field) not in (None, "always")]

    def stay_terms(self, item):
        """Check-out, how many can sleep there, and what to pay on arrival."""
        t, due = self.t, item.get("due_on_arrival")
        return [item.get("check_out_by") and t["check_out"].format(time=item["check_out_by"]),
                item.get("sleeps") and t["sleeps"].format(n=item["sleeps"]),
                due and t["due"].format(amount=self.money(item, due))]

    def money(self, item, amount):
        if not vt.is_number(amount):
            return amount
        return f"{item.get('currency') or ''} {amount:,.2f}".strip().removesuffix(".00")

    def status(self, item):
        """The status of a booking or a stay, with what is still to pay."""
        status, paid = item.get("status"), item.get("paid")
        if status == "booked" and paid and isinstance(paid, str):
            status = "pending"
        text = self.t["st"].get(status, status)
        if status != "booked" or not isinstance(paid, bool):
            return text
        return f"{text} · {self.t['paid' if paid else 'pay_later']}"

    def ref(self, item):
        return None if self.hide_refs else item.get("ref")

    def nights(self):
        return [(day["date"], day["stay"]) for day in self.plan["days"]
                if day.get("stay") and not self.is_past(day["date"])]

    def write_bookings(self):
        self.add("h2", self.t["bookings"])
        booked = [b for b in self.plan.get("bookings") or [] if not self.is_past(b.get("date"))]
        items = list(booked)
        for night, stay in self.nights() if "hotels" not in self.sections else ():
            row = {**stay, "what": self.stay_name(stay), "date": night}
            if any(b.get("cost") and vt.is_room(b, stay) for b in booked):
                row["cost"] = None  # that row has the price, maybe of several nights
            for n, b in enumerate(items):
                if (b.get("date") == night and b.get("status") == stay.get("status")
                        and vt.is_room(b, stay)):
                    items[n] = {**row, **b}
                    break
            else:
                items.append(row)
        done = ("booked", "walk_up", "cancelled")
        items.sort(key=lambda b: (b.get("status") in done,
                                  b.get("book_by") or b.get("date") or "", b.get("date") or ""))
        rows = [[b.get("book_by"), b.get("what"),
                 "\n".join(filter(None, (b.get("date"), b.get("time")))), self.status(b),
                 self.ref(b), " · ".join(filter(None, (
                     b.get("cost") and f"{self.t['cost']} {self.money(b, b['cost'])}",
                     *self.stay_terms(b), b.get("cancel"), b.get("source"))))] for b in items]
        if rows:
            self.table(["book_by", "item", "date", "status", "ref", "terms"], rows,
                       [1.75, 3.9, 1.75, 1.3, 1.6, 4.1])
        else:
            self.add("p", self.t["no_bookings"])

    def write_hotels(self):
        rows = []
        for night, stay in self.nights():
            cost, status = stay.get("cost"), self.status(stay)
            if stay.get("book_by") and stay.get("status") not in ("booked", "cancelled"):
                status += f" · {self.t['book_by']} {stay['book_by']}"
            terms = (*self.check_in(stay), *self.stay_terms(stay), self.ref(stay),
                     stay.get("cancel"), stay.get("source"))
            rows.append([night, self.stay_name(stay), stay.get("brand") or "—", stay.get("room"),
                         None if cost is None else self.money(stay, cost),
                         status, " · ".join(map(str, filter(None, terms)))])
        if rows:
            self.add("h2", self.t["hotels"])
            self.table(["date", "hotel", "brand", "room", "cost", "status", "terms"], rows,
                       [1.75, 3.2, 1.2, 1.9, 1.2, 1.75, 3.4])

    def write_issues(self):
        t = self.t
        self.add("h2", t["issues"])
        self.bullets("requirements", self.requirements())
        lines, works = [], {b["index"] for b in self.result["backups"] if b["verdict"] == "PASS"}
        for n, c in enumerate(self.plan.get("contingencies") or []):
            head, name = c.get("risk", ""), str(c.get("risk") or c.get("plan_file") or "backup")
            self.listed.add(("backup", name))
            if self.is_past(c.get("decide_by")):
                continue
            if c.get("decide_by"):
                head += f" ({t['decide_by']} {c['decide_by']})"
            said = [self.say(f["message"], "backup") for f in self.result["findings"]
                    if (f["check"], f["item"]) == ("backup", name)]
            if n in works:
                said.append(t["backup_ok"].format(file=c["plan_file"]))
            body = " · ".join(filter(None, (c.get("trigger"), c.get("plan"), *said,
                                            c.get("source"))))
            lines.append(f"{head}: {body}" if body else head)
        self.bullets("plans", lines)
        confirm, notes = self.open_items()
        self.bullets("confirm", confirm)
        self.bullets("note", notes)
        if self.blocks[-1][0] == "h2":
            self.add("p", t["none"])

    def requirements(self):
        """Every requirement, and why it is open. A brief report only counts those that are met."""
        t, items = self.t, self.result["constraints"]
        mark = {"PASS": t["met"], "FAIL": t["not_met"], "UNKNOWN": t["to_confirm"]}
        manual = {c["id"] for c in self.plan.get("hard_constraints") or []
                  if c["type"] == "manual"}
        lines = []
        if items and not self.full:
            met, unknown, failed = (sum(c["status"] == s for c in items)
                                    for s in ("PASS", "UNKNOWN", "FAIL"))
            lines.append(t["met_count"].format(met=met, unknown=unknown, failed=failed))
        for c in items:
            if self.full or c["status"] != "PASS":
                line = f"[{mark[c['status']]}] {c['nl']}"
                if self.full and c["status"] == "UNKNOWN" and c["id"] not in manual:
                    line += f" ({self.say(c['detail'])})"
                lines.append(line)
        return lines

    def write_prep(self):
        self.add("h2", self.t["prep"])
        prep = self.plan.get("prep") or {}
        for key in ("checklist", "packing"):
            self.bullets(key, vt.as_list(prep.get(key)))
        if self.blocks[-1][0] == "h2":
            self.add("p", self.t["not_ready"])

    def write_sources(self):
        self.add("h2", self.t["sources"])
        sources = {}
        for f in self.plan.get("facts") or []:
            if f.get("source"):
                sources.setdefault(f["source"], f.get("checked"))
        if sources:
            self.add("bullets", [f"{source} ({checked})" if self.full and checked else source
                                 for source, checked in sources.items()])
        else:
            self.add("p", self.t["no_sources"])


def build(plan, result, opts):
    return Report(plan, result, opts).blocks


LABELLED = {"km", "drive", "leg", "sunset", "date", "cost", "ref"}
NAMES = {"place", "hotel", "stay"}
UNBROKEN = {"time", "leg", "date", "km", "drive"}


def phone_cell(column, head, value):
    """A table cell on its own: numbers get their column name, so "60" reads "60 km"."""
    text = str(value).replace("\n", " ")
    if column not in LABELLED or column == "leg" and not text[:1].isdigit():
        return text  # "Ferry 45 min" says how to get there
    return f"{text} {head}" if column == "km" else f"{head} {text}"


def markdown_text(text):
    """Text from a page or a paste stays text: no HTML, remote images or odd link targets."""
    text = re.sub(r"<(?=[a-zA-Z/!?])", "&lt;", text).replace("![", "!\\[")
    return re.sub(r"\]([(:])(?!\s*https?://)", r"]\\\1", text)


def to_markdown(blocks, layout="print"):
    """layout "phone" turns every table into a list, so nothing scrolls sideways."""
    def flat(text):
        return str(text).replace("\n", " ")

    def cell(column, x):
        text = flat(x)
        if column in NAMES:
            text = re.sub(r"([*_`])", r"\\\1", text)
        if layout == "print":
            text = URL.sub(lambda m: m[0].replace("|", "%7C"), text).replace("|", "\\|")
        return text

    out = []
    for b in blocks:
        kind = b[0]
        if kind in ("h1", "h2", "h3", "h4"):
            out.append("#" * int(kind[1]) + " " + flat(b[1]))
        elif kind in ("p", "small"):
            out.append(flat(b[1]))
        elif kind == "bullets":
            out.append("\n".join(f"- {flat(x)}" for x in b[1]))
        elif kind == "table":
            _, heads, rows, _, columns = b
            rows = [[cell(c, x) for c, x in zip(columns, r)] for r in rows]
            if layout == "phone":
                lines = []
                for r in rows:
                    rest = " · ".join(phone_cell(c, head, x) for c, head, x in
                                      zip(columns[1:], heads[1:], r[1:])
                                      if x.strip() not in ("", "—", "--"))
                    lines.append(f"- **{r[0]}** {rest}" if r[0] else f"- {rest}")
            else:
                lines = ["| " + " | ".join(r) + " |" for r in (heads, *rows)]
                lines.insert(1, "|" + "---|" * len(heads))
            out.append("\n".join(lines))
    return markdown_text("\n\n".join(out)) + "\n"


CSS = """
:root{--ink:#1d2430;--muted:#5b6575;--line:#d9dee6;--head:#1f4e5f;--band:#eef3f6;--bg:#fff}
@media (prefers-color-scheme:dark){:root:not([data-theme=light]){--ink:#e6e9ee;--muted:#a3adbb;
--line:#3a4250;--head:#8cc7d9;--band:#222a33;--bg:#15191f;color-scheme:dark}}
:root[data-theme=dark]{--ink:#e6e9ee;--muted:#a3adbb;--line:#3a4250;--head:#8cc7d9;
--band:#222a33;--bg:#15191f;color-scheme:dark}
body{background:var(--bg);color:var(--ink);font:14px/1.55 -apple-system,"PingFang SC",
"Microsoft YaHei",sans-serif;max-width:980px;margin:0 auto;padding:24px 16px}
h1{color:var(--head);margin:.2em 0}h2{color:var(--head);border-bottom:2px solid var(--line);
padding-bottom:4px;margin-top:2em}h3{background:var(--band);padding:8px 10px;border-radius:6px}
h4{margin:1.2em 0 .3em}.t{overflow-x:auto}table{border-collapse:collapse;width:100%;margin:.6em 0}
th,td{border:1px solid var(--line);padding:5px 7px;text-align:start;vertical-align:top}
th{background:var(--band)}td{white-space:pre-line}.n{white-space:pre}.w{min-width:12em}
p{margin:.4em 0}
a{color:var(--head)}h1,h2,h3,p,li,a{overflow-wrap:anywhere}
@media (max-width:600px){body{padding:16px 10px}th,td{padding:4px}}
@media print{h3{break-after:avoid}tr{break-inside:avoid}body{max-width:none}}
"""


def linked(text, style="", short=False):
    """Escaped text with its web addresses as links, for HTML and for PDF paragraphs. short
    shows only the name of the site, for a narrow table cell."""
    parts = [html.escape(part) for part in re.split(f"({URL.pattern})", str(text))]
    for n in range(1, len(parts), 2):
        shown = re.sub(r"https?://(?:www\.)?([^/?#]+).*", r"\1", parts[n]) if short else parts[n]
        parts[n] = f'<a href="{parts[n]}"{style}>{shown}</a>'
    return "".join(parts)


def to_html(blocks, title, lang="en"):
    esc = html.escape
    way = " dir=rtl" if lang[:2].lower() in RIGHT_TO_LEFT else ""
    out = [f'<!doctype html><html lang="{esc(lang)}"{way}><meta charset=utf-8>'
           '<meta name=viewport content="width=device-width,initial-scale=1">'
           f"<title>{esc(title)}</title><style>{CSS}</style>"]
    for b in blocks:
        kind = b[0]
        if kind in ("h1", "h2", "h3", "h4", "p", "small"):
            out.append(f"<{kind}>{linked(b[1])}</{kind}>")
        elif kind == "bullets":
            out.append("<ul>" + "".join(f"<li>{linked(x)}</li>" for x in b[1]) + "</ul>")
        elif kind == "table":
            head = "".join(f"<th>{esc(h)}</th>" for h in b[1])
            cells = ["<td class=n>" if c in UNBROKEN else "<td class=w>" if c == "terms" else "<td>"
                     for c in b[4]]
            body = "".join("<tr>" + "".join(f"{td}{linked(x, short=True)}</td>"
                                             for td, x in zip(cells, r)) + "</tr>" for r in b[2])
            out.append(f'<div class="t"><table><tr>{head}</tr>{body}</table></div>')
    return "\n".join(out)


# (regular, bold, index in a .ttc). Only TrueType files: reportlab cannot load fonts with
# PostScript outlines, such as Noto Sans CJK.
FONTS = [
    ("/System/Library/Fonts/Supplemental/Arial.ttf",
     "/System/Library/Fonts/Supplemental/Arial Bold.ttf", 0),
    ("/System/Library/Fonts/Supplemental/Arial Unicode.ttf",) * 2 + (0,),
    ("/System/Library/Fonts/STHeiti Light.ttc", "/System/Library/Fonts/STHeiti Medium.ttc", 1),
    ("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
     "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 0),
    ("/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
     "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf", 0),
    ("/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",) * 2 + (0,),
    ("C:/Windows/Fonts/arial.ttf", "C:/Windows/Fonts/arialbd.ttf", 0),
    ("C:/Windows/Fonts/msgothic.ttc",) * 2 + (0,),
    ("C:/Windows/Fonts/msyh.ttc", "C:/Windows/Fonts/msyhbd.ttc", 0),
    ("C:/Windows/Fonts/malgun.ttf", "C:/Windows/Fonts/malgunbd.ttf", 0),
]
SCRIPTS = {"kana": r"[\u3040-\u30ff]", "hangul": r"[\uac00-\ud7af]", "han": r"[\u4e00-\u9fff]"}
LANGUAGE_SCRIPTS = {"ja": "kana", "ko": "hangul", "zh": "han"}
# Fonts a PDF viewer supplies itself, with an encoding that has about the same characters.
CID_FONTS = {"kana": ("HeiseiKakuGo-W5", "cp932"), "hangul": ("HYGothic-Medium", "cp949"),
             "han": ("STSong-Light", "gbk")}
SEPARATORS = "·•"  # the report puts these between facts and before list items
INSTEAD = {**dict.fromkeys(SEPARATORS + "–—", "-"), "©": "(c)"}  # if the font lacks them


def east_asian_script(text, lang):
    """The script of the language (kana, hangul or han), else one the text uses, or None."""
    return LANGUAGE_SCRIPTS.get(lang[:2].lower()) or next(
        (name for name, pattern in SCRIPTS.items() if re.search(pattern, text)), None)


def encodable(char, encodings):
    for name in encodings:
        try:
            char.encode(name)
            return True
        except UnicodeEncodeError:
            continue
    return False


def choose_fonts(text, lang, custom=None):
    """Register (regular, bold) fonts for a PDF. Returns their names and the characters of the
    text they cannot draw. The plan's report.font ({"regular": path, "bold": path}) wins, else
    the font that covers most of the text."""
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.cidfonts import UnicodeCIDFont
    from reportlab.pdfbase.ttfonts import TTFError, TTFont
    chars = {c for c in text if not c.isspace()}
    options = []  # (missing characters, regular, bold)

    def load(regular, bold, index):
        pair = [TTFont(path, path, subfontIndex=index) for path in (regular, bold)]
        options.append(({c for c in chars for font in pair
                         if ord(c) not in font.face.charToGlyph}, *pair))

    if custom:
        try:
            load(custom["regular"], custom.get("bold") or custom["regular"],
                 custom.get("index", 0))
        except Exception as exc:  # noqa: BLE001 - any broken font file
            print(f"WARN: report.font did not load, so the PDF uses another font: {exc!r}",
                  file=sys.stderr)
    if not options:
        for paths in FONTS:
            if os.path.exists(paths[0]) and os.path.exists(paths[1]):
                try:
                    load(*paths)
                except TTFError:
                    continue
        script = east_asian_script(text, lang)
        if script:
            name, codec = CID_FONTS[script]
            regular = bold = UnicodeCIDFont(name)
            encodings = [codec]
        else:
            regular, bold = map(pdfmetrics.getFont, ("Helvetica", "Helvetica-Bold"))
            encodings = [font.encName for font in (regular, *regular.substitutionFonts)]
        # The East Asian ones have no middle dot or bullet, whatever their encoding says.
        lacks = SEPARATORS if script else ""
        options.append(({c for c in chars if c in lacks or not encodable(c, encodings)},
                        regular, bold))
    missing, *pair = min(options, key=lambda option: len(option[0]))
    for font in pair:
        pdfmetrics.registerFont(font)
    return (*[font.fontName for font in pair], missing)


def to_pdf(blocks, path, title, lang="en", footnote="", font=None):
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.platypus import (ActionFlowable, CondPageBreak, KeepTogether, Paragraph,
                                    SimpleDocTemplate, Table, TableStyle)
    text = SEPARATORS + "".join(x for _, x in strings([title, blocks]))
    regular, bold, missing = choose_fonts(text, lang, font)
    plain = str.maketrans({c: INSTEAD[c] for c in missing.intersection(INSTEAD)})
    missing.difference_update(INSTEAD)
    if missing:
        print(f"WARN: the PDF font has no shape for {len(missing)} characters, which may print as "
              f"empty boxes: {' '.join(sorted(missing)[:30])}. Set report.font to a TrueType font "
              "that has them, or use --format html.", file=sys.stderr)
    if lang[:2].lower() in RIGHT_TO_LEFT:
        print("WARN: a PDF cannot lay out right-to-left text; use --format html", file=sys.stderr)
    base = dict(fontName=regular, fontSize=9, leading=12.5)
    st = {"p": ParagraphStyle("p", **base, spaceAfter=3),
          "small": ParagraphStyle("small", **{**base, "fontSize": 7.5, "leading": 9, "alignment": 1,
                                              "textColor": colors.HexColor("#7a8594")}),
          "cell": ParagraphStyle("c", **{**base, "fontSize": 8.3, "leading": 11}),
          "th": ParagraphStyle("th", **{**base, "fontName": bold, "fontSize": 8.3, "leading": 11}),
          "h1": ParagraphStyle("h1", **{**base, "fontName": bold, "fontSize": 18, "leading": 23,
                                        "textColor": colors.HexColor("#1f4e5f"), "spaceAfter": 6}),
          "h2": ParagraphStyle("h2", **{**base, "fontName": bold, "fontSize": 13.5, "leading": 18,
                                        "textColor": colors.HexColor("#1f4e5f"),
                                        "spaceBefore": 8, "spaceAfter": 4, "keepWithNext": 1}),
          "h3": ParagraphStyle("h3", **{**base, "fontName": bold, "fontSize": 11.5, "leading": 15,
                                        "textColor": colors.white, "backColor": colors.HexColor("#1f4e5f"),
                                        "borderPadding": (4, 5, 4, 5), "spaceBefore": 10,
                                        "spaceAfter": 7}),
          "h4": ParagraphStyle("h4", **{**base, "fontName": bold, "fontSize": 9.5,
                                        "spaceBefore": 5, "spaceAfter": 2, "keepWithNext": 1})}
    width = A4[0] - 30 * mm

    def para(text, style, short=False):
        text, style = str(text).translate(plain), st[style]
        if re.search(CJK, text):  # it has no spaces to break lines at
            style = ParagraphStyle("cjk", parent=style, wordWrap="CJK")
        return Paragraph(linked(text, ' color="#1f4e5f"', short).replace("\n", "<br/>"), style)

    story, day, head = [], None, 0

    def end_day():
        # A day stays on one page when it fits; a longer one flows on.
        nonlocal day
        if day:
            story.append(KeepTogether(day))
        day = None

    for b in blocks:
        kind = b[0]
        if kind in ("h1", "h2", "h3", "small"):
            end_day()
        if kind == "h2":
            head = len(story)
        elif kind == "h3":  # the first day takes the heading of its section along
            day, story[head:] = story[head:], []
            head += 1
        out = story if day is None else day
        if kind == "small":
            out.append(ActionFlowable(("credit", b[1])))
        elif kind in ("h1", "h2", "h3", "h4", "p"):
            out.append(para(b[1], kind))
        elif kind == "bullets":
            for x in b[1]:
                out.append(para(f"• {x}", "p"))
        elif kind == "table":
            if out and out[-1].getKeepWithNext():  # a long table starts below its heading
                out[-1].keepWithNext = 0
                out.insert(-1, CondPageBreak(45 * mm))
            weights = b[3]
            cols = [width * w / sum(weights) for w in weights]
            data = [[para(h, "th") for h in b[1]],
                    *([para(x, "cell", short=True) for x in r] for r in b[2])]
            table = Table(data, colWidths=cols, repeatRows=1, splitInRow=1, spaceAfter=10)
            table.setStyle(TableStyle([
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#e3edf1")),
                ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#c5ced8")),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#f6f8fa")])]))
            out.append(table)
    end_day()

    def footer(canvas, doc):
        canvas.setFont(regular, 7.5)
        canvas.setFillColor(colors.HexColor("#7a8594"))
        line = " · ".join((title, footnote, str(doc.page)))
        canvas.drawCentredString(A4[0] / 2, 9 * mm, line.translate(plain))

    def credit(line):
        # In the bottom margin of the last page, so it never needs a page of its own.
        line = para(line, "small")
        line.wrapOn(doc.canv, width, 0)
        line.drawOn(doc.canv, 15 * mm, 12 * mm)

    doc = SimpleDocTemplate(path, pagesize=A4, leftMargin=15 * mm, rightMargin=15 * mm,
                            topMargin=14 * mm, bottomMargin=16 * mm, title=title)
    doc.handle_credit = credit  # what ActionFlowable calls
    doc.build(story, onFirstPage=footer, onLaterPages=footer)


def check_fields(plan):
    """Stop on a wrong type in a field that only the report reads."""
    kinds = {"text": str, "an object": dict, "a number": "number"}
    fields = [(f"days[{n}].{key}", day.get(key), "text")
              for n, day in enumerate(plan["days"]) for key in ("title", "intro")]
    fields += [(f"days[{n}].stops[{i}].{key}", stop.get(key), "text")
               for n, day in enumerate(plan["days"]) for i, stop in enumerate(day["stops"])
               for key in ("note", "short")]
    fields += [(f"places.{pid}.label", place.get("label"), "an object")
               for pid, place in plan["places"].items()]
    fields += [(f"contingencies[{n}]", item, "an object")
               for n, item in enumerate(plan.get("contingencies") or [])]
    fields += [(f"{name}[{n}].{key}", item.get(key), "text") for name, keys in (
        ("facts", ("source",)), ("bookings", ("what", "date", "source", "cancel")),
        ("contingencies", ("risk", "trigger", "plan", "source")))
        for n, item in enumerate(plan.get(name) or []) if isinstance(item, dict) for key in keys]
    fields += [("prep", plan.get("prep"), "an object")]
    fields += [(f"report.{key}", (plan.get("report") or {}).get(key), "a number")
               for key in ("max_words_per_day", "max_words_total")]
    units = (plan.get("report") or {}).get("units")
    if units not in (None, "km", "mi"):
        raise vt.PlanError(f"report.units: expected km or mi, got {units!r}")
    for path, value, wanted in fields:
        if value is not None and vt.kind_of(value) != kinds[wanted]:
            raise vt.PlanError(f"{path}: expected {wanted}, got {value!r}")


def private_fields(plan, report):
    """{kind of personal data the report would print: where it comes from}."""
    def plain(text):  # "HX 43-21", "#hx4321" and "?ref=HX%204321" are one reference, 16:41 none
        return re.sub(r"[^\w:]|_", "", unquote(text)).lower()
    hidden = {plain(part) for path, ref in strings(plan if report.hide_refs else {})
              if path.endswith(".ref") for part in (ref, *re.findall(r"[^\s,:]*\d[^\s,:]*", ref))}

    def kinds(text):
        return personal_data(text) | {
            "booking reference" for ref in hidden if len(ref) > 3 and ref in plain(text)}
    printed = {kind for _, text in strings([report.title, report.blocks]) for kind in kinds(text)}
    return {kind: ", ".join(path for path, text in strings(plan) if kind in kinds(text)
                            and not (hidden and path.endswith(".ref")))
            or "the title" for kind in sorted(printed)}


def warnings(plan, report, layout, private):
    """What whoever made the report should know before sharing it."""
    found, prefs = [], plan.get("report") or {}
    fails, missing = report.result["counts"]["FAIL"], report.missing
    if fails:
        found.append(f"this plan FAILS {fails} checks. The report opens with them; it is not "
                     "a plan to travel with")
    if missing:
        found.append(f"no built-in labels for {report.lang!r}; {len(missing)} labels are in "
                     f"English: {', '.join(missing[:8])}{' ...' if len(missing) > 8 else ''}. "
                     "Translate the output of --print-labels into the plan's report.labels.")
    if report.english:
        found.append("sentences from the checker are in English: "
                     + " | ".join(report.english) + ". Fix what they report, or translate "
                     "them in report.labels.messages, keyed by the English sentence.")
    found += [f"the report seems to contain a {kind}, from {where}. Leave out personal data: "
              "people print and share reports." for kind, where in private.items()]
    if report.t["km"].strip(" .").lower() in ("mi", "mile", "miles") and not report.miles:
        found.append("report.labels.km changes only the word, so every distance is still in km. "
                     'Set report.units to "mi" instead')
    if layout == "phone":
        budget = prefs.get("max_words_per_day") or 200
        for head, words in day_lengths(report.blocks):
            if words > budget:
                found.append(f"{head} is about {words} words; phone budget is {budget}. "
                             "Shorten the notes (use `short`) rather than dropping facts.")
        total = word_count(to_markdown([b for b in report.blocks if b[0] != "small"], layout))
        limit = prefs.get("max_words_total") or max(1600, 400 + budget * len(plan["days"]))
        if total > limit:
            found.append(f"report is about {total} words; phone budget is {limit}. Use --detail "
                         "brief, drop sections the traveller doesn't need, or set "
                         "report.open_items to a short hand-written list. "
                         "report.max_words_total changes the limit.")
    return found


def render(args):
    """Write the report. Returns the exit code."""
    today = vt.iso_date(args.today) if args.today else date.today()
    if today is None:
        raise vt.PlanError(f"--today: expected YYYY-MM-DD, got {args.today!r}")
    plan, result = vt.evaluate(args.plan, today)
    if os.path.exists(args.out) and os.path.samefile(args.out, args.plan):
        raise vt.PlanError(f"--out {args.out} is the plan itself: choose a new file name")
    check_fields(plan)
    start = vt.iso_date(args.start)
    if args.start and not (start and args.start <= plan["days"][-1]["date"]):
        raise vt.PlanError(f"--from: expected a date up to {plan['days'][-1]['date']}, "
                           f"got {args.start!r}")
    prefs = plan.get("report") or {}
    fmt = args.format or os.path.splitext(args.out)[1].lstrip(".") or prefs.get("format", "md")
    if fmt not in ("md", "html", "pdf"):
        raise vt.PlanError(f"unknown format {fmt!r}; choose md, html or pdf")
    sections = args.sections or prefs.get("sections") or SECTIONS
    if isinstance(sections, str):
        sections = [name.strip() for name in sections.split(",")]
    unknown = [name for name in sections if name not in SECTIONS]
    if unknown:
        raise vt.PlanError(f"unknown sections {unknown}; choose from {SECTIONS}")
    opts = {"lang": args.lang or prefs.get("lang") or "en",
            "detail": args.detail or prefs.get("detail") or "full",
            "sections": [name for name in SECTIONS if name in sections],
            "title": args.title or prefs.get("title"), "today": today, "start": start,
            "hide_refs": args.hide_refs}
    layout = (args.layout or prefs.get("layout") or "phone") if fmt == "md" else "print"
    report = Report(plan, result, opts)
    blocks, title = report.blocks, report.title

    private = private_fields(plan, report)
    if "email address" in private:
        print("REFUSED: the report would contain an email address; remove it from "
              + private["email address"], file=sys.stderr)
        return 5
    for warning in warnings(plan, report, layout, private):
        print(f"WARN: {warning}", file=sys.stderr)

    if fmt == "pdf":
        to_pdf(blocks, args.out, title, opts["lang"], report.checked(), prefs.get("font"))
    else:
        text = to_markdown(blocks, layout) if fmt == "md" else to_html(blocks, title, opts["lang"])
        with open(args.out, "w", encoding="utf-8") as handle:
            handle.write(text)
    print(f"wrote {args.out} ({fmt}, {opts['lang']}, {opts['detail']}, "
          f"sections: {','.join(opts['sections'])}; verdict {result['verdict']})")
    return 0


def main():
    vt.utf8_output()
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("plan", nargs="?")
    parser.add_argument("--out")
    parser.add_argument("--format", choices=["md", "html", "pdf"])
    parser.add_argument("--lang", help="any language code; labels are built in for "
                        + " and ".join(sorted(TEXT)) + ", others come from report.labels")
    parser.add_argument("--print-labels", action="store_true",
                        help="print the English labels as JSON, to translate into report.labels")
    parser.add_argument("--sections", help="comma list from: " + ",".join(SECTIONS))
    parser.add_argument("--detail", choices=["full", "brief"])
    parser.add_argument("--layout", choices=["phone", "print"],
                        help="md only: phone turns tables into lists (default for md)")
    parser.add_argument("--title")
    parser.add_argument("--today", help="YYYY-MM-DD, for book-by checks (default: today)")
    parser.add_argument("--from", dest="start", metavar="DATE",
                        help="YYYY-MM-DD: leave out what has an earlier date")
    parser.add_argument("--hide-refs", action="store_true",
                        help="leave out booking references, for a copy to share")
    args = parser.parse_args()
    if args.print_labels:
        labels = {k: v for k, v in TEXT["en"].items() if k != "st"}
        labels["st"] = {k: v for k, v in TEXT["en"]["st"].items() if k}
        labels["checks"] = CHECKS["en"]
        print(json.dumps(labels, ensure_ascii=False, indent=2))
        return 0
    if not args.plan or not args.out:
        parser.error("a plan file and --out are required")
    try:
        return render(args)
    except vt.PlanError as exc:
        problem = f"INVALID PLAN: {exc}"
    except ImportError as exc:
        problem = (f"NOT WRITTEN: {exc}. A PDF needs reportlab: pip install reportlab (on Python "
                   '3.9: "reportlab<5.1"), or use --format html')
    except Exception as exc:  # noqa: BLE001 - a crash must not end in a verdict's exit code
        problem = f"NOT WRITTEN: {type(exc).__name__}: {exc}"[:400]
    print(" ".join(problem.split()), file=sys.stderr)
    return 3


if __name__ == "__main__":
    sys.exit(main())
