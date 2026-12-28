# Changelog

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
