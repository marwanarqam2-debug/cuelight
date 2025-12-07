# Performer flying and wire work

The `flying` command group runs performer flying and wire-work
safety: the tracks, winches and drums, the harnesses and
load-path hardware, the people certified to operate and rig
them, the plots built from performers and cues, and the
sign-offs, checks, flights, incidents, maintenance and hires
around them. A plot only flies when the safety chain is
complete, and the gates below are enforced, not merely recorded.

## The house dynamic-load model

Masses and ratings are stored in tenths of a kilogram
(`*_kg_x10`), speeds in hundredths of a metre per second,
distances and heights in tenths of a metre, and ramp times in
tenths of a second, so every figure stays integer-exact.

A cue accelerates its performer from rest to its stated peak
speed over its stated ramp time, so the peak acceleration is
`a = peak_speed / ramp_time` and the line tension while
accelerating (or decelerating at the same rate) is the static
weight scaled by `1 + a / g` with `g = 9.81 m/s^2`. The
**dynamic load** is therefore:

```
dynamic_kg = flying_mass_kg * (1 + peak_speed / (ramp_time * 9.81))
```

where the flying mass is the performer's recorded weight plus
the costume and props allowance. For example an 80.0 kg flying
mass (a 75.0 kg performer in 5.0 kg of costume) reaching
2.00 m/s over a 1.0 s ramp loads the line at
80.0 × (1 + 2.00 / 9.81) = 96.3 kg, a dynamic factor of 1.2039.

Every rating in the load path — the system, the harness, and
each piece of hardware rigged into the cue — is a minimum
breaking strength. The plot states a safety factor (5.0 unless
stated otherwise); the gate is:

```
dynamic_load × safety_factor ≤ weakest rating in the load path
```

so the same cue at safety factor 5.0 needs every component
rated at 481.5 kg or better. Against a 600.0 kg harness that is
80.25% utilised — a warning, not a blocker — and the allowable
dynamic load of that weakest link is 120.0 kg. Rig a 400.0 kg
connector into the path and it becomes the weakest link at
120.38% utilised, which blocks approval outright.

A cue must also be kinematically honest: its average speed
(travel over duration) may not exceed its stated peak speed,
its peak speed may not exceed the system's maximum, its travel
may not exceed a track system's length, and its height may not
exceed the plot's stated ceiling. Two cues for one performer,
or on one system, may not overlap in the cue timeline, and cue
start offsets do not go backwards as the sequence advances.
Sequences must be contiguous from 1 before approval.

Hardware life (house figures): a harness or other component
retires at whichever comes first of its stated maximum age from
manufacture and its stated maximum flight cycles; at or past
either limit it counts for nothing, and past 80% of either it
warns. Its inspection must be unexpired. A performer fit check
is current for 90 days. Recorded flights add cycles to every
harness and component in the load paths flown, and a flight
that would push a component past its cycle limit is refused
before it is recorded.

## Systems, hardware and certified people

`flying system-add CODE NAME KIND RATED_KG_X10 MAX_SPEED_X100
INSPECTION_DUE_ON [--track-length-m-x10 N] [--drum-diameter-mm
N] [--purchase-cost AMOUNT]` registers a `track`,
`manual_winch`, `motorised_winch` or `drum` active. A track
states its length; a drum states its drum diameter.
`system-show CODE` reports the allowable dynamic load at safety
factor 5.0, cue usage, maintenance spend and open incidents.
`system-retire CODE` is terminal and is refused while the
system is out on hire or has maintenance in progress.

`flying hardware-add CODE SERIAL KIND RATED_KG_X10
MANUFACTURED_ON INSPECTION_EXPIRES_ON [--max-age-years N]
[--max-cycles N] [--cycles-used N] [--size-label SIZE]
[--purchase-cost AMOUNT]` registers a `harness`, `carrier`,
`shackle`, `swivel`, `wire_rope`, `pulley` or `connector`. The
serial is unique across the fleet, and a harness states its
size label. `hardware-show CODE [--as-of DATE]` reports the
computed retirement date, age and cycle life, and life state
(`current`, `near_limit`, `inspection_expired`,
`retired_by_age`, `retired_by_cycles`). `hardware-release CODE
AS_OF` returns quarantined hardware to active only when every
incident against it is resolved, its inspection is current,
and it is inside both its age and cycle life.

