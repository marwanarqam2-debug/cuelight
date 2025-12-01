# Water effects

The `waterfx` command group runs stage water effects safety and
operation: the tanks and pumps, the people certified to run them,
the plans built from rigs and cues, and the water-quality tests,
chemical dosing, checks, usage, incidents, maintenance and hires
around them. A plan only runs when the safety chain is complete,
and the gates below are enforced, not merely recorded.

## The house water model

Volumes are computed in millilitres, rounded half up: a cue at
`flow` litres per minute for `duration` seconds delivers
`flow * duration * 1000 / 60` millilitres. One litre of water
weighs one kilogram and spread over one square metre is one
millimetre deep, so standing water of `V` litres over `A` square
metres loads the floor at `V / A` kilograms per square metre and
stands `V / A` millimetres deep — the two figures are numerically
equal, and both are reported. Stage areas are stored in tenths of
a square metre and floor limits in tenths of a kilogram per
square metre; loads and depths are reported in hundredths.

A tank keeps a stated reserve: the bottom 5% of capacity is dead
volume no cue may plan to use. Usable capacity is capacity minus
that reserve; water available to a plan is the current level
minus the reserve, never below zero.

The cue timeline is simulated exactly as written. Cues carry a
start offset and a duration; rigs may overlap, so inflow at any
moment is the sum of the flows then running, and the plan's
drainage rate runs against it: over each segment between cue
starts and ends, standing water changes by
`(inflow - drainage) * seconds / 60` litres, never below zero.
The peak of that simulation — not the total volume — is what the
floor must carry. The same sweep per pump gives the peak
simultaneous demand its rigs place on it, which must not exceed
the pump's flow.

Example: rain at 60 L/min for 120 s from 0, a curtain at 40 L/min
for 180 s from 60 s, and rain at 30 L/min for 60 s from 300 s
deliver 120 + 120 + 30 = 270 litres. Against 20 L/min drainage
the standing water runs 40, 120, 160 (peak at 240 s), 140, then
150 litres; over an 80.0 m2 stage the peak loads the floor at
2.00 kg/m2 and stands 2.00 mm deep, and the pump sees a peak
simultaneous demand of 100 L/min while the first two cues overlap.

Stored-water rules (house figures): keep stored water below
20.0 C or above 60.0 C; 20.0–60.0 C inclusive is the legionella
danger band and blocks readiness. A quality test at or over
1000 cfu/L fails and blocks; at or over 100 cfu/L it warns. The
latest test per tank governs and must be unexpired (30 days from
testing unless a different validity is recorded). Chemical dosing
concentration assumes the dose weighs 1 g per millilitre, so
`ppm = dose_ml * 1000 / tank_litres`; stated target bands are
chlorine 1.00–3.00 ppm, bromine 2.00–4.00, biocide 10.00–50.00
and algaecide 5.00–20.00 (`ph_adjuster` and `other` have no house
band), and a latest dose outside its band warns. For example,
4 ml of chlorine in a 2000-litre tank is exactly 2.00 ppm.

## Tanks, pumps and certified people

`waterfx tank-add CODE NAME CAPACITY_LITRES [--level-litres N]
[--purchase-cost AMOUNT]` registers a tank active.
`tank-fill CODE LITRES` and `tank-drain CODE LITRES` move the
level, refusing overflow past capacity and draining below zero;
a maintenance tank may be drained but not filled.
`tank-show CODE` reports reserve, usable capacity, availability,
maintenance and dosing spend, the latest quality test and open
incidents. `tank-retire CODE` is terminal and is refused while
the tank is out on hire or has maintenance in progress.

`waterfx pump-add CODE NAME TANK FLOW_L_MIN PRESSURE_BAR_X10
[--purchase-cost AMOUNT]` registers a pump plumbed to one tank,
its pressure in tenths of a bar (35 is 3.5 bar). `pump-show
CODE` and `pump-retire CODE` mirror the tank commands.

