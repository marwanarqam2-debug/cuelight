# Power

The `power` command group runs temporary electrical power
distribution for productions and events: the generators, the
distribution boards and cable runs they feed, the circuits and
loads of a power plan, and the inspections, earth/RCD tests,
fuel logs, checks, incidents, maintenance and hires around
them. A plan only runs when the safety chain is complete, and
the gates below are enforced, not merely recorded.

## The house electrical model

Nominal voltages are 230 V single-phase and 400 V three-phase.
A load of `W` watts at power factor `pf` (stored as `pf_x100`,
so 85 means 0.85) draws `I = W / (230 * pf)` amps single-phase
or `I = W / (sqrt(3) * 400 * pf)` amps per line three-phase.
Currents are carried in hundredths of an amp (`amps_x100`),
rounded half up. Apparent power is `VA = W / pf`, so generator
demand is the sum of load VA, never watts: a poor power factor
spends generator capacity exactly as a bigger load does. For
example 1840 W at pf 0.80 draws the same 10.00 A as 2300 W at
unity, and 12000 W three-phase at pf 0.85 draws 20.38 A per
line and 14118 VA.

Generator rating is stored in tenths of a kVA (`kva_x10`, so
1000 is 100.0 kVA). The usable rating is the rating minus the
generator's `reserve_percent` headroom (20% by default): a
100.0 kVA set with 20% reserve may be planned to 80 kVA, and
no approved plan may spend the reserve.

Phase balance is judged per board and per generator from the
per-phase currents (a three-phase load adds its line current
to every phase). Imbalance is `(max - min) / avg` over L1, L2
and L3: over 20% blocks approval, over 10% warns. Load on one
phase only is 300% imbalance, which is the point — spread
single-phase loads across the phases.

Cable runs are copper with resistivity 0.0175 ohm·mm2/m.
Length is stored in tenths of a metre and cross-section in
tenths of a square millimetre (25 is 2.5 mm2). Voltage drop is
`2 * L * I * rho / A` single-phase (out and back) and
`sqrt(3) * L * I * rho / A` three-phase, as a percentage of
nominal voltage: over 5% blocks approval, over 3% warns. For
example 50 m of 2.5 mm2 at 16 A single-phase drops 11.2 V,
4.87% — a warning, close to the limit. Cable current ratings
are the house table by cross-section (1.5 mm2: 16 A, 2.5: 25,
4: 32, 6: 40, 10: 63, 16: 80, 25: 100, 35: 125, 50: 160,
70: 200, 95: 250, 120: 300); only table sizes may be
registered. A circuit current over its cable's rating blocks
approval, as does one over its breaker; over 80% of either
warns.

Earth and RCD tests are judged against house limits: an RCD
must trip at or under 30 mA within 300 ms, and earth
resistance must be at or under 100.00 ohms (stored as
`earth_ohms_x100`). Test records carry no stored verdict:
pass is computed from the numbers.

This is a planning model, not a substitute for measurement —
approval still demands current inspections and earth/RCD
tests on the equipment in use.

## Generators, boards, cables and circuits

`power generator-add CODE NAME KVA_X10 [--fuel-type
diesel|petrol|hvo|gas] [--reserve-percent N]
[--tank-litres-x10 N] [--fuel-litres-x10 N] [--purchase-cost
AMOUNT]` registers a generator active. `generator-show CODE`
reports its usable rating, fuel state, maintenance spend and
latest inspection. `generator-retire CODE` is terminal and is
refused while the set is out on hire or has maintenance in
progress.

`power board-add CODE NAME RATING_AMPS [--generator CODE]`
registers a distribution board with a per-phase amp rating,
fed by the named generator or by mains when no generator is
given (mains boards skip the generator headroom gate; board,
breaker, cable and phase gates still apply). A retired or
maintenance generator takes no new boards.

`power cable-add CODE NAME LENGTH_M_X10 CROSS_SECTION_MM2_X10`
registers a cable run of a house size (250 is 25.0 m, 60 is
6.0 mm2). `power circuit-add CODE BOARD NAME BREAKER_AMPS
[--phase L1|L2|L3|three_phase] [--cable CODE]` adds a circuit
behind a breaker, optionally through a named cable. Boards
and cables retire like generators (`board-retire`,
`cable-retire`).

## Plans and loads

`power plan-add CODE PRODUCTION TITLE PLANNER` opens a plan in
draft. Plans walk `draft -> assessed -> approved`, with
`plan-retire CODE` from any live state. `plan-assess CODE
AS_OF` requires at least one load. `plan-approve CODE AS_OF
[--approver NAME]` enforces the readiness gate below and
refuses an approver who is the planner: the person who sized
the supply does not sign it off. An approved plan is frozen
against new loads, and a failing check, a failing inspection
or earth/RCD test on equipment the plan uses, or a critical
incident drops it back to `assessed` at once.

`power load-add CODE PLAN CIRCUIT DESCRIPTION WATTS
[--pf-x100 N] [--quantity N] [--priority
critical|important|shed_first] [--performance ID]` adds a
load; watts are per unit. A performance-tied load must belong
to the plan's own production. Overloading a breaker is not
refused here — the readiness gate judges the finished plan —
but loading in the gate counts this plan's loads plus every
other approved plan's loads on the same equipment: two
approved plans cannot each spend the same breaker.

## Inspections and earth/RCD tests

