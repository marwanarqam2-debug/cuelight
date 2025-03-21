# Artist agents and commissions

The `agents` command group runs representation: agencies, their
agents, the agreements they sign with artists, the engagements
booked through those agreements, and the commission statements
that turn bookings into money owed.

## Agencies and agents

`agents agency-add CODE NAME [--contact-email EMAIL]` registers an
agency; `agency-status` suspends, reactivates or closes one (with a
reason; closing is final and needs every agreement terminated
first). `agent-add CODE AGENCY NAME EMAIL` registers an agent —
emails are unique — and `agent-status` suspends, reinstates or
marks them left. Suspended agencies and agents sign nothing new and
book nothing new.

## Representation agreements

`agents agreement-add CODE AGENT ARTIST stage|screen|voice|all
COMMISSION_PERCENT STARTS_ON [--ends-on DATE] [--non-exclusive]
[--vat-percent P] [--withholding-percent P] [--runoff-days N]`
signs an artist (a person on the roster) to an agent. Rates are
percentages stored as basis points; commission may not exceed 50%.
An exclusive agreement may not overlap another exclusive agreement
for the same artist in an overlapping scope — `all` collides with
every scope, single scopes only with themselves — counting a
terminated agreement up to its termination date. Non-exclusive
agreements never collide. `agreements` and `agreement-show` report
engagement counts, fees, commission and run-off commission.

`agreement-terminate CODE ON REASON` ends an agreement. Bookings
after the termination date earn no commission under it, but work
booked before termination that plays afterwards still does — the
run-off — provided it starts inside the run-off window (180 days by
default); such engagements are flagged run-off.

## Engagements and the money

`agents engagement-add CODE AGREEMENT TITLE ENGAGER
stage|screen|voice BOOKED_ON STARTS_ON ENDS_ON FEE` books work.
The scope must sit inside the agreement's, and the booking date
inside its term (or, after termination, on or before the
termination date with the start inside the run-off window). The
money is snapshotted in integer cents, each step rounded half up:

- commission = fee × commission rate;
- VAT = commission × VAT rate; withholding = commission ×
  withholding rate (both charged on the commission, not the fee);
- due to the agency = commission + VAT − withholding;
- artist net = fee − commission.

`engagement-complete CODE ON` completes a booking;
`engagement-cancel CODE REASON` cancels one, pulling it off any
draft statement and re-totalling that draft. An engagement on an
issued statement is locked.

## Commission statements

`agents statement-add CODE AGENCY FROM TO` drafts a statement over
the agency's completed, not-yet-statemented engagements booked in
the period; an empty pick is refused. `statement-issue CODE ON`
issues it — never by the person who drafted it.
`payment-add CODE STATEMENT PAID_ON AMOUNT [--method
transfer|cheque|cash|other] [--reference TEXT]` records money
against an issued statement, never beyond the outstanding balance;
the statement flips to paid when the balance clears.
`statement-void CODE REASON` voids a draft or issued-but-unpaid
statement and frees its engagements for a future statement.

## Reports

- `agents top-earners FROM TO [--limit N]` — artists ranked by
  fees booked in the period, with commission and artist net.
- `agents outstanding` — issued-but-unpaid commission by agency,
  oldest statement first (exit 1 while anything is outstanding).
- `agents expiring AS_OF [--within-days N]` — live agreements
  ending inside the window, flagging lapsed ones (exit 1 while any
  has lapsed).
- `agents digest AS_OF` — active agencies, agents and agreements,
  booked engagements and overdue completions, unstatemented
  completed commission, draft statements, money outstanding, and
  items needing attention (exit 1 while any).

Agent tables are included in export/import (schema 76).
