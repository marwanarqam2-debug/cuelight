# Stage automation

The machinery that moves the scenery: driven **axes** — revolves,
lifts, wagons, flying bars, traps, turntables — fixed to a stage,
each with travel limits, a home preset, a maximum speed, a load
capacity in grams and a service interval. Axis codes are house-wide
asset tags (`REV1`), so cue sheets name a machine without venue or
stage qualification.

```bash
cuelight automation axis-add GRAND MAIN REV1 "Main revolve" revolve \
    --min -180 --max 180 --unit degrees --max-speed 6 \
    --capacity-grams 4000000 --service-days 180
cuelight automation inspection-add REV1 tech1 2022-09-01 pass --cost 450.00
cuelight automation certify REV1 op1 2022-09-01 2027-09-01
cuelight automation move-add HAMLET REV1 Q12 3600 0 90 \
    --load-grams 1200000 --operator op1
cuelight automation move-status 1 plotted
cuelight automation move-status 1 approved
cuelight automation readiness 42
cuelight automation execute 1 42 2022-09-20T20:04:00 completed
```

## Plotting moves

A **move** is plotted per production at a cue point (seconds into
the show). Both positions must sit inside the axis travel limits,
the load inside its capacity, and the travel must be real — no
zero-travel moves. Duration defaults to the fastest legal travel
time, `ceil(distance / max_speed)`; slower is allowed, faster is
refused. Live moves on the same axis in the same production may not
overlap in cue window; back-to-back is fine, and cutting a move
frees its window. Retired axes, and axes fixed to a different stage
than the production's, refuse moves.

Moves walk `draft -> plotted -> approved` (and back to draft, or
`cut` from any live state). Approval is the safety gate: an operator
must be assigned and the axis active. Assigning an operator requires
an unrevoked certification for that axis.

## Inspections and certification

**Inspections** are recorded in date order. A `fail` (note required)
grounds the axis to `maintenance` immediately; `pass` and `advisory`
set expiry from the service interval and return a grounded axis to
active. The latest inspection governs: failed, expired or
never-inspected axes may not execute. Retiring an axis is terminal
and blocked while live moves exist.

**Certifications** name who may drive an axis, at operator or
supervisor level, over a date range. Overlapping live certifications
for the same person and axis conflict; revocation is one-way and
frees the range for renewal.

## Execution and reports

Only approved moves execute, once per performance. The performance
must be the move's production on the axis's stage, the axis active
with inspection valid on the show date, and the operator certified
covering that date. Faulted, aborted and skipped outcomes need a
note; repair money in integer cents attaches to faulted and aborted
runs, and a fault grounds the axis until it passes inspection again.

Reports: `readiness` names every blocker for a performance —
unapproved moves, wrong stage, inactive axis, inspection state,
operator certification, and plot discontinuity where a move does not
start where the previous move (or the home preset) left the axis.
`utilisation` totals moves, executions, fault rate, travel and
inspection-plus-repair cost per axis. `overdue` lists axes that may
not run on a date, worst first.
