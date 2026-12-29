# Intake: asking enough before planning

This is for a new plan. A quick check or a trip already under way skips it.

Each question here once came up after a plan was already built and forced a new version: hotel brand, daily distance, the number of drivers, seasickness, beaches, a last day without sightseeing. So ask what is open, and nothing that is already known.

## How to ask

- One card is one AskUserQuestion call: 1–4 questions with 2–4 options each. "Other" is added automatically, so never add your own. Headers can be at most 12 characters. Without that tool, ask the same questions as one short numbered list.
- **At most 5 cards** for a trip of 4 days or more, card 0 included. **At most 2 for a trip of 1–3 days:** card 1, then one with Vehicle, Drivers, Daily km and Avoid. Whatever doesn't fit becomes a stated assumption.
- Before each card, cross out what the traveller already said or provided, such as a pasted itinerary, a booking or a ticket, and fill the free places from the next card. Skip a card with nothing left.
- Write the questions and options in the language the traveller writes in. When that isn't the destination's language, add the place name as local maps show it in brackets.
- Build the options from what you know about this trip: real cities on the route, the local currency, sensible distances for the country. Put the one you'd recommend first and mark it "(Recommended)" in the traveller's language. Use `multiSelect: true` only where answers combine, such as interests or things to avoid.
- For a free-form answer, such as the exact start and end cities, still offer 2–4 likely choices from context. If there is no context to build them from, ask in plain text.
- After the last card, read back a short summary before routing anything: hard limits, preferences, and "I'm assuming ..." with the defaults below. Record the answers in `hard_constraints` and `preferences`.
- Once the plan exists, ask only about the change at hand.

## Card 0: choosing the destination or route (only if undecided)

Skip this if the traveller already named a route. If they only gave a region, a time window or a feeling ("somewhere scenic for 10 days in December"), shape 2–3 real route options first. A one-way rental fee or one fixed flight can rule out a whole route, and both can be checked before any day-by-day planning.

For each option, research:

- **One-way rental:** cost for those dates, from a real quote. Often the deciding number.
- **Flights:** into the start and out of the end, from where the travellers come from and go to. A single daily flight can fix the first day's timing.
- **Total km and longest day:** at the traveller's pace, from a rough `route_legs.py` run.
- **Season on these dates:** weather, closures, school holidays, events that fill towns.
- **Hotel brand coverage:** whether the traveller's brand has hotels along the way.
- **Signature sights:** what matches their interests.

Then ask one question with each route as an option, your recommendation first. The option's `description` gives its trade-off in one line, for example "cheapest rental, fewer brand hotels, two 550 km days", and its `preview` a short day-by-day outline, so that they can compare the routes side by side. Continue with card 1, without what the choice already settled.

## Card 1: the trip

| Header | Question | Options to adapt |
|---|---|---|
| Route | Where do you start and finish the drive? | One-way A→B (name real cities) · Loop from A · Not sure yet, suggest one |
| Dates | Which dates, and does the first night start at the arrival city? | Exact dates from context · Flexible by a day |
| Travellers | Who is travelling? | Adults only · Family with children (ask ages: car seats, walk length, child prices) · Group of friends · Older travellers or limited mobility |
| Booked | What's already booked? (multiSelect) | Flights · Rental car · Some hotels · Nothing yet |

Ask them to paste or attach anything booked. Those are fixed points: plan around them instead of deciding them again.

## Card 2: car, drivers and flights

| Header | Question | Options to adapt |
|---|---|---|
| Vehicle | What will you drive? | Rental car · Own car · Campervan or motorhome · Electric car |
| Drivers | How many people will drive? | Only one · Two sharing · More |
| Licence | Which of these fit your drivers, and in which country do you live? (multiSelect) | Licence in the language of the country you'll drive in · Licence in another language (may need a permit or translation) · A driver under 25, or 70 or over · A driver licensed for under 2 years, or provisional |
| Flights | Do you all fly in and out together? | Same flights both ways · Same in, different out · Different both ways · No flights |

- The country decides park fees and passes with resident prices, and which side of the road they are used to. For a trip at home in their own car, take a full local licence as given.
- The last two licence options are for a rental: firms set limits on both. Never ask for a date of birth. For every rental, record the facts in `research.md`, "Flights, ferries and rental cars", also when you didn't ask this question.
- Work out `vehicle.range_km` from the vehicle. For a campervan or an electric car, read those lines in `research.md`.
- Record the number of drivers in `preferences.drivers`. With 1, the checker warns about a long day from 7 hours instead of 8. Suggest a break every 2 hours.
- If someone leaves separately, the plan needs more than the car's timeline: see "Travellers who leave separately" in `plan-format.md`.

