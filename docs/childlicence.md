# Child performance licensing and chaperones

The `childlicence` command group keeps child performers inside the
terms of their local-authority licences: permitted hours, permitted
days, latest finishes, rest days, and chaperone ratios.

## Children, licences and chaperones

`childlicence child-add CODE NAME DATE_OF_BIRTH REGISTERED_ON
[--guardian-name NAME] [--guardian-contact TEXT]` registers a child
performer (under 18 on the registration date); `child-status`
activates or deactivates the record. `child-show CODE [--as-of
DATE]` reports age and the age-band latest finish: 20:00 up to age
7, 21:00 to 11, 22:00 to 15, 23:00 to 17.

`licence-add CODE CHILD AUTHORITY NUMBER FROM TO MAX_MINUTES_PER_DAY
MAX_DAYS_PER_WEEK [--conditions TEXT]` records the licence. It must
not run past the eighteenth birthday, and a child holds only one
active licence over any dates. `licence-status CODE
active|suspended|revoked` suspends, reactivates or revokes it.

`chaperone-add CODE NAME NUMBER FROM TO [--max-children N]`
registers a licensed chaperone; the ratio capacity defaults to the
usual 1:12 and may be set lower, never higher. `chaperone-status`
suspends, reactivates or retires them.

## Assignments and the hard rules

`assign CODE CHILD LICENCE CHAPERONE PRODUCTION
performance|rehearsal STARTS_AT ENDS_AT` schedules one call on one
day. It is refused, naming the rule, when:

- the licence is not active, belongs to another child, or does not
  cover the date;
- the chaperone is not active or their licence does not cover the
  date;
- the finish passes the child's age-band latest finish;
- the day's scheduled minutes would pass the licence daily cap;
- the Monday-to-Sunday week would gain a day past the licence
  weekly-days cap;
- the child would work seven days in a row (every rolling
  seven-day window needs a rest day);
- the child is already assigned at that time; or
- the chaperone already supervises their ratio capacity of children
  across overlapping assignments.

`assignment-cancel CODE [--reason TEXT]` cancels a scheduled call
and frees every allowance again.

## Sign-in and out

`sign-in CODE AT` signs a child in from an hour before the call to
its end. `sign-out CODE AT` signs them out and completes the
assignment with its actual minutes. `no-show CODE AT` marks a
finished call nobody signed into. Actual minutes are reported
alongside scheduled minutes, so a late finish that pushes the
actual day past the licence cap is visible in the hours report.

## Reports

- `childlicence expiry-report AS_OF [--within-days N]` — child and
  chaperone licences expiring inside the window (30 days by
  default), already-expired ones flagged.
- `childlicence hours-report WEEK_FROM` — scheduled and actual
  minutes, days worked and the weekly allowance
  (daily cap × weekly days) by child for a Monday week, flagging
  children at 80% or more of their allowance.
- `childlicence digest AS_OF` — active children, licences and
  chaperones, licences expiring within 30 days, near-cap children
  this week, unsigned finished calls, open sign-ins, and items
  needing attention (exit 1 while any).

Child-licensing tables are included in export/import (schema 79).
