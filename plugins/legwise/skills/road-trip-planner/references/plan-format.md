# Plan file format

A plan is one JSON file. `scripts/verify_trip.py` reads it and `scripts/route_legs.py` fills in coordinates and leg numbers.

## Example

```json
{
  "trip": {"name": "Coast run", "travellers": 2},
  "vehicle": {"type": "2WD rental", "range_km": 650},
  "rules": {"sunset_buffer_min": 30},
  "places": {
    "adl": {"name": "Adelaide", "query": "Adelaide, South Australia", "tz": "Australia/Adelaide"},
    "mus": {"name": "Example Museum", "query": "Port Pirie, South Australia", "tz": "Australia/Adelaide"},
    "pta": {"name": "Port Augusta", "query": "Port Augusta, South Australia", "tz": "Australia/Adelaide"}
  },
  "hard_constraints": [
    {"id": "c1", "nl": "No more than 700 km on any day", "type": "max_daily_km", "params": {"km": 700}},
    {"id": "c2", "nl": "Rental allows the unsealed section", "type": "manual"}
  ],
  "facts": [
    {"id": "f1", "claim": "The museum is open 09:00-17:00, closed on Mondays", "status": "verified",
     "source": "https://example.com/visit", "checked": "2026-11-04"}
  ],
  "days": [
    {
      "date": "2026-11-10",
      "depart": "09:00",
      "claimed_km": 310,
      "stops": [
        {"place": "adl", "kind": "start"},
        {"place": "mus", "kind": "visit", "dwell_min": 60, "booking": "none",
         "hours": ["09:00", "17:00"], "hours_for": "2026-11-10", "closed_on": ["Mon"],
         "leg": {"km": 226, "drive_min": 155, "from": "adl", "to": "mus",
                 "source": "OSRM demo server, 2026-11-04"}},
        {"place": "pta", "kind": "overnight", "refuel": true, "hours": "always",
         "leg": {"km": 93, "drive_min": 64, "from": "mus", "to": "pta",
                 "source": "OSRM demo server, 2026-11-04"}}
      ],
      "stay": {"name": "Example Motel", "place": "pta", "brand": null, "status": "unbooked",
               "source": "https://example.com", "check_in_until": "20:00", "cost": 180}
    }
  ]
}
```

## Fields

Times are local, as `"HH:MM"`, and dates `"YYYY-MM-DD"`. The checker warns about most misspelt fields, any unknown rule and any unknown field on a stop. A name starting with `x_` is never reported, so use that for notes of your own.

**`vehicle.range_km`** is the real range on a full tank. The fuel check assumes a full tank at the start and resets only at stops with `"refuel": true`.

**`rules`** overrides these defaults. The checker and the report list every rule you change:

| Rule | Default | Meaning |
|---|---|---|
| `drive_buffer_pct` | 10 | Added to every leg's drive time when building the timeline |
| `no_drive_after_sunset` | true | A leg must arrive before the sunset limit |
| `sunset_buffer_min` | 30 | Minutes before sunset that count as the limit |
| `no_drive_before_sunrise` | true | A leg must not depart before sunrise at the place it starts from |
| `night_ok_max_min` | 60 | Longest night driving in a row, in minutes, that `night_ok` can excuse |
| `max_continuous_drive_min` | 120 | Warns if driving runs longer without a break |
| `break_min_dwell` | 15 | A stop or a ferry crossing this long counts as a break |
| `min_rest_min` | 480 | Warns if a day leaves sooner than this after the previous one arrived, unless the previous one ended with a ferry crossing at least this long |
| `fuel_reserve_pct` | 20 | Share of the range held back |
| `max_fact_age_days` | 30 | Warns when a verified fact is older |
| `claimed_km_tolerance_pct` | 10 | Warns if `claimed_km` differs from the routed total by more |
| `min_plausible_kmh` | 65 | Warns if a leg of 100 km or more averages below this |
| `book_by_warn_days` | 7 | Warns when an unbooked item's `book_by` is this close |
| `departure_day_max_drive_min` | 90 | Warns when the last day, ending at an `airport` stop, has more driving than this |
| `unknown_hours_window` | ["09:00", "17:00"] | A visit with unconfirmed hours outside this window is called out in its UNKNOWN finding |

**`places`** maps an id to `name`, `tz`, and `lat`/`lon`. `tz` must be an IANA zone name and is required. Use `query` to give the geocoder a precise search string. It is sent as written (without it, `name` is), so for a home or a private rental use the suburb or town. In remote areas, name the roadhouse or business rather than the locality, because a locality's map point can sit away from the highway.

Choose `tz` from what clocks do at that place, not from the state. Some remote areas keep unofficial local time, so check.

