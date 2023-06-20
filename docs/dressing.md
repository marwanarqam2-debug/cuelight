# Dressing rooms

Backstage space is finite and contested: one star room, a handful of
principal rooms, ensemble rooms with a fixed number of mirror
stations, quick-change booths in the wings. Rooms belong to a venue
and carry a kind (`star`, `principal`, `ensemble`, `quick_change`,
`wig_makeup`, `wardrobe`), a station count (a star room holds at most
two — it is not an ensemble room), floor, accessibility and shower
flags, and a status. A room with live allocations cannot be retired
from under a company.

```bash
cuelight dressing room-add GRAND star1 "Star Room" star 1 --shower
cuelight dressing room-add GRAND ens1 "Ensemble One" ensemble 12
cuelight dressing allocate GRAND STAR1 HAMLET 2022-09-28 2022-10-31 --exclusive
cuelight dressing allocate GRAND ENS1 HAMLET 2022-09-28 2022-10-31
cuelight dressing occupant-add 1 ADA --billing principal --station 1
cuelight dressing occupant-add 2 CY --station A
cuelight dressing allocation-confirm 1
cuelight dressing key-issue GRAND STAR1 ADA 2022-09-28 2022-10-31 --deposit 25.00
cuelight dressing board 2022-10-15 --venue GRAND
cuelight dressing plan HAMLET
cuelight dressing allocation-release 1 --turnover clean
cuelight dressing turnover-queue --venue GRAND
cuelight dressing keys-overdue 2022-11-05
cuelight dressing venue-report GRAND 2022-10-01 2022-10-31
```

## Allocations and sharing

A room is allocated to a production for a date range, **exclusively**
or **shared**. An exclusive allocation clashes with any overlapping
live allocation of that room, and a new exclusive allocation cannot
barge into shared ones; shared ensemble rooms may host two
productions at once. The same production cannot hold the same room
twice over overlapping dates. Allocations walk
`planned -> confirmed -> released`, or `cancelled` while live.

## Occupants

Occupants are company members: a confirmed casting, or a
signed/active contract overlapping the allocation. Visiting artists
are billed explicitly as `guest`. Nobody dresses in two rooms on
overlapping dates, billing must fit the room kind (ensemble billing
does not go in the star room; crew dress in wardrobe/quick-change),
station labels are unique inside an allocation, and the people in a
shared room across **all** overlapping allocations may not exceed
its stations.

## Turnovers

Between productions a room needs a turnover — `clean`, `inspect`,
`repair` or `reset`. A pending or failed turnover scheduled on or
before an allocation's first day blocks confirming it. Waiving a
turnover requires a written reason. Releasing an allocation can
schedule the clean for the day after the run ends automatically, and
`turnover-queue` lists what is still open.

## Keys

Keys are issued only to current occupants of the room, against a
deposit, one issued key per person per room. Returning a key refunds
the deposit; losing one forfeits it toward re-keying. `keys-overdue`
names holders past their due date with days overdue.

## Reports

`board` is the daily call-board view: every room, its productions,
occupants and free stations. `plan` shows a production's rooms and
occupants, keys out and deposits held, and — the useful part — the
cast and contracted company who still have nowhere to dress.
`venue-report` gives allocated days and utilisation per room over a
period, plus lost-key forfeits.
