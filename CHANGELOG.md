# Changelog

## 1.4.0 (2026-12-29)

This release includes 1.2.0 and 1.3.0, which weren't published on their own.

Electric cars, trips abroad, long days and a shorter document. Plans in the 1.3.0 format still load. They may gain two warnings, `long_day` and `meal`, and findings that were missed before: see Changed and Fixed. Translated reports need the new labels `mi`, `charge`, `credit`, `also_warn`, `also_warn_1`, `checks.long_day` and `checks.meal`: run `render_report.py --print-labels` again.

### Added

- Electric cars: `vehicle.charge_to_pct` is how full the battery is after a charge on the way. At a day's first or last stop, charging fills it. A charger without a charging time is unknown. An edit that raises or removes the field needs `--dropped charge_to_pct`.
- A warning that names the days with more than 8 hours of driving, or 7 if `drivers` is 1 in `preferences` (or in `vehicle`, where older plans have it). The rule `long_day_drive_min` changes the limit, and a `max_daily_drive_min` requirement replaces the warning, which the edit check doesn't count as an improvement. Changing `drivers` from 1 loosens that rule, so the edit check asks for `--dropped long_day_drive_min`.
- A warning that names the days with 5 hours or more of driving and no lunch stop. A stop of the kind `meal`, or `"meal": true` on another stop, counts as one if they are there at some time between 11:00 and 16:00.
- `report.units`: `mi` prints every distance and speed in miles. The plan and the checker stay in km. Relabelling `km` as miles gives a warning, because it changes only the word.
- `render_report.py --hide-refs` leaves out the booking references, for a copy to someone outside the trip, and warns if one is still in another text.
- Reports with routed drives end with the credit for OpenStreetMap and OSRM.
- The requirement `no_drive_after_dark`, with an optional `buffer_min`. It fails on every drive after sunset or before sunrise, whatever `rules` and `night_ok` allow. Recorded as a confirmed `manual` item, "no driving after dark" stayed "met" on such a day.
- The edit check names the roads a changed plan takes and the old one didn't, so that they get looked up too.
- The version is in `SKILL.md`, and the README says how to update.
- The skill now asks about drivers under 25, 70 or over, or licensed for under two years, and records whether the rental firm accepts every driver and lets the car into every country. It looks up vignettes, restricted zones, number-plate registration and the equipment each country requires, plans more time and a spare day for snow, gravel or strong wind, and reminds drivers who are used to the other side of the road which side to keep to.
- `references/report-format.md`, with the fields, options and labels of the report. They were in `plan-format.md`.
- A README note for a Python that refuses `pip install`, such as Homebrew's.

### Changed

- PDF reports no longer start the days and the bookings on a new page. The example has 4 pages instead of 6.
- In the tables of PDF and HTML reports, a link shows only the site's name. It still opens the full address.
- A stay's `cost` is defined as the total for the night with taxes and mandatory fees, and the intake asks for the budget that way.
- A `max_budget` is unknown until every item in `bookings` that isn't cancelled has a `cost` (0 if it is free), not only the booked ones.
- A plan without any fact is unknown, as one without requirements is.
- A backup plan whose roads or ferries nobody looked up counts as open, and the report no longer says that it passes every check.
- With open questions, the report's headline also counts the warnings. A ticket that doesn't fit the plan is always listed with the reason, also in a brief report.
- `route_legs.py` no longer looks up a place by its internal id: give it a `name` or a `query`.

### Fixed

- A hotel reception that closed the evening before fails when the car leaves after midnight, as it does when the car leaves before.
- A ticket for a day on which the plan only starts at that place, or drives through, fails like one for any other wrong day. If the plan ends that day there, as for a dinner, it warns. A `book_by` after the visit fails also when the item has no date, or an old one.
- A room that is `cancelled` in `bookings` but still booked in its stay is unknown.
- The edit check no longer counts deleted `hours` of a car return, or a meal, fuel or airport stop that is called something else, as a repair. It names a drive relabelled as a ride or ferry also when its km changed.
- `choose_nights.py` keeps the flight's check-in when the last day is a single stop, and no longer leaves notes about the old hotel when it picks another one in the same town.
- Tags written as one text, "beach, boat", count as two. Hotels that share a bare address such as `ihg.com` as their source give the same warning as with a link. A number in a block where the checker doesn't read it, such as `fuel_left_km` on the vehicle, is named.
- Only Markdown reports get the length warnings of the phone layout. A list where the report expects text, or as the `source` of a stay, is named instead of ending in a type error.
- Moving an unbooked night to another town or another day is no longer listed as a new warning by the edit check. A booked room that isn't booked any more always is.
- A PDF that ends with a table no longer risks an empty last page.
- A translated `km` label is also used for the figures of an imported itinerary.
- In a translated checker sentence, a day or a driving time that touches a Chinese or Japanese character is written out like any other.
- A plan with a list under `rules` is told which field is wrong.