`flying operator-add CODE PERSON operator|rigger CERTIFIED_ON
EXPIRES_ON` certifies an active person for a window (expiry
strictly after certification; one record per person per role).
`operator-suspend CODE` suspends at once; `operator-reactivate
CODE AS_OF` revives a suspended certification still inside its
window, and marks an out-of-window one `expired` instead —
recertification is a new record, not a status flip.

## Plots, performers and cues

`flying plot-add CODE PRODUCTION TITLE [--safety-factor-x10 N]
[--ceiling-height-m-x10 N] [--operator PERSON] [--rigger
PERSON]` opens a plot in draft. `flying plot-crew CODE
operator|rigger PERSON [--as-of DATE]` names the certified
operator or rigger; the two must be different people, and each
must hold the certification for the role they fill.

`flying performer-add PLOT PERSON HARNESS WEIGHT_KG_X10
FIT_CHECKED_ON FIT_CHECKED_BY [--costume-allowance-kg-x10 N]
[--fit-result pass|fail]` casts a performer at a recorded
weight on one harness. One harness flies one performer per
plot. `flying fit-check PLOT PERSON DATE RESULT CHECKED_BY
[--weight-kg-x10 N]` records a recheck (and a reweigh); the
newest check governs, a failed recheck on an approved plot
drops its approval, and a check older than 90 days is stale.
`flying performer-withdraw PLOT PERSON` withdraws a performer
who flies no cues and frees their harness.

`flying cue-add PLOT PERSON SYSTEM SEQUENCE DESCRIPTION
TRAVEL_M_X10 HEIGHT_M_X10 PEAK_SPEED_X100 DURATION_SECONDS
[--ramp-seconds-x10 N] [--start-offset-seconds N]` adds a
flight cue under the kinematic rules above. `flying cue-rig
PLOT SEQUENCE HARDWARE [--role primary|backup]` rigs a
component into the cue's load path; the performer's own
harness is already in the path and cannot be rigged twice.
`flying cues --plot PLOT` and `flying load-report [--plot
PLOT]` show every cue's dynamic load, required rating, weakest
link, allowable load and utilisation; the load report exits 1
when any cue is overloaded.

## Sign-offs, assessment and approval

`flying signoff-add CODE PLOT PERSON ground|low|full pass|fail
HEIGHT_M_X10 SIGNED_ON SIGNED_BY` records the rehearsal
progression. Stages are earned in order — `ground` at height
0, then `low` above 0 and at or under 2.0 m, then `full` above
2.0 m — each requiring a current pass at the previous stage.
The signer holds a current operator or rigger certification on
the signing date and is not the performer. The latest sign-off
at each stage governs, so a later failure revokes the
progression and drops any approval.

`flying plot-assess CODE AS_OF` moves a draft plot to
risk-assessed: the operator and rigger must be certified and
current on that date, and the plot must have at least one
performer and one cue. `flying readiness PLOT AS_OF` is the
approval gate, with blockers and warnings (below), exiting 1
when blocked. `flying plot-approve CODE AS_OF [--approver
NAME]` approves a risk-assessed plot only through that gate,
and the approver must not be the named operator — the person
who flies the performer does not sign it off. An approved plot
is frozen: no new performers, cues, load-path hardware or crew
swaps. A failing check, a failed fit check or sign-off, or any
incident touching the plot, its systems or its hardware drops
it back to risk-assessed at once. `flying plot-retire CODE`
retires from any live state.

