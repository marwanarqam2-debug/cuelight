# Call sheets and working rules

The `callsheet` command group is the working-time layer across a
production day. `show` holds the call sheet for one performance
night and `rehearsals` schedules rehearsal rooms; this group
publishes the day's **call sheet**, records who is called when, and
does the arithmetic the working rules demand — turnaround, meal
penalties and overtime — in exact integer cents.

## Working rules and terms

`callsheet rule-add CODE NAME [--turnaround-minutes N]
[--meal-after-minutes N] [--meal-break-minutes N] [--meal-penalty
AMOUNT] [--daily-minutes N] [--weekly-minutes N] [--overtime-bp N]`
creates a rules profile: an agreement in numbers. The defaults are
eleven hours' turnaround (660 minutes), a meal break due after five
continuous hours, a qualifying break of thirty minutes, a $25.00
meal penalty per started half hour beyond the limit, an eight-hour
contracted day, a forty-hour contracted week, and overtime at time
and a half (15000 basis points; 10000 is straight time).

`rule-amend CODE [--turnaround-minutes N] ...` changes numbers in
place when an agreement is renegotiated. Existing calls are not
rewritten: if tightening the turnaround creates breaches, the
turnaround report flags them unwaived rather than hiding them.
`rule-retire CODE` retires a profile, refused while live terms
still point at it.

`callsheet term-add CODE PERSON RULE HOURLY_RATE FROM TO
[--production CODE]` binds a person to a profile and an hourly rate
for a date window. A production-specific term may overlap a
house-wide one (the production term wins for that production); two
live terms of the same scope for one person may not overlap.
`term-end CODE` ends a term early.

## Sheets and calls

`callsheet sheet-add CODE PRODUCTION DATE [--title TEXT]` drafts one
production day's sheet. There is one live sheet per production per
date: a second sheet for the same day is an amendment of the first,
not a rival document (cancelling a sheet frees the day).

`callsheet call-add CODE SHEET PERSON KIND STARTS_AT ENDS_AT
[--location TEXT] [--turnaround-waiver TEXT]` calls one person on a
draft sheet. Kinds are `rehearsal`, `performance`, `fitting`,
`travel`, `tech` and `other`. A call starts on the sheet's date and
may run past midnight, up to twenty hours. The person must be
active, and double-booking is refused across every sheet, naming
the clashing call; back-to-back calls are fine.

**Turnaround** is judged between working dates: from the last call
ending on one calendar date to the first call starting on a later
date there must be at least the rule's rest. Same-day split calls
(matinee and evening) are not turnaround. A breach is refused
unless `--turnaround-waiver` gives a written reason, in which case
the call is recorded and the breach is flagged as waived in every
report. The rule applied is the person's own terms for the later
date, or the house defaults when they have none.

`call-meal-break CODE BREAK_STARTS_AT MINUTES` records the break
actually taken inside a call; it must sit inside the call.
`call-complete`, `call-no-show` and `call-cancel CODE REASON` close
a scheduled call out. Cancelling a call on an issued sheet is
refused — amend the sheet so the company sees the change.

## Issue, amendment, acknowledgement

`callsheet sheet-issue CODE AT` issues a draft. Issue demands at
least one live call, re-checks every called person's overlaps and
unwaived turnaround breaches at the moment of issue, and opens a
pending acknowledgement for every person called.
`callsheet ack SHEET PERSON AT` records one person's
acknowledgement of the current revision; only a person actually
called on the sheet can acknowledge it, and only once per revision.

`sheet-amend CODE` returns an issued sheet to draft at the next
revision. The previous revision's acknowledgements stay on record,
and re-issuing opens fresh pending ones, so nobody is treated as
having acknowledged a sheet they have not seen. `sheet-cancel CODE
REASON` cancels a draft or issued sheet with the reason on record.

## Meal penalties

Work is split into stretches by qualifying breaks: a recorded meal
break, or a gap between calls, of at least the rule's break length
resets the continuous-work clock. A shorter break or gap does not
reset it, and the clock runs through it. Each stretch longer than
the meal-after limit accrues the rule's penalty per started half
hour beyond the limit: seven hours straight through at the defaults
is two hours of excess, four intervals, $100.00.

## Overtime

Worked minutes are call minutes less recorded meal breaks. Daily
overtime is the excess over the contracted day and weekly overtime
the excess over the contracted week; the payable overtime is the
greater of the two, so the same hour is never paid twice. Straight
and overtime pay come from the person's hourly rate, overtime at
the rule's multiplier, each component rounded half up to the cent,
with meal penalties added on top. A person with no terms covering
the week appears in the summary flagged, with minutes counted and
no money invented for them.

## Reports

- `callsheet day-report DATE [--production CODE]` — the day's
  sheets and every person called, with worked minutes, longest
  continuous stretch, meal penalty, acknowledgement state, and
  whether a signed or active contract covers them for that
  production that day.
- `callsheet turnaround-report FROM TO` — rest breaches whose later
  date falls in the window, waived and unwaived counted apart.
- `callsheet weekly-report WEEK_START [--person CODE]` — per-person
  days, worked minutes, daily and weekly overtime, straight and
  overtime pay, meal penalties and total, for the Monday-to-Sunday
  week containing the date given.
- `callsheet digest AT` — issued sheets still awaiting
  acknowledgements, turnaround breaches in the next seven days,
  recent meal penalties, and draft sheets in the coming week.
