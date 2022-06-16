# Safety and compliance

A **risk assessment** is scoped to a production, a venue, or both, and
walks `draft -> in_review -> approved`, with `rejected` sending it
back through `draft` for rework and `superseded` / `expired` closing
an approved assessment. Each **hazard** is scored on the 5x5 matrix —
likelihood times severity, banded low (1-4), medium (5-9), high
(10-16) or extreme (17-25) — first inherently, then residually once
controls are in place. Residual scores may never exceed the inherent
ones on either axis, and an unassessed residual counts as the
inherent risk: no controls have been shown to bring it down yet.

```bash
cuelight safety assessment-add RA-HAMLET "Hamlet at the Grand" \
    --production HAMLET --venue GRAND --review-due 2027-01-15
cuelight safety hazard-add 1 rigging "Flown flat over the stalls" 4 5 \
    --controls "Secondary safeties, daily check" \
    --residual-likelihood 1 --residual-severity 5 --owner RIG
cuelight safety assessment-status 1 in_review
cuelight safety assessment-status 1 approved --on 2022-09-20
cuelight safety action-add 1 "Replace hemp lines 1-4" 2022-09-25 \
    --assignee RIG --priority high
cuelight safety action-complete 1 --note "New lines fitted and tested"
cuelight --actor "Safety Officer" safety action-verify 1
cuelight safety inspection-add GRAND fire_alarm 2022-09-01 2027-09-01 pass \
    --inspector "City Fire"
cuelight safety report 2022-09-20
```

## Approval gates

Approval refuses an assessment with no hazards, one carrying an open
hazard at extreme residual risk, and one whose open high-risk hazards
have no controls written down. An extreme hazard can be **accepted**
instead, but only with a note saying who accepts the risk. Hazards
can be added and reassessed only while the assessment is draft or in
review, so an approved assessment is a frozen record; expiry before
the review-due date is refused (supersede it instead).

Hazards themselves walk `open -> mitigated / accepted / closed`, and
can be reopened. Mitigation requires residual scores and controls; a
high-or-extreme hazard cannot close straight from open.

## Corrective actions

Actions hang off hazards with a due date, assignee and priority
(`low`/`medium`/`high`/`critical`), and walk
`open -> in_progress -> done -> verified` (or `cancelled`).
Completion requires a note, and verification must come from a
different actor than the completer — nobody signs off their own fix —
and cannot predate completion. Overdue is derived against an explicit
`--as-of` date, never the wall clock.

## Inspections and the compliance report

Inspections record venue- or stage-level checks (`fire_alarm`,
`emergency_lighting`, `rigging`, `electrical`, `seating`, `other`)
with `pass` / `pass_with_actions` / `fail`; the next due date must
follow the performed date, and a failure must say what failed. The
latest inspection per venue/stage/kind is the one in force.

`safety report AS_OF` counts assessments by status and open hazards
by residual band, lists overdue corrective actions with days
overdue, splits in-force inspections into overdue and due within the
window (`--due-within-days`, default 30), flags approved assessments
past their review date, and names venues with no currently-valid
passing inspection.
