#!/usr/bin/env python3
"""Choose where to sleep each night so the trip gets the most brand nights within the limits.

    choose_nights.py trip.json                         list the best options, change nothing
    choose_nights.py trip.json --write trip_v4.json    save option 1 as a new plan
    choose_nights.py trip.json --write new.json --pick 2
    choose_nights.py trip.json --offline               straight-line estimate, no network

The route is treated as one line: every stop of every day, in order. A night is spent at
a town on that line: where a day ends now, or an `overnight_candidates` entry, which goes
in after every pass of its `after` place, in the order listed (if the route doesn't pass
there, `after` can name an earlier candidate). A town can host as many nights in a row as
it has entries. Stops stay in order and are assigned to whichever day passes them. A town
nobody sleeps in leaves the route, unless the trip needs it for a visit, a booking, a `be_by`,
`"fixed": true`, a requirement or the day's only fuel: then it stays as a stop on the way. A
visit counts only as a stop of its own, not as the `start` of a day.

Limits come from the plan's `max_daily_km` and `max_daily_drive_min` constraints, or
`--max-km` / `--max-drive-min`. Kept fixed: booked stays, booked or pending `bookings` that
name a `place` and `date`, `must_stay`, `no_visits_on` dates (for visits), and the day of an
airport stop or one with `"fixed": true`. Once the trip has started, nights before today stay
too, whatever the limits. Drive times recorded in the plan beat the router's.

Options are ranked by brand nights (`preferences.hotel_brands` and `min_nights_brand`), then
by fewer hotels if `preferences.min_nights_per_stop` is 2 or more, then driving on a flight
day beyond the `departure_day_max_drive_min` rule, then the longest driving day, then total
driving. The search starts with the most brand nights and stops when the list is full. If
`preferences.brand_rule` is "price_first", fewer nights without a `cost` and then the lowest
total cost rank before all that. Towns with no brand candidate are listed, because a hotel
nobody looked up can't be chosen.

The same towns are listed once, with the split of the stops that fails the fewest checks. Two
hotels in one town count as the same unless only one is a preferred brand or, when the price
comes first, they cost different amounts. What the checker still fails with these drive times
is shown beside an option, not hidden. Always re-route and check the written plan.
"""
import argparse
import copy
import math
import shlex
import sys
from collections import Counter, namedtuple
from datetime import date
from functools import lru_cache
from itertools import chain, islice

import verify_trip as vt
from order_stops import WORTHWHILE_MIN, closed_notes
from route_legs import (by_hand, check_output, drive_table, exit_code, has_numbers, measured,
                        save_plan)

SLACK = 0.10  # how far over a limit a near miss may go
TOP, NEAR_TOP = 5, 3
SPLITS = 20  # ways to split the stops between the same towns that are checked
SLOW, SLOW_MIN = 1.15, 15  # a drive recorded as this much longer than usual is worth a note
MAX_ARRANGEMENTS = 500_000  # a few seconds
# What a stay and a candidate have in common. The rest of a stay belongs to its own date.
LODGING_FIELDS = ("name", "brand", "cost", "currency", "source", "sleeps", "check_in_from",
                  "check_in_until", "check_out_by")

Option = namedtuple("Option", "nights days brand_nights hotels depart_over over price")


def params_of(plan, ctype):
    return [c.get("params") or {} for c in plan.get("hard_constraints") or [] if c["type"] == ctype]


def by_price(plan):
    rule = (plan.get("preferences") or {}).get("brand_rule")
    return str(rule).strip().lower().replace(" ", "_") == "price_first"


def currencies(stays):
    return sorted({str(stay["currency"]).upper() for stay in stays if stay.get("currency")})


def other_hotel(plan, a, b):
    """True if two stays in one town are worth telling apart: by brand, or by price."""
    brands = vt.brands_of(plan)
    return (a.get("brand") in brands) != (b.get("brand") in brands) or (
        by_price(plan) and a.get("name") != b.get("name") and a.get("cost") != b.get("cost"))


def place_name(plan, pid):
    return plan["places"][pid].get("name") or pid


