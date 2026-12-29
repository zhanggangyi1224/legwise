#!/usr/bin/env python3
"""Fill missing coordinates and leg distances in a plan from OpenStreetMap services.

    route_legs.py trip.json                  fill what is missing, in place
    route_legs.py trip.json --force          re-route every leg but those entered by hand
    route_legs.py trip.json --dry-run        print results, write nothing: a real run asks again

Coordinates come from Nominatim and legs from the public OSRM demo server. They
receive only place names or `query` texts, and coordinates. Treat OSRM as a good distance
figure and a rough time figure: it does not know about roadworks or closures. So read what
is printed: the place each name matched, the roads (`via`), ferries, and map points OFF ROAD.

Each leg records the places it was measured from and to. When either stop changes, a
routed leg is measured again; a leg entered by hand is kept and reported. A place whose
`query` changed is looked up again, unless its coordinates were set by hand. Each result
is saved at once, so when a service fails or a time limit ends the run, a new run only
asks for the rest.

ROAD_TRIP_NOMINATIM and ROAD_TRIP_OSRM set the address of another server for either service.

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

# Both services ask for a User-Agent that names the application. ROAD_TRIP_UA replaces it.
USER_AGENT = os.environ.get("ROAD_TRIP_UA", "legwise road-trip-planner skill")
NOMINATIM = os.environ.get("ROAD_TRIP_NOMINATIM", "https://nominatim.openstreetmap.org").rstrip("/")
OSRM = os.environ.get("ROAD_TRIP_OSRM", "https://router.project-osrm.org").rstrip("/")
PAUSE = 1.1  # seconds from one request to the next: both services allow one a second
RETRY_WAIT, MAX_WAIT = 5, 60  # seconds before the one retry, and the longest a service can ask
GIVE_UP = 3  # failures in a row that mean the service or the network is down
DONE = {"geocoded", "routed", "re-routed", "kept"}
MEASURED = ("km", "drive_min", "via", "ferry_min", "ferry", "off_road_km")  # by the router
MAIN_ROAD_KM = 5  # the shortest road worth naming
OFF_ROAD_KM = 1  # a map point further than this from any road is worth a warning
last_asked = {}  # service -> when
STARTED = time.monotonic()  # stands in for that at first: another run may have asked just before


class RouterError(Exception):
    """A map service could not be reached or refused to answer."""


def take_turn(url):
    """Wait until the service may be asked again. A request it refused counts too."""
    service = urllib.parse.urlsplit(url).netloc
    wait = last_asked.get(service, STARTED) + PAUSE - time.monotonic()
    if wait > 0:
        time.sleep(wait)
    last_asked[service] = time.monotonic()


def get_json(url, timeout=30):
    """The service's reply, after one retry if it is busy or out of reach."""
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    for wait in (RETRY_WAIT, None):
        take_turn(url)
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                return json.load(response)
        except urllib.error.HTTPError as exc:
            with exc:
                problem, asked = f"HTTP {exc.code}", exc.headers.get("Retry-After") or ""
                if exc.code == 403:
                    problem += ", so set ROAD_TRIP_UA to another application name"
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
    except (OSError, http.client.HTTPException, ValueError):
        reply = None
    if isinstance(reply, dict) and reply.get("code"):
        return reply
    raise RouterError(problem)


def geocode(query):
    """The first match, or None. A better `query` is what puts another one first."""
    params = urllib.parse.urlencode({"q": query, "format": "json", "limit": 1})
    return next(iter(get_json(f"{NOMINATIM}/search?{params}")), None)


def route(start, end):
    """(what a leg records of the drive, both ends on the road), or None if no road connects them.

    `km` leaves out what a ferry sails. `drive_min` is the whole time, with the ferry's in it.
    """
    coords = f"{start['lon']},{start['lat']};{end['lon']},{end['lat']}"
    data = get_json(f"{OSRM}/route/v1/driving/{coords}?overview=false&steps=true")
    if data.get("code") in ("NoRoute", "NoSegment"):
        return None
    if data.get("code") != "Ok" or not data.get("routes"):
        raise RouterError(data.get("message") or data.get("code") or "no route in the reply")
    best, ferries, roads = data["routes"][0], [], {}
    for step in (step for part in best["legs"] for step in part["steps"]):
        if step["mode"] == "ferry":
            ferries.append(step)
        else:
            road = ((step.get("ref") or "").split(";")[0].strip() or step.get("name")
                    or "unnamed road")
            roads[road] = roads.get(road, 0) + step["distance"] / 1000
    sailed, afloat = (sum(step[key] for step in ferries) for key in ("distance", "duration"))
    leg = {"km": round((best["distance"] - sailed) / 1000, 1),
           "drive_min": round(best["duration"] / 60),
           "via": [f"{road} ({km:.0f} km)" for road, km in roads.items() if km >= MAIN_ROAD_KM],
           "ferry_min": max(1, round(afloat / 60)) if ferries else 0}
    names = dict.fromkeys(step["name"] for step in ferries if step.get("name"))
    if names:
        leg["ferry"] = ", ".join(names)
    return leg, data["waypoints"]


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
        data = get_json(f"{OSRM}/table/v1/driving/{coords}?annotations=duration,distance",
                        timeout=60)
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


def check_output(args):
    """Refuse a --write that would replace the plan it is to be compared with."""
    if args.write and os.path.exists(args.write) and os.path.samefile(args.write, args.plan):
        raise vt.PlanError(f"--write {args.write} is the plan itself: choose a new file name")


def forget(block, *keys):
    for key in keys:
        block.pop(key, None)


