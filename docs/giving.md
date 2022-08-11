# Fundraising

The `giving` command group runs the development office: donors,
campaigns, donations with tax reclaim, instalment pledges and
production sponsorships.

## Donors and recognition tiers

A donor (`individual`, `household`, `company`, `trust`, `foundation`)
accumulates lifetime giving from received donations, pledge payments
and sponsorship payments. The recognition tier is derived from that
total: **supporter** under $100, **friend** from $100, **patron**
from $500, **benefactor** from $2,500 and **founder** from $10,000.
Donors may default to anonymous; top-donor reports honour that.

```bash
cuelight --actor "Sam Stage" giving donor-add PATRON-1 "Pat Patron" --email pat@example.com
cuelight --actor "Sam Stage" giving donor-list --tier patron
```

## Campaigns

A campaign has a target and a window, optionally tied to a
production, and walks `draft -> open -> closed` (or `cancelled`).
Only open campaigns accept donations and pledges. Progress counts
received donations plus pledge payments against the target; active
pledged totals are shown separately.

```bash
cuelight --actor "Sam Stage" giving campaign-add ROOF "Raise the roof" 10000 2022-09-01 2022-12-31
cuelight --actor "Sam Stage" giving campaign-status ROOF open
```

## Donations and tax reclaim

A donation lands against a donor and optionally a campaign or
production. With `--gift-aid` it carries a reclaim declaration; the
reclaim is computed at a percentage rate (25% by default, override
with `--reclaim`). Refunding a donation needs a reason and removes
it from every total and from the reclaim claim.

```bash
cuelight --actor "Sam Stage" giving donate PATRON-1 400 2022-09-10 --campaign ROOF --gift-aid
cuelight --actor "Sam Stage" giving report reclaim --since 2022-09-01 --until 2022-09-30
```

## Pledges

A pledge promises a total in equal instalments — monthly, quarterly
or annually from a start date. Remainder cents ride on the first
instalment, and month-end dates clamp (31 January quarterly falls on
30 April). Payments are capped at the pledged balance; paying the
last cent fulfils the pledge. Arrears are derived against an
explicit `--as-of` date: instalments due by then, less what was
paid. Cancelling needs a reason; money already paid stays given.

```bash
cuelight --actor "Sam Stage" giving pledge-add PATRON-1 120 12 2022-10-01 --campaign ROOF
cuelight --actor "Sam Stage" giving pledge-pay 1 10 2022-10-01
cuelight --actor "Sam Stage" giving report arrears --as-of 2022-12-01
```

## Sponsorships

A sponsorship ties a donor to a production for an agreed sum with
named benefits, walking `proposed -> agreed -> active -> fulfilled`
(or `cancelled`). Payments are accepted once agreed, capped at the
balance, and fulfilment requires payment in full.

```bash
cuelight --actor "Sam Stage" giving sponsor-add ACME-FDN HAMLET 5000 --benefits "Logo in programme"
cuelight --actor "Sam Stage" giving sponsor-status 1 agreed
cuelight --actor "Sam Stage" giving sponsor-pay 1 2000 2022-09-02
```

## Reports

- `giving report reclaim --since DATE --until DATE` — the gift-aid
  claim for a period.
- `giving report arrears --as-of DATE` — active pledges behind
  schedule, largest first.
- `giving report tiers` — donor counts and lifetime giving per tier.
- `giving report top [--limit N]` — largest lifetime givers, with
  anonymous donors masked.