def build_line(plan):
    """The trip as one list of items, in travel order.

    Role "end" is the first and the last item, "town" a place for one night at one hotel, and
    "stop" anything else. A town that is a night now has its number in `night`, its overnight
    stop in `stop` and the next day's first stop in `start`. `keep` items stay on the route
    even when nobody sleeps there: True for a stop to make, such as a visit, "town" for a night
    the day only has to pass, "fuel" if it would lose its fuel stop. `day` ties an airport or
    `fixed` stop to its day.
    """
    line, days = [], plan["days"]
    needed = {(c.get("params") or {}).get("place") for c in plan.get("hard_constraints") or []
              if c["type"] != "must_stay"}
    needed |= {b.get("place") for b in plan.get("bookings") or [] if b.get("status") in vt.HELD}

    def add(place, stop=None, prev=None, day=None):
        line.append({"place": place, "stop": stop, "prev": prev, "start": None, "role": "stop",
                     "stay": {}, "keep": True, "night": None, "day": day, "depth": 0,
                     "candidate": None})

    for n, day in enumerate(days):
        stops, last_day, stay = day["stops"], n == len(days) - 1, day.get("stay") or {}
        first, last = stops[0], stops[-1]
        if n and line[-1]["place"] != first["place"]:
            raise vt.PlanError(f"D{n + 1} doesn't start where D{n} ended: fix that first")
        if not last_day and stay.get("place", last["place"]) != last["place"]:
            raise vt.PlanError(f"D{n + 1} doesn't end where its stay is: fix that first")
        if n == 0:
            add(first["place"])
        landed = last_day and n and len(stops) == 1  # already where the trip ends
        line[-1]["start"] = None if landed else first
        for prev, stop in zip(stops, stops[1:]):
            tied = stop.get("kind") == "airport" or stop.get("fixed")
            add(stop["place"], stop, prev["place"], n if tied else None)
        if len(stops) == 1:  # a day without driving: only the night, or the flight home
            add(first["place"], first if landed else None)
        if not last_day:
            stop = line[-1]["stop"] or {}
            keep = (bool(stop.get("be_by") or stop.get("fixed"))
                    or stop.get("kind") not in (None, "overnight", "start", "pass")
                    or last["place"] in needed and "town" or bool(stop.get("refuel")) and "fuel")
            line[-1].update(role="town", night=n, stay=stay, keep=keep)
    line[0]["role"] = line[-1]["role"] = "end"
    add_candidates(plan, line)
    return line


def add_candidates(plan, line):
    """Put each candidate behind every pass of its `after` place, in the order listed."""
    # A visit or `be_by` that ends a day is made once, so no candidate gets a copy of it.
    now = {item["place"]: {**item, "stop": None} if item["keep"] is True else item
           for item in line if item["role"] == "town"}
    candidates = plan.get("overnight_candidates") or []
    if not isinstance(candidates, list):
        raise vt.PlanError(f"overnight_candidates: expected a list, got {candidates!r}")
    for cand in candidates:
        if not isinstance(cand, dict) or cand.get("place") not in list(plan["places"]):
            raise vt.PlanError(f"overnight_candidates: {cand!r} has no known place")
        pid, after = cand["place"], cand.get("after")
        check_lodging(cand, f"candidate {pid}")
        named = [i for i, item in enumerate(line) if item["place"] == after]
        passes = [i for i in named if not line[i]["depth"]] or named  # the route comes first
        if not passes:
            raise vt.PlanError(f"candidate {pid}: 'after' place {after} is not on the route")
        if pid in now and names_no_hotel(plan, cand):  # the plan knows its own hotel there better
            cand = {**cand, **lodging(now[pid]["stay"])}
        same = now.get(pid, {"stop": None, "prev": None, "start": None, "stay": cand})
        if other_hotel(plan, same["stay"], cand):  # what the stop says is about the old one
            same = {**same, "stay": cand, "stop": {
                key: value for key, value in (same["stop"] or {}).items()
                if key not in ("note", "short")} or None}
        for i in reversed(passes):
            anchor = line[i]
            town = {"role": "town", "candidate": cand, "stay": same["stay"]}
            if (pid == after and anchor["role"] == "stop"
                    and anchor["stop"].get("kind") == "pass"):
                anchor.update(town)  # the route already passes through, so sleep there
                continue
            at = i if i == len(line) - 1 else i + 1
            while i < at and line[at]["depth"] > anchor["depth"]:
                at += 1  # behind the candidates already here
            line.insert(at, {**same, **town, "place": pid, "keep": False, "night": None,
                             "day": None, "depth": anchor["depth"] + 1})


