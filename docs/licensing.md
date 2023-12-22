# Venue licensing and statutory compliance

Performance rights say a play may be staged; premises licensing says
an audience may legally be in the building while it is. Cuelight
tracks the second: the licences a venue itself holds — premises,
entertainment, alcohol, late-night, pyrotechnics, child-performance
venue approval, food hygiene, music — each with its issuing
authority, licence number, holder, capacity limit and licensed
hours. A licence is applied for, its initial fee paid, and only then
granted for a term; it can be suspended and reinstated inside that
term, surrendered, revoked, or refused at application. Apart from
pyrotechnics permits, which are per-production, only one licence of
a kind may cover a venue at a time — an overlapping grant is refused,
and licence numbers are unique per authority.

```bash
cuelight licensing licence-apply prem1 GRAND premises "City Council" \
    "Grand Theatre Trust" 2022-01-05 --capacity 400 \
    --opens 09:00 --closes 23:00 --fee 1200.00
cuelight licensing fee-pay PREM1 initial 1200.00 2022-01-06
cuelight licensing licence-grant PREM1 2022-02-01 2027-01-31 \
    --number PL-2026-001
cuelight licensing licence-list --venue GRAND
```

## Conditions, renewals and variations

The obligations printed on a licence are tracked as conditions with
due dates. A condition is met on written evidence, waived with the
authority's reason, or recorded breached — and a breached condition
can be remedied back to met, again on evidence. Renewals are applied
for ahead of expiry: the new term must start after the current term
ends (never overlapping it, never more than a year beyond it), the
renewal fee must be paid before approval, and approval rolls the
licence's term and number forward. Variations — capacity, licensed
hours, holder, conditions — change nothing until approved and paid
for, and must take effect inside the current term; a variation that
proposes what the licence already says is refused as no change.

```bash
cuelight licensing condition-add PREM1 noise \
    "Noise limiter calibrated quarterly" --due 2022-05-01
cuelight licensing condition-meet 1 2022-04-01 --note "Certificate CAL-9"
cuelight licensing renewal-apply PREM1 2022-11-01 2027-02-01 2028-01-31 500.00
cuelight licensing fee-pay PREM1 renewal 500.00 2022-11-03 --renewal 1
cuelight licensing renewal-approve 1 2022-12-01
cuelight licensing variation-apply PREM1 capacity "New balcony" \
    2022-03-01 2022-04-01 --capacity 450 --fee 250.00
```

## Inspections and enforcement notices

Authority inspections are recorded with their outcome and raise
required actions with severity and deadlines; an inspection that
found major issues cannot close without tracked actions, and no
inspection closes over open high or critical actions. Improvement
notices carry a compliance deadline; prohibition notices stop the
venue outright. An appeal does not suspend a prohibition, and a
prohibition lifts only after a follow-up inspection with a
satisfactory or minor outcome and no open serious actions.

```bash
cuelight licensing inspection-record GRAND "City Council" "R. Patel" \
    routine major_issues 2022-03-01 --licence PREM1
cuelight licensing action-add 1 "Repair exit sign over door B" high 2022-03-15
cuelight licensing action-complete 1 2022-03-16 --note "Invoice E-77, sign lit"
cuelight licensing notice-issue GRAND improvement "Fire Service" IMP-1 \
    2022-03-01 2022-03-02 "Alarm log gaps" --due 2022-04-01
cuelight licensing notice-lift 1 2022-03-20 --note "Log inspected and complete"
```

## The gate and the reports

The gate answers the duty manager's question — may this venue
legally host a performance on a date? It checks that a premises
licence is in force, that no prohibition bites and no improvement
notice is overdue, that no condition stands breached and no serious
inspection action is overdue, and that the audience — expected, or
seats already sold for that day's performances, whichever is larger —
fits the licensed capacity, with an optional finish time checked
against licensed hours. Blockers exit 1; warnings (expiring
licences, overdue conditions, live improvement notices) do not.
Around it sit the expiry horizon, the fee ledger per venue and year
with outstanding fees.

```bash
cuelight licensing gate GRAND 2022-10-01 --audience 300 --finish 22:30
cuelight licensing expiry 2022-12-01 --within-days 90
cuelight licensing fees --venue GRAND --year 2022
```