`waterfx operator-add CODE PERSON operator|responsible_person
CERTIFIED_ON EXPIRES_ON` certifies an active person for a window
(expiry strictly after certification; one record per person per
role). `operator-suspend CODE` suspends at once;
`operator-reactivate CODE AS_OF` revives a suspended record still
inside its window, and marks one whose window has closed
`expired` instead — recertification is a new record. An expired
or suspended certification counts for nothing at assessment,
approval or readiness.

## Plans, rigs and cues

`waterfx plan-add CODE PRODUCTION TITLE [--stage-area-m2-x10 N]
[--floor-limit-kg-m2-x10 N] [--drainage-l-min N]
[--refill-cost-cents-per-litre N] [--operator PERSON]` opens a
plan in draft. Plans walk `draft -> risk_assessed -> approved`,
with `plan-retire CODE` from any live state. `plan-operator CODE
PERSON [--as-of DATE]` names the certified operator, who must
hold an `operator` certification. `plan-assess CODE AS_OF`
requires that operator current on the date, at least one rig and
at least one cue. `plan-approve CODE AS_OF [--approver NAME]`
enforces the readiness gate below and refuses an approver who is
the named operator: the person who runs the water does not sign
it off. An approved plan is frozen against new rigs, cues and
operator swaps, and a failing check, a failing quality test or a
critical incident drops it back to `risk_assessed` at once.
`plan-show CODE` reports rigs, cues, total volume, peak standing
water, floor load, depth and usage so far.

`waterfx rig-add CODE PLAN NAME KIND PUMP TANK MAX_FLOW_L_MIN
[--purchase-cost AMOUNT]` adds a rig (`rain`, `water_curtain`,
`fountain`, `waterfall`, `mist`). Tank and pump must be active,
the pump must be plumbed to the rig's tank, and the rig maximum
may not exceed the pump's flow. `rig-show CODE` and
`rig-retire CODE` mirror the other assets.

`waterfx cue-add PLAN RIG SEQUENCE DESCRIPTION FLOW_L_MIN
DURATION_SECONDS [--start-offset-seconds N]` adds a cue at or
under the rig maximum. Sequence numbers are unique and must be
contiguous from 1 before approval; start offsets may not go
backwards as the sequence advances, and one rig cannot run two
cues at once — overlapping cues belong on different rigs, where
the pump gate judges their combined demand.

## Water quality, dosing and checks

`waterfx quality-add CODE TANK TESTED_ON TESTED_BY CFU_PER_LITRE
TEMPERATURE_C_X10 [--valid-days N] [--lab NAME]` records a
legionella / water-quality test, temperature in tenths of a
degree (185 is 18.5 C). The latest test per tank governs
readiness; a failing test — cfu at or over 1000/L, or stored
water in the danger band — drops every approved plan drawing on
the tank. `waterfx quality-report AS_OF [--within-days N]` lists
tanks whose latest test is missing, expired or failing, and
those expiring within the window; it exits 1 when any tank needs
attention.

`waterfx dosing-add CODE TANK CHEMICAL DOSE_ML DOSED_ON DOSED_BY
[--cost AMOUNT]` logs a chemical dose (`chlorine`, `bromine`,
`biocide`, `algaecide`, `ph_adjuster`, `other`) against the
tank's current level, which is snapshotted so the computed
concentration stays true after later fills and drains. Dosing an
empty tank is refused.

`waterfx check-add CODE PLAN KIND pass|fail CHECKED_AT
CHECKED_BY [--performance ID]` records one of the six pre-show
kinds — `floor_protection`, `drainage_clear`, `pump_test`,
`e_stop`, `slip_test`, `hose_inspection`. A check tied to a
performance must belong to the plan's own production. A failing
check drops an approved plan.

## Usage

