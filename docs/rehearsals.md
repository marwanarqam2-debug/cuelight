# Rehearsals, rooms, calls and attendance

## Rooms

A rehearsal room belongs to a venue and carries the facilities that
constrain scheduling: capacity, a piano, mirrors. Rooms move between
`active`, `maintenance` and `retired`; a room with live sessions
cannot leave `active` until those sessions are cancelled or moved.

## Sessions

A rehearsal session belongs to a production (approved or later, never
frozen) and happens on a stage or in a room. Kinds: `table_read`,
`blocking`, `music`, `dance`, `fight`, `tech`, `dress`, `understudy`,
`notes`. A dance call in a room needs mirrors; a music call needs a
piano. A session may focus on one act/scene of the script, which must
exist, and runs between 15 minutes and 12 hours.

The space cannot be double-booked: overlapping live sessions on the
same stage or in the same room are refused (`space_double_booked`),
while back-to-back sessions are fine. Cancelling frees the space.

Lifecycle:

```
scheduled -> confirmed -> completed
     \-----------> cancelled <-/
```

Completing a session nobody was called to is refused. Rescheduling a
live session re-checks the space and every committed person, and each
call keeps its own offset before the new start.

## Calls

Calling a person checks, in one transaction:

- the person is active and **engaged** on the production: a
  signed/active contract covering the rehearsal date, or a confirmed
  casting;
- the person is not recorded **unavailable** that day;
- the person is not already called to an **overlapping** live session
  of any production (declined/excused calls do not block);
- the room's **capacity** is not exceeded.

Call time defaults to the session's `--call-minutes` offset and can be
overridden per person.

## Attendance

`confirmed`/`declined` are replies before the session;
`present`/`late`/`absent` are taken at it (the session must be
confirmed or completed); `excused` can be granted before completion.
A late marking requires `--arrived-at` after the start, and a present
marking with an arrival after the start is refused in favour of late,
so lateness is always measurable. `rehearsal show` prints the call
sheet with counts and total late minutes; `rehearsal report
PRODUCTION` summarises per-person attendance, late minutes and an
attendance percentage. `rehearsal agenda --person CODE` (or
`--production CODE`) lists calls in a window, excluding cancelled
sessions and declined calls.
