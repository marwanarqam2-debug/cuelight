# Artist and company residencies

The `residency` command group hosts artists and companies in
residence: a programme at one venue opens for applications, selects,
runs and completes; each residency is allocated a space and a mentor,
spends against stipend and materials budgets, and shares its work
before it completes. It is distinct from venue hire (renting a room
by the hour) and rehearsal scheduling (calls for a production):
here the unit is a hosted stay with selection, allocation and
outcome. Money is integer USD cents throughout.

## Programmes and spaces

`residency programme-add CODE NAME VENUE CAPACITY STARTS ENDS
DEADLINE [--stipend AMOUNT] [--materials AMOUNT]` registers a
programme in `draft`. Capacity is how many residencies may overlap
in it at once; the stipend and materials defaults snapshot onto each
application. `programme-status` walks `draft` → `open` →
`selecting` → `running` → `completed`: opening must happen by the
application deadline, selecting starts at the deadline (earlier only
with a reason for closing applications early), running needs at
least one accepted residency, and completing needs nobody still in
residence. Cancelling needs a reason, is refused while anyone is in
residence, and cancels scheduled outcome events with it.

`residency space-add CODE VENUE NAME [--kind studio|rehearsal_room|
workshop|office|theatre]` registers a studio or room.
`space-status` moves it between `active`, `maintenance` and
`retired`; a space hosting live residencies cannot leave active
service until they finish or move.

## Applications and selection

`residency apply CODE PROGRAMME ARTIST EMAIL PROJECT APPLIED STARTS
ENDS` enters an application while the programme is open, on or
before its deadline, with the requested stay inside the programme
window. One live application per artist email and project per
programme; a rejected, declined or withdrawn entry may reapply under
a new code. `budget CODE [--stipend AMOUNT] [--materials AMOUNT]`
renegotiates the snapshotted budgets before arrival, never below
what is already spent in that category.

`transition CODE shortlisted|offered|accepted|in_residence|completed|
rejected|declined|withdrawn DATE` drives selection and the stay.
Offers need the programme selecting or running. **Accepting is the
allocation gate**: a space must already be allocated with
`allocate CODE SPACE`, and space, mentor and programme capacity are
all re-checked for overlaps. Arrival (`in_residence`) needs the
programme running and a date inside the stay; completion needs at
least one completed outcome event. Rejected, declined and withdrawn
need a reason; withdrawing cancels scheduled events.

## Allocation, mentors and spend

`allocate CODE SPACE` allocates or moves a space for an offered or
accepted residency. The space must sit at the programme's venue and
be active, and its window must clear every occupying (accepted,
in-residence or completed) residency already there. Dates are
inclusive: a residency ending the day another starts in the same
space is a clash; the day after is fine. `mentor CODE --person
PERSON` assigns an active roster person under the same overlap
rule — a mentor cannot mentor two overlapping occupying residencies
— and `--clear` removes them. Programme capacity is enforced the
same way at acceptance, counting overlapping occupying residencies.

`residency spend CODE stipend|materials AMOUNT DESCRIPTION REFERENCE
DATE` ledgers spend against one budget category. Spend belongs to
accepted, in-residence or completed residencies, can never overspend
its category, falls within thirty days either side of the stay, and
references are unique per residency. `spend-list CODE` is the ledger.

## Outcome events

`event-add CODE RESIDENCY TITLE DATETIME [--kind sharing|
work_in_progress|open_studio|premiere] [--space SPACE]` schedules a
sharing of the work in progress. Events belong to accepted or
in-residence residencies, fall inside the stay or the fortnight
after it, default to the residency's allocated space, and protect
their space window against other events (back-to-back is fine).
`event-complete CODE AUDIENCE OUTCOME` records the audience against
capacity plus an outcome note; `event-cancel` frees the window.

## Reports

- `residency pipeline PROGRAMME` — residencies by state, placed
  count and acceptance rate.
- `residency occupancy PROGRAMME` — booked days per space at the
  venue against the programme window; empty spaces appear at zero.
- `residency budget-report [--programme CODE]` — committed (accepted
  or later) stipend and materials versus spent, remaining, and the
  offered pipeline, per residency.
- `residency arrivals AS_OF [--within-days N]` — accepted
  residencies arriving in the window, with space and mentor.
- `residency digest AS_OF` — one-screen position (exit 1 while a
  resident is in residence past their stay end).

Residency tables are included in export/import (schema 70).