Readiness blockers: the plot retired or still in draft, no
current certified operator or rigger (or one person in both
roles), no performers or cues, cue sequences not contiguous
from 1, a cued performer withdrawn, inactive, without a
current passing fit check, or without a full-height sign-off,
a harness or rigged component not active, inspection-expired
or at the end of its age or cycle life, a system not active or
past its inspection date, an asset out on hire that day, a cue
whose dynamic load times the safety factor exceeds the weakest
rating in its load path, and open incidents on the plot or its
assets. Warnings never block: utilisation over 80% of the
weakest rating, peak speed over 80% of a system maximum,
average speed over 80% of peak, hardware past 80% of its age
or cycle life, and fit checks, certifications or inspections
running out inside their warning windows.

## Checks, flights and incidents

`flying check-add CODE PLOT KIND pass|fail CHECKED_AT
CHECKED_BY [--performance ID]` records one of the six pre-show
kinds — `harness_check`, `track_clear`, `winch_test`, `e_stop`,
`comms`, `rescue_plan`. `flying performance-readiness PLOT
PERFORMANCE_ID` requires the plot approved, still passing the
readiness gate on the performance date, and the latest check
of every kind for that performance passing; a missing kind
blocks exactly like a failing one.

`flying flights-add CODE PLOT PERFORMANCE_ID RECORDED_ON
[--flights-count N] [--operator-fee AMOUNT]` records flown
cues at one performance of an approved plot. Every cue is
flown the stated number of times: cycles accumulate on each
harness and rigged component (a harness counts once per cue
its performer flies), a recording that would push any
component past its cycle limit is refused whole, and the
operator fee is exact cents. `flying flight-report
[--production CODE]` totals flights and fees per plot and
production.

`flying incident-add CODE REPORTED_BY SEVERITY DESCRIPTION
[--plot PLOT] [--asset-kind system|hardware --asset CODE]`
files an incident. Any incident drops every approved plot it
touches, whatever the severity, and named hardware is
quarantined at once. `incident-review CODE` moves it under
review; `incident-resolve CODE RESOLUTION [--resolved-by
NAME]` resolves it, and the resolver is not the reporter.
Resolution alone does not release quarantined hardware — that
is the separate `hardware-release` gate.

## Maintenance, hires and reports

`flying maintenance-add CODE system|hardware ASSET KIND
SCHEDULED_ON` schedules `inspection`, `repair`,
`wire_replacement`, `harness_service`, `winch_service` or
`track_service`. Starting repair-class work takes an active
asset into maintenance (and drops approvals that use it);
finishing or cancelling the last in-progress job returns it to
active — unless it is quarantined, which maintenance alone
never clears. `maintenance-complete CODE COMPLETED_ON [--cost
AMOUNT] [--next-inspection-on DATE]` records the exact cost;
an inspection may state the next inspection date, which
becomes the system's due date or the component's expiry.
Completed costs accumulate per asset and per kind; estimates
and cancelled work never count as spend.

`flying hire-add CODE system|hardware ASSET HIRER STARTS_ON
ENDS_ON [--fee AMOUNT] [--deposit AMOUNT]` books an asset out.
Overlapping live hires of one asset are refused, as are hires
of non-active assets. Sending a hire out drops approvals that
use the asset. Returning it damaged auto-files a medium
incident in the actor's name: hardware is quarantined, a
system goes to maintenance. Fees and deposits total in exact
cents; assets out past their return date surface in the
digest.

`flying inspection-report AS_OF [--within-days N]` lists
system and hardware inspections overdue or due inside the
window, exiting 1 when any are overdue. `flying harness-life
AS_OF` lists every harness by age and cycle life, worst first,
exiting 1 when any is at the end of its life or inspection.
`flying digest AS_OF` reports fleet counts and value,
quarantined value, plot counts, maintenance spend, flights and
operator fees, open incidents by severity, expiring and
expired certifications, inspection and harness attention,
overloaded cues, hires out and overdue with live fees and
deposits, and plots not ready — exiting 1 when attention is
needed: open critical incidents, overdue inspections,
harnesses at the end of their life, overdue hire returns, or
approved plots that no longer pass their gate.

All mutating commands require `--actor`, run in one
transaction with an audit row, and support `--json`. Exit
codes are 0 answered, 1 negative answer (not found, conflict,
illegal state, a gate with blockers, a report needing
attention), 2 unusable input.
