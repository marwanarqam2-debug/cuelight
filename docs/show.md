# Stage management: show reports, incidents and calls

The show report is the stage manager's record of a night that actually
happened; the call sheet is who was expected, and when, before it.

```bash
cuelight show call-generate 12
cuelight show call-signin 34 2022-10-01T18:05
cuelight show call-summary 12
cuelight show report-add 12 --filed-by SM1 \
    --house-open 2022-10-01T18:45 --curtain-up 2022-10-01T19:35 \
    --interval-start 2022-10-01T20:35 --interval-end 2022-10-01T20:55 \
    --curtain-down 2022-10-01T21:55 --audience 412 --latecomers 6
cuelight show incident-add 12 2022-10-01T20:40 safety critical \
    "Fly bar slipped" --action "Bar re-rigged and inspected"
cuelight show incident-resolve 7 2022-10-01T21:10
cuelight show report-file 12 --at 2022-10-01T22:30
cuelight show call-history ALICE
```

## Show reports

One report per performance, opened only once the performance is
*performed*. Timings run in order (house open, curtain up, interval,
curtain down) and an interval is recorded as a pair or not at all. The
actual runtime (curtain to curtain less the interval), curtain delay,
occupancy and variance against the advertised runtime plus intervals
are computed, never typed in. The audience cannot exceed the
performance's capacity snapshot, and latecomers/walkouts are subsets
of the audience.

A report is a draft until filed. Filing needs both curtain times and
is refused while a critical incident is still open. Once filed the
report is locked: no edits and no new incidents — the only later
change is resolving an incident's follow-up.

## Incidents

Incidents hang off the report with a category (technical, medical,
audience, safety, performance, other) and severity (minor, major,
critical). A critical incident always requires follow-up, whatever the
caller asked for, and resolution cannot predate the incident.

## Performance calls

`call-generate` builds the sheet from confirmed casting (as `cast`)
plus signed/active contracts covering the performance date, mapping
engagements to call kinds (cast, crew/creative, musician,
front-of-house) and de-duplicating per person and kind. Default calls
are 90 minutes before curtain for cast, 120 for crew, 60 for
front-of-house and 75 for musicians, overridable per kind; generation
is safe to re-run. `call-add` puts one extra person on the sheet.

Sign-in more than fifteen minutes after the call is recorded as
`late` with the minutes kept; absence can only be marked once curtain
time has passed; an expected call can be excused in advance; sign-out
must follow sign-in and leaves the attendance outcome standing.
`call-summary` rolls up present/late/absent/excused per kind, and
`call-history` gives one person's late rate, absence rate and average
lateness across every call.