`tags` is an optional list describing a place, used by `avoid_tag`. Use a small shared vocabulary such as `beach`, `boat`, `ferry`, `long_walk`, `heights`, `paid_tour`, `cave`, `geothermal`, `museum`, `city`, `wildlife` and `unsealed_road`. When any `avoid_tag` constraint exists, give every visited place a `tags` list, even an empty one, because an untagged visit stays UNKNOWN.

**`preferences`** (optional) records the intake answers that aren't hard limits, so later versions keep them. For example: `{"language": "fr", "output": "detailed PDF", "hotel_brands": ["Accor"], "min_nights_per_stop": 2, "brand_rule": "as many as possible", "room": "two beds", "pace": "max sights", "interests": [...], "avoid": ["boat", "beach"], "drivers": 1, "scope": "driving part only"}`. The scripts read only `hotel_brands` (see `brand_note` below) and `min_nights_per_stop`: from 2 up, `choose_nights.py` prefers fewer hotels among options with equal brand nights, and the edit check counts fewer hotels as an improvement.

**`days[].date`** is required and **`days[].depart`** is when the car leaves. Without `depart`, no time that day can be checked.

**`days[].claimed_km`** is the distance a source itinerary states. Add it when importing an existing plan, so that disagreements surface.

**`days[].stops[]`**

| Field | Meaning |
|---|---|
| `place` | Place id |
| `kind` | `start`, `visit`, `fuel`, `meal`, `overnight`, `airport` or `pass` |
| `dwell_min` | Minutes at the stop. A `visit` or `meal` without it is UNKNOWN |
| `hours` | `"always"`, `"closed"`, `["09:00", "17:00"]`, or several periods: `[["09:00", "12:30"], ["14:00", "18:00"]]`. Closing at or before the opening time means the next day (`["17:00", "02:00"]`). `visit`, `fuel` and `meal` stops are UNKNOWN without it. The clock waits for the opening time. For an arrival after midnight, the next day's periods that start before 06:00 count too |
| `hours_for` | The visit's date, once you have checked the hours for that day. If the visit moves to another date, the hours turn UNKNOWN. One warning counts the visits without `hours_for` |
| `closed_on` | Weekdays (`"Mon"`) and dates the place is shut. A visit on one FAILs, so weekly closing days survive a date change. If the place opens on its closing day for a holiday, leave that weekday out and record that day's `hours` with `hours_for`: if the visit then moves, the hours turn UNKNOWN |
| `last_entry` | Latest time to get in. Later FAILs |
| `refuel` | True if the tank gets filled here. If the next fuel is out of range with this pump shut, its hours must be known: one UNKNOWN lists all such pumps. Record them in `hours` on this stop. On a `visit` or `meal`, `hours` belongs to the sight or kitchen, so add a `fuel` stop. If you arrive after the pump closes, put `refuel` and `hours` on the next day's first stop |
| `be_by` | Latest arrival, such as a flight check-in. An `airport` stop at the end of a drive is UNKNOWN without it. A time before 06:00 means the next morning only if the day leaves after it and arrives more than 12 hours past it. So a 05:30 check-in missed by leaving at 08:00 FAILs |
| `fixed` | True keeps the stop in place when `order_stops.py` reorders the day. Set it on a car pick-up, car return or luggage stop. False lets a meal, or a return to the day's starting place, move |
| `booking` | For `visit` stops: `none`, `walk_up`, `recommended` or `required`, from a source checked for the travel year. A missing value is UNKNOWN. `required` FAILs, on any kind of stop, while `bookings` has no item for the `place`. For wrong dates and several days, see `bookings` below |
| `note` / `short` | Report text for this stop: full and brief detail. Written in the traveller's language |
| `leg` | How you got here from the previous stop: `km`, `drive_min`, `source`, `from` and `to`. Optional `night_ok: true` turns a daylight failure into a warning, only for a lit urban drive. `night_ok_max_min` limits the night driving in a row, over all its legs, so a stop on the way doesn't reset it |

**A fixed session**, such as a timed tour or a show, has no start field. Set `hours` to the session itself, `dwell_min` to its length and `be_by` to the check-in time: a 45-minute tour at 10:40 is `"hours": ["10:40", "11:25"], "dwell_min": 45, "be_by": "10:25"`. The clock then waits for the start, and the report prints it. With only `be_by`, the stop would end before the tour does.

**`leg.from`** and **`leg.to`** are the place ids the leg was measured between. `route_legs.py` writes them, and measures a leg again when either stop is another one now: after adding, cutting, moving or replacing a stop. Add them to legs you enter by hand: those are kept, and reported if they no longer fit. A leg counts as entered by hand unless its `source` starts with "OSRM demo server", so when you correct a routed leg, replace its source too. A leg measured between other places, shorter than the straight line or faster than 130 km/h is UNKNOWN (`stale_leg`).

