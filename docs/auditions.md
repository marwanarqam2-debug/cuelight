# Auditions

The `audition` command group runs casting calls: sessions and slots,
applications, bookings with conflict rules, panel scoring, callbacks
and final decisions.

## Sessions and slots

A session belongs to a production and optionally one role; it is an
`initial` call or a `callback`, and walks
`draft -> open -> closed -> completed` (or `cancelled`, which releases
its live bookings). Slots sit inside the session window with a room
and a capacity; overlapping slots in the same room of one session
clash, and a slot may be closed or cancelled (cancelling releases its
bookings back to the applicants).

```bash
cuelight --actor "Sam Stage" audition session-add HAM-CALL HAMLET \
    2022-08-10T09:00 2022-08-10T17:00 --role HAMLET
cuelight --actor "Sam Stage" audition session-status HAM-CALL open
cuelight --actor "Sam Stage" audition slot-add HAM-CALL \
    2022-08-10T09:00 2022-08-10T09:30 --capacity 2 --room "Studio 1"
cuelight audition slot-list HAM-CALL
```

## Applications and bookings

An application is one person's candidacy for a production/role, linked
to a roster person with `--person` (supplying name and email) or
registered with `--name`/`--email`. One live application per email per
production and role; a rejected or withdrawn application frees the
email. Applications walk `applied -> booked -> seen -> callback ->
booked -> seen`, then `offered` / `waitlisted` / `rejected`, and may be
withdrawn while live.

Booking enforces: the session is open and for the same production (and
role, when both are scoped), the slot is open and not full, the
applicant holds no other place in that session, and no live booking of
theirs overlaps in time. Callback slots need a callback invitation;
initial slots need an `applied` applicant. Check-in marks the
applicant seen; a no-show frees the seat and returns the application
to `applied` (or `callback`) so it can rebook.

```bash
cuelight --actor "Sam Stage" audition apply HAMLET --name Ada \
    --email ada@example.com --role HAMLET
cuelight --actor "Sam Stage" audition book 1 1
cuelight --actor "Sam Stage" audition attendance 1 checked_in
```

## Panel scores, callbacks and decisions

Panellists score criteria (`acting`, `singing`, `dancing`, `presence`,
`suitability`) in half points from 0 to 10, only for applicants seen in
that session. Re-scoring the same criterion by the same panellist
replaces the mark. `audition ranking PRODUCTION [--role ROLE]
[--stage initial|callback]` averages every mark, with per-criterion
means in the JSON output.

A seen applicant may be invited to callbacks (`audition callback ID`)
and then book a callback slot; decisions (`offered`, `waitlisted`,
`rejected`) are taken from `seen`, `callback` or `waitlisted`, so a
waitlisted applicant can still be offered later.

```bash
cuelight --actor "Sam Stage" audition score 1 HAM-CALL Director acting 9
cuelight audition ranking HAMLET --role HAMLET
cuelight --actor "Sam Stage" audition callback 1
cuelight --actor "Sam Stage" audition decide 1 offered --note "First choice"
```

## Reports

`audition report fill PRODUCTION` shows per-session capacity, places
taken, seen and no-shows with fill percentage.
`audition report funnel PRODUCTION` shows conversion from applications
through booked, seen and callback to offered, plus the offer rate.
