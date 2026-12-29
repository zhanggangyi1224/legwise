# Plan file format

A plan is one JSON file. Write the places and stops, and leave out `lat`, `lon` and `leg`: `scripts/route_legs.py` fills them in. `scripts/verify_trip.py` then checks the plan.

**Contents**

- [Example](#example): enough for a quick check of one day
- [Fields](#fields): every part of the plan, with what the checker does with it
- [Patterns](#patterns): fixed session, sailing, rental car, closed road, travellers who leave separately
- [A trip under way](#a-trip-under-way)
- [Constraint types](#constraint-types)
- [Checking an edit](#checking-an-edit)

The texts and options of the document are in `report-format.md`.

## Example

```json
{
  "trip": {"name": "Coast run", "travellers": 2},
  "vehicle": {"type": "2WD rental", "range_km": 650},
  "places": {
    "adl": {"name": "Adelaide", "query": "Adelaide, South Australia", "tz": "Australia/Adelaide"},
    "wak": {"name": "Port Wakefield", "query": "Port Wakefield, South Australia", "tz": "Australia/Adelaide"},
    "mus": {"name": "Example Museum", "query": "Port Pirie, South Australia", "tz": "Australia/Adelaide"},
    "pta": {"name": "Port Augusta", "query": "Port Augusta, South Australia", "tz": "Australia/Adelaide"}
  },
  "hard_constraints": [
    {"id": "c1", "nl": "At most 6 hours of driving a day", "type": "max_daily_drive_min", "params": {"minutes": 360}}
  ],
  "facts": [
    {"id": "f1", "claim": "The museum is open 09:00-17:00, closed on Mondays", "status": "verified",
     "source": "https://example.com/visit", "checked": "2026-11-04"},
    {"id": "f2", "claim": "Assumed: 650 km on a full tank", "status": "unverified"}
  ],
  "days": [
    {
      "date": "2026-11-10",
      "depart": "09:00",
      "claimed_km": 310,
      "stops": [
        {"place": "adl", "kind": "start"},
        {"place": "wak", "kind": "fuel", "refuel": true, "dwell_min": 15, "hours": "always",
         "leg": {"km": 100, "drive_min": 76, "from": "adl", "to": "wak", "source": "OSRM demo server, 2026-11-04"}},
        {"place": "mus", "kind": "visit", "dwell_min": 60, "booking": "none",
         "hours": ["09:00", "17:00"], "hours_for": "2026-11-10", "closed_on": ["Mon"],
         "leg": {"km": 127, "drive_min": 93, "from": "wak", "to": "mus", "source": "OSRM demo server, 2026-11-04"}},
        {"place": "pta", "kind": "overnight",
         "leg": {"km": 92, "drive_min": 69, "from": "mus", "to": "pta", "source": "OSRM demo server, 2026-11-04"}}
      ],
      "stay": {"name": "Example Motel", "place": "pta", "status": "unbooked",
               "source": "https://example.com", "check_in_until": "20:00", "cost": 180}
    }
  ]
}
```

A lunch stop has the kind `meal`, with `dwell_min` and the kitchen's `hours`. If they eat at a fuel stop or a sight, put `"meal": true` on that stop instead.

## Fields

Times are local, as `"HH:MM"`, and dates `"YYYY-MM-DD"`. Every distance is in km: convert miles (1 mile is 1.609 km). The checker warns about most misspelt fields, any unknown rule and any unknown field on a stop. A name starting with `x_` is never reported: use one for your own notes.

**`vehicle.range_km`** is the real range on a full tank. The fuel check assumes a full tank at the start of the plan and resets only at stops with `"refuel": true`. If the car starts a day with less, put what is left in that day's `fuel_left_km`: the count restarts from it, minus the reserve.

**`vehicle.charge_to_pct`** marks an electric car. It is the share of `range_km` in the battery after a charge on the way: 80 is usual, since fast chargers slow down after that. `range_km` is then the real range at motorway speed in that season.

- A `refuel` stop between a day's first and last stop charges to that share. Give it the charging time in `dwell_min`: without one it is UNKNOWN. At a day's first or last stop, where the car stands overnight, `refuel` means a full battery.
- The reserve is held back from what is in the battery: 80% of 400 km gives 256 km to use.
- A charger on the way: `{"place": "chg", "kind": "fuel", "refuel": true, "dwell_min": 40, "hours": "always", "meal": true}`, with `meal` if they eat there. A hotel with a charger has `"refuel": true` on its `overnight` stop, and `"hours": "always"` once a source or the hotel confirms that guests can charge overnight.

**`rules`** overrides these defaults. The checker and the report list every rule you change:

| Rule | Default | Meaning |
|---|---|---|
| `drive_buffer_pct` | 10 | Added to every leg's drive time when building the timeline |
| `no_drive_after_sunset` | true | A leg must arrive before the sunset limit |
| `sunset_buffer_min` | 30 | Minutes before sunset that count as the limit |
| `no_drive_before_sunrise` | true | A leg must not depart before sunrise at the place it starts from |
| `night_ok_max_min` | 60 | Longest night driving in a row, in minutes, that `night_ok` can excuse |
| `max_continuous_drive_min` | 120 | Warns if driving runs longer without a break |
| `break_min_dwell` | 15 | A stop, or a stretch by ferry, on foot or on a ride, this long counts as a break |
| `min_rest_min` | 480 | Warns if a day leaves sooner than this after the previous one arrived, unless the previous one ended with a ferry or a ride at least this long |
| `fuel_reserve_pct` | 20 | Share of the range held back |
| `max_fact_age_days` | 30 | Warns when a verified fact is older |
| `long_day_drive_min` | 480 | Warns once, naming the days with more driving than this before the buffer. 420 if `preferences.drivers` is 1. A `max_daily_drive_min` requirement replaces this warning: shorten the day, or ask the traveller and record the hours they accept |
| `claimed_km_tolerance_pct` | 10 | Warns if the routed distance differs from `claimed_km` by more, or the routed time is longer than `claimed_drive_min` by more |
| `min_plausible_kmh` | 65 | Warns if a leg of 100 km or more averages below this. Lower it for mountain, coast or fjord roads, once the map points are checked |
| `book_by_warn_days` | 7 | Warns when an unbooked item's `book_by` is this close |
| `departure_day_max_drive_min` | 90 | Warns when the last day, ending at an `airport` stop, has more driving than this |
| `unknown_hours_window` | ["09:00", "17:00"] | A visit with unconfirmed hours outside this window is called out in its UNKNOWN finding |

**`places`** maps an id to `name`, `tz`, and `lat`/`lon`. `tz` is required: the IANA zone that clocks follow there, since some remote areas keep unofficial local time. Coordinates far from that zone are UNKNOWN: `lat` and `lon` may be swapped, or it is another place of that name.

`query` is the text to look up. Without it, `name` is sent.

- Write `"<sight>, <county or nearest town>, <state or country>"`, not the park's name: "Balanced Rock, Grand County, Utah".
- It is sent as written, so for a home or a private rental use the suburb or town, and no names or booking references.
- Use a point the car can reach. For a park, peak, glacier, lake or trail that is the visitor centre, car park or trailhead, and in remote areas the roadhouse or business rather than the locality.

`route_legs.py` records the match in `matched` and the text it sent in `geocoded_from`. When `query` changes, it looks the place up again and measures the drives beside it again. To set coordinates by hand, delete `geocoded_from` and the legs on both sides. A place without `geocoded_from` (set by hand, or from before 1.3.0) is never looked up again unless you delete `lat`, `lon` and those legs.

`tags` is an optional list describing a place, used by `avoid_tag`. Use a small vocabulary such as `beach`, `boat`, `long_walk`, `heights`, `paid_tour`, `cave`, `museum`, `city` and `unsealed_road`. With an `avoid_tag` constraint, give every visited place a `tags` list, even an empty one: an untagged visit is UNKNOWN.

**`preferences`** (optional) records the intake answers that aren't hard limits, so later versions keep them. For example: `{"hotel_brands": ["Accor"], "min_nights_per_stop": 2, "brand_rule": "as many as possible", "room": "two beds", "pace": "max sights", "interests": [...], "diet": "vegetarian", "drivers": 1, "residence": "France"}`. The scripts read only four:

- `hotel_brands`: see `brand_note` below.
- `min_nights_per_stop`: from 2 up, `choose_nights.py` prefers fewer hotels among options with equal brand nights, and the edit check counts fewer hotels as an improvement.
- `brand_rule`: only `"price_first"` has an effect. `choose_nights.py` then ranks by the lowest total cost, before brand nights.
- `drivers`: how many people drive, as a number. With 1, long days warn from 7 hours, not 8.

**`days[].date`** is required and **`days[].depart`** is when the car leaves. Without `depart`, no time that day can be checked.

**`days[].claimed_km`** and **`days[].claimed_drive_min`** are the distance and driving time a source itinerary states for the whole day.

- The time warns only when the routed time is longer. A shorter routed distance can mean that the router took another road, so look at `via` first.
- If the source's figure covers only some drives, compare it with those, and name the one it left out.
- On a day you change, delete both.

**`days[].stops[]`**

| Field | Meaning |
|---|---|
| `place` | Place id |
| `kind` | `start`, `visit`, `fuel`, `meal`, `overnight`, `airport` or `pass`: a waypoint, or an errand without a ticket (a bag drop, a rental desk) with `dwell_min` and `hours`. Every day begins with a `start`: a visit where they slept is its second stop |
| `dwell_min` | Minutes at the stop. A `visit` or `meal` without it is UNKNOWN |
| `hours` | `"always"`, `"closed"`, `["09:00", "17:00"]`, or several periods: `[["09:00", "12:30"], ["14:00", "18:00"]]`. Closing at or before the opening is the next day (`["17:00", "02:00"]`). `"always"` is for a place without staff, gate or pump, or one that a source says never closes. `visit`, `fuel` and `meal` stops are UNKNOWN without it. They are checked on any other kind too, such as a rental branch's `start` or `airport` stop. The clock waits for the opening time. For an arrival after midnight, the next day's periods that start before 06:00 count too |
| `hours_for` | The visit's date, once you have checked the hours for that day. If the visit moves to another date, the hours turn UNKNOWN. One warning counts the visits without `hours_for` |
| `closed_on` | Weekdays (`"Mon"`) and dates the place is shut. A visit on one FAILs, so weekly closing days survive a date change. If the place opens on its closing day for a holiday, leave that weekday out and record that day's `hours` with `hours_for` |
| `last_entry` | Latest time to get in. Later FAILs |
| `refuel` | True if the tank gets filled here. If the next fuel is out of range with this pump shut, its hours must be known: one UNKNOWN lists all such pumps. Record them in `hours` on this stop. On a `visit` or `meal`, `hours` belongs to the sight or kitchen, so add a `fuel` stop. If you arrive after the pump closes, put `refuel` and `hours` on the next day's first stop |
| `be_by` | Latest arrival, such as a flight check-in. An `airport` stop at the end of a drive is UNKNOWN without it. A time before 06:00 means the next morning only if the day leaves after it and arrives more than 12 hours past it |
| `meal` | True if they also eat here, at a sight with a café, a picnic spot or a charger. A day with 5 hours or more of driving that leaves before 12:00 and arrives after 14:00 WARNs without a `meal` stop or this. Breakfast and dinner don't count: they must be there at some time between 11:00 and 16:00. Add `fixed` to keep it at lunchtime in `order_stops.py` |
| `fixed` | True keeps the stop, such as a car pick-up, in place in `order_stops.py` and on its day in `choose_nights.py`. False lets a meal or a return to the day's start move |
| `booking` | For `visit` stops: `none`, `walk_up`, `recommended` or `required`, from a source checked for the travel year. A missing value is UNKNOWN. `required` FAILs, on any kind of stop, while `bookings` has no item for the `place` |
| `note` / `short` | Text for this stop in the report: see `report-format.md` |
| `leg` | How you got here from the previous stop: see below |

**`stops[].leg`**

| Field | Meaning |
|---|---|
| `km`, `drive_min` | Kilometres by road, and minutes from stop to stop. A ferry inside the drive counts in the minutes and not in the km |
| `source` | Where the numbers come from. Unless it starts with "OSRM demo server", the leg counts as entered by hand, and `route_legs.py` never replaces it, even with `--force`. So when you correct a routed leg, replace its source too. To route a leg again, delete it |
| `from`, `to` | The place ids the leg was measured between. `route_legs.py` writes them, and measures a leg again when either stop is another one now. Add them to legs you enter by hand: those are kept, and reported if they no longer fit |
| `via` | The roads of 5 km or more, in driving order, such as `"A82 (117 km)"`. Tracks without a number or name appear as `unnamed road`. While any leg has them, one warning (`roads`) asks for a road check, until a fact has `"topic": "roads"` |
| `ferry_min`, `ferry` | Minutes of this drive on a ferry, and its name. 0 means that the router found none. One warning (`ferry`) names them until a fact has `"topic": "ferry"` |
| `off_road_km` | How far this stop's map point is from the nearest road, if more than 1 km. WARNs: use the point where the car stops |
| `mode` | `drive` (the default), `ferry`, `walk` or `ride` (bus, shuttle, taxi, train). Enter these legs by hand: `route_legs.py` only routes drives |
| `closed` | Text: why this road is shut, or that this ferry doesn't run, with the source. FAILs while the leg is in the plan |
| `night_ok` | `true` turns a daylight failure into a warning. Only for a lit town stretch, or a motorway or main road if the traveller accepts those in the dark. `night_ok_max_min` limits the night driving in a row, over all its legs |

A leg measured between other places, shorter than the straight line or faster than 130 km/h is UNKNOWN (`stale_leg`). A leg without `from` and `to`, such as one from before 1.2.0, can't show that it is old: delete it when its stop, or the stop before, is another one now.

**Ferry, walk and ride legs**, and the ferry part of a drive, count towards the clock and as a break, but not as driving: no km, fuel, daily limit, drive buffer or daylight check. `km` 0 with minutes is a ferry too, unless the leg has a `mode` or `ferry_min`.

**`days[].stay`** needs `name`, `place`, `status`, `check_in_until`, and `source` unless booked. Every night except the last day needs one, and its place must match the day's last stop.

- `status` is `booked`, `held`, `unbooked`, `walk_up` or `cancelled`. An unbooked or cancelled room for tonight or tomorrow FAILs.
- `date` is the first night on the confirmation of a booked or held room. If the plan arrives on another date, it FAILs.
- `check_in_from` is when the room is ready. Arriving more than an hour earlier WARNs: add a stop, or ask to leave the bags.
- `check_in_until` is the latest check-in, or `"always"`. Leave it out until a source says it. A time before 06:00 is the next morning, unless the day itself leaves before that time. For an arrival before 06:00, the evening before counts.
- `book_by` is the date to book the room by, and FAILs once passed. Record a room's deadline in one place, here or in `bookings`: in both, it is reported twice.
- `brand` is the chain or loyalty program the traveller named, such as "Accor" (not "Novotel"), so that `min_nights_brand` counts it. When `preferences.hotel_brands` is set, a night at another brand is UNKNOWN without a `brand_note` saying why, ideally naming the checked plan that tried the brand hotel.
- `cost` is the total for that night, for the whole party, with taxes and mandatory fees, even those paid on arrival. A price before tax isn't a `cost`: leave it out, and put the price and what is missing in an unverified fact. The budget then stays UNKNOWN instead of passing on too low a number.
- `sleeps` is how many the room sleeps. Fewer than a numeric `trip.travellers` WARNs.
- For a booked stay, also keep `ref`, `room`, `currency`, `paid`, `cancel` (the terms as stated), `check_out_by` and `due_on_arrival` (an amount in the stay's currency, or text). The last two are only printed. `paid` is `true`, `false` (prints as "pay on arrival") or a text such as "Pending": not confirmed, so it WARNs.

**`bookings`** (optional) lists what needs booking. Each item has `id`, `what`, `date`, `status` (`unbooked`, `pending`, `booked`, `walk_up` or `cancelled`), and `book_by` while unbooked. Optional fields are `place` (links it to a stop), `time`, `ref`, `source`, `cancel`, and `cost`, `currency` and `paid` as on a stay. An item is a room if it has the stay's `place`, and either the stay's `ref` or a `what` that is the stay's name, alone or with only words about the room or the nights ("Twin room at the Example Motel, 2 nights"). With any other word, as in "Example Motel dinner" or "Example Motel, 10 Nov", it is no room. For a room worded differently, add the stay's `ref`.

- **Deadline:** an unbooked item past `book_by` FAILs, one within `rules.book_by_warn_days` WARNs, and one without `book_by` is UNKNOWN. A `book_by` after the visit's date FAILs. A pending item WARNs. A `walk_up` item for a stop with `booking: required` is UNKNOWN.
- **Wrong date:** the checker compares `date` with the days of a visit, a meal or a stop with `booking: required` at `place`. A booked or pending item for another day FAILs, and so does one for a room. But where nothing is `required`, a day with an `airport` stop there fits (a flight), and one that ends there only WARNs (a dinner). With only other stops there (a ferry, a hire car), it WARNs if the plan isn't there that day. An unbooked item only WARNs. For a room, `date` is the first night, unless the stay has its own `date`, which then counts. One row per night is fine too.
- **Wrong time:** `time` is the start, pick-up, departure or landing at `place`. A booked or pending item FAILs if the plan is there that day but arrives after `time`, or drives on before it (a car available from 10:00). A `be_by` decides the arrival instead, because a timed entry may allow an hour: so when a booked time changes, change `hours` and `be_by` too. But at an `airport`, or a `pass` before a ferry or ride, a `be_by` later than `time` FAILs. The car may drive on before someone else's flight if the stop is an `airport`. For its own return, or someone else's bus, landing or earlier flight, leave out `place`. A room's own row isn't compared.
- **No stop there:** a booked or pending item for a place that is no stop WARNs: cancel it or ask for a refund.
- **Several days:** a pass needs one row for each day, with the same `ref` and its own `id`. With only the first day's, a `required` stop is UNKNOWN on the later days.

**`extra_costs`** (optional) lists costs that are neither a stay nor a booking, for `max_budget`: `[{"what": "Fuel", "cost": 240, "currency": "NZD"}]`.

**`facts`** holds real-world claims that the scripts cannot compute. Each needs `claim`, `status`, `source` and `checked`. Anything not marked `verified` with a source is UNKNOWN, and so is a plan without facts. The checker can't tell where a stop's `hours` came from, so record the source of every opening time here. Optional `topic`: `"roads"` marks your road check for these dates, `"ferry"` your check of sailing times and booking. "Verified" only means that the claim is true: a verified "the road is closed" fails nothing, so put a closure on the leg.

**`contingencies`** (optional) lists backup plans for road or weather risks: `risk`, `trigger` (what to watch), `decide_by` (date), `plan` (what changes), `plan_file` and `source`.

- `plan_file` names the backup's own plan file, next to this one. It is checked along with this plan: a WARN if it fails, or leaves open something this plan doesn't (also a road or ferry check), and UNKNOWN if it can't be read or is this plan itself.
- Give each backup its own `risk` text: the scripts use it as its name.
- A `decide_by` date that has passed WARNs.
- The report says when its file passes, so don't write "checked" yourself.

**`overnight_candidates`** (optional, for `choose_nights.py`) lists towns or hotels that could host a night: `place` (a place id with coordinates), `after` (the place on the current route it sits after), and optionally `brand`, `name`, `cost`, `currency`, `source`, `sleeps`, `check_in_from`, `check_in_until`, `check_out_by` and `refuel`.

- List them in travel order. The current stays are always candidates too.
- `after` puts the town behind every pass of that place. If the route doesn't pass there, `after` can name an earlier candidate. When you drop a stop, correct every `after` that names it.
- List a town again, `after` itself, to allow a second night there.
- Two hotels in one town count as one option, unless only one is a preferred brand or, with `price_first`, their costs differ. `price_first` needs all costs in one currency.
- The script needs a daily limit (`max_daily_km`, `max_daily_drive_min` or its options). It keeps booked nights, dated tickets, `must_stay`, `no_visits_on` and the order of the sights.

## Patterns

**A fixed session**, such as a timed tour or a show, has no start field. Set `hours` to the session itself, `dwell_min` to its length and `be_by` to the check-in time: a 45-minute tour at 10:40 is `"hours": ["10:40", "11:25"], "dwell_min": 45, "be_by": "10:25"`. The clock then waits for the start, and the report prints it. With only `be_by`, the stop would end before the tour does.

**A planned sailing** works the same way: the terminal is a session from the check-in deadline to the departure, and the crossing is the next stop's leg, with the timetable's minutes. For a 14:00 ferry:

```json
{"place": "terminal", "kind": "pass", "be_by": "13:00", "hours": ["13:00", "14:00"], "dwell_min": 60,
 "booking": "required", "short": "The ferry sails at 14:00",
 "leg": {"km": 170, "drive_min": 150, "source": "..."}},
{"place": "harbour", "kind": "pass",
 "leg": {"mode": "ferry", "km": 0, "drive_min": 95, "from": "terminal", "to": "harbour", "source": "operator's timetable"}}
```

After an overnight crossing, end the day at the arrival harbour, with the cabin as its `stay`, and start the drive on the next day's date.

Enter the Channel Tunnel this way too, as a `ride`: the router calls it a ferry.

**A rental car:** put the branch's opening hours for that date in `hours` (and `hours_for`) on the pick-up and the return stop, or `"always"` with a source if keys can be dropped after hours. When the car goes back before a flight, make the return and the terminal two stops, each with its own `be_by`.

**A closed road:** `"closed": "landslip, both ways, until 28 Dec (road authority, 25 Dec)"` on every leg that uses it. The plan then FAILs, so a detour with its own numbers counts as an improvement. Save the closure as a version first, without `--baseline`, and compare the detour with that one. To wait for it to reopen, move the drive to that day without `closed`, and add an unverified fact with who says that it reopens then. If the only open road breaks one of the traveller's limits, ask them.

**Travellers who leave separately:** the timeline follows the car. For the others, add:

- a line in that day's `intro`, and in the `short` of the stop where they part: when they leave, how, and by when they must be at the airport. Say whose times the table shows;
- a `manual` constraint for the transfer, `confirmed` once the transfer is arranged, not once the ticket is seen;
- their flight, and a taxi or shuttle that needs booking, as `bookings` items without `place`: the car isn't there for them.

## A trip under way

From the second day to the last, the days before today count as done. They and their bookings give no findings, and daily limits, avoided tags, the longest day and the sunset margin start today. Visits, nights, costs and fuel count for the whole trip, so keep past days in the file.

Run `verify_trip.py`, `choose_nights.py` and `render_report.py` with `--today`, the date where the car is. This computer's can be a day ahead, and then today isn't checked.

Start today where and when it really started, and enter the driving so far as one leg to where the car is:

```json
{"date": "2026-12-26", "depart": "09:00", "fuel_left_km": 446,
 "stops": [
   {"place": "hotel", "kind": "start"},
   {"place": "here", "kind": "pass", "fixed": true, "dwell_min": 68,
    "leg": {"km": 196, "drive_min": 211, "from": "hotel", "to": "here", "source": "the driver, 26 Dec 14:00"}}
 ]}
```

- `km` and `drive_min` are what was driven, including any turning back. Then come the stops still ahead.
- Choose `dwell_min` so that the leave time the checker prints is the time now.
- If they stay where they are, keep the `here` stop and add the same place again as `overnight`, with a `walk` leg of 0 km and 0 minutes and a `source`.
- `fuel_left_km` belongs to the morning: what the car shows now, plus the km driven today. If it refuelled on the way, add that pump as a stop with `refuel` instead. Planning tomorrow in the evening, set tomorrow's to what the car shows.
- For a document, `render_report.py --from 2026-12-26` leaves out days, nights, bookings and backups with an earlier date, and keeps the day numbers. The rental car's row and last night's check-out time go too: if they still matter, repeat them in a note or start a day earlier.

## Constraint types

| Type | Params | Checks |
|---|---|---|
| `must_visit` | `place` | The place is a stop |
| `must_stay` | `place`, optional `date` | A night is spent there |
| `max_daily_km` / `min_daily_km` | `km` | Every day's driving, without ferries, walks and rides |
| `max_daily_drive_min` | `minutes` | Every day's drive time before buffer |
| `arrive_between` | `place`, `from`, `to`, optional `date` | First arrival, local time. A day's first stop is no arrival |
| `min_dwell` | `place`, `minutes` | Total time at the place |
| `min_nights_brand` | `brand` (a name or a list), `nights` | Nights at any of the brands |
| `max_budget` | `amount`, optional `currency` | Sum of the stays, `extra_costs`, and `bookings` that are neither cancelled nor a stay's own room. A missing cost, also of an unbooked item, or a second currency is UNKNOWN. Write `0` for what is free or counted elsewhere, such as the other days of a pass |
| `max_nightly_cost` | `amount`, optional `currency` | Every stay's `cost`, with the same two exceptions |
| `avoid_tag` | `tag` (a name or a list) | No stop's place carries the tag. An untagged visit, or only a similar spelling, is UNKNOWN. With `ferry`, `boat` or `boats`, no leg may use a ferry either, and a drive without `ferry_min` is UNKNOWN: run `route_legs.py --force`, or add `ferry_min` (0 for none) to legs entered by hand |
| `no_drive_after_dark` | optional `buffer_min` | Every drive is in daylight, whatever `rules` and `night_ok` allow. The sunset limit is the larger of `buffer_min` and `rules.sunset_buffer_min`. A drive that breaks it is one `daylight` FAIL |
| `no_visits_on` | `date` | No `visit` stops on that date, such as the day someone flies out |
| `manual` | none | UNKNOWN until the item has a `confirmed` string saying who confirmed it and how. Not for what the checker can check: it would stay "met" in a plan that breaks it |

An unrecognised type, or a missing or unknown param, FAILs. Each constraint needs its own `id`.

## Checking an edit

`verify_trip.py new.json --baseline old.json` compares both plans, and always prints the new plan's own verdict last. During the trip, only findings from today on count, in both plans.

- **Rejected:** a new FAIL, or one that grows by more than 5 (minutes, km or cost). For requirements that count things (`min_nights_brand`, `no_visits_on` and `avoid_tag`), any growth. A new UNKNOWN, unless `--allow-new-unknowns` (a requirement that was met must stay met). An edit that improves nothing, unless `--user-requested`.
- **Rejected unless `--dropped ID` names it:** a requirement removed or loosened, a rule loosened (also through `drivers`), a larger `range_km`, a larger or missing `charge_to_pct`, a new `night_ok`, or a booked room or a booked or pending item that moved or disappeared. An item whose `date`, `time` or `place` changed has moved. Copy the ID from the rejection, such as `c1`, `range_km` or `stay:<place>`. To change a limit, edit it under the same id. A `manual` requirement counts as changed when its wording changes.
- **Accepted, but listed under "got worse":** new or bigger warnings, a longer longest day, less margin before sunset, fewer brand nights, 5 minutes or more of extra driving, a drive relabelled as another mode, roads the old plan didn't take, a later `be_by`, a booking set to `cancelled`, a held room that is no longer in the plan, another hotel name or status on a booked stay, or a FAIL or UNKNOWN that moved to another day.
- **An improvement:** fewer findings, a FAIL or warning that shrinks by more than 5, a shorter longest day, more margin before sunset, or more brand nights. With every visit kept, also 5 minutes less driving, or fewer hotels if `min_nights_per_stop` is 2 or more.
- **Not an improvement:** a failure that can't be checked any more, a long-day warning that a new `max_daily_drive_min` replaces, or a finding lost by giving a stop another kind or by deleting a fact, booking, extra cost, preferred brand, `hours`, `be_by`, `closed_on`, `hours_for`, `last_entry`, `fuel_left_km`, `claimed_km`, `claimed_drive_min`, a booking's `cost`, a backup's `plan_file`, a stay's `date`, `book_by`, `check_in_from` or `sleeps`, or a leg's `from`, `to`, `closed` or `off_road_km`.

When dates move, use `--user-requested --allow-new-unknowns`: hours checked for the old dates turn UNKNOWN until you look them up again.
