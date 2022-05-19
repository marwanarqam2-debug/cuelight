# Front of house staffing

Every performance needs a house team. A **shift** states how many
people of one role (usher, box office, bar, programmes, cloakroom,
house manager, access host) a performance needs, the window they work
and the hourly rate. An **assignment** puts a person on a shift and
walks `assigned -> confirmed -> completed`, or `declined` / `no_show`.

```bash
cuelight foh shift-add 12 usher 2022-10-01T18:15 2022-10-01T21:15 \
    --needed 4 --rate 20
cuelight foh shift-add 12 house_manager 2022-10-01T18:00 2022-10-01T22:00 \
    --rate 30
cuelight foh assign 3 UMA
cuelight foh confirm 7
cuelight foh coverage 12
cuelight foh complete 7 --worked-minutes 240
cuelight foh payroll 2022-10-01 2022-10-31
cuelight foh understaffed 2022-10-01T00:00
```

## Shift windows

House-facing roles (usher, house manager, access host) must start no
later than doors and finish no earlier than curtain; every shift must
overlap the performance evening. A house-manager shift needs exactly
one person, and a performance carries at most one live house-manager
shift. Shift status follows staffing: `planned` until the confirmed
count meets the need, then `filled`; cancelling a shift declines its
live assignments, and a shift closes only once every assignment has
settled.

## Assignments and double-booking

Assigned plus confirmed never exceeds the needed count; declining
frees the slot, and a declined or no-show person can be assigned
again on the same shift. Nobody is double-booked: a live assignment
may not overlap another of the person's FOH assignments, a performance
call they are expected at, or a rehearsal call — checked both when
assigning and when confirming.

## Pay

Pay is computed, not typed. Completing a confirmed assignment records
the actual minutes worked (the planned window when not given);
minutes up to the planned window pay at the hourly rate and minutes
beyond it pay time-and-a-half, rounded half up to whole cents.
`foh payroll` totals completed shifts, worked minutes and pay per
person over a period, matching the shift's start date.

## Coverage

`foh coverage` reports needed vs assigned vs confirmed per role for
one performance, the shortfall, and warnings when there is no
house-manager shift or the house manager is not yet confirmed.
`foh understaffed` lists upcoming performances that are short of
confirmed cover or missing a confirmed house manager.