## 1.3.0 (2026-12-29)

Fewer questions, more about the road itself, and use during the trip. Plans in the 1.2.0 format still load, unless a field that is now checked holds another kind of value (see Changed). Before the trip they keep their findings, but may gain some: a budget is unknown until every booked item has a `cost` (0 if it is in `extra_costs`), a `decide_by` date that has passed gives a warning, and coordinates far from the time zone are unknown. Ferries: see Changed. Run `route_legs.py --force` once to get the roads and ferries of legs routed before. Translated reports need the new labels: run `render_report.py --print-labels` again.

### Added

- Quick check: a question about one driving day, or an itinerary to check, gets an answer from the router and the checker without the intake.
- A trip under way: days before today are no longer checked, but still count for the other requirements. `render_report.py --from DATE` leaves them out, and `days[].fuel_left_km` sets what is in the tank that morning. `choose_nights.py` keeps the nights before today, and takes `--today` too.
- `route_legs.py` records and prints the roads of each drive (`via`), ferries inside a drive (`ferry`, `ferry_min`), the place each name matched (`matched`) and map points more than 1 km from a road (`off_road_km`).
- Leg fields `mode` (`drive`, `ferry`, `walk`, `ride`) and `closed`. A plan that uses a closed road fails.
- One reminder about ferries and one about seasonal closures, roadworks and gravel, until a fact with `topic` `ferry` or `roads` records the check.
- `contingencies[].plan_file`: the backup plan is checked with the main plan. It gives a warning if it fails or leaves open something the main plan doesn't, and the report calls it checked only if it passes. A `decide_by` date that has passed gives a warning.
- Stays: `check_in_from`, `check_out_by`, `sleeps` and `due_on_arrival`, with a warning for an early arrival or too few beds.
- Bookings: `time`, `cost`, `currency` and `paid`. A booked item fails if the plan arrives after its time, or has already left, and `max_budget` counts the cost. An edit that changes the time of a held booking needs `--dropped`, as for its date.
- `days[].claimed_drive_min`, the driving time an itinerary states. It gives a warning when the drive takes longer than that, and the report prints both figures.
- `choose_nights.py` shows what each option costs. With `"brand_rule": "price_first"` the cheapest comes first.
- Coordinates that don't match the place's time zone are unknown, which catches swapped numbers and the wrong continent.
- `ROAD_TRIP_NOMINATIM` and `ROAD_TRIP_OSRM`, to use other servers.
- The example trip has a backup plan as its own file.

### Changed

- `time` on a booking, `mode`, `ferry` and `closed` on a leg, and `sleeps` and `check_in_from` on a stay are now checked. Another kind of value there, such as "10:00-10:30", "2 adults" or `true` for a ferry's name, ends in exit code 3: correct it, or rename the field to `x_...`.
- Ferries, walks and rides no longer count as driving, for a daily limit, fuel, breaks or daylight, and get no drive buffer. They need no `night_ok`.
- `avoid_tag` with `ferry` or `boat` also fails on a ferry inside a drive, and is unknown while a leg doesn't say.
- The intake has at most 5 rounds, or 2 for a trip of one to three days. It also asks about the vehicle, diet and country of residence. The rest are defaults that are read back.
- `SKILL.md` is shorter. The research steps moved to `references/research.md`.
- `choose_nights.py` keeps a stop with `"fixed": true` on its day.
- `route_legs.py --force` keeps legs entered by hand and names them. To route one, delete it.
- When a place's `query` changes, it is looked up again and the drives beside it are measured again. For a place looked up before 1.3.0, first delete its `lat`, `lon` and the legs beside it.
- `verify_trip.py --baseline`, `order_stops.py --write`, `choose_nights.py --write` and `render_report.py --out` refuse the plan's own file.
- When a day is less than 25% over a driving limit, the failure says that the time is a router estimate to check first.
- The report's label "Suspicious drive time" is now "Slow road, allow extra time".
- The README links the usage policies of the map services.

### Fixed

