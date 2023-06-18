# Patron services

Every message from the audience becomes a **case** with a reference
(`PS-0001`), a kind (`complaint`, `compliment`, `enquiry`,
`incident`, `access_issue`), a category (`box_office`, `seating`,
`facilities`, `performance`, `staff`, `access`, `pricing`, `other`),
the channel it arrived on, and a severity. Severity sets the
service-level clocks: a first response is due within 4/24/72/120
hours and a resolution within 48/120/336/720 hours for
critical/high/normal/low.

```bash
cuelight patron case-add complaint seating email "Nadia Patron" \
    nadia@example.com "Blocked view" 2022-10-02T09:00 \
    --severity high --performance 12 --order ORD-1042
cuelight patron case-assign PS-0001 FAY 2022-10-02T10:00
cuelight patron case-ack PS-0001 2022-10-02T11:00
cuelight patron case-respond PS-0001 "Sorry about the pillar" 2022-10-02T12:00
cuelight patron case-resolve PS-0001 2022-10-03T09:00 \
    --summary "Voucher sent" --compensation-kind voucher --compensation 25.00
cuelight patron case-close PS-0001 2022-10-03T10:00 --satisfaction 4
cuelight patron sweep 2022-10-04T09:00
cuelight patron report 2022-10-01T00:00 2022-10-31T23:59
cuelight patron ageing 2022-10-04T09:00
cuelight patron workload
cuelight patron production HAMLET
```

## Lifecycle

A case walks `open -> acknowledged -> in_progress -> resolved ->
closed`. Acknowledging or recording a patron-facing response stamps
the first-response clock (internal notes do not). Resolving requires
a written summary and an explicit compensation decision: a kind
(`voucher`, `refund`, `credit`, `gift`) and an amount that agree, or
neither. Compliments are never compensated. Closing may record a
1-5 satisfaction score.

A resolved or closed case can be **reopened** within thirty days of
its resolution; reopening restarts the resolution clock, clears the
previous compensation decision, and counts the reopening so repeat
failures stay visible. After thirty days a new case is opened
instead.

## Escalation and the sweep

`case-escalate` raises severity one step and recomputes both clocks
from the opening time, so the deadlines tighten. `sweep` escalates
every open case that has breached either clock (no first response by
its deadline, or unresolved past its resolution deadline), at most
once per breach, so re-running it is safe. Cases already critical
are reported rather than escalated.

## Duplicates

A second open case from the same email about the same category and
performance is refused as a probable duplicate; `--allow-duplicate`
insists. Once the first case resolves, the patron may raise the same
issue again.

## Reports

`report` summarises a period: counts by kind, category, severity and
status, first-response and resolution SLA compliance, average
resolution hours, compensation paid, reopenings and average
satisfaction. `ageing` buckets the open queue by age and lists
breaches. `workload` counts open, urgent and finished cases per
assignee. `production` splits the cases tied to one production's
performances.
