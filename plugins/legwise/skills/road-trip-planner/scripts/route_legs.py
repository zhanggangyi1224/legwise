#!/usr/bin/env python3
"""Fill missing coordinates and leg distances in a plan from OpenStreetMap services.

    route_legs.py trip.json                  fill what is missing, in place
    route_legs.py trip.json --force          re-route every leg
    route_legs.py trip.json --dry-run        print results, write nothing

Coordinates come from Nominatim and legs from the public OSRM demo server. They
receive only place names or `query` texts, and coordinates. Treat OSRM as a good distance
figure and a rough time figure: it does not know about roadworks or closures.

Each leg records the places it was measured from and to. When either stop changes, a
routed leg is measured again; a leg entered by hand is kept and reported. What was
found is saved even when a service fails, so a new run only asks for the rest.

Exit codes: 0 nothing is missing, 1 some gaps are left, 3 the plan can't be read or saved.
"""
import argparse
import http.client
import json
import math
import os
import shutil
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import date

import verify_trip as vt

# Nominatim's usage policy asks for an identifying User-Agent. Set ROAD_TRIP_UA to
# something that identifies you, such as "road-trip-planner/1.0 (you@example.com)".
USER_AGENT = os.environ.get("ROAD_TRIP_UA", "road-trip-planner-skill/1.0 (personal trip planning)")
NOMINATIM = "https://nominatim.openstreetmap.org/search"
OSRM = "https://router.project-osrm.org/route/v1/driving/"
OSRM_TABLE = "https://router.project-osrm.org/table/v1/driving/"
RETRY_WAIT, MAX_WAIT = 5, 60  # seconds before the one retry, and the longest a service can ask
GIVE_UP = 3  # failures in a row that mean the service or the network is down
DONE = {"geocoded", "routed", "re-routed"}
ROUTED = "OSRM demo server"  # a leg whose source starts with this was measured here


class RouterError(Exception):
    """A map service could not be reached or refused to answer."""


def get_json(url, timeout=30):
    """The service's reply, after one retry if it is busy or out of reach."""
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    for wait in (RETRY_WAIT, None):
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                return json.load(response)
        except urllib.error.HTTPError as exc:
            with exc:
                problem, asked = f"HTTP {exc.code}", exc.headers.get("Retry-After") or ""
                if exc.code == 403:
                    problem += ", so set ROAD_TRIP_UA to a name that identifies you"
                if exc.code != 429 and exc.code < 500:
                    return refusal(exc, problem)
            if wait and asked.isdigit():
                wait = min(int(asked), MAX_WAIT)
        except (OSError, http.client.HTTPException, ValueError) as exc:
            problem = str(getattr(exc, "reason", exc)) or type(exc).__name__
        if wait is not None:
            time.sleep(wait)
    raise RouterError(problem)


def refusal(exc, problem):
    """OSRM says "no route" as HTTP 400 with the reason in JSON, which is an answer."""
    try:
        reply = json.loads(exc.read())
    except (OSError, ValueError):
        reply = None
    if isinstance(reply, dict) and reply.get("code"):
        return reply
    raise RouterError(problem)


def geocode(query):
    params = urllib.parse.urlencode({"q": query, "format": "json", "limit": 1})
    try:
        results = get_json(f"{NOMINATIM}?{params}")
    finally:
        time.sleep(1.1)  # the policy allows one request a second, refused ones too
    if not results:
        return None
    return float(results[0]["lat"]), float(results[0]["lon"]), results[0]["display_name"]


def route(start, end):
    """(km, minutes) by road, or None if no road connects the two."""
    coords = f"{start['lon']},{start['lat']};{end['lon']},{end['lat']}"
    data = get_json(f"{OSRM}{coords}?overview=false")
    time.sleep(0.3)
    if data.get("code") in ("NoRoute", "NoSegment"):
        return None
    if data.get("code") != "Ok" or not data.get("routes"):
        raise RouterError(data.get("message") or data.get("code") or "no route in the reply")
    best = data["routes"][0]
    return round(best["distance"] / 1000, 1), round(best["duration"] / 60)


def drive_table(places, ids, offline=False):
    """{(from id, to id): (km, minutes)} for every pair. Infinity where no road connects them.

    Offline, the road is taken as 1.3 times the straight line, at 80 km/h.
    """
    ids = list(dict.fromkeys(ids))
    missing = [pid for pid in ids if not located(places[pid])]
    if missing:
        raise vt.PlanError(f"no coordinates for {', '.join(missing)}: run route_legs.py first")
    if offline:
        km = [[vt.straight_km(places[a], places[b]) * 1.3 for b in ids] for a in ids]
        minutes = [[d / 80 * 60 for d in row] for row in km]
    else:
        coords = ";".join(f"{places[pid]['lon']},{places[pid]['lat']}" for pid in ids)
        data = get_json(f"{OSRM_TABLE}{coords}?annotations=duration,distance", timeout=60)
        if data.get("code") != "Ok":
            raise RouterError(f"{data.get('message') or data.get('code')} ({len(ids)} places)")
        km, minutes = ([[math.inf if value is None else value / unit for value in row]
                        for row in data[name]]
                       for name, unit in (("distances", 1000), ("durations", 60)))
    return {(a, b): (km[i][j], minutes[i][j])
            for i, a in enumerate(ids) for j, b in enumerate(ids)}


def located(place):
    return place.get("lat") is not None and place.get("lon") is not None