- Requests to one map service start at least 1.1 seconds apart in all three scripts. OSRM could get more than the one a second it allows.
- The default User-Agent names the skill, and nothing suggests putting an email address in `ROAD_TRIP_UA`.
- `route_legs.py` saves after each result, so a run that a time limit cuts short isn't lost.
- The report no longer says "Drive here" for a ferry, a walk or a ride.
- On a day that ends with a night ferry, the report prints the same sunset as the checker, the one where the last drive ends, not the one at the port of arrival.
- Coordinates that are no numbers, or off the globe, end `route_legs.py` with the place's name before any request.
- A place that isn't found gives a hint on how to word `query`.
- Costs in the report keep their cents.
- A stay's `ref` written as a number no longer stops the report.
- The example's Bay of Islands stop was in the middle of a coastal park, away from any road. Its drives are measured again.

## 1.2.0 (2026-12-29)

The checker, the edit check and the report no longer say "fine" when it isn't. Plans in the 1.1.1 format still load, but may show findings that were missed before. Translated reports need new labels: run `render_report.py --print-labels` again.

### Fixed

Checker (`verify_trip.py`):

- Deadlines, closing times and check-in times after midnight count from the plan's day, so a missed flight or a closed reception no longer passes. `24:00`, and closing after midnight, are accepted.
- A ticket for a sight or a meal, or a room, booked for another date than the plan fails. A flight, ferry or car hire gives a warning, and so does a ticket for a place no longer in the plan. For a required stop, a ticket for the first of several days is unknown on the later ones.
- An unbooked room for tonight or tomorrow fails, and a stay's `book_by` date is checked.
- A leg that is left over from an edit, shorter than the straight line or faster than 130 km/h is unknown.
- Opening hours checked for another date are unknown, so moving a trip by a day no longer passes on the old hours. A visit on a recorded closing day, or after last entry, fails.
- Pumps without recorded hours are unknown when the next fuel depends on them, as one finding for the whole trip. An `airport` stop without `be_by`, and a visit or meal without `dwell_min`, are unknown too.
- Unknown rules, stop fields, stop kinds and constraint params, and most other misspelt fields, are reported instead of being ignored.
- Sunrise is taken where the drive starts. Sun times are right where clocks run a day ahead of the longitude, such as in Samoa, and polar night and midnight sun are told apart. Drives across a change of clocks are timed correctly.
- `night_ok` excuses at most 60 minutes of night driving in a row (`night_ok_max_min`). Ferry crossings are exempt, and one of 15 minutes or more counts as a break from driving.
- Placeholder names such as "motel or apartment" or "Airbnb" are flagged.
- A budget with a missing price or mixed currencies is unknown.
- One problem gives one finding: a fuel gap used to give one for every later stop.
- Bad input ends in exit code 3 instead of a traceback, and the message usually names the place, day or field.

Edit check (`--baseline`):

- It rejects edits that used to pass: a failure that grows (even if another one at the same place shrinks), a counted requirement that gets worse, a loosened rule or limit, a new `night_ok` (also a second one for the same town), a removed requirement, or a booking that moved or disappeared. Deleting a fact no longer counts as an improvement.
- It accepts edits it used to reject: a renamed or moved stop, more brand nights (also when only a requirement names the brand), and a shorter visit order.
- What an accepted edit made worse is listed, and the new plan's verdict is always printed.

Report (`render_report.py`):

- A plan that fails a check opens with everything that must be fixed, whatever the options, and the script warns about it. Safety warnings, drives without a distance and changed rules are always shown.
- Totals with missing drives show as "≥", an empty bookings or sources list says so, and warnings change the headline.
- Email addresses are also found when URL-encoded or in the title. One written with spaces gives a warning.
- HTML works on a phone and has links that can be tapped. PDFs use the font that covers the text and name the characters it lacks.
- Web addresses don't count towards the length limit, and the limit grows with the number of days.
- Errors are one line instead of a traceback, including a missing `reportlab`.

Routing and optimisers:

- `route_legs.py` measures a leg again when the stop before it changed or its own stop was replaced. A leg entered by hand is kept, and reported if it no longer fits. One failed request no longer loses the rest.
- `choose_nights.py` handles rest days, two nights in one town, loops, airports on the way and many candidate towns. It keeps every hotel you researched, tickets, `must_stay`, recorded drive times and a day's start time, and never copies a booking to another date. The same towns are listed once, with what the checker would still fail.
- A place that no road reaches is named instead of counting as 0 km.
- `order_stops.py` finds the best order for up to 12 movable stops, and says "approximate" for more. It uses and keeps drive times entered by hand.
- A plan value that stops one of these scripts ends in exit code 3 instead of a traceback.

Documentation:

