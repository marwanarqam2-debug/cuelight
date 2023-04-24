# Company travel, lodging and per-diems

Moving people, where `tour` moves freight.

A **trip** belongs to one production and walks
`draft -> confirmed -> completed` (or `cancelled`). Confirming needs
at least one leg or lodging block; completing is refused while any
passenger is still only `booked` — check them in or mark no-show.

**Travel legs** (rail, coach, flight, ferry, minibus) have a seat
capacity and a per-passenger fare. A person cannot be on two
overlapping legs. Manifest fare totals are exact integer cents.

**Lodging blocks** hold rooms with a capacity and nightly rate.
Assignments respect capacity per night, nobody sleeps in two rooms
on the same night, and each night's room cost splits between its
occupants to the cent (remainder to the first occupants by code).

**Per-diems** accrue from actual presence across legs and rooms:
arrival and departure days at half rate, full days between.
Payments can never exceed accrual.

```bash
cuelight --actor "Sam Stage" travel trip HAMLET TOUR-1 "Bristol week" \
  2022-11-02 2022-11-06 --per-diem 40.00
cuelight --actor "Sam Stage" travel leg HAMLET TOUR-1 OUT rail London Bristol \
  2022-11-02T09:00 2022-11-02T11:00 --capacity 20 --fare 55.00
cuelight --actor "Sam Stage" travel passenger HAMLET TOUR-1 OUT ACTOR1 --seat 4A
cuelight travel manifest HAMLET TOUR-1 OUT
cuelight --actor "Sam Stage" travel lodging HAMLET TOUR-1 HOTEL "Grand Hotel" \
  2022-11-02 2022-11-05
cuelight --actor "Sam Stage" travel room HAMLET TOUR-1 HOTEL 101 2 100.01
cuelight --actor "Sam Stage" travel assign HAMLET TOUR-1 HOTEL 101 ACTOR1
cuelight travel rooming HAMLET TOUR-1 HOTEL
cuelight --actor "Sam Stage" travel per-diem HAMLET TOUR-1 ACTOR1 10.00 \
  --paid-on 2022-11-03
cuelight travel report HAMLET TOUR-1
```