def save_plan(plan, path):
    """Write a plan file in one step, so a failure never leaves half a file."""
    data = json.dumps(plan, ensure_ascii=False, indent=2).encode("utf-8")
    path = os.path.realpath(path)
    try:
        with open(f"{path}.tmp", "wb") as handle:
            if os.path.exists(path):
                shutil.copymode(path, handle.name)  # a private file stays private
            handle.write(data)
        os.replace(f"{path}.tmp", path)
    except OSError as exc:
        raise vt.PlanError(f"cannot write {path}: {exc.strerror}") from exc


def jobs(plan, force):
    """[(label, function, arguments)] for each gap. Places come first: legs need them."""
    found, where = [], "places"
    try:
        places = plan.get("places") or {}
        for pid, place in places.items():
            where = f"place {pid}"
            if not located(place):
                found.append((pid, locate, (pid, place)))
        where = "days"
        for day_no, day in enumerate(plan.get("days") or [], 1):
            where = f"D{day_no}"
            for stop in day["stops"]:
                if stop.get("place") not in places:
                    raise vt.PlanError(f"INVALID PLAN: {where}: stop uses undefined place "
                                       f"{stop.get('place')!r}")
            for prev, stop in zip(day["stops"], day["stops"][1:]):
                leg, pids = stop.get("leg") or {}, (prev["place"], stop["place"])
                if force or measured(leg, *pids) != pids or not has_numbers(leg):
                    ends = [(pid, places[pid]) for pid in pids]
                    found.append((f"D{day_no} {pids[0]} -> {pids[1]}", measure,
                                  (ends, stop, force)))
    except (KeyError, TypeError, AttributeError) as exc:
        raise vt.PlanError(f"INVALID PLAN: {where}: {exc!r}") from exc
    return found


def has_numbers(leg):
    return leg.get("km") is not None and leg.get("drive_min") is not None


def by_hand(leg):
    """True for numbers the router didn't give, such as a ferry's or a gravel road's."""
    return has_numbers(leg) and not str(leg.get("source")).startswith(ROUTED)


def measured(leg, start, end):
    """(from, to) of the drive the leg was measured for. If it doesn't say, it is this one."""
    return leg.get("from") or start, leg.get("to") or end


def locate(pid, place):
    """Look up a place's coordinates. Returns (outcome, detail)."""
    found = geocode(place.get("query") or place.get("name") or pid)
    if not found:
        return "NOT FOUND", "add a better 'query' or coordinates"
    place["lat"], place["lon"] = found[0], found[1]
    return "geocoded", found[2]


def measure(ends, stop, force):
    """Route the leg to this stop between two (place id, place). Returns (outcome, detail)."""
    leg, tag, (start, end) = stop.get("leg") or {}, "routed", (pid for pid, _ in ends)
    was = measured(leg, start, end)
    if was != (start, end):
        if by_hand(leg) and not force:
            return "KEPT", (f"entered by hand and measured from {was[0]} to {was[1]}: correct it, "
                            "or delete the leg to route it")
        leg, tag = {}, "re-routed"  # anything else in it, such as night_ok, was for that drive
    missing = [pid for pid, place in ends if not located(place)]
    if missing:
        return "SKIPPED", f"no coordinates for {', '.join(missing)}"
    found = route(ends[0][1], ends[1][1])
    if found is None:
        return "NO ROUTE", "no road connects them: check the coordinates, or enter a ferry by hand"
    stop["leg"] = {**leg, "km": found[0], "drive_min": found[1], "from": start, "to": end,
                   "source": f"{ROUTED} (OSM data), {date.today().isoformat()}"}
    return tag, f"{found[0]} km, {found[1]} min"


def run(args):
    try:
        with open(args.plan, encoding="utf-8") as handle:
            plan = json.load(handle)
    except (OSError, ValueError) as exc:
        raise vt.PlanError(f"cannot read {args.plan}: {exc}") from exc
    gaps, problems, streak = jobs(plan, args.force), 0, 0
    try:
        for label, work, details in gaps:
            try:
                outcome, text = work(*details)
                streak = 0
            except RouterError as exc:
                outcome, text = "FAILED", str(exc)
                streak += 1
            print(f"{outcome:<10} {label}: {text}")
            problems += outcome not in DONE
            if streak == GIVE_UP:
                print(f"stopped after {streak} failures in a row: try again later")
                break
    finally:
        if not args.dry_run:
            save_plan(plan, args.plan)
    if problems and not args.dry_run:
        print("Some gaps are left. The rest is saved, so a new run asks only for what is missing")
    return 1 if problems else 0


def exit_code(run, args):
    """run(args), or 3 with one line on stderr if that fails. A traceback would exit with 1,
    which means a result here and in the scripts that import this."""
    try:
        return run(args)
    except vt.PlanError as exc:
        print(exc, file=sys.stderr)
    except RouterError as exc:
        print(f"the router failed: {exc}. Use --offline for an estimate", file=sys.stderr)
    except (KeyError, TypeError, AttributeError, ValueError, OverflowError) as exc:
        print(f"INVALID PLAN: {type(exc).__name__}: {exc}", file=sys.stderr)
    return 3


def main():
    vt.utf8_output()
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("plan")
    parser.add_argument("--force", action="store_true", help="re-route legs that have data")
    parser.add_argument("--dry-run", action="store_true")
    return exit_code(run, parser.parse_args())


if __name__ == "__main__":
    sys.exit(main())
