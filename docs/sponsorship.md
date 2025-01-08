# Corporate sponsorship

The `sponsorship` command group sells term-long commercial
association: a **package** (title, presenting, principal, partner or
supporter tier, a headline value, an inventory cap such as a single
title sponsor, an optional production link and a template of promised
benefits) to a **sponsor** organisation under an **agreement** that
runs for a fixed term. It is distinct from patron giving (individual
donations and production sponsorships under `giving`), grants (funder
programmes), group bookings and hospitality (hosted parties around one
performance). Money is integer USD cents; percentages are basis
points.

## Sponsors and packages

`sponsorship sponsor-add CODE NAME --sector --contact-name
--contact-email` registers a sponsor as a `prospect`; sponsors move
prospect → active → lapsed/blocked (blocking needs `--reason`, and a
blocked sponsor re-enters only as a prospect). A sponsor holding a
signed or active agreement cannot lapse or be blocked, and signing an
agreement promotes a prospect to active automatically.
`sponsor-contact` replaces the contact (and optionally the sector);
`sponsors` and `sponsor-show` list and inspect with committed and
pipeline totals.

`sponsorship package-add CODE NAME HEADLINE_VALUE --tier
--max-available N --production CODE` registers a package in `draft`.
`--max-available` is the inventory cap: how many signed/active
agreements with overlapping terms the package may carry at once (one
for a title sponsor). `package-benefit-add CODE KIND DESCRIPTION
--quantity --unit-value` builds the benefit template (naming rights,
logo placement, tickets, hospitality, advertising, activation); the
template value rolls up against the headline in `package-show`.
Packages go `on_sale` (only once they promise at least one benefit),
can be `withdrawn` and relisted, and never return to draft. Template,
headline (`package-headline`) and inventory (`package-inventory`,
never below slots already held) edits happen while draft or
withdrawn.

## Agreements

`sponsorship agreement-add CODE SPONSOR PACKAGE TERM_START TERM_END
CASH --in-kind VALUE` opens a **draft**. The total (cash + in-kind)
must be positive and at least half the package headline value — a 50%
discount cap, checked against the headline snapshotted at creation,
so later repricing never reopens a negotiated deal. Blocked and
lapsed sponsors cannot open drafts; the package must be on sale.
`agreement-value` renegotiates cash/in-kind while draft or proposed
(the floor still applies, and cash may not drop below instalments
already scheduled).

`sponsorship propose CODE DATE` sends the draft; `decline CODE DATE
REASON` records a refusal. `sign CODE SIGNED_ON` signs a proposal:
the date must not precede the proposal or fall after the term end,
the inventory cap is enforced across overlapping signed/active terms,
the package benefit template is snapshotted onto the agreement as
deliverables due at the term end, and a prospect sponsor becomes
active. `activate CODE DATE` activates once the instalment schedule
sums **exactly** to the cash amount (an all-in-kind agreement needs
no schedule), at most 90 days before the term starts and never after
it ends. `complete CODE DATE` closes an active agreement after the
term ends, marking undelivered benefits missed. `terminate CODE DATE
REASON` ends a signed/active agreement inside its term: benefits
already due become missed, benefits not yet due are waived under the
termination reason, and cash already owed stays payable.

## Benefits

Snapshotted benefits are joined by ad-hoc promises:
`benefit-add CODE KIND DESCRIPTION DUE_ON --quantity --unit-value`
(due inside the term). `benefit-schedule CODE ID DATE --due-on DATE`
schedules inside the term, no later than the due date;
`benefit-deliver CODE ID DATE --quantity N` delivers some or all of
it, always inside the term and never more than remains — partial
deliveries accumulate and the benefit stays scheduled until the full
quantity lands. `benefit-waive CODE ID DATE REASON` waives the
remainder; `benefit-missed CODE ID DATE` marks a benefit missed once
its due date has passed. `benefit-remove` drops an untouched promised
benefit, and `benefits CODE` lists the position with remaining
quantity and value.

## Instalments and payments

`instalment-add CODE SEQ DUE_ON AMOUNT` schedules cash (due within 90
days either side of the term; the schedule may never exceed the cash
total), `instalment-remove` drops one, and
`instalments-generate CODE COUNT FIRST_DUE --interval-days N
--replace` splits the cash into equal instalments exact to the cent,
remainder to the last. The schedule locks at activation.
`instalments CODE --as-of DATE` allocates net payments FIFO by
sequence and derives each state: paid, overdue (due date passed with
money owing, even part-paid), part-paid or unpaid (exit 1 while any
instalment is overdue).

`sponsorship pay CODE KIND AMOUNT DATE REFERENCE` ledgers a `payment`
or `refund` with method and a per-agreement unique reference. Money
moves only on signed, active, completed or terminated agreements (a
terminated deal may still settle); nothing overpays the cash total,
and a refund may not exceed net money paid. Every refund needs
`--reason` and `--approved-by` naming someone who is neither the
agreement's creator nor the person recording it. `payments CODE`
shows the ledger.

## Renewals

Renewal tracking runs on signed/active/completed agreements:
`renewal-status CODE in_discussion|offered|lapsed|none` moves the
pipeline by hand (`renewed` is never set by hand). `renew CODE
NEW_CODE TERM_START TERM_END --uplift-percent P` mints a successor
draft starting after the old term ends, same sponsor and package,
cash and in-kind each uplifted by the exact percentage, linked back
to its predecessor; the old agreement is marked renewed and can never
renew twice. A withdrawn package is grandfathered for its own
renewal; a blocked or lapsed sponsor is not.

## Reports

- `sponsorship valuation --status STATUS` — per agreement and per
  sponsor: cash + in-kind against the headline snapshot (discount),
  benefits promised vs delivered value and the fulfilment rate.
- `sponsorship pipeline` — agreements and value by lifecycle status,
  pipeline (draft + proposed) vs committed (signed + active).
- `sponsorship overdue-instalments DATE` — instalments past due with
  money owing, FIFO allocation applied (exit 1 while any are overdue).
- `sponsorship benefits-due DATE --within-days N` — overdue benefits
  and benefits falling due soon on live agreements (exit 1 while any
  are overdue).
- `sponsorship expiry DATE --within-days N` — signed/active
  agreements ending within N days without a secured renewal,
  including any already past their term end.
- `sponsorship sponsor-summary` — every sponsor with committed,
  pipeline, paid and outstanding money.
- `sponsorship digest DATE` — one-screen position: pipeline,
  committed value, overdue instalments and benefits, expiries in 90
  days and live fulfilment (exit 1 while anything is overdue).

Sponsorship tables are included in export/import (schema 67). Note
the payments ledger table is `sponsorship_agreement_payments`: the
plain name `sponsorship_payments` already belongs to the giving
module's production sponsorships.
