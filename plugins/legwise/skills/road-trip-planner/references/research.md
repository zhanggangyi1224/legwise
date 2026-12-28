# Researching the trip

How to do the steps in SKILL.md, step 2. Record every finding in the plan's `facts` with its source and the date you checked it. The checker can't tell that a fact is missing, so what isn't written down is invisible.

## Distances and times

- **A place it can't find, or finds in the wrong region:** set `query` to the sight, its county or nearest town, and the state or country. The park's name usually makes it fail. If a town's name matches a river or a glacier (Fox Glacier, Hokitika), use a street or a business in the town. If `query` already has that form, try the region instead of the district, the spelling on local maps, or the car park. Then run the script again.
- **The first run takes time:** about one second for each place and each leg, so two minutes or more for a long trip. Give the command enough time, or run it again: it goes on where it stopped.
- **Roads (`via`):** look up each pass, each road without a number (also `unnamed road`) and each minor road on the list for these dates: seasonal closure, roadworks, gravel (rental contracts often forbid it). The router knows nothing about these. To take another road, add a `pass` stop on it. Afterwards record one fact with `"topic": "roads"`: which roads you checked, and what you found. If it is too early for published works, leave the fact unverified and say when to look again. After an edit that takes other roads, check those too and update the fact. A closed road goes in `closed` on its leg.
- **Ferries inside a drive:** check the sailing times, the check-in deadline and whether to book, then record a fact with `"topic": "ferry"`. For a sailing with a fixed time, enter the terminal and the crossing as in "Patterns" in `plan-format.md`.
- **Slow drives:** a `leg_speed` warning means 100 km or more at under 65 km/h. Check the map points once. If they are right and it is a mountain, coast or fjord road, the time is real: tell the traveller to allow for it, and if there are many such drives, lower `rules.min_plausible_kmh`. Otherwise correct `query` and run the script again. On single-track and mountain roads the router can also be too quick, so keep a published or claimed time that is longer.
- **A drive that decides a limit:** the router drives at about 80% of the posted speed, so its times often run 10–25% long on fast highways. When a day misses a driving-time limit by less than about 25%, find a published time for the deciding drive before you cut anything. Put it in the leg's `drive_min` and that page in its `source`: the router then never replaces it. Use the published time even when it is longer. It is for dry roads, so allow more in snow. If only the whole day's drive is published, compare the totals and give the traveller both: don't split it over the legs.
- **Campervan or motorhome:** set `rules.drive_buffer_pct` to about 25. Each night is a named campsite or holiday park, with the time its gate closes in `check_in_until`. Check rules for overnight parking, height limits and unsealed roads. Skip the hotel brands.
- **Electric car:** the checker knows nothing about charging. Set `range_km` to what the car really does between charges at motorway speed, make each charger a `fuel` stop with `refuel` and the charging time as `dwell_min`, and tell the traveller that charger availability isn't checked.

## Visit order

For a day with three or more sights, run `order_stops.py trip.json --day N`. It suggests the order with the least driving, and keeps the start, the end, meals and any stop with `be_by` or `"fixed": true` in place. Set `fixed` on a car pick-up, car return or luggage stop, which it can't tell from a sight. To take the new order, save it with `--write trip_vN.json`, run `route_legs.py` on it and test it against the previous version. Opening hours, a geyser at 10:15 or the sunset can outweigh a few minutes, so the checker's verdict comes before the shorter order.

## Fuel

Get the real range for the vehicle class. If the traveller doesn't know it, assume 500 km for an ordinary petrol car, tell them, and record it as an unverified fact, so that the report lists it. On a remote stretch, give every pump its own `fuel` stop with `refuel` and its opening hours. In a larger town in the daytime, one station's published hours are enough.

## Sights: hours and booking rules

- Look up the hours for the exact day of the visit (weekday, public holiday, season). Record that date in `hours_for`, and weekly closing days in `closed_on`.
- For every headline sight, also search "<sight> booking required <year>": timed entry, booked parking and new fees appear without notice. Prices can differ for residents and non-residents.
- Don't schedule a sight whose hours you couldn't confirm before 09:00 or after 17:00: summit roads, gardens and visitor centres often open at 10:00.

## These exact dates

Search for what is on along the route on the travel dates: events that fill towns, fuel or supply disruptions, roadworks, school and public holidays. If an imported itinerary was written for a season or month, test its claims about weather and season again for the real dates.

## Flights, ferries and rental cars

- Don't invent flight or ferry times. Use the ticket, or a cited schedule marked as an assumption.
- After an international landing, allow 60–90 minutes for immigration, biosecurity and the rental counter before the car moves. After an overnight flight, plan no long drive.
- Look up the rental branch's opening hours for the days of pick-up and return, Sundays and public holidays above all, and put them in `hours` on those stops.
- On the departure airport's stop, set `be_by` to the check-in or the car return deadline, whichever is earlier.
- Sleep within about 90 minutes' drive of the airport the night before a flight. If it is further, change the overnight town unless the traveller agreed to the drive.

## Road risks and backup plans

For every key road, check its official closure page or bulletins for current problems (slips, convoys, roadworks) and seasonal ones (snow, flooding, fire). When one could break the plan:

1. Build the backup route as its own plan file, `trip_vN_B.json`, and check it like the main plan. Add a plan C if the road could close while they are on the trip.
2. Record it in `contingencies`, with the trigger to watch, a `decide_by` date and the file in `plan_file`. The checker then checks that file with every run.
3. Render it as its own short document, so that the traveller has its stops, times and hotels where there is no signal.
4. Advise holding cancellable rooms on the backup route until the `decide_by` date.

## Overnight towns

For every trip, whether or not the traveller wants a brand:

1. For each night that isn't booked, list two or three towns where the day could end, in `overnight_candidates`, in travel order, with a hotel and its price in `cost` where you have one. Run `route_legs.py` to find the coordinates of new places.
2. If they want a brand, look up all its hotels within about 30 km of any reasonable route on the chain's own site: in the start and end cities and in every town between. Add each one, with `brand`. Record a town without one as a fact with its source. Never rule out a brand hotel by guessing.
3. Run `choose_nights.py trip.json`. It needs a daily km or driving limit, keeps booked nights and the order of the sights, and ranks what fits, by brand nights first. With `"brand_rule": "price_first"` in `preferences`, the lowest total cost comes first. Set that also for a traveller with a price limit and no brand wish, once the candidates have prices. Each option shows its total cost, or for how many nights the cost is unknown.
4. It names the towns without a brand candidate: look each one up before you accept the result. It also lists **near misses**, with more brand nights but up to 10% over a limit: offer the best one to the traveller as a choice, and don't pick it for them.
5. Save the choice with `--write`, run `route_legs.py` on it and check it.

Then name every night's lodging: a real place, or two alternatives, from a source you read, with that place's own page as `source`. Never leave a night as "motel or apartment" or "to choose". A brand's search page is no source for another motel.

## Local rules

Check rental restrictions on the route, one-way fees, border and quarantine rules, and what clocks show there.