def jobs(plan, force, off_road):
    """[(label, function, arguments)] for each gap. Places come first: legs need them.

    A place whose `query` changed becomes a gap here, with the routed legs beside it.
    """
    found, moved, where = [], set(), "places"
    try:
        places = plan.get("places") or {}
        for pid, place in places.items():
            where = f"place {pid}"
            if place.get("query") and place.get("geocoded_from") not in (None, place["query"]):
                forget(place, "lat", "lon", "matched", "geocoded_from")
                moved.add(pid)
            vt.check_coordinates(pid, place)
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
                if moved.intersection(pids) and not by_hand(leg):
                    forget(leg, *MEASURED)
                if force or measured(leg, *pids) != pids or not has_numbers(leg):
                    ends = [(pid, places[pid]) for pid in pids]
                    found.append((f"D{day_no} {pids[0]} -> {pids[1]}", measure,
                                  (ends, stop, off_road)))
    except (KeyError, TypeError, AttributeError) as exc:
        raise vt.PlanError(f"INVALID PLAN: {where}: {exc!r}") from exc
    return found


def has_numbers(leg):
    return leg.get("km") is not None and leg.get("drive_min") is not None


def by_hand(leg):
    """True for numbers the router didn't give, such as a ferry's or a gravel road's."""
    return has_numbers(leg) and (vt.leg_mode(leg) != "drive"
                                 or not str(leg.get("source")).startswith(vt.ROUTED))


def measured(leg, start, end):
    """(from, to) of the drive the leg was measured for. If it doesn't say, it is this one."""
    return leg.get("from") or start, leg.get("to") or end


def locate(pid, place):
    """Look up a place's coordinates. Returns (outcome, detail)."""
    query = place.get("query") or place.get("name")
    if not query:
        return "NOT FOUND", "give the place a `name` or a `query`"
    found = geocode(query)
    if not found:
        return "NOT FOUND", ('set `query` to "<sight>, <county or nearest town>, <state or '
                             'country>", not the park\'s name, or add coordinates')
    place.update(lat=float(found["lat"]), lon=float(found["lon"]),
                 matched=found["display_name"], geocoded_from=query)
    return "geocoded", (f"{found['display_name']} ({found.get('class')}/{found.get('type')}, "
                        f"{place['lat']:.4f}, {place['lon']:.4f})")


def measure(ends, stop, off_road):
    """Route the leg to this stop between two (place id, place). Returns (outcome, detail).

    `off_road` collects the places far from any road, as {place id: (km, name of that road)}.
    """
    leg, tag, (start, end) = stop.get("leg") or {}, "routed", (pid for pid, _ in ends)
    was = measured(leg, start, end)
    if by_hand(leg):
        if was == (start, end):
            return "kept", (f"entered by hand ({leg.get('source') or 'no source'}): delete the "
                            "leg to route it")
        return "KEPT", (f"entered by hand and measured from {was[0]} to {was[1]}: correct it, "
                        "or delete the leg to route it")
    if vt.leg_mode(leg) != "drive":
        return "SKIPPED", f"enter the {leg['mode']} by hand: km, drive_min and source"
    shut = was != (start, end) and leg.get("closed")
    if was != (start, end):
        leg, tag = {}, "re-routed"  # anything else in it, such as night_ok, was for that drive
    missing = [pid for pid, place in ends if not located(place)]
    if missing:
        return "SKIPPED", f"no coordinates for {', '.join(missing)}"
    found = route(ends[0][1], ends[1][1])
    if found is None:
        return "NO ROUTE", "no road connects them: check the coordinates, or enter a ferry by hand"
    numbers, points = found
    for pid, point in zip((start, end), points):
        if point["distance"] / 1000 > OFF_ROAD_KM:
            off_road[pid] = round(point["distance"] / 1000, 1), point.get("name") or "no name"
    if end in off_road:
        numbers["off_road_km"] = off_road[end][0]
    forget(leg, *MEASURED)
    stop["leg"] = {**leg, **numbers, "from": start, "to": end,
                   "source": f"{vt.ROUTED} (OSM data), {date.today().isoformat()}"}
    text = f"{numbers['km']} km, {numbers['drive_min']} min"
    if numbers["via"]:
        text += " via " + ", ".join(numbers["via"])
    if numbers["ferry_min"]:
        text += f"; FERRY '{numbers.get('ferry', 'no name')}' {numbers['ferry_min']} min"
    if shut:
        text += (f"; no longer marked closed ({shut}): if this drive uses that road, "
                 'set "closed" again')
    return tag, text


def run(args):
    try:
        with open(args.plan, encoding="utf-8") as handle:
            plan = json.load(handle)
    except (OSError, ValueError) as exc:
        raise vt.PlanError(f"cannot read {args.plan}: {exc}") from exc
    problems, streak, off_road = 0, 0, {}
    for label, work, details in jobs(plan, args.force, off_road):
        try:
            outcome, text = work(*details)
            streak = 0
        except RouterError as exc:
            outcome, text = "FAILED", str(exc)
            streak += 1
        print(f"{outcome:<10} {label}: {text}", flush=True)
        if not args.dry_run:
            save_plan(plan, args.plan)
        problems += outcome not in DONE
        if streak == GIVE_UP:
            print(f"stopped after {streak} failures in a row: try again later")
            break
    for pid, (km, road) in off_road.items():
        print(f"OFF ROAD   {pid}: the map point is {km} km from the nearest road ({road}); "
              "use the car park, visitor centre or trailhead")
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
    parser.add_argument("--force", action="store_true",
                        help="re-route legs that have data, unless entered by hand")
    parser.add_argument("--dry-run", action="store_true")
    return exit_code(run, parser.parse_args())


if __name__ == "__main__":
    sys.exit(main())
