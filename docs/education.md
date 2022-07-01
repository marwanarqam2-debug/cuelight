# Education and outreach

A **programme** is a `workshop`, `masterclass`, `school_visit`,
`backstage_tour` or `talk` — optionally tied to a production, with an
age range, a capacity and a per-seat fee. It walks
`draft -> open -> closed -> completed`, or `cancelled`, which cancels
its scheduled sessions and live enrolments with it. Completing a
programme refuses while sessions are still scheduled.

```bash
cuelight education programme-add WS-HAMLET "Hamlet in the classroom" \
    workshop 20 --production HAMLET --age-min 11 --age-max 16 --fee 15
cuelight education programme-status WS-HAMLET open
cuelight education session-add WS-HAMLET FAC 2022-09-15T10:00 \
    2022-09-15T12:00 --venue GRAND --room STUDIO
cuelight education enrol WS-HAMLET "Riverside School" --seats 8 \
    --concession 25 --email office@riverside.example
cuelight education pay 1 90 2022-09-01
cuelight education attend 1 --now 2022-09-15T10:05
cuelight education report WS-HAMLET
cuelight education facilitators --starts-on 2022-09-01 --ends-on 2022-09-30
```

## Sessions

Sessions meet in a rehearsal room (`--venue` + `--room`) or a named
space (`--venue-name`, for school halls and foyers). A room smaller
than the programme capacity refuses the session, as does a room
already hosting a session or a rehearsal. The facilitator may not be
double-booked against other sessions, rehearsal calls, performance
calls, or their recorded unavailability — the whole house diary is
checked, so outreach cannot quietly clash with the show.

## Enrolments and fees

Enrolment is only open while the programme is open. Parties take
seats against the capacity; a party that does not fit is waitlisted
and promoted first-come-first-served when a cancellation frees seats
(skipping parties too large for the gap). One live enrolment per
email address per programme. The amount due is computed — fee times
seats, less any concession percentage — never typed. Payments are
capped at the balance and move the enrolment
`unpaid -> part_paid -> paid`; waitlisted parties cannot pay until
they have seats. A waiver needs a reason and zeroes the outstanding
balance (money already paid stays paid). Cancelling a paid enrolment
reports the refund due.

Attendance (`attend` / `no-show`) can only be marked once a session
has started, judged against the explicit `--now`.

## Reports

`education report PROGRAMME` shows fill rate, waitlisted seats,
sessions completed, revenue collected, outstanding balances, refunds
due on cancellations and waived places. `education facilitators`
totals sessions, minutes and programmes per facilitator over an
optional period.
