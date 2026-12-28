#!/usr/bin/env python3
"""Deterministic checker for a road trip plan. Standard library only.

    verify_trip.py trip.json                     check one plan
    verify_trip.py trip.json --json              machine-readable result
    verify_trip.py new.json --baseline old.json  accept or reject an edit

Every check has three outcomes, never two: PASS, FAIL or UNKNOWN. Missing data
is UNKNOWN, so a plan cannot pass a check nobody had the facts to run.

Exit codes: 0 PASS, 1 FAIL, 2 UNVERIFIED (no failures, some UNKNOWN),
            3 invalid plan file, 4 edit rejected by --baseline.
See references/plan-format.md for the file format.
"""
import argparse
import json
import math
import re
import shlex
import sys
from collections import Counter, namedtuple
from datetime import date, datetime, timedelta, timezone
from difflib import get_close_matches
from itertools import groupby
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

FAIL, UNKNOWN, WARN = "FAIL", "UNKNOWN", "WARN"

DEFAULT_RULES = {
    "drive_buffer_pct": 10,
    "no_drive_after_sunset": True,
    "sunset_buffer_min": 30,
    "no_drive_before_sunrise": True,
    "night_ok_max_min": 60,
    "max_continuous_drive_min": 120,
    "break_min_dwell": 15,
    "min_rest_min": 480,
    "fuel_reserve_pct": 20,
    "max_fact_age_days": 30,
    "claimed_km_tolerance_pct": 10,
    "min_plausible_kmh": 65,
    "book_by_warn_days": 7,
    "departure_day_max_drive_min": 90,
    "unknown_hours_window": ["09:00", "17:00"],
}
# Rules where a higher number is the looser setting. For the rest it is the stricter one.
HIGHER_IS_LOOSER = {"night_ok_max_min", "max_continuous_drive_min", "max_fact_age_days",
                    "claimed_km_tolerance_pct", "departure_day_max_drive_min"}
MAX_KMH = 130
# What the edit gate measures: metric, label, unit, 1 if higher is better, smallest real gain.
# Only the ones in minutes depend on every drive having a time.
GATE_METRICS = (
    ("longest_day_drive_min", "longest driving day", "min", -1, 0),
    ("min_sunset_slack_min", "margin before sunset", "min", 1, 0),
    ("total_drive_min", "total driving", "min", -1, 5),
    ("brand_nights", "nights at a preferred brand", "", 1, 1),
    ("hotels", "hotels", "", -1, 1),
)
GATE_STEP = 5  # the smallest change of a finding's amount that counts: minutes, km or money
COUNTED = ("min_nights_brand", "no_visits_on", "avoid_tag")  # here the amount is a number of things
TIMED_CHECKS = ("daylight", "hours", "be_by", "check_in", "rest", "fuel")  # silent without a leg

GENERIC = (r"(motels?|hotels?|hostels?|apartments?|airbnb|cabins?|campsites?|campgrounds?|"
           r"caravan parks?|b&bs?|guest ?houses?|accommodation|lodging)")
UNDECIDED_STAY = re.compile(
    r"\b(tbc|tbd|tba|to choose|to be (chosen|decided|confirmed)|researching|any|anything|"
    r"options?|or similar)\b|\?", re.I)
GENERIC_STAY = re.compile(
    rf"((an?|some|local) )?{GENERIC}(( or | / |/|, ){GENERIC})*( (in|near|around) .*)?", re.I)
# What may stand around a hotel's name in the booking of a room: "Twin room at the ..., 2 nights".
ROOM_WORDS = (r"(\W|\b(x?\d+x?|one|two|three|four|five|nights?|rooms?|beds?|stay|hotel|motel|"
              r"single|double|twin|triple|queen|king|family|studio|suite|standard|deluxe|extra|"
              r"at|in|the|for|a|and|with)\b)*")

STOP_KINDS = ("start", "visit", "fuel", "meal", "overnight", "airport", "pass")
SCHEDULED_KINDS = ("visit", "fuel", "meal")
TIMED_KINDS = ("visit", "meal")
BOOKING_RULES = ("none", "walk_up", "recommended", "required")
BOOKING_STATUS = ("unbooked", "pending", "booked", "walk_up", "cancelled")
HELD = ("booked", "pending")
STAY_STATUS = ("booked", "held", "unbooked", "walk_up", "cancelled")
WEEKDAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")

NUMBERS = {"km", "drive_min", "dwell_min", "cost", "claimed_km", "range_km"}
FLAGS = {"refuel", "night_ok"}
TEXTS = {"name", "place"}
TEXT_LISTS = {"tags", "closed_on", "hotel_brands"}
FIELDS = {
    "plan": {"trip", "vehicle", "rules", "places", "preferences", "hard_constraints", "facts",
             "days", "bookings", "extra_costs", "overnight_candidates", "contingencies", "prep",
             "report"},
    "rules": set(DEFAULT_RULES),
    "vehicle": {"type", "range_km"},
    "places": {"name", "tz", "lat", "lon", "query", "tags", "label"},
    "preferences": {"hotel_brands"},
    "facts": {"id", "claim", "status", "source", "checked"},
    "bookings": {"id", "what", "place", "date", "status", "book_by", "ref", "source", "cancel"},
    "extra_costs": {"what", "cost", "currency"},
    "hard_constraints": {"id", "nl", "type", "params", "confirmed"},
    "days": {"date", "depart", "claimed_km", "stops", "stay", "title", "intro", "tips"},
    "stops": {"place", "kind", "dwell_min", "hours", "hours_for", "closed_on", "last_entry",
              "refuel", "be_by", "fixed", "booking", "note", "short", "leg"},
    "leg": {"km", "drive_min", "source", "night_ok", "from", "to"},
    "stay": {"name", "place", "status", "date", "check_in_until", "source", "brand",
             "brand_note", "cost", "currency", "room", "ref", "paid", "cancel", "book_by"},
}
# Names a writer may use for a field, too far apart for spelling to match them.
ALIASES = {"arrive_by": "be_by", "be_before": "be_by", "duration_min": "dwell_min",
           "opening_hours": "hours", "check_in_by": "check_in_until"}
# Constraint type: (required params, optional params).
PARAMS = {
    "manual": ((), ()),
    "must_visit": (("place",), ()),
    "must_stay": (("place",), ("date",)),
    "max_daily_km": (("km",), ()),
    "min_daily_km": (("km",), ()),
    "max_daily_drive_min": (("minutes",), ()),
    "arrive_between": (("place", "from", "to"), ("date",)),
    "min_dwell": (("place", "minutes"), ()),
    "min_nights_brand": (("brand", "nights"), ()),
    "max_budget": (("amount",), ("currency",)),
    "max_nightly_cost": (("amount",), ("currency",)),
    "avoid_tag": (("tag",), ()),
    "no_visits_on": (("date",), ()),
}

Spot = namedtuple("Spot", "where day place")  # where a finding is: its text, day and place id
TRIP = Spot("trip", None, None)


class PlanError(Exception):
    """The plan file cannot be interpreted at all."""


def utf8_output():
    """Let any place name print on any console, such as a Windows one with an old code page."""
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")


def sun_angle(day, lat):
    """(equation of time in minutes, cosine of the hour angle at sunrise and sunset)."""
    gamma = 2 * math.pi / 365 * (day.timetuple().tm_yday - 1)
    eqtime = 229.18 * (0.000075 + 0.001868 * math.cos(gamma)
                       - 0.032077 * math.sin(gamma)
                       - 0.014615 * math.cos(2 * gamma)
                       - 0.040849 * math.sin(2 * gamma))
    decl = (0.006918 - 0.399912 * math.cos(gamma) + 0.070257 * math.sin(gamma)
            - 0.006758 * math.cos(2 * gamma) + 0.000907 * math.sin(2 * gamma)
            - 0.002697 * math.cos(3 * gamma) + 0.00148 * math.sin(3 * gamma))
    phi = math.radians(lat)
    return eqtime, (math.cos(math.radians(90.833)) / (math.cos(phi) * math.cos(decl))
                    - math.tan(phi) * math.tan(decl))


def sun_times_utc(day, lat, lon, tz=None):
    """NOAA approximation of (sunrise, sunset) in UTC for a local calendar day.

    Both are None when the sun stays up or down all day. Give the time zone to get the
    right date where clocks run a day ahead of the longitude, such as in Samoa.
    """
    if tz is not None:
        offset = datetime(day.year, day.month, day.day, 12, tzinfo=tz).utcoffset()
        day -= timedelta(days=round((offset.total_seconds() / 3600 - lon / 15) / 24))
    eqtime, cos_ha = sun_angle(day, lat)
    if abs(cos_ha) > 1:
        return None, None
    ha = math.degrees(math.acos(cos_ha))
    midnight = datetime(day.year, day.month, day.day, tzinfo=timezone.utc)
    sunrise = midnight + timedelta(minutes=720 - 4 * (lon + ha) - eqtime)
    sunset = midnight + timedelta(minutes=720 - 4 * (lon - ha) - eqtime)
    return sunrise, sunset


def straight_km(a, b):
    """Great-circle distance between two places with coordinates."""
    lat_a, lat_b = math.radians(a["lat"]), math.radians(b["lat"])
    dlon = math.radians(b["lon"] - a["lon"])
    h = (math.sin((lat_b - lat_a) / 2) ** 2
         + math.cos(lat_a) * math.cos(lat_b) * math.sin(dlon / 2) ** 2)
    return 2 * 6371 * math.asin(math.sqrt(h))


def parse_hhmm(text, where):
    """(hour, minute). "24:00" is allowed: midnight at the end of the day."""
    try:
        hour, minute = (int(part) for part in str(text).split(":"))
    except ValueError as exc:
        raise PlanError(f"{where}: expected HH:MM, got {text!r}") from exc
    if not (0 <= hour <= 23 and 0 <= minute <= 59 or (hour, minute) == (24, 0)):
        raise PlanError(f"{where}: {text!r} is not a time of day")
    return hour, minute