def names_no_hotel(plan, cand):
    """True if the candidate is only a town, with no name or the town's own."""
    return (not lodging({**cand, "name": None})
            and place_name(plan, cand["place"]).startswith(cand.get("name") or ""))


def check_lodging(cand, where):
    """Stop on a bad value here: the checker would blame it on a day that sleeps there."""
    for key in LODGING_FIELDS:
        value, number = cand.get(key), key in ("cost", "sleeps")
        if value is not None and not (vt.is_number(value) if number else isinstance(value, str)):
            raise vt.PlanError(f"{where}: {key} must be {'a number' if number else 'text'}, "
                               f"got {value!r}")
    for key in ("check_in_from", "check_in_until", "check_out_by"):
        if cand.get(key) not in (None, "always"):
            vt.parse_hhmm(cand[key], f"{where} {key}")


def between(line, a, b):
    """Items on the way from a to b. A town that was only a night needs no extra stop if the day
    starts or ends there, and nor does its fuel if the car refuels at the start or end."""
    ends = (line[a]["place"], line[b]["place"])
    fuel = any((source or {}).get("refuel") for i in (a, b)
               for source in (line[i]["stop"], line[i]["candidate"]))
    return [i for i in range(a + 1, b) if line[i]["keep"]
            and not (line[i]["keep"] in ("town", "fuel") and line[i]["place"] in ends)
            and not (line[i]["keep"] == "fuel" and fuel)]


def own_leg(line, a, b):
    """The plan's own leg from a to b, or None if it has none measured for that drive."""
    leg, start, end = (line[b]["stop"] or {}).get("leg") or {}, line[a]["place"], line[b]["place"]
    return leg if leg and measured(leg, line[b]["prev"], end) == (start, end) else None


def drive(line, table, a, b):
    """(km, minutes) driven from a to b, by the plan's own numbers if it has them, else the
    router's, which count a ferry as driving."""
    leg = own_leg(line, a, b)
    if leg and has_numbers(leg):
        return vt.driven(leg)
    return table[line[a]["place"], line[b]["place"]]


def current_nights(line):
    return tuple(i for i, item in enumerate(line) if item["night"] is not None)


def day_ends(line, nights):
    """(first item, last item) of each day."""
    return list(zip((0, *nights), (*nights, len(line) - 1)))


def limits_from(plan, args):
    def lowest(ctype, name):
        return min((p[name] for p in params_of(plan, ctype) if vt.is_number(p.get(name))),
                   default=None)
    return (args.max_km if args.max_km is not None else lowest("max_daily_km", "km"),
            args.max_drive_min if args.max_drive_min is not None
            else lowest("max_daily_drive_min", "minutes"))


def breaches(day, limits):
    """(value, limit, unit) for each limit a day's (km, minutes) breaks."""
    return [(value, limit, unit) for value, limit, unit in zip(day, limits, ("km", "min"))
            if limit is not None and value > limit]


