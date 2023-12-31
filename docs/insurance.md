# Insurance and claims

Licensing says the audience may legally be in the building; insurance
pays when something goes wrong anyway. Cuelight tracks the house's
policies — public and employers liability, property, business
interruption, cancellation / non-appearance, equipment, motor,
cyber, trustee — each covering one venue or the whole organisation,
with its insurer, broker, policy number, period, sum insured and
excess. A policy is quoted, its first premium instalment paid, and
only then bound; no two bound policies of a kind may cover the same
venue at once, and an organisation-wide policy overlaps every venue.
Policy numbers are unique per insurer.

```bash
cuelight insurance policy-create pl1 public_liability "Stage Mutual" \
    2022-01-01 2022-12-31 100000.00 3650.00 \
    --venue GRAND --excess 500.00 --instalments 10
cuelight insurance premium-pay PL1 365.00 2025-12-20
cuelight insurance policy-bind PL1 2025-12-21 --number SM-PL-001
cuelight insurance policy-list --venue GRAND
```

## Premium, endorsements, cancellation

The premium is an integer-cent instalment schedule, split monthly
with remainder cents on the earliest instalments, paid into one
ledger and never beyond what is owed; payments allocate
first-in-first-out across the schedule, so overdue instalments are
always visible. Endorsements change the sum insured, the excess or
the annual premium rate mid-term: the adjustment is pro-rata for the
days remaining, extra premium becoming a new instalment and a credit
shrinking the latest instalments first, any remainder refundable.
The sum insured cannot be cut below what claims have already paid
and reserved.

Cancellation earns premium pro-rata when the insurer cancels and
short-rate — pro-rata plus a tenth of the unearned premium — when
the insured does, except inside a fourteen-day cooling-off window
with no claim made, when nothing is earned. Non-payment lapses the
policy once an instalment stands fourteen days overdue. Unearned
premium already paid becomes refundable; earned premium still unpaid
stays payable. Renewal quotes a successor starting after the current
term — venue, kind, sum insured and excess carry over — and binding
it marks the old policy renewed.

```bash
cuelight insurance instalment-list PL1 --on 2022-06-01
cuelight insurance policy-endorse PL1 2022-07-02 \
    "Added pyrotechnics cover" --annual-delta 365.00 \
    --sum-insured 200000.00
cuelight insurance policy-cancel PL1 2022-07-02 insurer \
    --note "Insurer withdrew from theatre risks"
cuelight insurance premium-refund PL1 1830.00 2022-07-10
cuelight insurance policy-renew PL1 pl27 2027-01-01 2027-12-31 3800.00
```

## Claims

Claims are occurrence-based: the incident must fall inside the period
the policy actually covered, so an incident after cancellation or
lapse took effect is refused however promptly it is notified.
Notification is due within the policy's window of the incident
(thirty days by default); later notification needs a recorded reason
and is flagged late. The policy excess is snapshotted onto the claim.

A claim walks notified to investigating to reserved to settled, with
denied, withdrawn and reopened (within a year of closure) besides.
The reserve is the gross outstanding loss estimate and every movement
is ledgered with its reason; reserve plus settlement already paid may
not exceed the sum insured plus the excess. The excess is absorbed
once, out of the first settlement payment, so no payment may exceed
the reserve less any excess still to absorb. Claim costs (legal,
adjuster, medical) sit outside the reserve; recoveries — subrogation
receipts — are capped at what has been paid out. Incurred is paid
plus reserve less recoveries.

```bash
cuelight insurance claim-notify PL1 cl1 2022-03-10 2022-03-12 \
    "A. Patron" "Tripped on the aisle step" --estimated 12000.00
cuelight insurance claim-investigate CL1 2022-03-15
cuelight insurance claim-reserve CL1 10000.00 2022-03-20 \
    --reason "Adjuster estimate"
cuelight insurance claim-costs CL1 250.00 2022-04-01 --party Solicitors
cuelight insurance claim-settlement CL1 9500.00 2022-05-01
cuelight insurance claim-settle CL1 2022-05-02 --note "Paid in full"
cuelight insurance claim-recovery CL1 1000.00 2022-06-01 \
    --party "Cleaning contractor's insurer"
```

## The cover gate and the reports

The gate answers whether cover of a kind is in force for a venue on a
date — venue-specific cover preferred over organisation-wide, an
optional minimum sum insured enforced — with warnings for a policy
expiring within thirty days, overdue premium instalments and open
claims. Not covered exits 1. Around it sit the expiry horizon with
renewal-pending flags, the premium ledger per venue and year, and
the claims summary: incurred per policy and the loss ratio against
premium.

```bash
cuelight insurance gate GRAND 2022-06-01 public_liability \
    --minimum-sum 50000.00
cuelight insurance expiry 2022-11-01 --within-days 90
cuelight insurance premium-ledger --venue GRAND --year 2022
cuelight insurance claims-summary --kind public_liability
```
