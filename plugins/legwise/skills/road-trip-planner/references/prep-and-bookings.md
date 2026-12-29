# Bookings, meals and preparation

Read this once the route holds, or when the traveller pastes a confirmation. These are the parts of a trip that aren't about driving, but they can still go wrong because of the drive.

## 1. Booking tracker with book-by dates

List everything that needs action in the plan's `bookings` block. The checker fails an item that isn't booked by its book-by date, or is already booked for another day or time than the visit. It warns 7 days ahead, and warns on a payment that isn't confirmed. A room can carry its own `book_by` in `stay` instead.

```json
"bookings": [
  {"id": "k_caves", "what": "Cave tour, 2 adults", "place": "caves",
   "date": "2027-03-08", "time": "10:40", "book_by": "2027-02-20", "status": "booked", "ref": "#EXAMPLE1",
   "cost": 96, "currency": "NZD", "paid": true,
   "source": "https://example.com/caves", "cancel": "changes until 24 h before"},
  {"id": "k_tour", "what": "Guided tour 14:20", "place": "tour", "date": "2027-03-11",
   "book_by": "2027-03-01", "status": "pending", "ref": "#EXAMPLE2"},
  {"id": "k_park", "what": "Thermal park entry", "place": "park", "date": "2027-03-09",
   "status": "walk_up", "source": "official site says tickets at the gate"}
]
```

The stop holds the session itself, so that the clock waits for the start. For the 45-minute cave tour:

```json
{"place": "caves", "kind": "visit", "hours": ["10:40", "11:25"], "hours_for": "2027-03-08",
 "dwell_min": 45, "be_by": "10:25", "booking": "required"}
```

`status` is one of `unbooked`, `pending` (ordered, payment not confirmed), `booked`, `walk_up` (sold on the day, with a source saying so) or `cancelled`. Give an item its `place`, so that the checker can compare its date and `time` with the visit. A flight, ferry or hire car on another day only warns. But if a ferry or hire car leaves from a place with a visit or a meal on another day, its date is compared with that visit: give the terminal or desk its own place id, or leave `place` out. Leave it out too where the car needn't match the `time`: its own return, or someone else's bus, landing or earlier flight. A pass for several days needs one item for each day: same `ref`, its own `id`, and `cost` 0 on all but one. When a sight is dropped, have the traveller cancel its ticket first, and then set `cancelled`.

Work out each `book_by` from evidence, not a general rule:

- **Rental car:** the free-cancellation deadline and the price trend. One-way fees decide the route, so quote early.
- **Hotels:** the date free cancellation ends. For non-refundable rates, book only once the route is settled.
- **Fixed-session tours:** how far ahead slots sell out in that season (from the operator, or the booking page showing slots already gone). Also the operator's change and cancel window.
- **Ferries and permits:** the operator's release date and peak-season notes.
- **International driving permit:** normally issued only at home, so count back from the day they leave by the time the issuer takes.
- **Anything sold on site:** mark it `walk_up` and cite the source. If online is cheaper or the queue is long, say so. One tower was A$5 cheaper online, and one thermal park had a long queue at 10am.

For a fixed-time tour, use the real slot list from the booking page, and say whether walk-up tickets exist, with the source. Never book or pay yourself.

### When a confirmation is pasted

- Record the reference (`ref` holds only the code), date and time, room and beds, price and currency, whether it is paid or due on arrival, the cancellation terms, and the check-in and check-out times. A room goes in that night's `stay`, with its first night in `date`. Leave out personal data.
- **A date that can be read two ways** (03/04/2027): look for a weekday, a check-out date or a deadline in the paste that settles it. If nothing does, ask. Until they answer, add an unverified fact such as "Example Lodge is booked for 3 April, not 4 March" (and a line in `report.open_items`, if you write those yourself). In the chat alone, the doubt is lost.
- Point out anything not final, such as a payment marked "Pending", and any time that clashes with the plan. Then rebuild the document.
- **An operator cancels or moves a booking:** set the old item to `cancelled`, so that nobody uses its reference, and add the replacement as an item with its own `id`. For a room, set the stay to `cancelled`, or to `unbooked` with a new `book_by` once they look for another, and take the old `ref` and `date` out. Tell the traveller at once: the checker only warns about a cancelled room until the day before, or until `book_by` passes. It is a new fact, so check the plan without `--baseline`.

## 2. Meals on driving days

- **Long days (5 h or more of driving):** name a real lunch stop on the route for each day, with its hours from a source: a `meal` stop, or `"meal": true` on a stop where they can eat anyway. The checker warns about days without one. Remote stretches can have 200 km or more without food, and places shut early or close on certain weekdays, so check the actual weekday.
- **Breakfast before early starts:** if the hotel breakfast opens after departure time, say so and suggest buying food the night before.
- **Dinner on late arrivals:** check that something near the hotel is still open at arrival time. Small towns close kitchens around 20:00.
- **Food needs** (`preferences.diet`): filter by them, and name the place rather than "find a café".
- Name places only from sources you have read. If you can't verify one, write the town and "buy food here" instead of a made-up name.

## 3. Pre-departure checklist (self-drive)

Tailor this to the trip, dropping lines that don't apply and adding the trip's own:

- **Licence:** full or provisional, whether it's in English, and whether an international permit or translation is needed. Every driver must be named on the rental contract.
- **Side of the road:** if it isn't the one a driver is used to, see "Local rules" in `research.md`.
- **Rental:** the pick-up and return branches' hours on those dates (Sundays, public holidays) or the rule for dropping the keys after hours, the credit card in the driver's name, the excess level and what's excluded (unsealed roads, ferries, between islands). The firm's written agreement to take the car into each other country. The fuel policy and return time.
- **Children:** the seat that local law requires at their age, booked with the car.
- **Entry fees and passes:** resident and non-resident prices for each park, and whether an annual pass is cheaper.
- **Roads:** tolls and vignettes and how to pay them, stickers or number-plate registration for restricted zones, the equipment each country requires in the car, the official road-closure service for the route, seasonal closures, winter tyres and chains. Offline maps downloaded for areas with no signal.
- **Insurance:** whether each traveller's policy covers the whole trip, including different start and end countries, the rental excess and activities like caving. Give a factual comparison only.
- **Money:** places that take cards only, and fuel stations that are pay-at-pump or unattended at night.
- **Phone:** eSIM or roaming plan, and a car charger and mount.
- **Electric car:** the charging networks' apps or cards set up and tested at home, and the right cable.
- **Documents:** booking references in one offline list, without personal ID numbers.
- **Emergency:** the numbers themselves, from an official source: local emergency services, each insurer's emergency line, the rental company's breakdown line and the hotels' desks for late arrivals. These are public, so the privacy rule doesn't keep them out.

## 4. Packing for the route

Pack for what the itinerary actually contains, not a generic list. For example: shoes with grip for caves and wet tracks, a warm layer for caves and alpine passes, sun protection where UV is high, a swimsuit only if a hot pool is on the plan, and motion-sickness tablets if anyone gets carsick on winding roads. A cooler bag and water are useful on remote stretches. Note any rules on where you are going, such as no tripods or backpacks inside some caves, or biosecurity rules on food at borders.