class Chooser:
    """Finds and ranks the arrangements of nights that keep to the limits and fixed dates.

    options   the best TOP, one for each list of towns. `count` says how many were found, and
              `all_seen` if that is all there are. `cut_short`: some of these were not looked
              at, so better ones may exist
    near      near misses: over the km or driving limit by at most SLACK, with more brand
              nights than the best option. For the traveller to weigh, never chosen here
    current   the rank of the plan's own towns, or None. `problems` says why they don't fit

    The first `done` days are over: their nights stay, and no limit applies to them.
    """

    def __init__(self, plan, line, table, limits, done=0):
        self.plan, self.line, self.table, self.limits = plan, line, table, limits
        self.days, self.now, brands = plan["days"], current_nights(line), vt.brands_of(plan)
        self.dates = [vt.iso_date(day["date"]) for day in self.days]
        self.done, self.last_day, self.last = done, len(self.days) - 1, len(line) - 1
        self.towns = [i for i, item in enumerate(line) if item["role"] == "town"]
        # What tells one town in a list from another: the place, and if its hotel is a brand's.
        self.label = {i: (line[i]["place"], line[i]["stay"].get("brand") in brands)
                      for i in self.towns}
        self.price_first = by_price(plan) and len(
            currencies(line[i]["stay"] for i in self.towns)) < 2
        on_line = {item["place"] for item in line}
        self.tickets = [b for b in plan.get("bookings") or []
                        if b.get("status") in vt.HELD and b.get("place") in on_line]
        self.quiet = {vt.iso_date(p.get("date")) for p in params_of(plan, "no_visits_on")}
        self.must_stay = params_of(plan, "must_stay")
        stop_nights = (plan.get("preferences") or {}).get("min_nights_per_stop")
        self.few_hotels = vt.is_number(stop_nights) and stop_nights > 1
        self.flight_day = (line[-1]["stop"] or {}).get("kind") == "airport"
        self.depart_limit = vt.rules_of(plan)["departure_day_max_drive_min"]
        for name in ("cost", "excess", "choices", "brands_left"):
            setattr(self, name, lru_cache(maxsize=None)(getattr(self, name)))
        self.solve()

    def solve(self):
        fits, near, self.problems = {}, {}, self.current_problems()
        most = 0 if self.price_first else self.brands_left(0, 0, 0)
        for above in range(most - 1, -2, -1):  # brand nights rank first, unless the price does
            self.cut_short = not self.search(fits, 0, above)
            self.all_seen = above == -1 and not self.cut_short
            if len(fits) >= TOP or self.cut_short:
                break
        ranked = sorted(fits, key=fits.get)
        self.options = [self.describe(nights) for _, nights in sorted(
            map(self.best_split, ranked[:TOP]))]
        ranked[:TOP] = [self.towns_of(option.nights) for option in self.options]
        if self.now and not (self.price_first and ranked):
            self.search(near, SLACK, self.options[0].brand_nights if ranked else -1)
        self.near = [self.describe(nights) for _, nights in sorted(near.values())[:NEAR_TOP]]
        self.count, own = len(ranked), self.towns_of(self.now)
        self.current = None if self.problems or own not in fits else 1 + ranked.index(own)

    def cost(self, a, b):
        """(km, minutes) of the day from a to b."""
        path = [a, *between(self.line, a, b), b]
        legs = [drive(self.line, self.table, x, y) for x, y in zip(path, path[1:])]
        return sum(km for km, _ in legs), sum(minutes for _, minutes in legs)

    def excess(self, a, b):
        """How far the day from a to b is over a limit, as a share of it."""
        return max((value / limit - 1 if limit else math.inf
                    for value, limit, _ in breaches(self.cost(a, b), self.limits)), default=0.0)

    def broken(self, n, a, b):
        """The rule that keeps day n from running from a to b, or None."""
        line, stay = self.line, self.days[n].get("stay") or {}
        if n < self.done:
            return None if b == self.now[n] else "is over"
        if n < self.last_day and stay.get("status") == "booked" and b != self.now[n]:
            return "has a booked stay elsewhere"
        for params in self.must_stay:
            if (n < self.last_day and params.get("date") and params.get("place") != line[b]["place"]
                    and vt.iso_date(params["date"]) == self.dates[n]):
                return f"must end at {params.get('place')}"
        path = [*between(line, a, b), b]
        if self.dates[n] in self.quiet and any(
                (line[i]["stop"] or {}).get("kind") == "visit" for i in path):
            return "should have no visits"
        for i in path:
            if line[i]["day"] not in (None, n):
                return f"can't have the stop at {place_name(self.plan, line[i]['place'])}"
        here = {line[i]["place"] for i in (a, *path)}
        for item in self.tickets:
            if vt.iso_date(item.get("date")) == self.dates[n] and item["place"] not in here:
                return (f"misses {item.get('what') or item.get('id')} "
                        f"at {place_name(self.plan, item['place'])}")
        return "has a drive with no road route" if math.isinf(self.cost(a, b)[1]) else None

    def choices(self, slack, n, a):
        """Where day n can end after starting at a, if the rest of the trip still fits."""
        ends = [self.last] if n == self.last_day else [b for b in self.towns if b > a]
        return [b for b in ends if (n < self.done or self.excess(a, b) <= slack)
                and not self.broken(n, a, b)
                and (n == self.last_day or self.choices(slack, n + 1, b))]

    def brands_left(self, slack, n, a):
        """The most brand nights that can still follow when day n starts at a."""
        return max((self.label[b][1] + self.brands_left(slack, n + 1, b)
                    for b in self.choices(slack, n, a) if n < self.last_day), default=0)

    def arrangements(self, slack, above=-1, at=None, chosen=()):
        """Every tuple of nights that keeps to the rules and has more brand nights than `above`,
        or only those `at` a list of towns."""
        n = len(chosen)
        for b in self.choices(slack, n, chosen[-1] if chosen else 0):
            if n == self.last_day:
                yield chosen
            elif at is None or self.label[b] == at[n]:
                more = above - self.label[b][1]
                if self.brands_left(slack, n + 1, b) > more:
                    yield from self.arrangements(slack, more, at, (*chosen, b))

    def describe(self, nights):
        ends = day_ends(self.line, nights)
        days = [self.cost(a, b) for a, b in ends]
        stays = [(self.line[i]["place"], self.line[i]["stay"].get("name")) for i in nights]
        costs = [self.line[i]["stay"].get("cost") for i in nights]
        price = costs.count(None), sum(cost or 0 for cost in costs)  # stays without one last
        return Option(nights, days, sum(self.label[i][1] for i in nights),
                      len(stays) - sum(x == y for x, y in zip(stays, stays[1:])),
                      max(0.0, days[-1][1] - self.depart_limit) if self.flight_day else 0.0,
                      max(self.excess(a, b) for a, b in ends[self.done:]),
                      price if self.price_first else ())

    def rank(self, option):
        """Sort key, best first. Of two equal options, the one closer to the plan wins."""
        minutes = [day[1] for day in option.days[self.done:]]
        total = round(sum(minutes), 3)  # adding in another order may differ in the last digit
        changes = sum(x != y for x, y in zip(option.nights, self.now))
        first = (*option.price, -option.brand_nights)
        if option.over:
            return *first, round(option.over, 6), total, changes
        return (*first, option.hotels if self.few_hotels else 0,
                round(option.depart_over, 3), round(max(minutes), 3), total, changes)

    def towns_of(self, nights):
        return tuple(self.label[i] for i in nights)

    def missing_stays(self, nights):
        """Places that must host a night, whichever night that is, and don't."""
        wanted = {p.get("place") for p in self.must_stay if not p.get("date")}
        return (wanted - {self.line[i]["place"] for i in nights}
                - {(self.days[-1].get("stay") or {}).get("place")})

    def search(self, found, slack, above=-1):
        """Add the best split of each list of towns with more brand nights than `above` to
        `found`, as {towns: (rank, nights)}. False if there were too many to look at them all."""
        every = self.arrangements(slack, above)
        own = [] if self.problems or self.describe(self.now).brand_nights <= above else [self.now]
        for nights in chain(own, islice(every, MAX_ARRANGEMENTS)):
            if not self.missing_stays(nights):
                towns, entry = self.towns_of(nights), (self.rank(self.describe(nights)), nights)
                found[towns] = min(found.get(towns, entry), entry)
        return next(every, None) is None

    def best_split(self, towns):
        """(rank, nights) of the split that fails the fewest checks, then the best ranked."""
        splits = sorted((self.rank(self.describe(nights)), nights)
                        for nights in self.arrangements(0, at=towns))
        splits = splits[:SPLITS] + [split for split in splits[SPLITS:] if split[1] == self.now]
        return min(splits, key=lambda split: (len(self.failures(split[1])), split[0]))

    def failures(self, nights):
        """What the checker fails with these nights, taking missing drive times from the table.

        It runs as if long before the trip, because what is due by today isn't about the route.
        Nor are the days that are over, or a night nobody chose a hotel for.
        """
        trial, _ = build_plan(self.plan, self.line, nights)
        for day in trial["days"]:
            for prev, stop in zip(day["stops"], day["stops"][1:]):
                if not has_numbers(stop.get("leg") or {}):
                    km, minutes = self.table[prev["place"], stop["place"]]
                    stop["leg"] = {"km": round(km, 1), "drive_min": round(minutes),
                                   "source": "table"}
        checker = vt.Checker(trial, date.min)
        checker.days_done = self.done
        return [f for f in checker.run()["findings"]
                if f["level"] == vt.FAIL and f["check"] != "lodging"]

    def current_problems(self):
        """Why the plan's own nights are not among the options."""
        found = []
        for n, (a, b) in enumerate(day_ends(self.line, self.now)):
            broken = self.broken(n, a, b)
            found += [f"D{n + 1} {broken}"] if broken else []
            found += [f"D{n + 1} {value:.0f} {unit} against {limit:g} {unit}"
                      for value, limit, unit in breaches(self.cost(a, b), self.limits)
                      if value < math.inf and n >= self.done]
        return found + [f"no night at {pid}" for pid in sorted(self.missing_stays(self.now))]


