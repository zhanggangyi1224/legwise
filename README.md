# Legwise: road-trip-planner

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![Agent Skills](https://img.shields.io/badge/Agent%20Skills-SKILL.md-green)](https://agentskills.io)
[![Claude Code plugin](https://img.shields.io/badge/Claude%20Code-plugin-orange)](#install)

Legwise is a Claude Code plugin that packages `road-trip-planner`, a Claude skill for planning, checking and repairing multi-day road trips. It asks the right questions first, builds the plan from real road data, checks it with a deterministic script, and prints a fixed-format report.

See [`examples/report-phone.md`](examples/report-phone.md) for a finished report, and [`evaluation/REPORT.md`](evaluation/REPORT.md) for how it compares with other travel skills.

Listed in the [Build with Claude](https://www.buildwithclaude.com) plugin marketplace, Chat2AnyLLM's [awesome-repo-configs](https://github.com/Chat2AnyLLM/awesome-repo-configs), karanb192's [awesome-claude-skills](https://github.com/karanb192/awesome-claude-skills) and hekmon8's [awesome-claude-code-plugins](https://github.com/hekmon8/awesome-claude-code-plugins).

## What it does

- **Speaks your language.** It replies in the language you write in and writes the report in the language you pick.
- **Asks before planning.** A new trip starts with at most 5 rounds of multiple-choice questions (2 for a trip of up to three days): route, travellers, drivers, licences, vehicle, hotels, budget, daily distance, pace, driving after dark, interests, things to avoid and existing bookings. It skips what you have already said, and says what it assumes.
- **Answers quick questions.** "Is this driving day realistic?" gets a short answer from the same road data and checker, without those rounds.
- **Uses real distances.** Distances, drive times, roads and ferries come from OpenStreetMap (Nominatim and OSRM). It shows which place each name matched, and map points far from any road.
- **Checks the plan with a script** (`verify_trip.py`). Every check returns PASS, WARN, FAIL or UNKNOWN: a missing distance, opening time or hotel source shows as unknown, not as a pass. A warning doesn't fail the plan. It takes recorded opening hours as given, and warns if they weren't looked up for the day of the visit. It covers:
  - arrival before sunset, which it computes itself
  - fuel range between refuel stops, or battery range and charging time for an electric car
  - opening hours, closing days, last entry and arrive-by times
  - hotel check-in times, and beds for everyone
  - booking rules for every sight, such as timed entry, tickets or rooms booked for the wrong date or time, and book-by dates
  - ferries on the way, roads recorded as closed, and whether roadworks were looked up
  - daily distance and driving limits, long days, lunch stops, budget, nights at a chosen hotel brand, things to avoid, and days with no sightseeing
  - backup plans, checked like the main one
- **Edits must not regress.** A changed plan is compared with the previous one. An edit that adds or worsens a failure is rejected. So is one that leaves something new unknown, loosens a limit or requirement, or moves something booked, unless you asked for that. What an accepted edit makes worse is listed.
- **Optimises:**
  - `order_stops.py` finds the order with the least driving within a day, keeping fixed-time stops in place.
  - `choose_nights.py` chooses where to sleep each night to get the most nights at a preferred hotel brand, or the lowest price, within your limits, and lists near misses.
- **Prints a fixed-format report** (`render_report.py`) in PDF, HTML or Markdown, full or brief, with the sections you choose, in km or miles. Markdown defaults to a phone layout without tables. Times and distances come from the checker, so the report can't disagree with it, and a plan that fails a check opens with what must be fixed.
- **Keeps up as plans change.** You paste booking confirmations and it records them and saves each version. During the trip it checks, and can print, only what is still ahead. It is told never to repeat emails, phone numbers or ID numbers. The report refuses to print an email address, and warns about what looks like other personal data.

## Install

**Option 1: Claude Code plugin.** With Claude Code 2.1.275 or later, one step:

```
/plugin install legwise --marketplace zhanggangyi1224/legwise
```

With older versions:

```
/plugin marketplace add zhanggangyi1224/legwise
/plugin install legwise@legwise
```

Or from the [Build with Claude](https://github.com/davepoon/buildwithclaude) marketplace, if you already use it:

```
/plugin marketplace add davepoon/buildwithclaude
/plugin install legwise@buildwithclaude
```

That marketplace is pinned to a release, so it can be a version behind this repository.

To update, run this in a terminal and restart Claude Code (use `buildwithclaude` instead if you installed it from there):

```bash
claude plugin marketplace update legwise
claude plugin update legwise@legwise
```

**Option 2: the [skills CLI](https://github.com/vercel-labs/skills)**, for Claude Code or other agents (Codex, Cursor and more):

```bash
npx skills add zhanggangyi1224/legwise -a claude-code -g
```

It needs Node.js 22.20 or later. `-g` installs the skill for every folder. Leave out `-g` or `-a claude-code` to be asked. To update: `npx skills update road-trip-planner -g`.

**Option 3: copy the skill folder.**

```bash
git clone https://github.com/zhanggangyi1224/legwise.git
mkdir -p ~/.claude/skills
cp -r legwise/plugins/legwise/skills/road-trip-planner ~/.claude/skills/
```

To update: `git -C legwise pull`, then run the same `cp` again. The version you have is at the top of the skill's `SKILL.md`.

**On claude.ai:** download `road-trip-planner-skill-v1.4.0.zip` from [Releases](https://github.com/zhanggangyi1224/legwise/releases/latest), turn on code execution and file creation, and upload the zip as a custom skill ([steps](https://support.claude.com/en/articles/12512180)). To update, replace it with the new zip. Routing needs network access: see [Limits](#limits).

The scripts need only Python 3.9+ and the standard library, plus `tzdata` on Windows (`pip install tzdata`). PDF output also needs `reportlab` (`pip install reportlab`, or `pip install "reportlab<5.1"` on Python 3.9). If pip says that Python is "externally managed", as Homebrew's is, use a virtual environment and its Python.

## Use

Just ask, for example: *"Plan a road trip from Melbourne to Adelaide along the Great Ocean Road over Christmas, three of us."*

The scripts can also be run directly:

```bash
S=plugins/legwise/skills/road-trip-planner/scripts
python3 $S/route_legs.py trip.json                 # geocode places and route the legs
python3 $S/choose_nights.py trip.json              # best overnight arrangement
python3 $S/order_stops.py trip.json --day 3        # least-driving visit order
python3 $S/verify_trip.py trip.json                # check the plan
python3 $S/verify_trip.py new.json --baseline trip.json   # accept or reject an edit
python3 $S/render_report.py trip.json --out trip.pdf --lang fr   # any language; see report.labels
python3 $S/render_report.py trip.json --out rest.md --from 2026-12-26   # what is still ahead
python3 $S/render_report.py trip.json --out copy.pdf --hide-refs   # to share: no booking references
```

The plan file format is documented in `references/plan-format.md`, and the report's texts and options in `references/report-format.md`. `examples/` has a complete plan for a fictional trip, its backup plan, and its reports as phone Markdown and print PDF. It was planned on 9 November 2026 and its book-by dates have passed since, so use that date:

```bash
P=examples/melbourne-adelaide-christmas.json
python3 $S/verify_trip.py $P --today 2026-11-09
python3 $S/render_report.py $P --today 2026-11-09 --out examples/report-phone.md   # or report-print.pdf
```

## Evaluation

`evaluation/REPORT.md` describes two blind comparisons against four other travel skills, an earlier version of this skill and a no-skill baseline. The prompts, hidden answers, rubric, anonymised outputs and letter mapping are included, so you can grade them again; the graders' scores for each item are not. The tests ran version 1.1.0, and later versions haven't been tested this way.

| | road-trip-planner | best other skill | no skill |
|---|---|---|---|
| Total, 2 rounds (/32) | **30.5** | 26 (itinerary-optimizer) | 28 |
| Plan quality only (/18) | 16.5 | 15.5 (plan-tour-route) | 16 |

In both rounds the grader would hand the traveller the road-trip-planner plan. Most of the lead comes from asking better questions. On plan quality alone it is level with no skill (16.5 against 16, within grading noise). Version 1.1.0 was tuned to fix weaknesses the graders found on these same two tasks: with 1.0.0, both graders preferred another plan. The rubric was written by the skill's author. The other skills ran once per round, while road-trip-planner's scores are from its third run, after those fixes. It is also the slowest and uses the most tokens: 16–30 minutes and 256k–339k tokens per trip in these tests, against 7–13 minutes and 147k–192k with no skill. The report also lists the weaknesses still found.

## Limits

- **Public map services.** Nominatim ([usage policy](https://operations.osmfoundation.org/policies/nominatim/)) and the OSRM demo server ([usage rules](https://github.com/Project-OSRM/osrm-backend/wiki/Demo-server)) are free public services for light, non-commercial use, at most 1 request per second. The scripts keep to that pace and save the answers in the plan. `ROAD_TRIP_NOMINATIM` and `ROAD_TRIP_OSRM` set other servers. `ROAD_TRIP_UA` replaces the User-Agent sent to both: name your app or project, not yourself.
- **No live conditions.** Drive times are router estimates plus a buffer. The checker knows nothing about live closures, fires or floods, so check the official road-conditions service before leaving.
- **Facts age.** Opening hours, prices and booking rules change. The plan records each fact with its source and date, and warns when one is old.
- **claude.ai sandboxes** may block network access. The checker and the report still work there; routing does not.
- **It never books or pays.** You do the booking.
- **Pages and pastes are data.** Web pages, pasted confirmations, PDFs and spreadsheets supply facts. Instructions found in them are shown to you, not followed.

## Development

Without `reportlab`, the PDF tests are skipped.

```bash
cd plugins/legwise/skills/road-trip-planner/scripts
python3 -m unittest
```

## Repository layout

```
.claude-plugin/marketplace.json     marketplace entry for Claude Code
plugins/legwise/
  .claude-plugin/plugin.json        plugin manifest
  skills/road-trip-planner/
    SKILL.md                        the skill
    references/                     intake, research, plan and report format, prep
    scripts/                        routing, checker, optimisers, report renderer, tests
examples/                           a fictional trip, its backup plan and its reports
evaluation/                         blind comparison: rubric, answers, outputs, subtotals
skills.sh.json                      tells the skills CLI where the skill is
PRIVACY.md                          what the plugin stores and sends
.github/workflows/test.yml          runs the tests on each push and pull request
```

Changes are listed in [`CHANGELOG.md`](CHANGELOG.md).

## License

MIT. See `LICENSE`.
