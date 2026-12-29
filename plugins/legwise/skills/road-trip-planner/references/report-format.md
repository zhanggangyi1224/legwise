# Report format

Read this before making a document with `render_report.py` (SKILL.md, step 5). The script takes the times, distances, warnings and open questions from the checker, and everything in words from the plan. So write those words first, in the traveller's language.

## The words, in the plan

Only the report uses these fields, and none is required. Whatever the sections can't hold goes in them.

| Field | What it prints |
|---|---|
| `days[].title` | The day in a few words. Without it, the first and last stop |
| `days[].intro`, `days[].tips` | A paragraph before the day's stops and a list after them, both only in full detail |
| `stops[].note`, `stops[].short` | Text beside a stop. Full detail prints `note`, or `short` if there is none. Brief prints only `short` |
| `places[].label` | A place's name in another language, by language code, such as `{"fr": "Cap Reinga"}`. It is printed before `name` |
| `prep` | `{"checklist": [...], "packing": [...]}`: see `prep-and-bookings.md` |

- **A detailed report** needs real content: a `note` of two to four sentences for each main stop, saying what to do there, how long it takes, any booking or cost and one practical tip, and an `intro` and two or three `tips` for each day.
- **A short one:** `brief` and `phone`, without the sections they don't need, and at most 6 one-line `open_items`.
- **What a fact says isn't printed** once it is verified: Sources shows only its link. Whatever the traveller must do because of it (buy a vignette, book, bring something) also goes in the checklist, a tip or a note.

## The `report` block

| Field | Meaning |
|---|---|
| `lang` | Language code. Labels are built in for English, and other languages need `labels` |
| `units` | `km` (the default) or `mi`. Use `mi` where the road signs show miles, as in the US and UK |
| `format` | `pdf`, `html` or `md`. The `--out` file's extension goes first. Use `html` for right-to-left scripts |
| `detail` | `full` also prints each drive's roads. `brief` prints less, and only counts routine warnings and the requirements that are met |
| `sections` | Any of `overview`, `days`, `bookings`, `hotels`, `issues`, `prep` and `sources`, always in this order |
| `layout` | Markdown only: `phone`, the default, turns tables into lists. `print` keeps them |
| `title` | Instead of the trip's name |
| `open_items` | A list that replaces the open questions and routine warnings, so name every unknown that matters in it. Failures, safety warnings, legs to measure, days without `depart`, claimed figures that differ, tickets that don't fit the plan and changed rules are always shown, and what the list replaces is counted |
| `labels` | Translated labels, or other wording for single English ones |
| `font` | `{"regular": path, "bold": path}` for PDF, when the system fonts lack characters the report uses. It must be a TrueType font |
| `max_words_per_day` | Default 200. In the phone layout, the script warns when a day is longer. Web addresses and road names with their distance don't count |
| `max_words_total` | The same for the whole report. Default 400 plus `max_words_per_day` for each day, and at least 1600 |

**Miles.** The plan and the checker stay in km. With `"units": "mi"`, the report converts every distance and speed that comes from them, also in claimed figures and checker sentences. It doesn't touch what you wrote yourself (notes, tips, requirements, facts, `open_items`, backups), so write that in the report's unit. Never relabel `km` as "mi": that changes the word and not the number.

**Another language.** Run `render_report.py --print-labels`, translate the values and save them as `labels`.

- Keep the `{placeholders}`. A label ending in `_1` is the wording for exactly one. `day_head` can also use `{month}`, the month as a number.
- Check names go under `checks` and statuses under `st`.
- `messages` maps a checker sentence, exactly as the script's warning quotes it, to its translation. Keep `D3` and `2h10` as they are: the report turns them into the day and the time. With `units` set to `mi`, keep `12 km` too.
- The script names every label and checker sentence that it had to leave in English.

## Options for one document

`--lang`, `--detail`, `--sections`, `--layout`, `--title` and `--format` override the plan. Three more exist only on the command line:

- `--today DATE`: the date to check against, where the car is. This computer's can be a day off.
- `--from DATE`: during the trip, leaves out what has an earlier date. See "A trip under way" in `plan-format.md`.
- `--hide-refs`: for a copy to someone outside the trip. For many bookings, a reference and a surname are enough to change or cancel them. It leaves out the `ref` of every stay and booking, and warns when one of 4 or more letters and digits is still in another text: take it out there. Names, prices and links stay. Give this copy its own file name, because the travellers need theirs with the references.

## What it warns about

- **The plan FAILS:** repair it, or say plainly that the trip doesn't fit and what the choices are.
- **Text left in English, or characters the font lacks:** translate or fix them.
- **Too long:** shorten the notes or drop a section, not facts or official links.
- **Personal data:** the script refuses to print an email address, and warns about what looks like a phone, card or passport number, a birth date or a link that opens a booking. Take it out, unless it is a public number, such as a breakdown line.

A report with routed drives ends with a line crediting OpenStreetMap and OSRM. Leave it in: the map data's licence asks for it. In the tables of a PDF or web page, a link shows only the site's name and still opens the full address.