def route_stop(line, a, b, sleep):
    """The stop at item b when the car comes from item a. Its leg stays only if it still fits."""
    item = line[b]
    stop = copy.deepcopy(item["stop"]) or {"place": item["place"]}
    kind = stop.get("kind")
    if sleep:
        if kind in (None, "start", "pass"):
            stop["kind"] = "overnight"
            stop.pop("dwell_min", None)
        if (item["candidate"] or {}).get("refuel"):
            stop["refuel"] = True
    elif item["role"] == "end":
        stop["kind"] = "pass" if kind in (None, "start") else kind
    elif item["night"] is not None and kind in (None, "overnight", "start"):
        stop["kind"] = "pass"
        for key in () if stop.get("be_by") else ("note", "short"):  # written for a night there
            stop.pop(key, None)
    if not own_leg(line, a, b):
        stop.pop("leg", None)
    return stop


def lodging(stay):
    return {key: stay[key] for key in LODGING_FIELDS if stay.get(key) is not None}


def build_plan(plan, line, nights):
    """(the plan with these nights, notes on what else changed). An unchanged day is not touched."""
    new, now = copy.deepcopy(plan), current_nights(line)
    if nights == now:
        return new, []
    used, rewrite, released = {0, len(line) - 1, *nights}, [], []
    for n, (ends, was) in enumerate(zip(day_ends(line, nights), day_ends(line, now))):
        (a, b), day = ends, new["days"][n]
        path = between(line, a, b)
        used.update(path)
        if ends == was:
            continue
        start = copy.deepcopy(line[a]["start"]) or {"place": line[a]["place"], "kind": "start"}
        start.pop("leg", None)
        sleep, stops = n < len(now), [start]
        for x, y in zip([a, *path], [*path, b]):
            stops.append(route_stop(line, x, y, sleep and y == b))
        if [s["place"] for s in stops] != [s["place"] for s in day["stops"]]:
            rewrite.append(f"D{n + 1}")
            for key in ("title", "intro", "tips", "claimed_km", "claimed_drive_min"):
                day.pop(key, None)
            if stops[0]["place"] != day["stops"][0]["place"]:
                day.pop("fuel_left_km", None)
        day["stops"] = stops
        old, town = day.get("stay") or {}, line[b]
        if sleep and (old.get("place") != town["place"] or other_hotel(plan, old, town["stay"])):
            if old.get("status") == "held":
                released.append(f"{old.get('name')} on {day['date']}")
            day["stay"] = {"name": place_name(plan, town["place"]), **lodging(town["stay"]),
                           "place": town["place"], "status": "unbooked"}
            if f"D{n + 1}" not in rewrite:  # the same town, but the texts name the old hotel
                rewrite.append(f"D{n + 1}")
    new["overnight_candidates"] = left_over(new, line, nights, used)
    route, slept = ({line[i]["place"] for i in items} for items in (used, nights))

    def names(items):
        return ", ".join(dict.fromkeys(place_name(plan, line[i]["place"]) for i in items))

    notes = (("held rooms that lost their night, to move or cancel", ", ".join(released)),
             ("no longer on the route", names(i for i in now if line[i]["place"] not in route)),
             ("no night there, but still a stop on the way",
              names(i for i in now if i in used and line[i]["place"] not in slept)),
             ("write title, intro and tips again, and check the departure time, for",
              ", ".join(rewrite)))
    return new, [f"{text}: {what}" for text, what in notes if what]


