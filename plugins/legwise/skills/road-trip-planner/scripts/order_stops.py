#!/usr/bin/env python3
"""Suggest the visit order within a day that needs the least driving.

    order_stops.py trip.json --day 3                     suggest, change nothing
    order_stops.py trip.json --day 3 --write new.json    save the order as a new plan
    order_stops.py trip.json --day 3 --offline           straight-line estimate, no network

Only stops between anchors move. Anchors are the first and last stop, any stop with
`be_by` or `"fixed": true`, any `start`, `overnight` or `airport` stop, both ends of a
ferry, walk or ride, a `meal`, and a return to the place the day starts from;
`"fixed": false` lets those last two move. A fixed-time tour therefore stays where it
is. Mark a car pick-up, a car return and a luggage stop `"fixed": true`: the script
can't tell them from sights. Drive times come from the public OSRM table service, or from
straight-line distance x 1.3 at 80 km/h with --offline. A drive time entered by hand, such
as a gravel road's, beats both, and its leg stays on a stop that moves until someone
corrects it. This minimises driving only; opening hours and sunset are for verify_trip.py,
so check the new plan with it.
"""
import argparse
import copy
import math
import shlex
import sys
from collections import Counter
from datetime import date

import verify_trip as vt
from route_legs import (by_hand, check_output, drive_table, exit_code, has_numbers, measured,
                        save_plan)

ANCHOR_KINDS = {"start", "overnight", "airport"}
EXACT_LIMIT = 12
WORTHWHILE_MIN = 5  # the edit gate counts a smaller saving as no improvement


def is_anchor(stops, index):
    stop = stops[index]
    if (index in (0, len(stops) - 1) or stop.get("be_by")
            or stop.get("kind") in ANCHOR_KINDS
            or any(vt.leg_mode(x.get("leg") or {}) != "drive" for x in stops[index:index + 2])):
        return True
    if stop.get("fixed") is not None:
        return stop["fixed"]
    return stop.get("kind") == "meal" or stop["place"] == stops[0]["place"]


def segments(stops):
    """(first, last) index of each run of stops from one anchor to the next."""
    anchors = [i for i in range(len(stops)) if is_anchor(stops, i)]
    return list(zip(anchors, anchors[1:]))


def path_cost(order, m):
    return sum(m[a][b] for a, b in zip(order, order[1:]))


def best_order(m):
    """Matrix index 0 is the segment start, the last index its end; the rest move."""
    middle = list(range(1, len(m) - 1))
    order = (exact_order if len(middle) <= EXACT_LIMIT else rough_order)(middle, m)
    ends = [0, len(m) - 1]
    better = path_cost([0, *order, ends[1]], m) < path_cost([0, *middle, ends[1]], m) - 1e-6
    return order if better else middle


def exact_order(middle, m):
    """Held-Karp: keep the best way through each set of stops for each last stop."""
    best = {(frozenset([j]), j): (m[0][j], [j]) for j in middle}
    for _ in middle[1:]:
        longer = {}
        for (seen, last), (cost, order) in best.items():
            for j in middle:
                if j not in seen:
                    key, cost_j = (seen | {j}, j), cost + m[last][j]
                    if key not in longer or cost_j < longer[key][0]:
                        longer[key] = (cost_j, [*order, j])
        best = longer
    return min(best.values(), key=lambda found: found[0] + m[found[1][-1]][-1])[1]


def rough_order(middle, m):
    """Nearest neighbour, then reverse stretches while that helps. Not always the best."""
    end = len(m) - 1
    order, left = [], set(middle)
    current = 0
    while left:
        current = min(left, key=lambda j: m[current][j])
        order.append(current)
        left.remove(current)
    improved = True
    while improved:
        improved = False
        for i in range(len(order) - 1):
            for j in range(i + 1, len(order)):
                trial = order[:i] + order[i:j + 1][::-1] + order[j + 1:]
                if path_cost([0, *trial, end], m) < path_cost([0, *order, end], m) - 1e-9:
                    order, improved = trial, True
    return order


def drive_matrix(ids, places, offline):
    """Minutes between the places, by index. Stops where no road connects two of them."""
    table = drive_table(places, ids, offline)
    for (a, b), (_, minutes) in table.items():
        if math.isinf(minutes):
            a, b = (places[pid].get("name") or pid for pid in (a, b))
            raise vt.PlanError(f"no road route between {a} and {b}: check the coordinates, or for "
                               'a ferry set "fixed": true on the stops at both ends')
    return [[table[a, b][1] for b in ids] for a in ids]