`power inspection-add CODE TESTED_ON EXPIRES_ON pass|fail
TESTER [--kind pat|visual|thermal|load_bank] (--generator
CODE | --board CODE | --cable CODE)` records an inspection of
one item. The latest inspection per item governs: missing,
failing or expired blocks approval of any plan using the
item, and expiring within 30 days warns.

`power test-add CODE BOARD rcd|earth TESTED_ON EXPIRES_ON
TESTER [--rcd-trip-ms N --rcd-trip-ma N | --earth-ohms-x100
N]` records a board test. The latest test of each kind
governs, judged against the house limits above. A failing
inspection or test drops every approved plan using the item.

## Fuel

`power fuel-add CODE GENERATOR LOGGED_ON LITRES_X10 [--cost
AMOUNT] [--hours-run-x10 N] [--performance ID]` logs a refuel
(litres and hours in tenths) and raises the tank level; a
refuel that would overfill a known tank is refused. The
consumption rate is litres over the hours run the fuel
replaces. `power fuel-report [--generator CODE]` totals
litres, hours, burn rate (L/h), fuel cost, cost per litre and
cost per performance (performance-attributed fuel cost over
the performances it was attributed to), and flags generators
under 25% of tank; it exits 1 while any generator is low. An
empty tank blocks plan approval; low fuel warns.

## Checks and incidents

`power check-add CODE PLAN KIND pass|fail CHECKED_AT
CHECKED_BY [--performance ID]` records one of the five
pre-show kinds — `pre_show`, `phase_balance`, `rcd_test`,
`earth_test`, `fuel_check`. A check tied to a performance
must belong to the plan's own production, and a failing check
drops an approved plan.

`power incident-add CODE REPORTED_BY low|medium|high|critical
DESCRIPTION [--plan CODE] [--generator CODE] [--board CODE]
[--cable CODE]` reports against a plan and/or equipment (at
least one attachment is required). Incidents walk
`open -> under_review -> resolved` via `incident-review CODE`
and `incident-resolve CODE RESOLUTION [--resolved-by NAME]`;
the resolver must not be the reporter. Open or under-review
incidents on the plan or its equipment block approval;
critical incidents drop every approved plan they touch.

## Maintenance

`power maintenance-add CODE KIND SCHEDULED_ON (--generator
CODE | --board CODE | --cable CODE) [--cost AMOUNT]
[--technician NAME]` schedules `service`, `repair`,
`inspection` or `load_test` work; the cost is an estimate
until completion. `maintenance-start CODE` starts it —
starting a service or repair takes an active item into
`maintenance`, out of the hire pool and blocking plans that
use it. `maintenance-complete CODE COMPLETED_ON [--cost
AMOUNT]` completes at the actual cost (never before the
scheduled date); finishing or cancelling
(`maintenance-cancel CODE`) the last in-progress job returns
the item to `active`. Completed costs accumulate per item
and per kind in exact cents.

## Hires

`power hire-add CODE HIRER STARTS_ON ENDS_ON (--generator
CODE | --board CODE | --cable CODE) [--fee AMOUNT] [--deposit
AMOUNT] [--condition-out good|worn|damaged]` books an active
item out for an inclusive window; overlapping live hires of
one item are refused, sharing a boundary day included.
`hire-out CODE` sends it out (it must still be active),
`hire-return CODE good|worn|damaged` takes it back, and
`hire-cancel CODE` cancels a booking. Returning an item
damaged auto-files a medium incident (`INC-<hire>`) in the
actor's name and sends the item to maintenance.

## Reports

- `power readiness PLAN AS_OF` — the approval gate: blockers
  (unassessed plan, no loads, circuit over breaker, board
  phase over rating, generator demand over usable rating,
  phase imbalance over 20%, circuit over cable rating or over
  5% voltage drop, equipment not active or out on hire,
  missing/failing/expired inspections and earth/RCD tests,
  empty fuel tank, open incidents) and warnings (loading over
  80% of breaker/board/cable, generator over 90% of usable,
  imbalance over 10%, voltage drop over 3%, no cable recorded,
  inspections/tests expiring within 30 days, low fuel, power
  factor under 0.80), with per-circuit amps and voltage drop.
  Exits 1 while blocked.
- `power performance-readiness PLAN PERFORMANCE_ID` — the
  plan approved and still passing the gate on the performance
  date counting only that performance's loads, plus the
  latest check of every kind for that performance passing; a
  missing kind blocks like a failing one. Exits 1 while
  blocked.
- `power load-schedule (--board CODE | --generator CODE)
  [--plan CODE]` — per-circuit amps against breaker,
  per-phase amps, kVA, percent loaded and phase imbalance.
  Without `--plan`, every live plan's loads count.
- `power shed-plan PLAN [--target-kva-x10 N]` — what to shed,
  `shed_first` before `important`, largest first, never
  `critical`, to get under the target (default: the summed
  usable rating of the generators the plan uses), with
  cumulative kVA shed and remaining. Exits 1 when even
  shedding everything sheddable misses the target.
- `power fuel-report` — see Fuel above.
- `power inspection-report AS_OF [--within-days N]` — items
  whose latest inspection is missing, failing or expired, and
  those expiring within the window. Exits 1 while anything is
  overdue.
- `power digest AS_OF` — fleet counts and live value, plan
  counts, maintenance and fuel spend, low-fuel generators,
  open incidents by severity, overdue and expiring
  inspections, hires out and overdue with live fee/deposit
  totals, and plans not ready. Exits 1 when open critical
  incidents, overdue inspections, overdue hire returns,
  low-fuel generators or approved-but-blocked plans need
  attention.