def left_over(new, line, nights, used):
    """The towns and hotels the new days don't sleep in, so that a later run can offer them.

    `used` items are on the new route. A candidate whose anchor is gone moves to the last stop
    before it, and one entry is enough for several passes of the same hotel.
    """
    def hotel(pid, stay):
        return pid, stay.get("name") or place_name(new, pid)

    entries = {i: hotel(item["place"], item["candidate"] or item["stay"])
               for i, item in enumerate(line) if item["role"] == "town"}
    slept = Counter(hotel(day["stops"][-1]["place"], day.get("stay") or {})
                    for day in new["days"][:-1])
    for i in sorted(entries, key=lambda i: i not in nights):  # a night uses up one entry
        if slept[entries[i]]:
            slept[entries[i]] -= 1
            del entries[i]
    found, known = {}, {line[i]["place"] for i in used}
    for i, (pid, name) in entries.items():
        item = line[i]
        cand = item["candidate"] or {
            "place": pid, "after": pid if i in used else None, **lodging(item["stay"]),
            **({"refuel": True} if (item["stop"] or {}).get("refuel") else {})}
        after = cand["after"]
        if after not in known:
            after = line[max(k for k in used if k < i)]["place"]
        known.add(pid)
        found[pid, name, after] = {**cand, **found.get((pid, name, after), {}), "after": after}
    return list(found.values())