A leg without `from` and `to`, such as one from before 1.2.0, can't show that it is old. So before you run `route_legs.py`, delete the leg of every stop that now comes after a different stop, or has a different `place`.

**A ferry crossing** is a leg with `km` 0 and the crossing time in `drive_min`, which counts towards the day's driving time. A night crossing also needs `night_ok: true`, and `night_ok_max_min` doesn't apply to it.

**`days[].stay`** needs `name`, `place`, `status`, `check_in_until`, and `source` unless booked. Every night except the last day needs one, and its place must match the day's last stop.

- `status` is `booked`, `held`, `unbooked`, `walk_up` or `cancelled`. An unbooked or cancelled room for tonight or tomorrow FAILs.
- `date` is the first night on the confirmation of a booked or held room. If the plan arrives on another date, it FAILs.
- `check_in_until` is the latest check-in, or `"always"`. A time before 06:00 is the next morning, unless the day itself leaves before that time.
- `book_by` is the date to book the room by, and FAILs once passed. Record a room's deadline in one place, here or in `bookings`: in both, it is reported twice.
- `brand` and `cost` are used by constraints. Set `brand` to the chain or loyalty program the traveller named, such as "Accor" (not "Novotel"), so that `min_nights_brand` counts it. When `preferences.hotel_brands` is set, a night at another brand needs `brand_note` saying why, ideally naming the checked plan that tried the brand hotel. Otherwise it is UNKNOWN.
- For a booked stay, also keep `ref`, `room`, `currency`, `paid` and `cancel` (the terms as stated). Any text in `paid`, such as "Pending", means not confirmed and gives a warning. `false` prints as "pay on arrival".

**`bookings`** (optional) lists what needs booking. Each item has `id`, `what`, `date`, `status` (`unbooked`, `pending`, `booked`, `walk_up` or `cancelled`), and `book_by` while unbooked. Optional fields are `place` (links it to a stop), `ref`, `source` and `cancel`. An item is a room if it has the stay's `place`, and either the stay's `ref` or a `what` that is the stay's name, alone or with only words about the room or the nights around it ("Example Motel, 2 nights", "Twin room at the Example Motel"). With any other word, as in "Example Motel dinner", "Example Motel, breakfast included" or "Example Motel, 10 Nov", it is no room. For a room worded differently, add the stay's `ref`. See `prep-and-bookings.md`.

- **Deadline:** an unbooked item past `book_by` FAILs, one within `rules.book_by_warn_days` WARNs, and one without `book_by` is UNKNOWN. A `book_by` after the visit's date FAILs. A pending item WARNs. A `walk_up` item for a stop with `booking: required` is UNKNOWN.
- **Wrong date:** the checker compares `date` with the days the plan is at `place`. A booked or pending item for another day FAILs if it is for a visit, a meal, a stop with `booking: required` or a room. For a room, `date` is the first night, so a booked or pending room dated only on a later night of the stay FAILs, unless the stay has its own `date`, which is compared instead. One row for each night is fine too. For any other stop, such as a flight, a ferry or car hire, it WARNs. An unbooked item for another day only WARNs.
- **No stop there:** a booked or pending item for a place that is no stop WARNs: cancel it or ask for a refund.
- **Several days:** a pass needs one row for each day, with the same `ref` and its own `id`. With only one, dated the first day, a `required` stop is UNKNOWN on the later days.

**`extra_costs`** (optional) lists costs besides the stays for `max_budget`: `what`, `cost` and `currency`.

**`facts`** holds real-world claims that the scripts cannot compute. Each needs `claim`, `status`, `source` and `checked`. Anything not marked `verified` with a source is UNKNOWN. The checker can't tell where a stop's `hours` came from, or that a fact is missing, so record the source of every opening time here.

**`contingencies`** (optional) lists backup plans for road or weather risks: `risk`, `trigger` (what to watch), `decide_by` (date), `plan` (what changes, and the backup plan file), and `source`. The report shows them under open items.

**`overnight_candidates`** (optional, used by `choose_nights.py`) lists towns or hotels that could host a night: `place` (a place id with coordinates), `after` (the place on the current route it sits after), and optionally `brand`, `name`, `cost`, `currency`, `source`, `check_in_until` and `refuel`.

- List them in travel order. The current stays are always candidates too.
- `after` puts the town behind every pass of that place. If the route doesn't pass there, `after` can name an earlier candidate.
- List a town again, `after` itself, to allow a second night there.
- Two hotels in one town count as one option, unless only one is a preferred brand.
- The script needs `max_daily_km`, `max_daily_drive_min`, `--max-km` or `--max-drive-min`. It keeps booked nights, dated tickets, `must_stay`, `no_visits_on` and the order of the sights. After `--write`, the days it names need a new title, intro and tips, and a check of the departure time.

## Report text

