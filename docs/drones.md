# Drones

The `drones` command group runs drone and aerial light-show
operations: the aircraft, the pilots licensed to fly them, the
shows built from sorties inside geofence zones, and the batteries,
weather, checks, incidents, maintenance and hires around them. A
show only flies when the safety chain is complete, and the gates
below are enforced, not merely recorded.

## The house model

Aircraft and licence classes rank `micro < light < medium <
heavy`. A class also bounds maximum takeoff weight: micro at most
249 g, light 250–4000 g, medium 4001–25000 g, heavy over 25000 g.
The pilot in command (PIC) must hold a current licence whose rank
is at least the heaviest aircraft class in the show — a light
licence does not cover a medium aircraft.

Battery consumption is a planning estimate, not telemetry. Base
drain is micro 1.5, light 2.0, medium 2.5 and heavy 3.0 percent
per minute; flying above three quarters of the aircraft's maximum
speed adds 0.5 percent per minute. Estimates round up to a whole
percent. A sortie may only be planned, and a show only approved,
when every battery still lands with 20% in hand after the
cumulative planned drain of all its sorties in that show. No
battery flies below 50% charge or 70% health, or at or beyond 500
cycles; crossing the health floor or cycle ceiling retires the
pack.

House weather minima are per aircraft class: sustained wind at
most micro 20, light 30, medium 40, heavy 50 km/h, gusts at most
15 km/h above the wind limit, and visibility at least 1000 m
(1500 m for heavy). The latest weather record governs, judged
against every class the show flies.

## Aircraft, pilots and batteries

`drones unit-add CODE NAME SERIAL micro|light|medium|heavy
MTOW_G MAX_SPEED_KMH MAX_ALTITUDE_M [--purchase-cost AMOUNT]`
registers an aircraft active; code and serial are unique and the
class must match the weight band. `unit-show CODE` reports flight
time, maintenance spend, inspection state and open incidents.
`unit-retire CODE` is terminal and is refused while the unit is
out on hire or has maintenance in progress.

`drones pilot-add CODE PERSON CLASS CERTIFIED_ON EXPIRES_ON
[--licence-number TEXT]` licences an active person for a window
(expiry strictly after certification; one record per person).
`pilot-suspend CODE` suspends at once; `pilot-reactivate CODE
AS_OF` revives a suspended licence still inside its window, and
marks one whose window has closed `expired` instead — relicensing
is a new record. A suspended or expired licence counts for
nothing at assessment, approval or readiness.

`drones battery-add CODE SERIAL [--cycles N] [--health-pct N]
[--charge-pct N] [--purchase-cost AMOUNT]` registers a pack; one
already past its health floor or cycle ceiling registers
`retired`. `battery-charge CODE CHARGE_PCT` charges a pack and
returns it to service — it is also how a quarantined pack
(`battery-quarantine CODE`) comes back. `battery-retire CODE` is
terminal.

## Shows, zones and sorties

`drones show-add CODE PRODUCTION TITLE [--pic PERSON]` opens a
show in draft. Shows walk `draft -> risk_assessed -> approved ->
flown`, with `show-retire CODE` from any live state (a flown show
is history and cannot be retired). `show-pic CODE PERSON
[--as-of DATE]` names the pilot in command, who must hold a
licence covering every aircraft class already in the show.
`show-assess CODE AS_OF` requires that PIC current on the date, at
least one sortie and at least one zone. `show-approve CODE AS_OF
[--approver NAME]` enforces the readiness gate below and refuses
an approver who is the PIC: the person who will fly the show does
not sign it off. An approved show is frozen against new sorties,
zones and PIC changes, and a failing check or a critical incident
drops it back to `risk_assessed` at once.

`drones zone-add CODE SHOW NAME audience|performer|stage|exclusion
MAX_ALTITUDE_M [--min-audience-distance-m N]` names a geofence.
House minimum audience distances are audience 30 m, performer
15 m, stage 5 m; an exclusion zone caps altitude at 0 and takes
no sorties at all.

`drones sortie-add SHOW UNIT BATTERY ZONE SEQUENCE DESCRIPTION
EFFECT ALTITUDE_M SPEED_KMH DURATION_MINUTES AUDIENCE_DISTANCE_M`
adds a sortie (`formation`, `light_painting`, `reveal`, `chase`,
`finale`, `other`). Every gate is checked at planning time: the
unit active, the zone in this show and not an exclusion zone,
altitude at or under the lower of the aircraft and zone caps,
speed at or under the aircraft maximum, audience distance at or
beyond the zone minimum, the PIC licensed for the class, and the
battery flyable with reserve to spare. Sequence numbers are
unique and must be contiguous from 1 before approval.
`sortie-cancel SHOW SEQUENCE` cancels a planned sortie; the gap
it leaves blocks approval, so cancelling the last sortie is the
clean way to shorten a show.

## Weather and checks

