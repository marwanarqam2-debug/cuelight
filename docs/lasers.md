# Lasers

The `lasers` command group runs laser effects safety and
operation: the projectors, the people certified to run them, the
shows built from cues and exposure zones, and the measurements,
checks, incidents, maintenance and hires around them. A show only
runs when the safety chain is complete, and the gates below are
enforced, not merely recorded.

## The house exposure model

Beam divergence is a house constant of 1.0 mrad with a 3 mm exit
aperture, so the beam diameter at distance `d` metres is `3 + d`
millimetres and irradiance is power over the circular beam area,
in microwatts per square centimetre, rounded half up. Distances
are stored in tenths of a metre to stay integer-exact. House
limits are 2500 uW/cm2 for audience and performer zones (the
2.5 mW/cm2 visible-CW MPE figure) and 10000 uW/cm2 for stage
zones. An exclusion zone has no limit: the beam must never enter
it, and any measured irradiance above zero there fails. A unit's
nominal ocular hazard distance (NOHD) is where its maximum power
falls to the audience limit. This is a planning model, not a
substitute for measurement — approval still demands a passing
measurement per cue.

## Units and certified people

`lasers unit-add CODE NAME 3R|3B|4 WAVELENGTH_NM MAX_POWER_MW
[--no-scan] [--purchase-cost AMOUNT]` registers a unit active.
`unit-show CODE` reports its NOHD, maintenance spend, calibration
state and open incidents. `unit-retire CODE` is terminal and is
refused while the unit is out on hire or has maintenance in
progress.

`lasers operator-add CODE PERSON lso|operator CERTIFIED_ON
EXPIRES_ON` certifies an active person for a window (expiry
strictly after certification; one record per person per role).
`operator-suspend CODE` suspends at once;
`operator-reactivate CODE AS_OF` revives a suspended record still
inside its window, and marks one whose window has closed
`expired` instead — recertification is a new record. An expired
or suspended certification counts for nothing at assessment,
approval or readiness.

## Shows, cues and zones

`lasers show-add CODE PRODUCTION TITLE [--audience-scanning]
[--lso PERSON]` opens a show in draft. Shows walk
`draft -> risk_assessed -> approved`, with `show-retire CODE` from
any live state. `show-lso CODE PERSON [--as-of DATE]` names the
Laser Safety Officer, who must hold an `lso` certification —
operating a desk does not make anybody the safety officer.
`show-assess CODE AS_OF` requires that LSO current on the date,
at least one cue and at least one zone. `show-approve CODE AS_OF
[--approver NAME]` enforces the readiness gate below and refuses
an approver who is the LSO: the person who assessed the risk
does not sign it off. An approved show is frozen against new
cues, zones and LSO changes, and a failing measurement, a
failing check or a critical incident drops it back to
`risk_assessed` at once.

`lasers cue-add SHOW UNIT SEQUENCE DESCRIPTION EFFECT POWER_MW
[--scan-angle-deg N] [--dwell-ms N] [--target-zone ZONE]` adds a
cue (`beam`, `fan`, `tunnel`, `liquid_sky`, `cone`, `other`).
The unit must be active and the power at or under its maximum.
Targeting the audience needs the show's audience-scanning flag,
and a static beam into the audience — dwell above zero, or a
unit that cannot scan — is refused even then. Sequence numbers
are unique and must be contiguous from 1 before approval.

`lasers zone-add CODE SHOW NAME audience|stage|performer|exclusion
MIN_DISTANCE_M_X10` names where people are and the closest the
beam gets, in tenths of a metre (100 is 10.0 m).

## Measurements and checks

`lasers measurement-add CODE SHOW MEASURED_ON MEASURED_BY
IRRADIANCE_UW_CM2 [--cue-sequence N] [--zone CODE]
[--limit-uw-cm2 N] [--instrument NAME]` records exposure. The
limit defaults to the house limit for the zone or cue target; a
stricter instrument limit may be recorded, but readiness still
judges the value against the house limit. The latest measurement
per cue governs: every cue needs a latest passing measurement
before approval, and a failing measurement on an approved show
drops it to `risk_assessed`.

