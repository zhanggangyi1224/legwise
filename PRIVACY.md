# Privacy policy

Last updated: 29 December 2026

Legwise is an open-source plugin that packages the `road-trip-planner` skill. It has no server, no account and no analytics. This policy covers what its files do. It does not cover Claude or the app you use it in, which have their own policies.

## What it stores

- **Your trip plan.** The plan is a JSON file saved in a folder you choose, and reports (PDF, HTML or Markdown) are written next to it. The plan also keeps what the map services returned: coordinates, the full name of each place that matched and the text that was looked up, distances, drive times, and the names of roads and ferries. The files stay on your device or in your Claude workspace, and you can delete them at any time.
- **Nothing else.** The plugin keeps no logs, caches or copies of your data.

## What it sends

Only the routing scripts make network requests, and only when you route a plan:

| Service | What it receives | Why |
|---|---|---|
| `nominatim.openstreetmap.org` | Place names or `query` texts from the plan | To look up coordinates |
| `router.project-osrm.org` | Coordinates of the places | To get distances, drive times, roads and ferries |

Each request carries a User-Agent that names the skill and nothing about you. If you set the `ROAD_TRIP_UA` environment variable, its value is sent to both services instead, so don't put your name or email address in it. If you set `ROAD_TRIP_NOMINATIM` or `ROAD_TRIP_OSRM`, the requests go to that server instead. The place names and `query` texts in the plan are sent as written, so keep home addresses and people's names out of them. The rest of the plan, such as booking references, is not sent. These services are run by third parties under their own policies:

- [OpenStreetMap Foundation privacy policy](https://osmfoundation.org/wiki/Privacy_Policy) (Nominatim)
- [OSRM demo server](https://github.com/Project-OSRM/osrm-backend/wiki/Demo-server)

The checker and the report renderer work offline, and `order_stops.py` and `choose_nights.py` have an `--offline` mode that makes no requests.

## Personal data in your plan

You may paste booking confirmations into the conversation so the plan can record them. The skill tells Claude to record only what the plan needs, such as booking references, and not to repeat emails, phone numbers, addresses or ID numbers. The report renderer refuses to write a report that contains an email address, and warns about one written with spaces and about what looks like a phone, card or passport number, a date of birth or a link that opens a booking. It can miss some, so read a report before you share it. Reports print your booking references, because you need them on the road. For a copy to someone outside the trip, `render_report.py --hide-refs` leaves them out, and warns if one of four or more characters is still in another text.

## Children

The plugin is not intended for people under 18.

## Contact

Questions or concerns: open an issue at https://github.com/zhanggangyi1224/legwise/issues.