`drones weather-add CODE SHOW RECORDED_AT RECORDED_BY WIND_KMH
GUST_KMH VISIBILITY_M [--performance ID] [--temperature-c N]`
records the sky; a gust below the sustained wind is refused as a
transcription error. The latest record governs readiness: bad
weather does not itself drop an approval, but the gate refuses to
call the show ready while it stands.

`drones check-add CODE SHOW KIND pass|fail CHECKED_AT CHECKED_BY
[--performance ID]` records one of the six pre-flight kinds —
`airframe`, `battery`, `gps`, `geofence`, `comms`, `failsafe`. A
check tied to a performance must belong to the show's own
production. A failing check drops an approved show.

## Flying the show

`drones sortie-complete SHOW SEQUENCE FLOWN_ON
[--actual-minutes N] [--battery-drain-pct N]` logs one sortie of
an approved show as flown. Actual minutes default to the planned
duration and the drain to the house estimate; recorded telemetry
may replace either, but a drain larger than the charge in hand
cannot be logged. The cascade adds the minutes to the aircraft
and the PIC, drains the battery and logs one cycle (retiring the
pack if it crosses its floors), and walks the show to `flown`
when no planned sortie remains. `drones show-flown CODE FLOWN_ON`
completes every remaining planned sortie at its planned duration
and estimated drain in one transaction, refusing up front if any
battery cannot cover its share — half a show is never logged.

## Incidents

`drones incident-add CODE REPORTED_BY low|medium|high|critical
DESCRIPTION [--show CODE] [--unit CODE]` reports against a show,
a unit, or both (at least one is required). Incidents walk
`open -> under_review -> resolved` via `incident-review CODE` and
`incident-resolve CODE RESOLUTION [--resolved-by NAME]`; the
resolver must not be the reporter. Open or under-review incidents
on the show, or on a unit its sorties use, block approval; a
critical incident drops every approved show it touches.

## Maintenance and inspection

`drones maintenance-add CODE UNIT KIND SCHEDULED_ON [--cost
AMOUNT] [--technician NAME]` schedules `inspection`,
`calibration`, `repair`, `motor_service` or `firmware` work; the
cost is an estimate until completion. `maintenance-start CODE`
starts it — starting a repair or motor service takes an active
unit into `maintenance`, out of the sortie and hire pools.
`maintenance-complete CODE COMPLETED_ON [--cost AMOUNT]`
completes at the actual cost (never before the scheduled date);
finishing or cancelling (`maintenance-cancel CODE`) the last
in-progress job returns the unit to `active`. Completed costs
accumulate per unit and per kind in exact cents.

A unit with no completed inspection or calibration inside 90 days
is overdue, and overdue inspection blocks approval of any show
using that unit. `drones inspection-report AS_OF
[--within-days N]` lists overdue units (never-inspected included)
and those due within the window; it exits 1 when anything is
overdue.

## Hires

`drones hire-add CODE UNIT HIRER STARTS_ON ENDS_ON [--fee AMOUNT]
[--deposit AMOUNT] [--condition-out good|worn|damaged]` books an
active unit out for an inclusive window; overlapping live hires
of one unit are refused, sharing a boundary day included.
`hire-out CODE` sends it out (it must still be active),
`hire-return CODE good|worn|damaged RETURNED_ON` takes it back,
and `hire-cancel CODE` cancels a booking. Returning a unit
damaged auto-files a medium incident (`INC-<hire>`) in the
actor's name, sends the unit to maintenance and opens a repair
job (`MNT-<hire>`) already in progress.

## Reports

- `drones readiness SHOW AS_OF` — the approval gate: blockers
  (unassessed, retired or flown show, no current PIC licensed for
  every class flown, no sorties or zones, sequence gaps, inactive
  or hired-out sortie units, sorties over their caps, batteries
  not flyable or landing under reserve, latest weather outside
  the minima, open incidents, overdue inspection) and warnings
  (licence or inspection running out inside 30 days, batteries
  near their floors, sorties near their altitude cap, weather
  near its limits or not yet recorded), with per-sortie estimates
  and per-battery landing charge. Exits 1 while blocked.
- `drones performance-readiness SHOW PERFORMANCE_ID` — the show
  approved and still passing the gate on the performance date,
  the latest check of every kind for that performance passing,
  and the latest weather for that performance present, no more
  than six hours old at curtain, not recorded after it, and
  inside the minima. A missing check or weather record blocks
  like a failing one. Exits 1 while blocked.
- `drones inspection-report AS_OF` — see above.
- `drones battery-report` — pack counts by status, live value,
  average health and charge, total cycles, packs due retirement
  and packs below the takeoff charge floor. Exits 1 when any
  pack is due retirement.
- `drones flight-report` — flight-time totals per unit, per
  pilot and per show, planned against flown.
- `drones digest AS_OF` — unit and show counts, live fleet value
  and total flight time, maintenance spend, open incidents by
  severity, expiring and expired licences, overdue inspections,
  battery health summary, hires out and overdue with live
  fee/deposit totals, and shows not ready. Exits 1 when open
  critical incidents, overdue inspections, overdue hire returns,
  batteries due retirement or approved-but-blocked shows need
  attention.
