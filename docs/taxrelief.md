# Theatre production tax relief

The `taxrelief` command group tracks qualifying productions, their
core expenditure, and the relief claims computed from that spend.

## Qualifying productions

`taxrelief production-add CODE PRODUCTION COMPANY PERIOD_FROM
PERIOD_TO ENHANCEMENT_PERCENT RELIEF_PERCENT
[--surrenderable-loss AMOUNT]` registers a production on the books
as qualifying, once per production. The enhancement rate (80% in
the classic scheme) uplifts qualifying spend into an enhanced
deduction; the relief rate (25%) prices the surrenderable amount;
the surrenderable loss caps how much of the enhanced deduction can
be surrendered. `production-terms CODE [--enhancement-percent P]
[--relief-percent P] [--surrenderable-loss AMOUNT]` adjusts the
terms while no live claim relies on them, and `production-close`
closes the record once no claim is in flight. `production-show`
reports the live position: spend, qualifying spend, enhanced
deduction, surrenderable amount (flagged when the loss cap bites),
potential relief, and whether expenditure is locked.

## Categories and expenditure

`taxrelief category-add CODE NAME QUALIFYING_PERCENT` defines a
spend category — cast wages at 100%, venue hire at 50%, catering at
0% — and `category-rate` changes the percentage for future claims
(filed claims keep their snapshot). `category-status` retires a
category. `spend-add CODE PRODUCTION CATEGORY DESCRIPTION SPENT_ON
AMOUNT [--supplier NAME]` records a line; the date must fall inside
the production period. `spend-void CODE REASON` voids a line.
Expenditure locks while a claim is submitted, accepted or paid —
drafting an amendment unlocks it again.

## The arithmetic

Exact integer cents, every step rounded half up:

1. qualifying spend = Σ line amount × category rate (per line);
2. enhanced deduction = qualifying + qualifying × enhancement rate;
3. surrenderable = min(enhanced deduction, surrenderable loss);
4. relief = surrenderable × relief rate.

## Claims

`taxrelief claim-add CODE PRODUCTION` drafts a claim snapshotting
the live lines and figures; a claim with no qualifying spend is
refused, and only one draft may exist per production.
`claim-refresh CODE` re-snapshots a draft after spend or terms
change; `claim-withdraw` abandons one. `claim-submit CODE ON`
files it — never by the person who drafted it. `claim-decide CODE
accepted|rejected ON [--reason TEXT]` decides it, never by the
submitter; rejection needs its reason. `claim-pay CODE ON AMOUNT
REFERENCE` pays an accepted claim for exactly its relief amount.

`claim-amend CODE SUPERSEDES` drafts a new version over a
submitted, accepted, paid or rejected claim, unlocking expenditure
for corrections. Submitting the amendment supersedes the old claim,
and the amendment reports its relief delta against it. After a
rejection, a fresh `claim-add` also works and supersedes the
rejected claim on submission.

## Reports

- `taxrelief category-report [--production CODE]` — live spend and
  qualifying spend by category.
- `taxrelief period-report FROM TO` — claims submitted in a period
  by status, with relief claimed, relief paid and qualifying spend.
- `taxrelief digest AS_OF` — qualifying productions, qualifying
  spend and potential relief, draft/submitted/stale claims,
  accepted-unpaid relief, relief paid, and items needing attention
  (exit 1 while any).

Tax-relief tables are included in export/import (schema 77).
