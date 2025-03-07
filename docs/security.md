# Venue security and patron incidents

The `security` command group runs licensed door staffing and the
patron-conduct record: who may work the doors, what happened, who is
barred, and what still needs following up.

## Licensed staff

`security staff-add CODE NAME door_supervisor|security_guard|
cctv_operator|event_steward LICENCE_NUMBER EXPIRES_ON [--agency
NAME]` registers a worker; licence numbers are unique.
`staff-status` suspends, reinstates or marks a worker left (with a
reason; leaving is final). `staff-renew CODE NEW_EXPIRY
[--licence-number N]` extends a licence. `staff` and `staff-show`
filter and report licence liveness as of a date.

## Door shifts

`shift-add CODE PERFORMANCE_ID STARTS_AT ENDS_AT
[--door-supervisors N] [--security-guards N] [--cctv-operators N]
[--event-stewards N]` plans a shift for one performance. It falls
on the performance date, covers curtain-up, and runs at most
sixteen hours. `shift-assign SHIFT STAFF [--role KIND]` rosters a
person: they must be active, their licence must stay live to the
end of the shift (an expired licence cannot be rostered), and the
licence must cover the post — a door supervisor may fill guard or
steward posts, a guard a steward post, CCTV only its own. A post
fills to its required headcount and no further. One person cannot
overlap shifts, and needs eight hours' rest between them.
`shift-unassign` withdraws someone, dropping a confirmed shift back
to planned. `shift-confirm` requires every post filled;
`shift-complete CODE DATETIME` lands after the shift ends, then
`shift-attendance SHIFT STAFF attended|no_show` records who turned
up. `shift-cancel` needs a reason.

## Incidents

`incident-add CODE VENUE OCCURRED_AT KIND OUTCOME DESCRIPTION
[--severity low|medium|high|critical] [--patron NAME]
[--outcome-reason TEXT] [--performance ID] [--reported-by STAFF]`
records disorder, intoxication, filming, aggression,
medical_assist, trespass or other conduct, ending warned, ejected,
police_called or no_action. No action needs its reason; an
ejection names the patron. A linked performance must be at the
venue on the incident date. `incidents` filters by venue, kind,
severity, status and performance.

## Bans and appeals

`ban-add CODE VENUE PATRON STARTS_ON REASON [--expires-on DATE]
[--review-on DATE] [--incident CODE]` bars a named patron from one
venue. A fixed term ends on its expiry date; an indefinite ban
needs a review date. One live ban covers a patron at a venue at a
time. With `--incident`, the incident must be an ejection of the
same patron at the same venue. `ban-lift CODE ON REASON` lifts a
ban outright. `ban-check VENUE PATRON ON` answers whether the
patron is barred that day, why and until when, exiting 1 while
banned; name matching ignores case and extra spaces.

`appeal-add CODE BAN APPEALED_ON GROUNDS` appeals a live ban, one
pending appeal at a time. `appeal-decide CODE upheld|lifted|reduced
ON REASON [--new-expires-on DATE]` decides it — never by the person
who imposed the ban. Reduced sets an earlier expiry (or ends an
indefinite ban on a date); lifted ends the ban on the decision
date; upheld leaves it standing.

## Follow-ups

`followup-add CODE INCIDENT DUE_ON OWNER ACTION` adds an action to
an open incident. `followup-done` and `followup-cancel` settle one
with a note. `incident-close CODE ON` closes an incident only once
every follow-up is settled.

## Reports

- `security incidents-report FROM TO [--venue CODE]` — incidents by
  kind, severity, venue and outcome, with serious (high/critical),
  ejection, police and still-open counts.
- `security expiring-bans AS_OF [--within-days N]` — bans in force,
  those expiring inside the window, and indefinite bans due (or
  past) review.
- `security unfilled FROM_ON [--venue CODE]` — upcoming shifts
  short of their posts, shortfall by licence kind (exit 1 while
  any).
- `security overdue AS_OF` — open follow-ups past due, by owner
  (exit 1 while any).
- `security digest AS_OF` — active staff and expired/expiring
  licences, unfilled shifts, bans in force and expiring, open
  incidents, pending appeals, overdue follow-ups, and items
  needing attention (exit 1 while any).

Security tables are included in export/import (schema 74).
