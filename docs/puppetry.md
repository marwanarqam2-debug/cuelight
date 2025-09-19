# Puppetry

The `puppetry` command group runs the puppetry department: the
puppets themselves, the operators trained and certified to work
them, their controls, and the diary of performances, rehearsals,
maintenance, damage and transport around them. A puppet only goes
on stage when it is genuinely show-ready, and the gates below are
enforced, not merely recorded.

## Puppets and the ready gate

`puppetry puppet-add CODE NAME KIND [--production CODE] [--builder
PERSON] [--operators-required N] [--weight-grams N] [--value
AMOUNT] [--inspection-interval-days N] [--last-inspected-on DATE]`
registers a puppet in build. Kinds are `rod`, `hand`, `marionette`,
`shadow`, `bunraku`, `tabletop`, `giant` and `other`.

Puppets walk `in_build -> ready -> in_repair -> ready`, with
`puppet-retire CODE` as a terminal exit from any status: a retired
puppet takes no new assignments, rehearsals, maintenance or
transport. `puppet-repair CODE` sends a puppet to the workshop
manually; damage and repair maintenance can also move it there.

`puppet-ready CODE AS_OF` enforces the ready gate on that date:

- at least `operators_required` distinct **certified** operators in
  lead/assistant roles (a certified voice never counts toward the
  hands a puppet needs, and one person holding two certified roles
  counts once);
- at least one certified lead;
- no broken controls;
- no open major or critical damage;
- an inspection inside its interval — `last_inspected_on` plus
  `inspection_interval_days`, due date inclusive. A puppet that has
  never been inspected is not ready.

Returning from `in_repair` re-checks exactly the same gate.

## Operators and controls

`puppetry operator-add PUPPET PERSON lead|assistant|voice
[--trained-on DATE] [--certified]` attaches an active person to a
puppet. `operator-certify PUPPET PERSON ROLE [--trained-on DATE]`
certifies them; certification requires a training date on record.
`operators [--puppet CODE] [--person CODE] [--role ROLE]
[--certified]` lists the crews.

`puppetry control-add PUPPET NAME KIND [--status STATUS]` registers
a control — `string`, `rod`, `trigger`, `cable`, `mouth`, `eye` or
`other`. `control-status PUPPET NAME ok|worn|broken|replaced`
records its state as the workshop finds it. A **broken** control
blocks the ready gate and assignment confirmation until it is
replaced; **worn** is a warning only.

## Assignments

`puppetry assignment-add CODE PUPPET PERFORMANCE_ID [--lead
PERSON]` plans a puppet into one performance. Planning is allowed
while the puppet is still in build or in repair, but the puppet and
its lead are refused double-booking from the moment the plan
exists: the performance window is curtain plus the production's
`runtime_minutes` (120 minutes when the production advertises
none), and overlapping live (planned/confirmed) assignments clash.
Matinee and evening on the same day do not clash; back-to-back
curtains are fine. Cancelled or performed performances take no new
assignments.

`assignment-confirm CODE [--lead PERSON]` confirms, naming or
replacing the lead if needed. Confirmation requires the puppet
`ready`, the lead a **certified lead operator of that puppet**, no
broken controls, no open major/critical damage, an inspection
current on the performance date, and no live transport overlapping
the performance window. `assignment-cancel CODE` cancels a planned
or confirmed assignment; `assignment-performed CODE` marks a
confirmed assignment performed after the show.

## Maintenance and damage

`puppetry maintenance-add CODE PUPPET KIND SCHEDULED_ON
[--technician PERSON] [--cost AMOUNT]` schedules `repair`,
`cleaning`, `stringing`, `repaint`, `inspection` or `mechanism`
work. The cost is an estimate until the job completes.
`maintenance-start CODE STARTED_ON` starts it — starting a repair
on a ready puppet moves it to `in_repair`.
`maintenance-complete CODE COMPLETED_ON [--cost AMOUNT]` completes
at the actual cost (replacing the estimate). Completing an
inspection stamps the puppet's `last_inspected_on`. Completing a
repair returns an in-repair puppet to **`in_build`, never straight
to ready**, once no other major/critical damage is open and no
other repair is still in progress; it must pass the ready gate
again. `maintenance-cancel CODE` cancels scheduled or in-progress
work. Completed costs accumulate per puppet and per kind in exact
cents; estimates never count as spend.

`puppetry damage-add CODE PUPPET REPORTED_BY minor|major|critical
DESCRIPTION [--performance ID] [--cost AMOUNT]` reports damage.
**Critical** damage moves a ready or in-build puppet to `in_repair`
at once. Major and critical damage block the ready gate and
confirmation; confirmed assignments already on the books are
flagged in readiness and the digest rather than silently
cancelled. `damage-repair CODE RESOLVED_ON [--cost AMOUNT]` marks
damage repaired — major and critical repairs must record what they
cost, minor damage may honestly cost nothing.
`damage-write-off CODE RESOLVED_ON` writes the puppet off and
retires it.

## Rehearsals

`puppetry rehearsal-add CODE PUPPET STARTS_AT ENDS_AT ROOM
[--focus FOCUS]` books a puppet and a room; neither may be
double-booked against another live puppet rehearsal (room names
match case-insensitively, back-to-back is fine). Focuses are
`manipulation`, `voice`, `sync`, `fight`, `dance` and `other`.
`rehearsal-attendee-add REHEARSAL PERSON` adds an attendee, who
must be an operator of the puppet (any role) or its builder —
nobody else is in the room. `rehearsal-complete CODE` and
`rehearsal-cancel CODE REASON` close a scheduled rehearsal; no
attendees are added afterwards.

## Transport

`puppetry transport-add CODE PUPPET FROM TO DEPARTS_AT ARRIVES_AT
[--crate CODE] [--condition-out good|worn|damaged]` plans a
movement. Giant and marionette puppets travel in a crate: the
crate code is required for those kinds. A puppet cannot be in two
overlapping live transports. `transport-depart CODE` sends it on
its way, refused while a confirmed assignment's performance window
falls inside the transit window. `transport-arrive CODE
good|worn|damaged` records arrival; arriving **damaged** after
leaving good or worn auto-creates an open major damage report
(`DMG-<transport>`) in the actor's name and moves the puppet to
`in_repair`. `transport-cancel CODE` cancels a planned movement.

## Reports

- `puppetry readiness PERFORMANCE_ID` — every planned/confirmed
  puppet for the performance with its blockers (unconfirmed, not
  ready, no certified lead, broken controls, open major/critical
  damage, inspection out by curtain, in transit) and warnings
  (worn controls, minor damage). Exits 1 unless at least one
  puppet is assigned and none is blocked.
- `puppetry inspection-report AS_OF [--within-days N]` — overdue
  inspections (never-inspected puppets included) with days overdue,
  and inspections due within the window (14 days by default).
  Retired puppets are excluded. Exits 1 when anything is overdue.
- `puppetry digest AS_OF` — fleet counts, live fleet value and
  value in repair, completed maintenance spend, open damage by
  severity, overdue inspections, transports departing in the next
  14 days, unconfirmed assignments to performances in the next 7
  days, and confirmed assignments put at risk by later damage or
  breakage. Exits 1 when overdue inspections, critical damage or
  at-risk confirmed assignments need attention.