def towns_without_brand(plan, line):
    """Towns still open for a night, with no candidate of a preferred brand."""
    brands = vt.brands_of(plan)
    towns = [item for item in line if item["role"] == "town"]
    covered = {item["place"] for item in towns if item["stay"].get("brand") in brands}
    free = dict.fromkeys(item["place"] for item in towns if item["stay"].get("status") != "booked")
    return [place_name(plan, pid) for pid in free if pid not in covered] if brands else []


def drive_notes(plan, line, table, offline=False):
    """Drives the table knows nothing about, or knows less about than the plan does."""
    for a, (item, ahead) in enumerate(zip(line, line[1:])):
        if math.isinf(drive(line, table, a, a + 1)[1]):
            yield (f"no road route between {place_name(plan, item['place'])} and "
                   f"{place_name(plan, ahead['place'])}: check the coordinates, or add the "
                   "ferry's leg")
    for item in line:
        leg = (item["stop"] or {}).get("leg") or {}
        if item["depth"] or not by_hand(leg):
            continue
        usual, recorded = table[item["prev"], item["place"]][1], vt.driven(leg)[1]
        if recorded > max(usual * SLOW, usual + SLOW_MIN):
            yield (f"{place_name(plan, item['prev'])} to {place_name(plan, item['place'])} is "
                   f"recorded as {recorded:.0f} min, "
                   f"{'the estimate is' if offline else 'the router says'} {usual:.0f}: a night "
                   "on that road needs its own leg times")


def total_cost(stays):
    """What an option's stays cost, as text. No sum with gaps in it, or of two currencies."""
    gaps, found = sum(stay.get("cost") is None for stay in stays), currencies(stays)
    if gaps:
        return f"cost unknown for {gaps} night{'' if gaps == 1 else 's'}"
    if len(found) > 1:
        return f"costs in {' and '.join(found)}"
    return " ".join([f"cost {sum(stay['cost'] for stay in stays):,.0f}", *found])


def print_result(found, offline):
    plan, line, limits, brands = found.plan, found.line, found.limits, vt.brands_of(found.plan)

    def show(label, option):
        stays = []
        for i in option.nights:
            town, stay = place_name(plan, line[i]["place"]), line[i]["stay"]
            hotel = stay.get("name") if found.price_first or stay.get("brand") in brands else None
            stays.append(f"{town} ({hotel})" if hotel and hotel != town else town)
        print(f"{label} " + f"brand nights {option.brand_nights}, " * bool(brands)
              + f"{option.hotels} hotel{'' if option.hotels == 1 else 's'}, "
              f"{total_cost([line[i]['stay'] for i in option.nights])}: " + " | ".join(stays))
        print("   days: " + ", ".join(f"{km:.0f} km/{minutes / 60:.1f} h"
                                      for km, minutes in option.days))

    shown = " and ".join(f"{limit:g} {unit}" for limit, unit in zip(limits, ("km", "min"))
                         if limit is not None)
    print(f"{'' if found.all_seen else 'at least '}{found.count} night arrangements fit the daily "
          f"limits ({shown} of driving a day)")
    if found.cut_short:
        print(f"the search was cut short after {MAX_ARRANGEMENTS:,} arrangements, so better ones "
              "may exist: list fewer candidate towns to try them all")
    if found.now and all(line[i]["stay"].get("status") == "booked" for i in found.now):
        print("every night is booked, so there is nothing to choose")
    if by_price(plan) and not found.price_first:
        print("note: price_first can't rank stays in two currencies: give every cost in one")
    for note in dict.fromkeys(drive_notes(plan, line, found.table, offline)):
        print(f"note: {note}")
    for k, option in enumerate(found.options, 1):
        show(f"{k}.", option)
        if option.depart_over:
            print(f"   flight day has {option.days[-1][1]:.0f} min of driving")
        fails = found.failures(option.nights)
        if fails:
            print(f"   the checker finds {len(fails)} FAIL, first: {fails[0]['where']}: "
                  f"{fails[0]['message']}")
    if found.current:
        moved = found.now not in [option.nights for option in found.options]
        print(f"\nThe plan's own towns rank {found.current} of {found.count}" + (
            ", with the stops split differently" + " or a cheaper hotel" * found.price_first
            if moved and found.current <= TOP else ""))
    elif found.problems:
        print("\nThe plan's own nights don't fit: " + "; ".join(found.problems))
    else:
        print(f"\nThe plan's own towns are not among the best {found.count}")
    missing = towns_without_brand(plan, line)
    if missing:
        print("\nNo brand candidate recorded in: " + ", ".join(missing) + ". Check the brand's "
              "own site for each and add any hotel you find to overnight_candidates.")
    if found.near:
        print("\n" + ("Near misses: more brand nights, but a day goes over a limit"
                      if found.options else "Slightly over a limit") + " (traveller decides):")
    for option in found.near:
        show(f"   +{option.over * 100:.0f}% over;", option)
        over = [(n, *breach) for n, day in enumerate(option.days, 1) if n > found.done
                for breach in breaches(day, limits)]
        flags = [f"{flag} {math.ceil(max(value for _, value, _, unit in over if unit == name))}"
                 for flag, name in (("--max-km", "km"), ("--max-drive-min", "min"))
                 if any(unit == name for *_, unit in over)]
        print("   " + ", ".join(f"day {n}: {value:.0f} {unit} against {limit:g} {unit}"
                                for n, value, limit, unit in over)
              + f" (allowed by {' '.join(flags)})")


