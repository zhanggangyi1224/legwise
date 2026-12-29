# Legwise

Legwise packages the `road-trip-planner` skill. Plan, check and repair multi-day road trips with Claude. For a new trip, the skill first asks multiple-choice questions (route, travellers, drivers, hotels and budget, daily distance, pace, things to avoid). A quick question, such as whether a driving day is realistic, gets a short answer without them. It builds the plan from OpenStreetMap road data and checks it with a deterministic script: sunset, fuel or battery range, long days, ferries, opening hours, check-in times, booking rules, book-by dates, daily and budget limits, and backup plans. It can choose overnight towns for the most nights at a preferred hotel brand or the lowest price, order each day's stops, and print a fixed-format report in PDF, HTML or Markdown, in any language, in km or miles. During the trip it checks only what is still ahead.

Setup: Python 3.9+, plus `tzdata` on Windows. PDF output also needs `reportlab` (on Python 3.9, `"reportlab<5.1"`). The public map services are for light use, at most 1 request per second ([Nominatim policy](https://operations.osmfoundation.org/policies/nominatim/), [OSRM rules](https://github.com/Project-OSRM/osrm-backend/wiki/Demo-server)), and the scripts keep to that. It never books or pays for anything.

Install (Claude Code 2.1.275 or later):

```
/plugin install legwise --marketplace zhanggangyi1224/legwise
```

## What it sends and stores

- **Network:** the scripts contact only two public OpenStreetMap services, and only when routing:
  - `nominatim.openstreetmap.org` receives place names or `query` texts and returns coordinates and the full name of the match (`route_legs.py`).
  - `router.project-osrm.org` receives coordinates and returns distances, drive times, roads and ferries (`route_legs.py`, `order_stops.py`, `choose_nights.py`).

  Requests carry a User-Agent that names only this skill. `ROAD_TRIP_UA` replaces it: name your app or project there, not yourself. `ROAD_TRIP_NOMINATIM` and `ROAD_TRIP_OSRM` send the requests to other servers instead. The place names and `query` texts in the plan are sent as written, so keep home addresses and people's names out of them. The rest of the plan is not sent. The checker and the report renderer work offline, and `order_stops.py` and `choose_nights.py` have an `--offline` mode that makes no requests.
- **Storage:** the plan is a JSON file in a folder you choose, with what the map services returned, and reports are written next to it. The plugin keeps no other data and has no server of its own.
- **Personal data:** the plan may hold booking references you paste in. The skill is told not to repeat emails, phone numbers or ID numbers. The report renderer refuses to write a report that contains an email address, and warns about one written with spaces and about what looks like a phone, card or passport number, a date of birth or a link that opens a booking. Reports print the booking references unless you use `--hide-refs`.

See the repository README for usage, examples and the evaluation report.