`lasers check-add CODE SHOW KIND pass|fail CHECKED_AT CHECKED_BY
[--performance ID]` records one of the five pre-show kinds —
`pre_show`, `alignment`, `scan_fail_test`, `interlock_test`,
`e_stop_test`. A check tied to a performance must belong to the
show's own production. A failing check drops an approved show.

## Incidents

`lasers incident-add CODE REPORTED_BY low|medium|high|critical
DESCRIPTION [--show CODE] [--unit CODE]` reports against a show,
a unit, or both (at least one is required). Incidents walk
`open -> under_review -> resolved` via `incident-review CODE`
and `incident-resolve CODE RESOLUTION [--resolved-by NAME]`; the
resolver must not be the reporter. Open or under-review
incidents on the show, or on a unit its cues use, block
approval; a critical incident drops every approved show it
touches.

## Maintenance and calibration

`lasers maintenance-add CODE UNIT KIND SCHEDULED_ON [--cost
AMOUNT] [--technician NAME]` schedules `alignment`,
`optics_clean`, `scan_fail_calibration`, `repair` or
`inspection` work; the cost is an estimate until completion.
`maintenance-start CODE` starts it — starting a repair or
alignment takes an active unit into `maintenance`, out of the
cue and hire pools. `maintenance-complete CODE COMPLETED_ON
[--cost AMOUNT]` completes at the actual cost (never before the
scheduled date); finishing or cancelling (`maintenance-cancel
CODE`) the last in-progress job returns the unit to `active`.
Completed costs accumulate per unit and per kind in exact cents.

A unit with no completed scan-fail calibration inside 180 days
is overdue, and overdue calibration blocks approval of any show
using that unit. `lasers calibration-report AS_OF
[--within-days N]` lists overdue units (never-calibrated
included) and those due within the window; it exits 1 when
anything is overdue.

## Hires

`lasers hire-add CODE UNIT HIRER STARTS_ON ENDS_ON [--fee
AMOUNT] [--deposit AMOUNT] [--condition-out good|worn|damaged]`
books an active unit out for an inclusive window; overlapping
live hires of one unit are refused, sharing a boundary day
included. `hire-out CODE` sends it out (it must still be
active), `hire-return CODE good|worn|damaged` takes it back,
and `hire-cancel CODE` cancels a booking. Returning a unit
damaged auto-files a medium incident (`INC-<hire>`) in the
actor's name and sends the unit to maintenance.

## Reports

- `lasers readiness SHOW AS_OF` — the approval gate: blockers
  (unassessed show, no current LSO, no cues or zones, sequence
  gaps, inactive or hired-out cue units, computed audience
  irradiance over the limit at the nearest audience zone,
  missing/failing/over-house-limit latest measurements,
  exclusion-zone measurements, open incidents, overdue
  calibration) and warnings (cues over 80% of unit maximum,
  measurements within 10% of their limit, LSO certification or
  calibration running out inside 30 days), with per-cue computed
  irradiance and per-unit NOHD. Exits 1 while blocked.
- `lasers performance-readiness SHOW PERFORMANCE_ID` — the show
  approved and still passing the gate on the performance date,
  plus the latest check of every kind for that performance
  passing; a missing kind blocks like a failing one. Exits 1
  while blocked.
- `lasers calibration-report AS_OF` — see above.
- `lasers digest AS_OF` — unit and show counts, live fleet
  value, maintenance spend, open incidents by severity, expiring
  and expired certifications, overdue calibrations, hires out
  and overdue with live fee/deposit totals, and shows not ready.
  Exits 1 when open critical incidents, overdue calibrations,
  overdue hire returns or approved-but-blocked shows need
  attention.