## Card 3: hotels and distance

| Header | Question | Options to adapt |
|---|---|---|
| Hotel brand | Which hotel brands or loyalty programs should I favour? (multiSelect) | Accor (ALL: Novotel, Mercure, ibis, Pullman…) · Marriott Bonvoy · IHG / Hilton / Hyatt · No preference, motels are fine |
| Room | What room do you need? | Two beds (twin or 2 queens) · One bed · Two rooms or family room |
| Budget | Hotel budget per night, in the local currency, all taxes and fees included? | Three tiers sized to the country · No limit |
| Daily km | The most you want to drive in a day? | Values sized to the route, such as ≤300 · ≤400 · ~500 · 500–600 km |

For a campervan, ask about campsites and holiday parks instead of brand and room.

## Card 4: rhythm

| Header | Question | Options to adapt |
|---|---|---|
| Brand rule | How strict is the brand wish? (Ask this only if they named one) | As many brand nights as possible, others where the brand has no hotel (Recommended) · Brand only, change the route to fit · Price first |
| Pace | How full should the days be? | As many sights as possible, early starts · Balanced · Relaxed, with rest days |
| After dark | Driving after dark? | Never after sunset (Recommended) · Short lit town stretches are fine · Fine on motorways and main roads |
| Last day | On the day you fly out: | No sightseeing (Recommended) · Sights only if there's time before the flight |

What these answers become in the plan:

- **Brand:** the names in `preferences.hotel_brands`, and the chain in each `stay.brand`. Price first: `"brand_rule": "price_first"`, which makes `choose_nights.py` rank by cost, and "price first" in the `brand_note` of a cheaper night elsewhere. Before promising brand nights, check on the chain's own site where it really has hotels along the route. Where it has none, offer the trade-off as a question, such as one other night that reaches a must-see.
- **After dark:** "never" is the default, and becomes a `no_drive_after_dark` constraint. The other answers get none. Lit town stretches: `night_ok: true` on those legs only. Motorways and main roads: `night_ok: true` on those legs, and `rules.night_ok_max_min` raised to the longest run of them, such as 240 (a leg counts in full, even if only its end is dark). Other roads then still fail after sunset, as they should: animals, no lighting, no help nearby. Only someone who says that any road is fine gets `no_drive_after_sunset: false` and `no_drive_before_sunrise: false`.
- **Last day:** no sightseeing becomes a `no_visits_on` constraint.

## Card 5: interests and the document

| Header | Question | Options to adapt |
|---|---|---|
| Interests | What do you most want to see? (multiSelect) | Pick 4 that fit the region: landscapes and lookouts · geothermal, caves or wildlife · culture, history and museums · cities and food |
| Avoid | Anything to avoid? (multiSelect) | Boats or ferries (seasickness) · Beaches · Long or steep walks · Expensive guided tours |
| Diet | Any food needs? | None · Vegetarian or vegan · Halal or kosher · Allergy (say which) |
| Output | What should the final plan be? | Short phone-friendly Markdown · Detailed PDF · Web page · Summary in chat |

- Turn each "avoid" into an `avoid_tag` constraint, and tag every place visited.
- Recommend the output from context: reading on the road suggests phone Markdown, printing or sharing a PDF. Never default to PDF. Save it in the plan's `report` block.
- **Language of the document:** don't ask someone who writes in English. Say in the read-back that the document will be in English and that they can name another language. For anyone else, ask it in a free place: the language they write in, with local place names (Recommended) · English.

## Defaults to read back instead of asking

- **The car's range:** 500 km for an ordinary petrol car, unless they know better.
- **Units:** what the road signs show, so miles in the US and UK: use them in the questions and set `"units": "mi"` in `report`. The plan itself stays in km.
- **Hotels:** a new one most nights. Someone who wants bases of 2–3 nights gets `preferences.min_nights_per_stop: 2`, so that `choose_nights.py` prefers fewer hotels. Suggest it for a relaxed pace.
- **Fixed-time tours:** booked ahead, and shown to them before they book.
- **Scope:** the driving part. Flights and transfers count only as fixed points.
- **Document:** brief on a phone, full in a PDF, with all seven sections.

## Questions to ask at the right moment

- **Before detailed routing:** a real one-way rental quote. The fee can make a whole route unaffordable. Also check the pick-up branch's hours against the flight's arrival.
- **Before fixing a tour time:** the real slot list. Ask the traveller to paste the booking page's available times rather than assuming a schedule.
- **Before offering alternatives:** one question with 2–4 concrete options, each with its effect on time and distance, not a lettered list in chat (unless the question tool is missing).