- The README and the evaluation report no longer claim a lead on plan quality, that each skill ran once, or that every score can be checked. The README gives the time and tokens a run took.
- Install steps corrected: the manual copy without a `skills` folder, the skills CLI, claude.ai, `tzdata` on Windows and `reportlab` on Python 3.9.
- The skill explains fixed sessions, imported itineraries without start times, and what to do after changing a stop or moving dates.

### Changed

- `choose_nights.py` needs a daily km or driving limit, and exits with 3 without one.
- `order_stops.py` leaves meals in place unless the stop has `"fixed": false`.
- An unknown section or file type in `render_report.py` exits with 3, as an invalid plan does, instead of 2.
- Changed rules are listed in the checker's output and in the report.
- A stay's `status` outside the documented values, or two constraints with one `id`, makes a plan invalid.
- `avoid_tag` fails on every stop with the tag, also where a day only starts or ends, not only on visits. `booking: required` is checked on every kind of stop. `arrive_between` ignores the stop a day starts from. An unbooked item with a `book_by` after its date fails.

### Added

- Plan fields: `leg.from` and `leg.to`; `hours_for`, `closed_on` and `last_entry` on stops; `date` and `book_by` on stays; and the status `cancelled`. `hours` also takes `"closed"` and several periods a day, and `check_in_until` takes `"always"`.
- `--dropped ID` for a requirement or booking the traveller chose to give up.
- Rules `night_ok_max_min` and `min_rest_min` (a warning after a short night, and a failure if a day leaves before the previous one arrives).
- `preferences.min_nights_per_stop`, to prefer fewer hotels.
- `report.labels.messages` for translated checker sentences, labels for days without a departure time, and warnings about phone, card and passport numbers, birth dates and links that open a booking.
- The checker's `--json` result gives each finding its day, place, item and amount.
- Tests for `route_legs.py`, and a GitHub workflow that runs all tests on Linux, macOS and Windows.

## 1.1.1 (2026-11-10)

- The skill treats opening-hours pages, booking pages, pasted confirmations, PDFs and spreadsheets as data. Nothing in them is a reason to change the plan or run a command; instructions found there are reported to the traveller instead of followed.

## 1.1.0 (2026-11-09)

Fixes for the weaknesses the blind evaluation found.

- Every night names a real lodging with its own source. The checker flags a stay left as "to choose" and two stays sharing one link.
- The checker warns when a flight day has more than 90 minutes of driving (`departure_day_max_drive_min`), and `choose_nights.py` ranks such arrangements lower.
- `choose_nights.py` lists the towns with no brand-hotel candidate, so a brand hotel in the start or end city isn't missed.
- A visit with unconfirmed hours scheduled before 09:00 or after 17:00 is called out (`unknown_hours_window`).
- PDF reports keep each day together instead of starting every day on a new page, so they are shorter with less white space.
- The requirement summary reads "Requirements: 7 met, 3 to confirm, 0 not met".
- A detailed report gives each main stop two to four sentences.
- Phone-layout lines label their numbers ("78 km · Driving 1 h 07 · Sunset 20:45").
- The example trip names every night's lodging.
- Evaluation re-run with this version: both road-trip-planner runs repeated and all submissions graded again.

## 1.0.0 (2026-11-09)

First public release of Legwise, the Claude Code plugin that packages the `road-trip-planner` skill.

- Multiple-choice intake in 3–5 rounds: route, travellers, drivers, licences, hotel brand, room and budget, daily distance, pace, interests, things to avoid, bookings, and report language and format.
- The traveller chooses the language. Replies follow the language they write in, and the report can be in any language: labels are built in for English, and Claude translates the labels from `render_report.py --print-labels` into the plan's `report.labels`.
- `route_legs.py`: geocoding and road distances from OpenStreetMap (Nominatim and OSRM).
- `verify_trip.py`: deterministic checker with PASS, FAIL or UNKNOWN for sunset, fuel range, opening hours, check-in times, booking rules, book-by dates, daily limits, budget, brand nights, things to avoid and no-sightseeing days. Edits are compared with the previous version and rejected if anything regresses.
- `order_stops.py`: least-driving visit order within a day, with fixed-time stops kept in place.
- `choose_nights.py`: overnight towns chosen for the most brand nights within the limits, with near misses listed.
- `render_report.py`: fixed-format report in PDF, HTML or Markdown, full or brief, with a phone layout and length limits. PDF fonts follow the script the report uses, and `report.font` can name one.
- Directory listing details in `plugin.json`, and a privacy policy in `PRIVACY.md`.
- Blind evaluation against four other travel skills and a no-skill baseline (`evaluation/`).