def saves_little(found, option):
    """True if the option gains nothing but a few minutes of driving, too few for the edit gate."""
    if found.problems:
        return False

    def gains(option):
        minutes = [minutes for _, minutes in option.days[found.done:]]
        return (*option.price, option.brand_nights, option.hotels, round(max(minutes)),
                len(found.failures(option.nights))), sum(minutes)

    (was, before), (now, after) = gains(found.describe(found.now)), gains(option)
    return now == was and before - after < WORTHWHILE_MIN


def run(args):
    today = vt.iso_date(args.today) if args.today else date.today()
    if today is None:
        raise vt.PlanError(f"--today: expected YYYY-MM-DD, got {args.today!r}")
    plan, result = vt.evaluate(args.plan, today)
    check_output(args)
    line, limits = build_line(plan), limits_from(plan, args)
    if limits == (None, None):
        raise vt.PlanError("no daily limit recorded, so every arrangement would fit: add a "
                           "max_daily_km or max_daily_drive_min constraint, or pass --max-km or "
                           "--max-drive-min")
    table = drive_table(plan["places"], [item["place"] for item in line], args.offline)
    found = Chooser(plan, line, table, limits, result["days_done"])
    print_result(found, args.offline)
    if not found.options:
        print("none fit; relax what stops the plan's own nights, add candidate towns, or add a day")
        return 1
    if not 1 <= args.pick <= len(found.options):
        raise vt.PlanError(f"--pick {args.pick}: choose 1 to {len(found.options)}")
    if args.write:
        nights = found.options[args.pick - 1].nights
        if nights == found.now:
            print(f"option {args.pick} is the plan as it is, nothing to save")
            return 0
        if saves_little(found, found.options[args.pick - 1]):
            print(f"saves less than {WORTHWHILE_MIN} min: probably not worth changing")
        new, notes = build_plan(plan, line, nights)
        save_plan(new, args.write)
        for note in (*notes, *closed_notes(plan["places"], plan["days"], new["days"])):
            print(note)
        print(f"wrote {args.write}; next: route_legs.py on it, then verify_trip.py "
              f"{shlex.quote(args.write)} --baseline {shlex.quote(args.plan)} "
              "--allow-new-unknowns" + " --user-requested" * found.price_first
              + f" --today {today}" * bool(args.today))
    return 0


def main():
    vt.utf8_output()
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("plan")
    parser.add_argument("--write", help="save the chosen option as a new plan file")
    parser.add_argument("--pick", type=int, default=1, help="which option to write (1-based)")
    parser.add_argument("--max-km", type=float)
    parser.add_argument("--max-drive-min", type=float)
    parser.add_argument("--offline", action="store_true")
    parser.add_argument("--today", help="YYYY-MM-DD, defaults to the system date")
    return exit_code(run, parser.parse_args())


if __name__ == "__main__":
    sys.exit(main())