def at(day, text, tz, where, next_day=False):
    """The moment (UTC) when clocks in tz show text on a plan day, or on the day after it."""
    hour, minute = parse_hhmm(text, where)
    day += timedelta(days=hour // 24 + next_day)
    local = datetime(day.year, day.month, day.day, hour % 24, minute, tzinfo=tz)
    return local.astimezone(timezone.utc)


def period(day, start, end, tz, where):
    """(start, end) as moments of a plan day. An end at or before the start is the next day's."""
    next_day = parse_hhmm(end, where) <= parse_hhmm(start, where)
    return at(day, start, tz, where), at(day, end, tz, where, next_day)


def hhmm(moment, tz):
    return moment.astimezone(tz).strftime("%H:%M")


def minutes_between(start, end):
    return (end - start).total_seconds() / 60


def iso_date(text):
    """The date in a YYYY-MM-DD text, or None."""
    try:
        return date.fromisoformat(text)
    except (TypeError, ValueError):
        return None


def kind_of(value):
    """"number" for either kind of number, else the type. True and False are no numbers."""
    number = isinstance(value, (int, float)) and not isinstance(value, bool)
    return "number" if number else type(value)


def is_number(value):
    """True for a finite number of 0 or more."""
    return kind_of(value) == "number" and 0 <= value < math.inf


def as_list(value):
    return [value] if isinstance(value, str) else list(value or [])


def is_texts(value):
    """True for a text, a list of texts, or nothing."""
    return value is None or isinstance(value, (str, list)) and all(
        isinstance(item, str) for item in as_list(value))


def places_where(plan, test, nights=False):
    """How many stops, or nights, pass the test at each place where one does."""
    return Counter(item.get("place") for day in plan["days"] for item in (
        filter(None, [day.get("stay")]) if nights else day["stops"]) if test(item))


def rules_of(plan):
    """The plan's rules, with the defaults for those it leaves out."""
    return {**DEFAULT_RULES, **(plan.get("rules") or {})}


def brands_of(plan):
    """Brands the traveller wants, from the preferences and from the requirements."""
    wanted = [(plan.get("preferences") or {}).get("hotel_brands")]
    wanted += [(item.get("params") or {}).get("brand") for item in
               plan.get("hard_constraints") or [] if item["type"] == "min_nights_brand"]
    return list(dict.fromkeys(b for names in wanted if is_texts(names) for b in as_list(names)))


def item_id(item):
    """What names a booking or a fact: its id, or else its text."""
    return item.get("id") or item.get("what") or item.get("claim")


def is_room(booking, stay):
    """True if a bookings row is the stay's own room, whatever its date.

    It has the stay's ref, or its name with only room words around it: a dinner or a
    parking space at the hotel is no room.
    """
    ref, booked_ref, name, what = (str(x or "").strip().lower() for x in (
        stay.get("ref"), booking.get("ref"), stay.get("name"), booking.get("what")))
    return (booking.get("status") != "cancelled" and booking.get("place") == stay.get("place")
            and bool(ref and ref == booked_ref or name and what and (
                name.startswith(what)
                or re.fullmatch(ROOM_WORDS + re.escape(name) + ROOM_WORDS, what))))


def same_booking(stay, before):
    """True if two nights in a row are held at one lodging, and not under two refs."""
    refs = {str(night["ref"]) for night in (stay, before) if night.get("ref")}
    return (all(night.get("status") in ("booked", "held") for night in (stay, before))
            and all(stay.get(key) == before.get(key) for key in ("place", "name"))
            and len(refs) < 2)


def is_session(stop):
    """True if the stop's hours are one tour slot: as long as the visit itself."""
    hours = stop.get("hours")
    if not isinstance(hours, list) or [type(x) for x in hours] != [str, str]:
        return False
    (h1, m1), (h2, m2) = (parse_hhmm(text, "hours") for text in hours)
    return (h2 * 60 + m2 - h1 * 60 - m1) % 1440 == stop.get("dwell_min")


def fmt_min(minutes):
    return f"{int(minutes) // 60}h{int(minutes) % 60:02d}"


class Checker:
    def __init__(self, plan, today):
        self.plan = plan
        self.today = today
        self.rules = rules_of(plan)
        self.places = plan.get("places") or {}
        self.findings = []
        self.days = []
        self.dates = []
        self.constraints = []
        self.tz = {}
        self.stop_days = {}  # place id -> dates it is a stop
        self.misnamed = {}  # field nobody reads -> the known name it resembles, or None
        self.no_coordinates = set()
        self.night = []  # drives in a row that need night_ok: (spot, minutes, problems)

    def add(self, level, check, spot, message, item=None, amount=None):
        """Record a finding. amount says how far over the limit, so an edit can be compared."""
        self.findings.append(
            {"level": level, "check": check, "where": spot.where, "message": message,
             "day": spot.day, "place": spot.place, "item": item,
             "amount": None if amount is None else round(amount, 1)})

    def run(self):
        self.validate()
        self.check_fields()
        self.check_sequence()
        for day_no, day in enumerate(self.plan["days"], 1):
            self.days.append(self.simulate_day(day_no, day))
        self.check_rest()
        self.check_hours_dates()
        self.check_fuel()
        self.check_breaks()
        self.check_stays()
        self.check_departure_day()
        self.check_entry_rules()
        self.check_facts()
        self.check_bookings()
        self.check_constraints()
        return self.result()

    def validate(self):
        plan = self.plan
        self.scan("plan", plan, "plan")
        if not isinstance(plan.get("days"), list) or not plan["days"]:
            raise PlanError("plan has no days")
        for name in ("rules", "vehicle", "preferences"):
            self.scan(name, plan.get(name) or {}, name)
        for name, value in (plan.get("rules") or {}).items():
            default = DEFAULT_RULES.get(name, value)
            if kind_of(value) != kind_of(default):
                raise PlanError(f"rules.{name}: expected a value like {default!r}, got {value!r}")
        window = self.rules["unknown_hours_window"]
        if len(window) != 2:
            raise PlanError(f"rules.unknown_hours_window: expected two times, got {window!r}")
        for text in window:
            parse_hhmm(text, "rules.unknown_hours_window")
        for pid, place in self.places.items():
            self.validate_place(pid, place)
        for day_no, day in enumerate(plan["days"], 1):
            self.validate_day(day_no, day)
        for name in ("facts", "bookings", "extra_costs", "hard_constraints"):
            for item in plan.get(name) or []:
                self.scan(name, item, name)
        for item in plan.get("bookings") or []:
            if item.get("status") is not None and item["status"] not in BOOKING_STATUS:
                raise PlanError(f"booking {item.get('id')}: status must be one of "
                                f"{sorted(BOOKING_STATUS)}, got {item['status']!r}")
        ids = set()
        for item in plan.get("hard_constraints") or []:
            if not all(item.get(key) and isinstance(item[key], (str, int))
                       for key in ("id", "nl", "type")):
                raise PlanError(f"constraint needs id, nl and type: {item}")
            if not isinstance(item.get("params") or {}, dict):
                raise PlanError(f"constraint {item['id']}: params must be an object")
            if str(item["id"]) in ids:
                raise PlanError(f"two constraints share the id {item['id']!r}")
            ids.add(str(item["id"]))

    def scan(self, kind, block, where):
        """Stop on a value no check can use, and collect the names nobody reads."""
        if not isinstance(block, dict):
            raise PlanError(f"{where}: expected an object, got {block!r}")
        for key, value in block.items():
            if key in NUMBERS and value is not None and not is_number(value):
                raise PlanError(f"{where}: {key} must be a number of 0 or more, got {value!r}")
            if key in FLAGS and value is not None and not isinstance(value, bool):
                raise PlanError(f"{where}: {key} must be true or false, got {value!r}")
            if key in TEXTS and value is not None and not isinstance(value, str):
                raise PlanError(f"{where}: {key} must be text, got {value!r}")
            if key in TEXT_LISTS and not is_texts(value):
                raise PlanError(f"{where}: {key} must be text or a list of texts, got {value!r}")
            known = FIELDS[kind]
            if key in known or key.startswith("x_"):
                continue
            near = ALIASES.get(key) if ALIASES.get(key) in known else None
            near = near or next(iter(get_close_matches(key, known, 1, 0.85)), None) or next(
                (name for name in known if sorted(name) == sorted(key)), None)  # swapped letters
            # Elsewhere plans carry harmless extras, so only near misses are worth a mention.
            if near or kind in ("rules", "stops"):
                self.misnamed[f"{kind}.{key}"] = near

    def validate_place(self, pid, place):
        self.scan("places", place, f"place {pid}")
        try:
            self.tz[pid] = ZoneInfo(place.get("tz") or "")
        except (ZoneInfoNotFoundError, ValueError, TypeError, OSError) as exc:
            try:
                ZoneInfo("UTC")
            except ZoneInfoNotFoundError:
                raise PlanError("this computer has no time zone data: run "
                                "pip install tzdata") from exc
            raise PlanError(
                f"place {pid}: invalid or missing tz {place.get('tz')!r}") from exc
        for key, limit in (("lat", 90), ("lon", 180)):
            value = place.get(key)
            if value is not None and not (kind_of(value) == "number" and abs(value) <= limit):
                raise PlanError(f"place {pid}: {key} must be a number from -{limit} to {limit}, "
                                f"got {value!r}")

    def validate_day(self, day_no, day):
        tag = f"D{day_no}"
        self.scan("days", day, tag)
        day_date = iso_date(day.get("date"))
        if day_date is None:
            raise PlanError(f"{tag}: bad date {day.get('date')!r}")
        self.dates.append(day_date)
        if not day.get("stops"):
            raise PlanError(f"{tag}: no stops")
        for stop in day["stops"]:
            self.scan("stops", stop, f"{tag} stop")
            if stop.get("place") not in self.places:
                raise PlanError(f"{tag}: stop uses undefined place {stop.get('place')!r}")
            self.scan("leg", stop.get("leg") or {}, f"{tag} {self.name(stop['place'])} leg")
            self.stop_days.setdefault(stop["place"], set()).add(day_date)
        stay = day.get("stay") or {}
        self.scan("stay", stay, f"{tag} stay")
        if stay.get("status") is not None and stay["status"] not in STAY_STATUS:
            raise PlanError(f"{tag} stay: status must be one of {sorted(STAY_STATUS)}, "
                            f"got {stay['status']!r}")

    def name(self, pid):
        return self.places.get(pid, {}).get("name") or pid

    def spot(self, day_no, pid):
        return Spot(f"D{day_no} {self.name(pid)}", day_no, pid)

    def walk(self):
        """Every stop as (day number, position in the day, stop)."""
        for day_no, day in enumerate(self.plan["days"], 1):
            for index, stop in enumerate(day["stops"]):
                yield day_no, index, stop

    def check_fields(self):
        if self.misnamed:
            names = [f"{key} (did you mean {near}?)" if near else key
                     for key, near in self.misnamed.items()]
            self.add(WARN, "fields", TRIP, "names the checker doesn't know, so it ignored them: "
                     + ", ".join(names))
        odd = [f"{self.spot(day_no, stop['place']).where} ({stop.get('kind') or 'no kind'})"
               for day_no, _, stop in self.walk() if stop.get("kind") not in STOP_KINDS]
        if odd:
            self.add(UNKNOWN, "fields", TRIP,
                     f"stop kind must be one of {', '.join(sorted(STOP_KINDS))}, so opening hours, "
                     "booking and tag rules were not checked at " + ", ".join(odd))

    def date_gaps(self):
        return [(b - a).days for a, b in zip(self.dates, self.dates[1:])]

    def check_sequence(self):
        days = self.plan["days"]
        for prev_no, (prev, cur, gap) in enumerate(zip(days, days[1:], self.date_gaps()), 1):
            end, start = prev["stops"][-1]["place"], cur["stops"][0]["place"]
            spot = Spot(f"D{prev_no + 1}", prev_no + 1, start)
            if gap != 1:
                self.add(FAIL, "dates", spot, f"date is {gap} days after the previous day")
            if end != start:
                self.add(FAIL, "continuity", spot,
                         f"starts at {self.name(start)} but D{prev_no} ended at "
                         f"{self.name(end)}")

    def simulate_day(self, day_no, day):
        """Time one day. The clock runs in UTC, so a change of clocks on the way is counted."""
        tag = Spot(f"D{day_no}", day_no, None)
        day_date = self.dates[day_no - 1]
        summary = {"day": day_no, "date": day["date"], "km": 0.0, "drive_min": 0.0,
                   "km_complete": True, "timed": True, "stops": [],
                   "sunset_slack_min": None}
        clock = None
        if day.get("depart"):
            clock = at(day_date, day["depart"], self.tz[day["stops"][0]["place"]],
                       f"{tag.where} depart")
        else:
            summary["timed"] = False
            self.add(UNKNOWN, "timing", tag._replace(place=day["stops"][0]["place"]),
                     "no departure time, so the day cannot be timed")

        prev = None
        for stop in day["stops"]:
            pid = stop["place"]
            tz = self.tz[pid]
            spot = self.spot(day_no, pid)
            row = {"place": pid, "name": self.name(pid), "kind": stop.get("kind", ""),
                   "leg_km": None, "arrive": None, "leave": None}
            if prev is not None:
                clock = self.drive_leg(stop, prev, day_date, spot, summary, row, clock)
            arrival = clock
            self.check_be_by(stop, arrival, day_date, day.get("depart"), spot,
                             needed=prev is not None and stop.get("kind") == "airport")
            clock = self.check_hours(stop, arrival, day_date, spot)
            if arrival is not None:
                row["arrive"] = hhmm(arrival, tz)
                row["arrive_utc"] = arrival.isoformat()
                row["leave"] = hhmm(clock, tz)
            summary["stops"].append(row)
            prev = pid
        self.end_night_run()

        claimed = day.get("claimed_km")
        if claimed and summary["km_complete"]:
            diff = abs(summary["km"] - claimed) / claimed * 100
            if diff > self.rules["claimed_km_tolerance_pct"]:
                self.add(WARN, "claimed_km", tag,
                         f"source itinerary says {claimed} km, routed legs total "
                         f"{summary['km']:.0f} km ({diff:.0f}% apart)")
        return summary

    def drive_leg(self, stop, prev, day_date, spot, summary, row, clock):
        """Add the leg from the place prev to this stop. Returns the arrival, or None."""
        leg = stop.get("leg") or {}
        km, minutes = leg.get("km"), leg.get("drive_min")
        if km is None or minutes is None:
            self.add(UNKNOWN, "leg", spot, "leg has no distance or drive time")
            summary["km_complete"] = False
            summary["timed"] = False
            return None
        if not leg.get("source"):
            self.add(UNKNOWN, "grounding", spot, "leg numbers have no source")
        self.check_leg(leg, prev, spot)
        row["leg_km"] = km
        row["leg_min"] = minutes
        summary["km"] += km
        summary["drive_min"] += minutes
        if clock is None:
            return None
        arrival = clock + timedelta(minutes=minutes * (1 + self.rules["drive_buffer_pct"] / 100))
        self.check_daylight(leg, prev, clock, arrival, day_date, spot, summary)
        return arrival

    def check_leg(self, leg, prev, spot):
        """Numbers that cannot belong to this drive, most often left over from an edit."""
        km, minutes = leg["km"], leg["drive_min"]
        a, b = self.places[prev], self.places[spot.place]
        straight = 0
        if None not in (a.get("lat"), a.get("lon"), b.get("lat"), b.get("lon")):
            straight = straight_km(a, b)
        again = "; correct it if it was entered by hand, else delete the leg and route it again"
        if leg.get("from") and leg["from"] != prev:
            self.add(UNKNOWN, "stale_leg", spot, f"leg was measured from {leg['from']}, but the "
                     f"stop before is {self.name(prev)}{again}")
        elif leg.get("to") and leg["to"] != spot.place:
            self.add(UNKNOWN, "stale_leg", spot, f"leg was measured to {leg['to']}, but this "
                     f"stop is {self.name(spot.place)}{again}")
        elif km and km < 0.95 * straight - 1:  # km 0 marks a ferry crossing
            self.add(UNKNOWN, "stale_leg", spot, f"leg is {km:.0f} km, but {self.name(prev)} is "
                     f"{straight:.0f} km away in a straight line{again}")
        elif km / ((minutes + 0.5) / 60) > MAX_KMH:  # routers round to whole minutes
            self.add(UNKNOWN, "stale_leg", spot, f"{km:.0f} km in {fmt_min(minutes)} is faster "
                     f"than {MAX_KMH} km/h{again}")
        elif km >= 100 and minutes and km / (minutes / 60) < self.rules["min_plausible_kmh"]:
            self.add(WARN, "leg_speed", spot,
                     f"{km:.0f} km in {fmt_min(minutes)} is {km / (minutes / 60):.0f} km/h, "
                     "so a map point may be off the main road")

    def sun(self, pid, day_date, day_no):
        """(sunrise, sunset, dark all day) at a place. No coordinates, no times."""
        place = self.places[pid]
        if place.get("lat") is not None and place.get("lon") is not None:
            return (*sun_times_utc(day_date, place["lat"], place["lon"], self.tz[pid]),
                    sun_angle(day_date, place["lat"])[1] > 1)
        if pid not in self.no_coordinates:
            self.no_coordinates.add(pid)
            self.add(UNKNOWN, "daylight", self.spot(day_no, pid), "place has no coordinates")
        return None, None, False

    def check_daylight(self, leg, prev, depart, arrival, day_date, spot, summary):
        """Leave after sunrise where the drive starts, arrive before the limit where it ends."""
        rules, minutes = self.rules, leg["drive_min"]
        late, early = rules["no_drive_after_sunset"], rules["no_drive_before_sunrise"]
        sunrise, _, dark_here = self.sun(prev, day_date, spot.day)
        _, sunset, dark_there = self.sun(spot.place, day_date, spot.day)
        problems = []
        if (dark_here or dark_there) and (late or early):
            problems.append((minutes, "the sun does not rise on this date, so the drive is dark"))
            sunrise = sunset = None
        if sunset is not None:
            cutoff = sunset - timedelta(minutes=rules["sunset_buffer_min"])
            slack = minutes_between(arrival, cutoff)
            current = summary["sunset_slack_min"]
            summary["sunset_slack_min"] = slack if current is None else min(current, slack)
            if late and slack < 0:
                tz = self.tz[spot.place]
                problems.append((-slack, f"arrives {hhmm(arrival, tz)}, sunset {hhmm(sunset, tz)}, "
                                 f"limit is {rules['sunset_buffer_min']} min before sunset"))
        if early and sunrise is not None and depart < sunrise:
            tz = self.tz[prev]
            problems.append((minutes_between(depart, sunrise), f"departs {self.name(prev)} "
                             f"{hhmm(depart, tz)}, sunrise {hhmm(sunrise, tz)}"))
        ferry, night_ok = leg["km"] == 0, leg.get("night_ok")  # on a ferry nobody is driving
        if problems and night_ok and not ferry:
            self.night.append((spot, minutes, problems))
            return
        if not ferry:
            self.end_night_run()
        level, note = (WARN, " (a ferry crossing)") if night_ok else (FAIL, "")
        for amount, message in problems:
            self.add(level, "daylight", spot, message + note, amount=amount)

    def end_night_run(self):
        """night_ok covers a short lit drive, however many legs that drive is split into."""
        run, self.night = self.night, []
        total, limit = sum(minutes for _, minutes, _ in run), self.rules["night_ok_max_min"]
        if run and total > limit:
            spot, _, problems = run[0]
            self.add(FAIL, "daylight", spot, f"{problems[0][1]} (night_ok covers short lit drives, "
                     f"up to {limit} min in a row; this is {total:.0f} min)", amount=total - limit)
            return
        for spot, _, problems in run:
            for amount, message in problems:
                self.add(WARN, "daylight", spot, message + " (allowed by night_ok)", amount=amount)

    def check_be_by(self, stop, arrival, day_date, depart, spot, needed):
        text, where = stop.get("be_by"), f"{spot.where} be_by"
        if not text:
            if needed:
                self.add(UNKNOWN, "be_by", spot, "no latest arrival time: record the flight "
                         "check-in or car return time, whichever is earlier, as be_by")
            return
        if arrival is None:
            return
        tz = self.tz[spot.place]
        late = minutes_between(at(day_date, text, tz, where), arrival)
        # A deadline in the small hours is the next morning's, if the arrival is nearer to that.
        if late > 720 and parse_hhmm(text, where) < min((6, 0), parse_hhmm(depart, where)):
            late = minutes_between(at(day_date, text, tz, where, next_day=True), arrival)
        if late >= 1:
            self.add(FAIL, "be_by", spot,
                     f"arrives {hhmm(arrival, tz)}, must be there by {text}", amount=late)

    def is_shut(self, stop, day_date, spot):
        """Report what a date alone can tell about the opening hours. True if shut that day."""
        today = f"{day_date:%a} {day_date}"
        for entry in as_list(stop.get("closed_on")):
            weekday = [n for n, name in enumerate(WEEKDAYS)
                       if len(entry) > 2 and name.startswith(entry.lower())]
            if not weekday and iso_date(entry) is None:
                raise PlanError(f"{spot.where} closed_on: expected a weekday such as \"Mon\" or a "
                                f"YYYY-MM-DD date, got {entry!r}")
            if day_date.weekday() in weekday or iso_date(entry) == day_date:
                self.add(FAIL, "hours", spot, f"closed on {today}")
                return True
        hours, checked = stop.get("hours"), stop.get("hours_for")
        if checked and hours not in (None, "always") and checked != day_date.isoformat():
            self.add(UNKNOWN, "hours", spot,
                     f"hours were checked for {checked}, but this stop is on {today}")
        elif hours == "closed":
            self.add(FAIL, "hours", spot, f"closed on {today}")
        return hours == "closed"

    def open_periods(self, hours, day_date, arrival, tz, where):
        """Opening periods as (opens, closes) moments, earliest first."""
        one = hours and isinstance(hours, list) and isinstance(hours[0], str)
        pairs = [hours] if one else hours
        if not pairs or not isinstance(pairs, list) or not all(
                isinstance(pair, list) and len(pair) == 2 for pair in pairs):
            raise PlanError(f"{where}: expected \"always\", \"closed\", [open, close] or a list "
                            f"of such pairs, got {hours!r}")
        after_midnight = arrival.astimezone(tz).date() > day_date
        periods = []
        for pair in pairs:
            periods.append(period(day_date, *pair, tz, where))
            if after_midnight and parse_hhmm(pair[0], where) < (6, 0):  # tomorrow's count too
                periods.append(period(day_date + timedelta(days=1), *pair, tz, where))
        return sorted(periods)

    def check_hours(self, stop, arrival, day_date, spot):
        """Return the departure time, waiting for opening when needed. None if untimed."""
        kind, hours, tz = stop.get("kind"), stop.get("hours"), self.tz[spot.place]
        where = f"{spot.where} hours"
        if kind in TIMED_KINDS and stop.get("dwell_min") is None:
            self.add(UNKNOWN, "dwell", spot, "no time allowed for this stop (dwell_min)")
        minutes = stop.get("dwell_min") or 0
        dwell = timedelta(minutes=minutes)
        shut = self.is_shut(stop, day_date, spot)
        if hours is None and kind in SCHEDULED_KINDS and not shut:
            message = "opening hours not confirmed"
            early, late = self.rules["unknown_hours_window"]
            if kind == "visit" and arrival is not None and not (
                    at(day_date, early, tz, where) <= arrival
                    and arrival + dwell <= at(day_date, late, tz, where)):
                message += (f", and the visit ({hhmm(arrival, tz)}–{hhmm(arrival + dwell, tz)}) "
                            f"is outside the usual {early}–{late}: "
                            "confirm the opening time or move the visit")
            self.add(UNKNOWN, "hours", spot, message)
        if arrival is None:
            return None
        if shut:
            return arrival + dwell

        start, opens, closes = arrival, None, None
        if hours not in (None, "always"):
            periods = self.open_periods(hours, day_date, arrival, tz, where)
            fitting = [p for p in periods if max(arrival, p[0]) + dwell <= p[1]]
            opens, closes = fitting[0] if fitting else periods[-1]
            start = max(arrival, opens)
            wait = minutes_between(arrival, start)
            # Being early for a tour slot is the plan, not a surprise.
            if wait and not (wait <= 60 and stop.get("be_by") and is_session(stop)):
                self.add(WARN, "hours", spot,
                         f"arrives {hhmm(arrival, tz)}, waits until {hhmm(opens, tz)} to open",
                         amount=wait)
        entry = stop.get("last_entry")
        if entry:
            where = f"{spot.where} last_entry"
            day = opens.astimezone(tz).date() if opens else day_date
            limit, next_day = (at(day, entry, tz, where, n) for n in (False, True))
            if opens and limit < opens and next_day <= closes:
                limit = next_day  # past midnight, like the closing time
            late = minutes_between(limit, arrival)
            if late >= 1:
                self.add(FAIL, "hours", spot, f"gets there at {hhmm(arrival, tz)}, but last entry "
                         f"is {entry}", amount=late)
                closes = None
        if closes and start + dwell > closes:
            self.add(FAIL, "hours", spot,
                     f"arrives {hhmm(arrival, tz)} and stays {minutes} min, but it closes at "
                     f"{hhmm(closes, tz)}", amount=minutes_between(closes, start + dwell))
        return start + dwell

    def check_rest(self):
        """Nobody can leave before the previous day has ended, or drive well without sleep."""
        for prev, cur, gap in zip(self.days, self.days[1:], self.date_gaps()):
            last = prev["stops"][-1]
            end, start = last.get("arrive_utc"), cur["stops"][0].get("arrive_utc")
            if not end or not start or gap != 1:
                continue
            rest = minutes_between(datetime.fromisoformat(end), datetime.fromisoformat(start))
            need = self.rules["min_rest_min"]
            slept = last["leg_km"] == 0 and last["leg_min"] >= need  # on a night ferry
            spot = Spot(f"D{cur['day']}", cur["day"], cur["stops"][0]["place"])
            if rest < 0:
                self.add(FAIL, "rest", spot, f"leaves {fmt_min(-rest)} before D{prev['day']} has "
                         "arrived", amount=-rest)
            elif rest < need and not slept:
                self.add(WARN, "rest", spot, f"leaves only {fmt_min(rest)} after D{prev['day']} "
                         "arrived", amount=need - rest)

    def check_hours_dates(self):
        undated = sum(1 for _, _, stop in self.walk() if stop.get("kind") == "visit"
                      and isinstance(stop.get("hours"), list) and not stop.get("hours_for"))
        if undated:
            self.add(WARN, "hours", TRIP,
                     f"{undated} visit(s) have opening hours without the date they were checked "
                     "for (hours_for), so a weekly closing day or public holiday could be missed",
                     amount=undated)

    def check_fuel(self):
        """One FAIL for each stretch between refuels that is longer than the usable range."""
        range_km = (self.plan.get("vehicle") or {}).get("range_km")
        if not range_km:
            self.add(UNKNOWN, "fuel", TRIP, "vehicle range_km is not set")
            return
        usable = range_km * (1 - self.rules["fuel_reserve_pct"] / 100)
        stretch = {"from": "the start", "km": 0.0, "out": None}  # out: where it runs dry
        stretches, pumps = [stretch], []
        for day_no, index, stop in self.walk():
            km = (stop.get("leg") or {}).get("km")
            spot = self.spot(day_no, stop["place"])
            if km is None and index:
                self.add(UNKNOWN, "fuel", spot, "cannot track fuel across a leg with no distance")
                break
            stretch["km"] += km or 0
            if stretch["km"] > usable and not stretch["out"]:
                stretch["out"] = spot
            if stop.get("refuel"):
                stretch = {"from": self.name(stop["place"]), "km": 0.0, "out": None}
                stretches.append(stretch)
                pumps.append((stop, spot))
        for item in stretches:
            if item["out"]:
                self.add(FAIL, "fuel", item["out"],
                         f"{item['km']:.0f} km without refuelling after {item['from']}, usable "
                         f"range is {usable:.0f} km: refuel before here",
                         amount=item["km"] - usable)
        unsure = []
        for (stop, spot), before, after in zip(pumps, stretches, stretches[1:]):
            # On a visit or a meal, hours are the sight's or the kitchen's, not the pump's.
            known = stop.get("hours") and stop.get("kind") not in TIMED_KINDS
            if (not known and stop.get("kind") != "fuel" and not before["out"]
                    and not after["out"] and before["km"] + after["km"] > usable):
                unsure.append(self.name(spot.place))
        if unsure:
            names = ", ".join(dict.fromkeys(unsure))
            self.add(UNKNOWN, "fuel", TRIP, "pump hours not confirmed, and the next fuel is out of "
                     f"range if the pump is shut: {names}; record them in `hours` on that stop, or "
                     "on a visit or meal add a fuel stop. If you arrive after the pump closes, put "
                     "`refuel` and `hours` on the next day's first stop", amount=len(unsure))

    def check_breaks(self):
        """One warning for each run of driving that is too long without a break."""
        limit, dwell = self.rules["max_continuous_drive_min"], self.rules["break_min_dwell"]
        runs = []
        for day_no, index, stop in self.walk():
            leg, pause = stop.get("leg") or {}, stop.get("dwell_min") or 0
            if index and leg.get("km") == 0:  # on a ferry nobody is driving
                pause += leg.get("drive_min") or 0
            elif index:
                runs[-1]["min"] += leg.get("drive_min") or 0
                if runs[-1]["min"] > limit and not runs[-1]["out"]:
                    runs[-1]["out"] = self.spot(day_no, stop["place"])
            if index == 0 or pause >= dwell:
                runs.append({"min": 0.0, "out": None})  # out: where it gets too long
        for run in runs:
            if run["out"]:
                self.add(WARN, "breaks", run["out"], f"{fmt_min(run['min'])} of driving without a "
                         f"{dwell} min break", amount=run["min"] - limit)

    def check_stays(self):
        days = self.plan["days"]
        sources, reported, previous, known = {}, set(), None, {}
        for day_no, day in enumerate(days, 1):
            stay, last_stop = day.get("stay"), day["stops"][-1]["place"]
            if not stay:
                previous = None
                if day_no < len(days):
                    self.add(FAIL, "lodging", Spot(f"D{day_no} stay", day_no, last_stop),
                             "no lodging for this night")
                continue
            spot = Spot(f"D{day_no} stay", day_no, stay.get("place"))
            if stay.get("place") != last_stop:
                self.add(FAIL, "lodging", spot, f"lodging is at {self.name(stay.get('place'))}, "
                         f"but the day ends at {self.name(last_stop)}")
            named = self.check_stay_name(stay, spot)
            lodging = (stay.get("place"), stay.get("name"))
            own = {key: stay[key] for key in ("ref", "paid", "book_by")
                   if stay.get(key) is not None}
            if lodging != previous:
                self.check_stay_date(stay, spot)
                self.check_arrival(stay, spot, named)
                reported, known = set(), {}
            elif {**known, **own} != known:  # an added night with a booking of its own
                reported = set()
                if known.get("ref") and own.get("ref") not in (None, known["ref"]):
                    self.check_stay_date(stay, spot)
            known = {**known, **own}
            # A stay of several nights is one booking, so it gets one finding.
            if self.dates[day_no - 1] >= self.today and stay.get("status") not in reported:
                reported.add(stay.get("status"))
                self.check_room(stay, spot, named)
            previous = lodging
            if (stay.get("source") or "").startswith("http"):
                sources.setdefault(stay["source"], set()).add(stay.get("name"))
        for url, names in sources.items():
            if len(names) > 1:
                self.add(WARN, "grounding", Spot("stays", None, None),
                         f"{', '.join(sorted(n or '?' for n in names))} share one source link "
                         f"({url}); give each lodging its own page")

    def check_stay_name(self, stay, spot):
        """An unnamed night is one open question, so its other gaps are only listed once named."""
        name = (stay.get("name") or "").strip()
        town = re.escape((self.name(spot.place) or "").split(",")[0])
        # A booked rental may have no better name. The town test minds capitals on purpose:
        # "Robe Hotel" is a real pub, "Robe hotel" is not a name.
        generic = stay.get("status") != "booked" and (
            GENERIC_STAY.fullmatch(name) or re.fullmatch(f"(?i:{town}) {GENERIC}", name))
        if not name or generic or UNDECIDED_STAY.search(name):
            self.add(UNKNOWN, "stay_name", spot,
                     f"no specific lodging named ({name or 'blank'}): name one or two real "
                     "places from a source")
            return False
        if not stay.get("source") and stay.get("status") != "booked":
            self.add(UNKNOWN, "grounding", spot, f"{name}: existence not confirmed by a source")
        brands = as_list((self.plan.get("preferences") or {}).get("hotel_brands"))
        if brands and stay.get("brand") not in brands and not stay.get("brand_note"):
            self.add(UNKNOWN, "brand", spot,
                     f"{name}: not {'/'.join(brands)}, and no brand_note says why")
        return True

    def check_stay_date(self, stay, spot):
        """The confirmation's date must be the first night of the booking."""
        name, night = stay.get("name") or "the room", self.dates[spot.day - 1]
        if stay.get("status") in ("booked", "held") and stay.get("date"):
            booked_for = iso_date(stay["date"])
            if booked_for is None:
                self.add(UNKNOWN, "booking", spot, f"{name}: date {stay['date']!r} is not "
                         "YYYY-MM-DD, so it was not compared with the plan")
            elif booked_for != night:
                self.add(FAIL, "booking", spot,
                         f"{name}: booked from {booked_for}, but the plan arrives on {night}")

    def check_arrival(self, stay, spot, named):
        """The latest check-in must fit the arrival on the first night."""
        name, night = stay.get("name"), self.dates[spot.day - 1]
        until = stay.get("check_in_until")
        if until is None and named:
            self.add(UNKNOWN, "check_in", spot, f"{name}: latest check-in not confirmed")
        if until in (None, "always"):
            return
        rows = self.days[spot.day - 1]["stops"]
        row = next((r for r in rows[1:] if (r["kind"], r["place"]) == ("overnight", spot.place)),
                   rows[-1])
        if row.get("arrive_utc"):
            tz, where = self.tz[row["place"]], f"{spot.where} check_in_until"
            arrival = datetime.fromisoformat(row["arrive_utc"])
            depart = parse_hhmm(self.plan["days"][spot.day - 1]["depart"], where)
            next_day = parse_hhmm(until, where) < min((6, 0), depart)
            late = minutes_between(at(night, until, tz, where, next_day), arrival)
            if late >= 1:
                self.add(FAIL, "check_in", spot, f"arrives {hhmm(arrival, tz)}, check-in closes "
                         f"{until}", amount=late)

    def check_room(self, stay, spot, named):
        """Is a room secured for a night that is still to come?"""
        name, status = stay.get("name") or "the room", stay.get("status")
        left = (self.dates[spot.day - 1] - self.today).days
        book_by = stay.get("book_by")
        due = iso_date(book_by)
        if status == "booked":
            if stay.get("paid") and isinstance(stay["paid"], str):
                self.add(WARN, "booking", spot, f"{name}: booked, but payment is not confirmed")
        elif status in ("unbooked", "cancelled") and left <= 1:
            self.add(FAIL, "booking", spot,
                     f"{name}: {status}, and the night is {'tomorrow' if left else 'tonight'}")
        elif status != "walk_up" and due and due < self.today:
            self.add(FAIL, "book_by", spot,
                     f"{name}: not booked and book-by date {due} has passed")
        elif not named:
            return
        elif status is None:
            self.add(UNKNOWN, "booking", spot, f"{name}: status not recorded")
        elif book_by and due is None:
            self.add(UNKNOWN, "book_by", spot, f"{name}: book_by {book_by!r} is not YYYY-MM-DD")
        else:
            self.add(WARN, "booking", spot, f"{name}: {status}, {left} days before that night"
                     + (f", book by {due}" if due else ""))

    def check_departure_day(self):
        """The night before a flight should be close to the airport."""
        last = self.plan["days"][-1]["stops"][-1]
        if last.get("kind") != "airport":
            return
        minutes = self.days[-1]["drive_min"]
        limit = self.rules["departure_day_max_drive_min"]
        if minutes > limit:
            day_no = len(self.days)
            self.add(WARN, "departure_day", Spot(f"D{day_no}", day_no, last["place"]),
                     f"{minutes:.0f} min of driving on the day you fly (more than {limit}); "
                     "sleep closer to the airport the night before unless the traveller "
                     "agreed to this", amount=minutes - limit)

    def check_entry_rules(self):
        tickets = {}  # place id -> {date of a booking, None if not recorded: is it held?}
        for item in self.plan.get("bookings") or []:
            if item.get("status") != "cancelled":
                dates, day = tickets.setdefault(item.get("place"), {}), iso_date(item.get("date"))
                dates[day] = dates.get(day) or item.get("status") in HELD
        for day_no, _, stop in self.walk():
            pid, rule = stop["place"], stop.get("booking")
            spot = self.spot(day_no, pid)
            if rule is None:
                if stop.get("kind") == "visit":
                    self.add(UNKNOWN, "booking_rule", spot,
                             "not checked whether booking or timed entry is needed")
            elif rule not in BOOKING_RULES:
                raise PlanError(f"{spot.where}: booking must be one of {sorted(BOOKING_RULES)}")
            elif rule == "required" and pid not in tickets:
                self.add(FAIL, "booking_rule", spot,
                         "booking is required but the bookings list has none for this place")
            elif rule == "required":
                # A ticket for a day without a visit is check_bookings' finding.
                today = self.dates[day_no - 1]
                if tickets[pid].keys() <= self.stop_days[pid] - {today}:
                    earlier = [day for day, held in tickets[pid].items() if held and day < today]
                    if earlier:
                        self.add(UNKNOWN, "booking_rule", spot, f"the ticket is dated "
                                 f"{max(earlier)}: confirm that it also covers this day")
                    else:
                        self.add(FAIL, "booking_rule", spot,
                                 "booking is required but every booking is for another day")

    def check_facts(self):
        for fact in self.plan.get("facts") or []:
            spot, item = Spot(fact.get("id", "fact"), None, None), item_id(fact)
            if fact.get("status") != "verified" or not fact.get("source"):
                self.add(UNKNOWN, "fact", spot, f"not verified: {fact.get('claim')}", item)
                continue
            checked = iso_date(fact.get("checked"))
            if checked is None:
                self.add(UNKNOWN, "fact", spot, f"no check date: {fact.get('claim')}", item)
                continue
            age = (self.today - checked).days
            if age > self.rules["max_fact_age_days"]:
                self.add(WARN, "fact", spot, f"checked {age} days ago: {fact.get('claim')}", item)

    def check_bookings(self):
        for booking in self.plan.get("bookings") or []:
            if booking.get("status") == "cancelled":
                continue
            item, pid = item_id(booking), booking.get("place")
            spot = Spot(booking.get("id") or "booking", None, pid)
            what = booking.get("what", item)
            for found in filter(None, (self.ticket_date(booking), self.ticket_status(booking))):
                level, check, text = found
                self.add(level, check, spot, f"{what}: {text}", item)

    def required_places(self):
        return places_where(self.plan, lambda stop: stop.get("booking") == "required")

    def ticket_date(self, booking):
        """Is a booked item for a day the plan is there? (level, check, message) if not."""
        pid, day = booking.get("place"), iso_date(booking.get("date"))
        held, required = booking.get("status") in HELD, pid in self.required_places()
        nights = {self.dates[n] for n, plan_day in enumerate(self.plan["days"])
                  if is_room(booking, plan_day.get("stay") or {})}
        there = nights or self.stop_days.get(pid)
        if not there:
            return (WARN, "booking", f"{booking['status']}, but the plan has no stop there: if the "
                    "stop was cut, cancel it or ask for a refund") if held and pid else None
        # A flight, a ferry or a hire car may well be dated the day before or after.
        exact = nights or required or pid in places_where(
            self.plan, lambda stop: stop.get("kind") in TIMED_KINDS)
        if day is None:
            if held and exact and (booking.get("date") or required):
                return UNKNOWN, "booking", "no usable date, so it was not compared with the plan"
        elif day not in there:
            days = ", ".join(str(d) for d in sorted(there))
            return (FAIL if held and exact else WARN, "booking",
                    f"dated {day}, but the plan is there on {days}")
        elif held and nights:
            return self.first_night(day)
        return None

    def first_night(self, day):
        """A room held from a later night leaves the first one without a room."""
        stays = dict(zip(self.dates, (item.get("stay") or {} for item in self.plan["days"])))
        first = day
        while same_booking(stays[first], stays.get(first - timedelta(days=1), {})):
            first -= timedelta(days=1)
        stay = stays[first]
        # check_stay_date compares a date in the stay itself.
        if first == day or stay.get("date") or any(
                row.get("status") in HELD and iso_date(row.get("date")) == first
                and is_room(row, stay) for row in self.plan["bookings"]):
            return None
        return FAIL, "booking", f"booked from {day}, but the plan arrives on {first}"

    def ticket_status(self, booking):
        """Is it booked, or still in time to book? (level, check, message) if not."""
        status, day = booking.get("status"), iso_date(booking.get("date"))
        due = iso_date(booking.get("book_by"))
        required = booking.get("place") in self.required_places()
        if status == "pending":
            return WARN, "booking", "ordered but payment not confirmed"
        if status == "walk_up" and required:
            return UNKNOWN, "booking", ("sold on site here, but the stop says booking is required: "
                                        "confirm which")
        if status in ("booked", "walk_up"):
            return None
        if due is None:
            return UNKNOWN, "book_by", "no book-by date"
        left = (due - self.today).days
        if left < 0:
            return FAIL, "book_by", f"not booked and book-by date {due} has passed"
        if day and due > day:
            return FAIL, "book_by", f"book-by date {due} is after the visit on {day}"
        if left <= self.rules["book_by_warn_days"]:
            return WARN, "book_by", f"book by {due}, {left} days left"
        if required:
            return WARN, "book_by", f"required and not booked yet, book by {due}"
        return None

    def check_constraints(self):
        items = self.plan.get("hard_constraints") or []
        if not items:
            self.add(UNKNOWN, "constraints", TRIP,
                     "no hard constraints recorded, so nothing was checked against "
                     "the traveller's requirements")
        for item in items:
            params = item.get("params") or {}
            problem = self.bad_params(item["type"], params)
            outcome = (FAIL, problem) if problem else getattr(
                self, f"c_{item['type']}")(params, item)
            status, detail, amount = (*outcome, None)[:3]  # not every check has an amount
            self.constraints.append({"id": item["id"], "nl": item["nl"],
                                     "status": status, "detail": detail})
            if status in (FAIL, UNKNOWN):
                self.add(status, "constraint", Spot(item["id"], None, params.get("place")),
                         f"{item['nl']}: {detail}", item["id"], amount)

    def bad_params(self, ctype, params):
        """Why a constraint cannot be checked as written, or None."""
        if ctype not in PARAMS:
            return (f"unsupported type {ctype!r}; rewrite it "
                    "with a supported type or as manual")
        required, optional = PARAMS[ctype]
        wrong = [f"{key} is missing" for key in required if params.get(key) in (None, "", [])]
        wrong += [f"{key} is not a {ctype} param" for key in params
                  if key not in required + optional and key != "note"]
        wrong += [f"{key} must be a number" for key in ("km", "minutes", "nights", "amount")
                  if key in params and not is_number(params[key])]
        wrong += [f"{key} must be text or a list of texts" for key in ("brand", "tag")
                  if not is_texts(params.get(key))]
        if params.get("date") and iso_date(params["date"]) is None:
            wrong.append("date must be YYYY-MM-DD")
        return "cannot be checked: " + ", ".join(wrong) if wrong else None

    def all_stops(self):
        for day, summary in zip(self.plan["days"], self.days):
            for stop, row in zip(day["stops"], summary["stops"]):
                yield day, stop, row

    def brand_nights(self, brands):
        return sum(1 for d in self.plan["days"] if (d.get("stay") or {}).get("brand") in brands)

    def hotels(self):
        """Hotels slept in, nights in a row at one counting once. None unless few are wanted."""
        least = (self.plan.get("preferences") or {}).get("min_nights_per_stop")
        if not is_number(least) or least <= 1:
            return None
        stays = [day["stay"] for day in self.plan["days"] if day.get("stay")]
        return sum(1 for _ in groupby(stays, lambda s: (s.get("place"), s.get("name"))))

    def c_manual(self, params, item):
        if item.get("confirmed"):
            return "PASS", f"confirmed: {item['confirmed']}"
        return UNKNOWN, "needs a person to confirm it"

    def c_must_visit(self, params, item):
        hit = any(stop["place"] == params["place"] for _, stop, _ in self.all_stops())
        return ("PASS", "on the route") if hit else (FAIL, "not on the route")

    def c_must_stay(self, params, item):
        for day in self.plan["days"]:
            stay = day.get("stay") or {}
            if stay.get("place") == params["place"] and (
                    "date" not in params or day["date"] == params["date"]):
                return "PASS", f"{stay.get('name')} on {day['date']}"
        return FAIL, "no matching night"

    def daily_limit(self, field, limit, unit, sign=1):
        """sign 1 for a maximum, -1 for a minimum."""
        bad, over, incomplete = [], 0, []
        for summary in self.days:
            excess = (summary[field] - limit) * sign
            if not summary["km_complete"]:
                incomplete.append(f"D{summary['day']}")
            elif excess > 0:
                bad.append(f"D{summary['day']} {summary[field]:.0f}")
                over += excess
        if bad:
            return FAIL, f"limit {limit} {unit}: " + ", ".join(bad), over
        if incomplete:
            return UNKNOWN, "missing legs on " + ", ".join(incomplete)
        return "PASS", f"all days within {limit} {unit}"

    def c_max_daily_km(self, params, item):
        return self.daily_limit("km", params["km"], "km")

    def c_min_daily_km(self, params, item):
        return self.daily_limit("km", params["km"], "km", sign=-1)

    def c_max_daily_drive_min(self, params, item):
        return self.daily_limit("drive_min", params["minutes"], "min")

    def c_arrive_between(self, params, item):
        # A day's first stop is where it starts, not an arrival.
        rows = [(day_date, row) for day_date, summary in zip(self.dates, self.days)
                for row in summary["stops"][1:] if row["place"] == params["place"]
                and params.get("date") in (None, summary["date"])]
        if not rows:
            return FAIL, "the plan never arrives there" + (
                f" on {params['date']}" if params.get("date") else "")
        day_date, row = rows[0]
        if row["arrive"] is None:
            return UNKNOWN, "arrival time could not be computed"
        early, late = period(day_date, params["from"], params["to"], self.tz[params["place"]],
                             f"constraint {item['id']}")
        arrival = datetime.fromisoformat(row["arrive_utc"]).replace(second=0, microsecond=0)
        outside = max(minutes_between(arrival, early), minutes_between(late, arrival))
        if outside <= 0:
            return "PASS", f"arrives {row['arrive']}"
        return FAIL, f"arrives {row['arrive']}, wanted {params['from']}-{params['to']}", outside

    def c_min_dwell(self, params, item):
        spent = sum(s.get("dwell_min") or 0 for _, s, _ in self.all_stops()
                    if s["place"] == params["place"])
        if spent >= params["minutes"]:
            return "PASS", f"{spent} min"
        return FAIL, f"{spent} min, wanted {params['minutes']}", params["minutes"] - spent

    def c_min_nights_brand(self, params, item):
        nights = self.brand_nights(as_list(params["brand"]))
        if nights >= params["nights"]:
            return "PASS", f"{nights} nights"
        return FAIL, f"{nights} nights, wanted {params['nights']}", params["nights"] - nights

    def stay_costs(self):
        """({night: cost}, nights without a cost)."""
        costs, missing = {}, []
        for day_no, day in enumerate(self.plan["days"], 1):
            stay = day.get("stay")
            if stay and stay.get("cost") is None:
                missing.append(f"D{day_no} {stay.get('name')}")
            elif stay:
                costs[f"D{day_no} {stay.get('name')}"] = stay["cost"]
        return costs, missing

    def mixed_currencies(self, params, items):
        found = {str(x["currency"]).upper() for x in [params, *items] if x and x.get("currency")}
        return "costs are in different currencies: " + ", ".join(sorted(found)) if len(
            found) > 1 else None

    def c_max_nightly_cost(self, params, item):
        mixed = self.mixed_currencies(params, [d.get("stay") for d in self.plan["days"]])
        if mixed:
            return UNKNOWN, mixed
        costs, missing = self.stay_costs()
        over = {night: cost for night, cost in costs.items() if cost > params["amount"]}
        if over:
            return (FAIL, f"over {params['amount']} a night: "
                    + ", ".join(f"{night} {cost:.0f}" for night, cost in over.items()),
                    sum(over.values()) - params["amount"] * len(over))
        if missing:
            return UNKNOWN, "no cost for " + ", ".join(missing)
        return "PASS", f"every night within {params['amount']}"

    def c_avoid_tag(self, params, item):
        avoid = {tag.lower() for tag in as_list(params["tag"])}
        shown = ", ".join(repr(tag) for tag in as_list(params["tag"]))
        hits, untagged, used = [], [], set()
        for day, stop, _ in self.all_stops():
            tags = self.places[stop["place"]].get("tags")
            here = f"{day['date']} {self.name(stop['place'])}"
            if tags is None and stop.get("kind") == "visit":
                untagged.append(here)
            tags = {tag.lower() for tag in as_list(tags)}
            used |= tags
            if tags & avoid:
                hits.append(here)
        if hits:
            return FAIL, f"tagged {shown}: " + ", ".join(hits), len(hits)
        if untagged:
            return UNKNOWN, "places without tags: " + ", ".join(untagged)
        near = {match for tag in avoid for match in get_close_matches(tag, used, 1, 0.8)}
        if near:
            return UNKNOWN, (f"no stop tagged {shown}, but some are tagged "
                             f"{', '.join(sorted(near))}: use one spelling")
        return "PASS", f"no stop tagged {shown}"

    def c_no_visits_on(self, params, item):
        day_date = iso_date(params["date"])
        if day_date not in self.dates:
            return UNKNOWN, f"{params['date']} is not a day of this trip"
        hits = [self.name(stop["place"]) for day_no, _, stop in self.walk()
                if self.dates[day_no - 1] == day_date and stop.get("kind") == "visit"]
        if hits:
            return FAIL, f"visits on {params['date']}: " + ", ".join(hits), len(hits)
        return "PASS", f"no visits on {params['date']}"

    def c_max_budget(self, params, item):
        extras = self.plan.get("extra_costs") or []
        mixed = self.mixed_currencies(params, extras + [d.get("stay") for d in self.plan["days"]])
        if mixed:
            return UNKNOWN, mixed
        costs, missing = self.stay_costs()
        missing += [str(extra.get("what", "an extra cost")) for extra in extras
                    if extra.get("cost") is None]
        total = sum(costs.values()) + sum(extra.get("cost") or 0 for extra in extras)
        counted = f"{len(costs)} nights" + (f" and {len(extras)} extra costs" if extras else
                                            " only, no extra_costs listed")
        if total > params["amount"]:
            return (FAIL, f"{total:.0f} is over {params['amount']} ({counted})",
                    total - params["amount"])
        if missing:
            return UNKNOWN, "no cost for " + ", ".join(missing)
        return "PASS", f"{total:.0f} of {params['amount']} ({counted})"

    def result(self):
        counts = {level: sum(1 for f in self.findings if f["level"] == level)
                  for level in (FAIL, UNKNOWN, WARN)}
        verdict = "FAIL" if counts[FAIL] else "UNVERIFIED" if counts[UNKNOWN] else "PASS"
        slacks = [d["sunset_slack_min"] for d in self.days if d["sunset_slack_min"] is not None]
        brands = brands_of(self.plan)
        metrics = {
            "total_km": round(sum(d["km"] for d in self.days), 1),
            "total_drive_min": round(sum(d["drive_min"] for d in self.days), 1),
            "longest_day_drive_min": round(max(d["drive_min"] for d in self.days), 1),
            "min_sunset_slack_min": round(min(slacks), 1) if slacks else None,
            "brand_nights": self.brand_nights(brands) if brands else None,
            "hotels": self.hotels(),
            "legs_missing": sum(1 for f in self.findings if f["check"] == "leg"),
        }
        return {"verdict": verdict, "counts": counts, "metrics": metrics,
                "rules_changed": [
                    {"rule": rule, "default": default, "value": self.rules[rule]}
                    for rule, default in DEFAULT_RULES.items() if self.rules[rule] != default],
                "days": self.days, "constraints": self.constraints,
                "findings": self.findings}


def evaluate(path, today):
    """Read and check a plan file. Returns (plan, result), or raises PlanError."""
    try:
        with open(path, encoding="utf-8") as handle:
            plan = json.load(handle)
    except (OSError, ValueError) as exc:
        raise PlanError(f"cannot read {path}: {exc}") from exc
    try:
        return plan, Checker(plan, today).run()
    except (KeyError, TypeError, AttributeError, ValueError, OverflowError) as exc:
        raise PlanError(f"malformed plan: {exc!r}") from exc


def by_subject(result, level):
    """Findings of one level by check and by what they are about, whatever day that is on."""
    found = {}
    for f in result["findings"]:
        if f["level"] == level:
            # A new fuel stop can split one long stretch in two, so compare the km over in total.
            subject = "all" if f["check"] == "fuel" and level == FAIL else str(
                f["item"] or f["place"])
            found.setdefault((f["check"], subject), []).append(f)
    return found


def looser(rule, old, new):
    if rule == "unknown_hours_window":
        old, new = ([parse_hhmm(text, rule) for text in window] for window in (old, new))
        return new[0] < old[0] or new[1] > old[1]
    return new > old if rule in HIGHER_IS_LOOSER else new < old


def weakened(old, new):
    """True unless a constraint still asks for at least as much."""
    kind, before, after = old["type"], old.get("params") or {}, new.get("params") or {}
    if kind != new["type"] or kind == "manual" and old["nl"] != new["nl"]:
        return True
    times = [params.get(key) for params in (before, after) for key in ("from", "to")]
    for key, a in before.items():
        b = after.get(key)
        if a == b or key == "note":
            continue
        kept = False
        if is_number(a) and is_number(b):
            kept = b <= a if kind.startswith("max_") else b >= a
        elif key == "tag" and is_texts(a) and is_texts(b):
            kept = set(as_list(a)) <= set(as_list(b))
        elif key == "brand" and b and is_texts(a) and is_texts(b):
            kept = set(as_list(b)) <= set(as_list(a))
        elif key in ("from", "to") and all(times):
            was, now = (period(date(2000, 1, 1), *pair, timezone.utc, f"constraint {old['id']}")
                        for pair in (times[:2], times[2:]))
            kept = was[0] <= now[0] and now[1] <= was[1]
        if not kept:
            return True
    return False


def is_visit(stop):
    return stop.get("kind") == "visit"


def lost_bookings(old_items, new_items):
    """Yield (id, text) for each booked or pending item that moved, went or is held no more."""
    def row(item):
        return str(item_id(item)), str(item.get("date")), item.get("place")
    before = set(map(row, old_items))
    for item in old_items:
        if item.get("status") not in HELD or item in new_items:
            continue
        name, day, _ = row(item)
        # Items may share an id. One that was there before is not another one that moved.
        rows = [new for new in new_items if row(new) == row(item)] or sorted(
            (new for new in new_items if row(new)[0] == name and row(new) not in before),
            key=lambda new: str(new.get("date")) != day)
        now = rows[0] if rows else None
        moved = [f"{item[key]} -> {now.get(key)}" for key in ("date", "place")
                 if now and item.get(key) and now.get(key) != item[key]]
        if now is None:
            yield name, f"removes booking {name} ({item['status']})"
        elif moved:
            yield name, f"moves booking {name} {', '.join(moved)}"
        elif now.get("status") not in HELD:
            yield None, f"booking {name} was {item['status']}, now {now.get('status')}"


def lost_stays(old_days, new_days):
    """Yield (id, text) for each booked or held stay that moved, went or became another hotel."""
    nights = {day["date"]: day.get("stay") or {} for day in new_days}
    lost, replaced = {}, {}
    for day in old_days:
        stay, now = day.get("stay") or {}, nights.get(day["date"], {})
        pid, name, new_name = stay.get("place"), stay.get("name") or "?", now.get("name") or "?"
        status, new_status = stay.get("status"), now.get("status")
        moved, renamed = now.get("place") != pid, name not in new_name and new_name not in name
        if (status == "booked" and (moved or new_status != "booked" and new_name != name)
                or status == "held" and (moved or renamed or new_status not in ("booked", "held"))):
            lost.setdefault((status, pid, name), []).append(day["date"])
        elif status == "booked" and renamed:
            replaced[f"booked stay {name} is now {new_name}"] = True
    for (status, pid, name), dates in lost.items():
        when = ", ".join(dates)
        if status == "held":
            yield None, f"gives up the held room {name} ({when})"
        else:
            yield f"stay:{pid}", f"moves or removes the booked stay {name} ({when})"
    yield from ((None, text) for text in replaced)


def deadlines(plan):
    """{place: every be_by there, in the order of the trip}."""
    times = {}
    for day in plan["days"]:
        for stop in day["stops"]:
            if stop.get("be_by"):
                times.setdefault(stop["place"], []).append(
                    parse_hhmm(stop["be_by"], f"{stop['place']} be_by"))
    return times


def lost_ground(old_plan, new_plan):
    """Yield (id, text) for each requirement or booking the edit gives up.

    These need the traveller's word, whatever they do for the findings. A change with
    no id is only worth mentioning.
    """
    old_rules, new_rules = rules_of(old_plan), rules_of(new_plan)
    for rule in DEFAULT_RULES:
        if looser(rule, old_rules[rule], new_rules[rule]):
            yield rule, f"loosens rule {rule} {old_rules[rule]} -> {new_rules[rule]}"
    old_range, new_range = ((plan.get("vehicle") or {}).get("range_km")
                            for plan in (old_plan, new_plan))
    if old_range and (not new_range or new_range > old_range):
        yield "range_km", f"changes the vehicle's range_km {old_range} -> {new_range}"
    old_legs, new_legs = (places_where(plan, lambda stop: (stop.get("leg") or {}).get("night_ok"))
                          for plan in (old_plan, new_plan))
    for pid in new_legs - old_legs:
        yield f"night_ok:{pid}", f"adds night_ok on a leg to {pid}"
    wanted = {str(c["id"]): c for c in new_plan.get("hard_constraints") or []}
    for item in old_plan.get("hard_constraints") or []:
        name = str(item["id"])
        if name not in wanted:
            yield name, f"removes requirement {name} ({item['nl']})"
        elif weakened(item, wanted[name]):
            yield name, f"changes requirement {name} ({item['nl']})"
    yield from lost_bookings(old_plan.get("bookings") or [], new_plan.get("bookings") or [])
    yield from lost_stays(old_plan["days"], new_plan["days"])
    new_times = deadlines(new_plan)
    for pid, times in deadlines(old_plan).items():
        for was, now in zip(times, new_times.get(pid, [])):
            if now > was:
                yield None, "be_by at {} {:02d}:{:02d} -> {:02d}:{:02d}".format(pid, *was, *now)


def unwatched(old_plan, new_plan):
    """Yield (check, subject) of findings that are gone because nobody looks any more.

    Nothing was fixed. No check means every check, no subject means every place.
    """
    def ids(plan):
        return Counter(str(item_id(item)) for name in ("facts", "bookings")
                       for item in plan.get(name) or [])
    for name in ids(old_plan) - ids(new_plan):
        yield None, name

    for nights, test, checks in (
            (False, is_visit, ("hours", "dwell", "booking_rule")),
            (False, lambda stop: stop.get("be_by"), ("be_by",)),
            (False, lambda stop: stop.get("closed_on"), ("hours",)),
            (False, lambda stop: stop.get("last_entry"), ("hours",)),
            (False, lambda stop: stop.get("hours_for") or stop.get("hours") == "always",
             ("hours",)),
            (True, lambda stay: stay.get("date"), ("booking",)),
            (True, lambda stay: stay.get("book_by") or stay.get("status") in ("booked", "walk_up"),
             ("book_by",))):
        before, after = (places_where(plan, bool, nights) for plan in (old_plan, new_plan))
        for pid in places_where(old_plan, test, nights) - places_where(new_plan, test, nights):
            if after[pid] >= before[pid]:  # still in the plan, so it wasn't cut
                yield from ((check, pid) for check in checks)

    def drives(plan, end, recorded):
        """Legs with or without this end, by place and numbers: new numbers are a new leg."""
        legs = ((stop["place"], stop.get("leg") or {}) for day in plan["days"]
                for stop in day["stops"])
        return Counter((pid, leg.get("km"), leg.get("drive_min")) for pid, leg in legs
                       if bool(leg.get(end)) is recorded)
    for end in ("from", "to"):
        stripped = drives(new_plan, end, False) - drives(old_plan, end, False)
        yield from (("stale_leg", pid) for pid, *_ in stripped & drives(old_plan, end, True))

    old_costs, new_costs = (Counter(str(cost.get("what")) for cost in plan.get("extra_costs") or [])
                            for plan in (old_plan, new_plan))
    if old_costs - new_costs:
        yield from (("constraint", str(c["id"])) for c in old_plan.get("hard_constraints") or []
                    if c["type"] == "max_budget")
    old_brands, new_brands = (set(as_list((plan.get("preferences") or {}).get("hotel_brands")))
                              for plan in (old_plan, new_plan))
    if old_brands and not (new_brands and new_brands <= old_brands):
        yield "brand", None


def blinder(was, now):
    """True if more drives or days are without times than before, so less could be checked."""
    def gaps(result):
        return result["metrics"]["legs_missing"], sum(not day["timed"] for day in result["days"])
    return any(b > a for a, b in zip(gaps(was), gaps(now)))


def growth(known, found, step, same_days):
    """(how much worse findings about one thing got, the one that shows it).

    An hour later on one day is not made up for by an hour less on another, or by a repair,
    so each finding is compared with the one on its own day before, and the rest in trip order.
    """
    def change(before, after):
        """Endless if one lost its amount: 20 min late is less than closed that day."""
        was, now = (sum(f["amount"] is None for f in group) for group in (before, after))
        if was != now:
            return math.copysign(math.inf, now - was) if len(before) == len(after) else 0
        return sum(f["amount"] or 0 for f in after) - sum(f["amount"] or 0 for f in before)

    def day_of(finding):
        return finding["day"] or 0
    if found[0]["check"] == "fuel" or not same_days and len(known) != len(found):
        return change(known, found), found[0]
    old, new = ({(day, n): f for day, items in groupby(sorted(group, key=day_of), key=day_of)
                 for n, f in enumerate(items)} for group in (known, found))
    same = [key for key in new if same_days and key in old]
    pairs = [(old.pop(key), new.pop(key)) for key in same] + list(zip(old.values(), new.values()))
    changes = sorted(((change([a], [b]), b) for a, b in pairs), key=lambda item: item[0])
    grown = changes[-1][0] > step or sum(amount for amount, _ in changes) > 0
    return changes[-1 if grown else 0]


def moved_days(known, found):
    """Pairs of (old day, new day) where a finding is on another day than before."""
    was, now = (Counter(f["day"] for f in group if f["day"]) for group in (known, found))
    return zip(sorted((was - now).elements()), sorted((now - was).elements()))


def compare_findings(old, new, allow_new_unknowns):
    """What the edit does to the findings: (reasons, worse, improved, notes)."""
    (old_plan, was), (new_plan, now) = old, new
    reasons, worse, improved, notes = [], [], [], []
    passed = {("constraint", str(c["id"])) for c in was["constraints"] if c["status"] == "PASS"}
    counted = {("constraint", str(c["id"])) for c in new_plan.get("hard_constraints") or []
               if c["type"] in COUNTED}
    unseen = set(unwatched(old_plan, new_plan))
    if unseen:
        notes.append("no longer checked: " + ", ".join(sorted(
            f"{subject or 'everywhere'} ({check})" if check else subject
            for check, subject in unseen)))
    blind, unsure = blinder(was, now), 0
    questions = [by_subject(result, UNKNOWN) for result in (was, now)]
    for level in (FAIL, UNKNOWN, WARN):
        before, after = by_subject(was, level), by_subject(now, level)
        uncounted, moved = 0, []  # uncounted: findings that are gone, but that nobody fixed
        for key in {**after, **before}:
            check, subject = key
            known, found = before.get(key, []), after.get(key, [])
            days = [f["day"] for f in known]
            found.sort(key=lambda f: f["day"] not in days)  # what was there before comes first
            gone = max(0, len(known) - len(found))
            hidden = unseen & {key, (None, subject), (check, None)}
            if hidden:
                uncounted += gone
            elif gone and level != UNKNOWN:
                asked = [len(result.get(key, [])) for result in questions]
                lost = gone if blind and (level == WARN or check in TIMED_CHECKS) else max(
                    0, min(gone, asked[1] - asked[0]))
                uncounted += lost
                unsure += lost if level == FAIL else 0
            fresh = [] if known and subject == "all" else found[len(known):]
            for f in fresh:
                text = f"introduces {level} {check} at {f['where']}: {f['message']}"
                if level == WARN:
                    worse.append(text)
                elif level == UNKNOWN and allow_new_unknowns and key not in passed:
                    notes.append(text + " (allowed; research this next)")
                else:
                    reasons.append(text)
            if fresh or not known or not found:
                continue
            step = 0 if key in counted or subject == "None" else GATE_STEP
            change, shown = growth(known, found, step, len(was["days"]) == len(now["days"]))
            by = "" if math.isinf(change) else f" by {abs(change):.0f}"
            text = f"{level} {check} at {shown['where']}{by}"
            open_question = level == UNKNOWN and allow_new_unknowns
            if change > step:
                (worse if level == WARN or open_question else reasons).append(
                    f"increases {text}: {shown['message']}")
            elif change < -step and not (gone or hidden or blind or open_question):
                improved.append(f"reduces {text}")
            if level != WARN and len(was["days"]) == len(now["days"]):
                moved += [f"{check} at {subject} from D{a} to D{b}"
                          for a, b in moved_days(known, found)]
        if moved:
            worse.append(f"{level} moved: " + ", ".join(moved))
        # A new stop's facts are unresearched, so then compare only what is known.
        if level != UNKNOWN or not allow_new_unknowns:
            if now["counts"][level] < was["counts"][level] - uncounted:
                improved.append(f"{level} {was['counts'][level]} -> {now['counts'][level]}")
    if unsure:
        notes.append(f"{unsure} failure(s) can't be checked any more")
    return reasons, worse, improved, notes


def compare_metrics(old, new):
    """What the edit does to the whole trip: (reasons, worse, improved, notes)."""
    (old_plan, was), (new_plan, now) = old, new
    worse, improved = [], []
    cut = places_where(old_plan, is_visit).keys() - places_where(new_plan, is_visit).keys()
    same_brands = set(brands_of(old_plan)) == set(brands_of(new_plan))
    for name, label, unit, sign, step in GATE_METRICS:
        a, b = was["metrics"][name], now["metrics"][name]
        if a is None or b is None or name == "brand_nights" and not same_brands:
            continue
        gain, text = (b - a) * sign, f"{label} {a:g} -> {b:g} {unit}".strip()
        # A leg without numbers makes a day look shorter than it is.
        if gain <= -max(step, 1) and not (unit and blinder(now, was)):
            worse.append(text)
        elif gain > 0 and gain >= step and not (unit and blinder(was, now)) and not (
                cut and name in ("total_drive_min", "hotels")):
            improved.append(text)
    names = sorted(old_plan["places"][pid].get("name") or pid for pid in cut)
    return [], worse, improved, ["no longer visits: " + ", ".join(names)] if names else []


def compare(old, new, user_requested=False, allow_new_unknowns=False, dropped=()):
    """Decide whether new may replace old. Both are (plan, result) pairs from evaluate().

    Returns (accepted, reasons, worse): worse lists what an accepted edit still costs.
    dropped holds ids of requirements and bookings the traveller chose to give up.
    """
    reasons, worse, improved, notes = [], [], [], []
    unused = list(dropped)
    for item, text in lost_ground(old[0], new[0]):
        if item is None:
            worse.append(text)
        elif item in dropped:
            notes.append(f"{text}: the traveller's choice")
            unused = [name for name in unused if name != item]
        else:
            reasons.append(f"{text}; if the traveller asked for that, add "
                           f"--dropped {shlex.quote(item)}")
    for found in compare_findings(old, new, allow_new_unknowns), compare_metrics(old, new):
        for target, texts in zip((reasons, worse, improved, notes), found):
            target += texts
    unused = [f"{name}: nothing with this id was dropped" for name in unused]

    if reasons:
        return False, reasons + unused, worse
    requested = user_requested or len(unused) < len(dropped)
    notes += unused
    changed = worse or notes
    if requested:
        return True, ["requested by the traveller" + (
            "" if changed else ", and nothing regressed"), *notes], worse
    if improved:
        return True, improved + notes, worse
    return False, [("" if changed else "nothing regressed, but ") + "nothing measurably improved",
                   *notes], worse


def verdict_line(result):
    return (f"VERDICT: {result['verdict']}  "
            f"(FAIL {result['counts'][FAIL]}, UNKNOWN {result['counts'][UNKNOWN]}, "
            f"WARN {result['counts'][WARN]})")


def print_report(result):
    print(verdict_line(result))
    metrics = result["metrics"]
    slack = metrics["min_sunset_slack_min"]
    print(f"Total {metrics['total_km']} km; longest day "
          f"{fmt_min(metrics['longest_day_drive_min'])} driving before buffer; "
          f"tightest sunset margin {'unknown' if slack is None else f'{slack} min'}")
    if metrics["legs_missing"]:
        print(f"{metrics['legs_missing']} legs have no distance or time, so the totals are too low")
    if result["rules_changed"]:
        print("Rules changed from the default: " + ", ".join(
            f"{r['rule']} {r['default']} -> {r['value']}" for r in result["rules_changed"]))
    print()
    for day in result["days"]:
        print(f"D{day['day']} {day['date']}: {day['km']:.0f} km, "
              f"{fmt_min(day['drive_min'])} driving")
        for row in day["stops"]:
            leg = f"+{row['leg_km']:.0f} km" if row["leg_km"] is not None else ""
            print(f"   {row['arrive'] or '--:--'}-{row['leave'] or '--:--'}  "
                  f"{row['name']}  {leg}")
    if result["constraints"]:
        print("\nConstraints")
        for item in result["constraints"]:
            print(f"   [{item['status']}] {item['id']}: {item['nl']} ({item['detail']})")
    for level in (FAIL, UNKNOWN, WARN):
        rows = [f for f in result["findings"] if f["level"] == level and f["check"] != "constraint"]
        if rows:
            print(f"\n{level}")
            for row in rows:
                print(f"   [{row['check']}] {row['where']}: {row['message']}")


def print_decision(accepted, reasons, worse, result):
    print("ACCEPTED" if accepted else "REJECTED")
    for reason in reasons:
        print(f"   {reason}")
    if worse:
        print("got worse:")
        for item in worse:
            print(f"   {item}")
    if any(reason.startswith(("introduces FAIL", "increases FAIL")) for reason in reasons):
        print("If the edit only corrects a wrong fact, keep it: check it without --baseline "
              "and repair from there.")
    print(verdict_line(result))


def main():
    utf8_output()
    parser = argparse.ArgumentParser(description="Check a road trip plan.")
    parser.add_argument("plan")
    parser.add_argument("--baseline", help="previous plan; accept or reject this edit")
    parser.add_argument("--user-requested", action="store_true",
                        help="with --baseline: the traveller asked for this change, so "
                             "it need not improve a metric, but it may not regress")
    parser.add_argument("--allow-new-unknowns", action="store_true",
                        help="with --baseline: the edit adds a new stop or hotel whose "
                             "facts are not researched yet. New UNKNOWNs are listed "
                             "instead of rejecting the edit. New FAILs still reject it")
    parser.add_argument("--dropped", action="append", default=[], metavar="ID",
                        help="with --baseline: a requirement, rule or booking the traveller "
                             "chose to drop or change, by the id the rejection names. Repeatable")
    parser.add_argument("--today", help="YYYY-MM-DD, defaults to the system date")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    try:
        today = iso_date(args.today) if args.today else date.today()
        if today is None:
            raise PlanError(f"--today: expected YYYY-MM-DD, got {args.today!r}")
        plan, result = evaluate(args.plan, today)
        decision = compare(evaluate(args.baseline, today), (plan, result),
                           args.user_requested, args.allow_new_unknowns,
                           args.dropped) if args.baseline else None
    except PlanError as exc:
        print(f"INVALID PLAN: {exc}", file=sys.stderr)
        return 3
    if decision:
        accepted, reasons, worse = decision
        if args.json:
            print(json.dumps({"accepted": accepted, "reasons": reasons, "worse": worse,
                              "verdict": result["verdict"], "counts": result["counts"]},
                             indent=2, ensure_ascii=False))
        else:
            print_decision(accepted, reasons, worse, result)
        return 0 if accepted else 4
    if args.json:
        print(json.dumps(result, indent=2, ensure_ascii=False))
    else:
        print_report(result)
    return {"PASS": 0, "FAIL": 1, "UNVERIFIED": 2}[result["verdict"]]


if __name__ == "__main__":
    sys.exit(main())
