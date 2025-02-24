# Venue car-park operations

The `parking` command group runs the venue's car parks: bay capacity
by type, permits, parking sessions priced from a tariff, enforcement
notices with appeals, and EV charging with idle fees. It is distinct
from front-of-house staffing and venue hire: here the unit is the
vehicle stay. Money is integer USD cents throughout.

## Car parks and tariffs

`parking lot-add CODE VENUE NAME HOURLY [--standard N] [--accessible
N] [--ev N] [--coach N] [--staff N] [--daily-cap AMOUNT]
[--event-flat AMOUNT] [--grace-minutes N] [--max-stay-minutes N]
[--ev-price AMOUNT] [--idle-fee-per-minute AMOUNT]` registers a car
park. Capacity is split by bay type; EV bays need a per-kWh price.
`lot-capacity CODE BAY_TYPE N` resizes one bay type, never below the
cars already in it, and `lot-status` closes a car park only once it
is empty.

## Permits

`permit-add CODE LOT PLATE HOLDER staff|artist|visitor|accessible
FROM UNTIL [--discount-percent P] [--price AMOUNT]` issues a permit
for at most a year. One live permit per plate across every car park;
a revoked plate may be issued again. Discounts default to 100% for
staff, artist and accessible permits and 50% for visitor permits.
Entitled bays follow the kind: accessible permits open accessible
bays, staff and artist permits open staff bays, and every kind may
use standard and EV bays. `permit-status` suspends, reinstates or
revokes (with a reason); `permit-renew` extends validity within a
year of the start.

## Sessions and charges

`parking enter CODE LOT PLATE DATETIME [--bay-type standard|
accessible|ev|coach|staff] [--permit CODE] [--event]` opens a
session. The bay type must have a free bay, accessible and staff
bays need an entitled permit covering the entry date, and one plate
may be inside a car park only once. A covering permit is found by
plate when not named, and its discount snapshots onto the session.

`parking exit CODE DATETIME` closes the session and prices the stay:
free inside the grace period, otherwise hourly rounded up to the
next hour and capped per 24-hour block by the daily cap. With
`--event`, the event flat rate replaces the hourly charge for the
first twelve hours, with capped hourly charges beyond. The permit
discount applies last. Stays beyond the maximum stay are flagged as
overstays. `session-pay` takes exactly the charge due,
`session-waive` waives it with a reason, and `session-void` frees a
bay entered in error. `session-show CODE --as-of DATETIME` prices an
open stay so far.

## EV charging

`ev-start CODE SESSION DATETIME` starts charging on an open EV-bay
session, one live charge at a time. `ev-complete CODE KWH DATETIME`
records the energy delivered, priced per kWh and rounded half up.
`ev-finish CODE DATETIME` unplugs: idle fees accrue per minute once
charging has completed and the idle grace has passed. A car cannot
leave while a charge is unfinished.

## Enforcement

`notice-issue CODE LOT PLATE overstay|no_permit|accessible_misuse|
unpaid DATETIME [--session CODE] [--fine AMOUNT]` issues a notice on
the fixed fine scale ($50 overstay, $70 no permit, $150 accessible
misuse, $60 unpaid). An overstay notice tied to a session must be
earned — the session closed as an overstay or is still open past the
maximum stay — and one live notice covers each session and kind.
Payment within fourteen days halves the fine; appeals land within
twenty-eight days (`notice-appeal`, then `notice-decide upheld|
cancelled`, which removes the early discount when upheld). A notice
still unpaid after its deadline escalates with
`notice-escalate`, doubling the fine. `notice-pay` takes exactly the
amount due on the payment date; `notice-cancel` cancels with a
reason.

## Reports

- `parking occupancy LOT` — capacity, cars inside, free bays and
  occupancy rate by bay type.
- `parking revenue FROM TO [--lot CODE]` — session charges by tariff
  kind and permit kind, discounts given, unpaid sessions, notices
  paid, EV energy and idle fees, permit sales, and the total.
- `parking enforcement AS_OF` — notices by status, money
  outstanding, appeals past their deadline (exit 1 while any), and
  fines paid.
- `parking digest DATETIME` — open sessions, overstays right now,
  live notices, revenue today, and items needing attention (exit 1
  while any).

Parking tables are included in export/import (schema 72).
