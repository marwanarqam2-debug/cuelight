# Visiting-company settlements

The `settlements` command group handles the money when a visiting
company plays the house: what the box office took, what comes off
the top, what the company is owed, and what the venue recharges.

## Agreements

`settlements agreement-add CODE PRODUCTION COMPANY RUN_FROM RUN_TO
COMPANY_PERCENT [--guarantee AMOUNT] [--vat-percent P]
[--card-fee-percent P] [--levy-percent P] [--contact-email EMAIL]`
registers the deal for one production run. The guarantee is the
least the company takes home for a statement period; the company
percent is its split of net receipts. `agreement-terms CODE
[--guarantee AMOUNT] [--company-percent P] ...` adjusts the terms
while no statement has left draft (draft figures recompute under
the new terms), and `agreement-close` closes the record once no
statement is in flight.

## Statements and the arithmetic

`settlements statement-add CODE AGREEMENT FROM TO PERFORMANCES
GROSS` drafts a statement for one settlement period inside the run;
periods for one agreement never overlap (a withdrawn statement frees
its period). The model is split-after-deductions, exact integer
cents, every percentage rounded half up on the gross:

1. VAT, card fees and levy each come off the gross at their rate;
2. net receipts = gross − VAT − card fees − levy;
3. split share = net × company percent;
4. company share = max(guarantee, split share) — the guarantee is a
   floor, flagged on the statement when it applies;
5. payable = company share − active contra total.

`statement-gross CODE GROSS [--performances N]` corrects a draft's
gross figure. `contra-add CODE STATEMENT KIND DESCRIPTION AMOUNT`
adds a recharge — `staffing`, `equipment`, `marketing` or `other` —
and `contra-void CODE REASON` voids one. Contra lines and the gross
figure lock the moment a statement is issued.

## Lifecycle

`statement-issue CODE ON` issues a draft — never by the person who
drafted it, never before the period end, and never while contra
charges exceed the company share. `statement-decide CODE
agreed|disputed ON [--reason TEXT]` records the company's answer,
never by the issuer; a dispute needs its reason.
`statement-reopen CODE` returns a disputed statement to draft for
correction (unlocking contra), `statement-withdraw` abandons a
draft, and `statement-pay CODE ON AMOUNT REFERENCE` pays an agreed
statement for exactly its payable amount.

## Reports

- `settlements production-report [--production CODE]` — gross, net,
  outstanding and paid by production, with each visiting company.
- `settlements outstanding-report` — every issued, agreed or
  disputed balance, grouped by company.
- `settlements digest AS_OF` — active agreements, draft/stale-draft
  statements (period ended over 14 days ago), issued and disputed
  money (stale disputes flagged), agreed-unpaid balances, money
  paid, guarantee statements, and items needing attention (exit 1
  while any).

Settlement tables are included in export/import (schema 78).