`waterfx usage-add CODE PLAN PERFORMANCE_ID TANK LITRES_USED
RECORDED_ON` records actual water used at one performance. Only
an approved plan runs water, the performance must belong to the
plan's production, and the tank must be one the plan's rigs draw
on. The litres come out of the tank level at once — using more
than the tank holds is refused — and the refill cost is litres
times the plan's stated rate, in exact cents; one record per
plan, performance and tank. Refill the tank afterwards with
`tank-fill`. `waterfx usage-report [--plan CODE]
[--production CODE]` totals litres and refill cost per
performance, plan and production.

## Incidents

`waterfx incident-add CODE REPORTED_BY low|medium|high|critical
DESCRIPTION [--plan CODE] [--asset-kind tank|pump|rig --asset
CODE]` reports against a plan, an asset, or both (at least one
is required). Incidents walk `open -> under_review -> resolved`
via `incident-review CODE` and `incident-resolve CODE RESOLUTION
[--resolved-by NAME]`; the resolver must not be the reporter.
Open or under-review incidents on the plan, or on assets its
rigs use, block approval; a critical incident drops every
approved plan it touches.

## Maintenance and hires

`waterfx maintenance-add CODE tank|pump|rig ASSET KIND
SCHEDULED_ON [--cost AMOUNT] [--technician NAME]` schedules
`repair`, `inspection`, `cleaning`, `descale`, `pump_service`,
`filter_change` or `seal_replacement` work; the cost is an
estimate until completion. `maintenance-start CODE` starts it —
starting a repair, descale, pump service or seal replacement
takes an active asset into `maintenance`, out of the rig and
hire pools. `maintenance-complete CODE COMPLETED_ON [--cost
AMOUNT]` completes at the actual cost (never before the
scheduled date); finishing or cancelling (`maintenance-cancel
CODE`) the last in-progress job returns the asset to `active`.
Completed costs accumulate per asset and per kind in exact
cents.

`waterfx hire-add CODE tank|pump|rig ASSET HIRER STARTS_ON
ENDS_ON [--fee AMOUNT] [--deposit AMOUNT] [--condition-out
good|worn|damaged]` books an active asset out for an inclusive
window; overlapping live hires of one asset are refused, sharing
a boundary day included. `hire-out CODE` sends it out (it must
still be active), `hire-return CODE good|worn|damaged` takes it
back, and `hire-cancel CODE` cancels a booking. Returning an
asset damaged auto-files a medium incident (`INC-<hire>`) in the
actor's name and sends the asset to maintenance.

## Reports

- `waterfx readiness PLAN AS_OF` — the approval gate: blockers
  (unassessed plan, no current certified operator, no rigs or
  cues, sequence gaps, inactive or hired-out rigs/pumps/tanks,
  peak simultaneous demand over a pump's flow, cumulative cue
  volume over usable capacity or over the water available above
  the reserve, peak standing water over the floor limit, missing,
  expired or failing quality tests, danger-band temperature,
  open incidents) and warnings (demand over 80% of the water
  available, floor load or pump demand over 80% of its limit,
  cues over 80% of rig maximum, cfu or temperature nearing their
  bands, a latest dose outside its band, low tank level,
  certification or quality tests running out), with per-cue
  volumes, per-tank demand and per-pump peak demand. Exits 1
  while blocked.
- `waterfx performance-readiness PLAN PERFORMANCE_ID` — the plan
  approved and still passing the gate on the performance date,
  plus the latest check of every kind for that performance
  passing; a missing kind blocks like a failing one. Exits 1
  while blocked.
- `waterfx quality-report AS_OF` — see above.
- `waterfx usage-report` — see above.
- `waterfx digest AS_OF` — asset and plan counts, live fleet
  value, maintenance and chemical spend, usage litres and refill
  cost, open incidents by severity, expiring and expired
  certifications, water-quality attention, hires out and overdue
  with live fee/deposit totals, and plans not ready. Exits 1
  when open critical incidents, water-quality attention, overdue
  hire returns or approved-but-blocked plans need attention.