These fields are used only by `render_report.py`: `days[].title`, `days[].intro` and `days[].tips` (a list); `places[].label` (keyed by language code, such as `{"fr": "Cap Reinga"}`, shown before `name`); `prep` (`{"checklist": [...], "packing": [...]}`); and `report`:

| Field | Meaning |
|---|---|
| `lang`, `format`, `detail`, `layout`, `sections`, `title` | Defaults for the command-line options of the same name |
| `open_items` | A list that replaces the open questions and routine warnings. Failures, safety warnings, legs to measure, days without `depart` and changed rules are always shown, and what the list replaces is counted |
| `labels` | Translations of the labels `render_report.py --print-labels` prints, or overrides of single English labels. Check names go under `checks` and statuses under `st`. A label ending in `_1` is the wording for exactly one. `day_head` can also use `{month}`, the month as a number. `messages` maps a checker sentence, exactly as the renderer's warning quotes it, to its translation |
| `font` | `{"regular": path, "bold": path}` for PDF, when the system fonts lack characters the report uses. It must be a TrueType font. No font makes a PDF lay out right-to-left scripts, so use HTML for those |
| `max_words_per_day` | Default 200. In the phone layout, the renderer warns when a day is longer. Web addresses don't count |
| `max_words_total` | The same for the whole report. Default 400 plus `max_words_per_day` for each day, and at least 1600 |

## Constraint types

| Type | Params | Checks |
|---|---|---|
| `must_visit` | `place` | The place is a stop |
| `must_stay` | `place`, optional `date` | A night is spent there |
| `max_daily_km` / `min_daily_km` | `km` | Every day's total |
| `max_daily_drive_min` | `minutes` | Every day's drive time before buffer |
| `arrive_between` | `place`, `from`, `to`, optional `date` | First arrival, local time. A day's first stop is no arrival |
| `min_dwell` | `place`, `minutes` | Total time at the place |
| `min_nights_brand` | `brand` (a name or a list), `nights` | Nights at any of the brands |
| `max_budget` | `amount`, optional `currency` | Sum of stay costs plus `extra_costs[].cost`. A missing cost or a second currency is UNKNOWN |
| `max_nightly_cost` | `amount`, optional `currency` | Every stay's `cost`, with the same two exceptions |
| `avoid_tag` | `tag` (a name or a list) | No stop's place carries the tag. An untagged visit, or only a similar spelling, is UNKNOWN |
| `no_visits_on` | `date` | No `visit` stops on that date, such as the day someone flies out |
| `manual` | none | UNKNOWN until the item has a `confirmed` string saying who confirmed it and how |

An unrecognised type, or a missing or unknown param, is a FAIL, so a requirement can't pass by being misspelt. Each constraint needs its own `id`.

## Checking an edit

`verify_trip.py new.json --baseline old.json` compares both plans, not only their findings. Whatever it decides, it prints the new plan's own verdict last.

- **Rejected:** a new FAIL, or one that grows by more than 5 (minutes, km or cost). For requirements that count things (`min_nights_brand`, `no_visits_on` and `avoid_tag`), any growth. A new UNKNOWN, unless `--allow-new-unknowns` (a requirement that was met must stay met). An edit that improves nothing, unless `--user-requested`.
- **Rejected unless `--dropped ID` names it:** a requirement removed or loosened, a rule loosened, a larger `range_km`, a new `night_ok`, or a booked room or a booked or pending item that moved or disappeared. An item whose `place` was changed or removed has moved. The ID is the one in the rejection: a constraint or booking id, the rule's name, `range_km`, `night_ok:<place>` or `stay:<place>`. One that matches nothing is reported and has no effect. To change a limit, edit it under the same id.
- **Not looser:** a narrower time window, a changed `note`, or a brand written as a list. A `manual` requirement counts as changed when its wording changes.
- **Accepted, but listed under "got worse":** new or bigger warnings, a longer longest day, less margin before sunset, fewer brand nights, 5 minutes or more of extra driving, a later `be_by`, a booking set to `cancelled`, a held room that is no longer in the plan, another hotel name on a booked stay, or a FAIL or UNKNOWN that moved to another day.
- **An improvement:** fewer findings, a FAIL or warning that shrinks by more than 5, a shorter longest day, more margin before sunset, or more brand nights (of brands in the preferences or in `min_nights_brand`). With every visit kept, also 5 minutes less driving, or fewer hotels if `min_nights_per_stop` is 2 or more. A sight that was cut is named.
- **Not an improvement:** a failure that can't be checked any more, or a finding lost by turning a visit into another kind of stop or by deleting a fact, booking, extra cost, preferred brand, `be_by`, `closed_on`, `hours_for`, `last_entry`, a stay's `date` or `book_by`, or a leg's `from` or `to`.

When dates move, use `--user-requested --allow-new-unknowns`: hours checked for the old dates turn UNKNOWN until you look them up again.