def use_own_minutes(m, segment, offline):
    """Put the plan's own drive times in the matrix. One entered by hand counts both ways, or
    the same slow road would look fast in reverse. The rest don't mix with an estimate."""
    for i, (prev, stop) in enumerate(zip(segment, segment[1:])):
        leg, pids = stop.get("leg") or {}, (prev["place"], stop["place"])
        if has_numbers(leg) and measured(leg, *pids) == pids:
            if by_hand(leg):
                m[i][i + 1] = m[i + 1][i] = leg["drive_min"]
            elif not offline:
                m[i][i + 1] = leg["drive_min"]


def reorder_day(day, places, offline=False):
    """(stops in the suggested order, minutes now, minutes then) for the stops that can move."""
    stops = day["stops"]
    new_stops, before, after = [stops[0]], 0.0, 0.0
    for a, b in segments(stops):
        segment = stops[a:b + 1]
        order = list(range(1, len(segment) - 1))
        if len(order) > 1:
            m = drive_matrix([s["place"] for s in segment], places, offline)
            use_own_minutes(m, segment, offline)
            before += path_cost(range(len(segment)), m)
            order = best_order(m)
            after += path_cost([0, *order, len(segment) - 1], m)
        new_stops.extend(segment[i] for i in order)
        new_stops.append(segment[-1])
    return new_stops, before, after


def drop_moved_legs(old_stops, new_stops):
    """Remove the leg of every stop that now follows another place. One entered by hand stays,
    marked with the place it was measured from: route_legs.py and the checker then report it."""
    came_from = {id(stop): prev["place"] for prev, stop in zip(old_stops, old_stops[1:])}
    for prev, stop in zip(new_stops, new_stops[1:]):
        leg, start = stop.get("leg") or {}, came_from[id(stop)]
        if start != prev["place"]:
            if by_hand(leg):
                leg["from"] = leg.get("from") or start
            else:
                stop.pop("leg", None)


def closed_notes(places, old_days, new_days):
    """Yield a line for each leg marked `closed` that the new days don't have. Its mark went with
    it, but the new route may still take that road, perhaps the other way."""
    def closed(days):
        return Counter((*measured(leg, prev["place"], stop["place"]), leg["closed"])
                       for day in days for prev, stop in zip(day["stops"], day["stops"][1:])
                       for leg in [stop.get("leg") or {}] if leg.get("closed"))

    for start, end, why in closed(old_days) - closed(new_days):
        start, end = ((places.get(pid) or {}).get("name") or pid for pid in (start, end))
        yield (f"closed road no longer marked: {start} to {end} ({why}). If a new leg uses it, "
               'either way, set "closed" there too')


def run(args):
    plan, _ = vt.evaluate(args.plan, date.today())
    check_output(args)
    if not 1 <= args.day <= len(plan["days"]):
        raise vt.PlanError(f"--day {args.day}: choose 1 to {len(plan['days'])}")
    day, places = plan["days"][args.day - 1], plan["places"]
    stops = day["stops"]
    new_stops, before, after = reorder_day(day, places, args.offline)

    def names(stops):
        return " -> ".join(places[s["place"]].get("name") or s["place"] for s in stops)

    print(f"current:   {names(stops)}")
    print(f"suggested: {names(new_stops)}")
    source = "straight-line estimate" if args.offline else "OSRM"
    print(f"movable driving: {before:.0f} min now, {after:.0f} min suggested ({source})")
    meals = [s for s in stops[1:-1]
             if s.get("kind") == "meal" and s.get("fixed") is None and not s.get("be_by")]
    if meals:
        print(f"kept in place: {names(meals)}. Set \"fixed\": false there to let it move")
    rough = any(b - a - 1 > EXACT_LIMIT for a, b in segments(stops))
    if rough:
        print("approximate: too many stops to try them all")
    if [id(s) for s in new_stops] == [id(s) for s in stops]:
        print(("no shorter order found" if rough else "already the shortest order")
              + (", nothing written" if args.write else ""))
        return 0
    if before - after < WORTHWHILE_MIN:
        print(f"saves less than {WORTHWHILE_MIN} min: probably not worth changing")
    if args.write:
        old_day = copy.deepcopy(day)
        drop_moved_legs(stops, new_stops)
        day["stops"] = new_stops
        save_plan(plan, args.write)
        for note in closed_notes(places, [old_day], [day]):
            print(note)
        print(f"wrote {args.write}; next: route_legs.py on it, then verify_trip.py "
              f"{shlex.quote(args.write)} --baseline {shlex.quote(args.plan)}")
    return 0


def main():
    vt.utf8_output()
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("plan")
    parser.add_argument("--day", type=int, required=True, help="day number, 1-based")
    parser.add_argument("--write", help="save a new plan file with the suggested order")
    parser.add_argument("--offline", action="store_true")
    return exit_code(run, parser.parse_args())


if __name__ == "__main__":
    sys.exit(main())
