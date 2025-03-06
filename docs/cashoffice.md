# Box-office cash office

The `cashoffice` command group reconciles the money side of the box
office: till sessions with floats and movements, closing counts with
variance control, banking batches, and card settlements with
chargebacks. Money is integer USD cents throughout.

Box-office orders carry no tender field, so expected money is
derived from the opening float plus recorded movements alone.
Takings reach the till as pay-ins by tender. When a session is tied
to a performance, `session-show` also reports that performance's
order money (completed and partially refunded orders, net of
refunds) for eyeballing; it is never folded into the expected
figures.

## Till sessions

`cashoffice session-open CODE VENUE OPERATOR TILL BUSINESS_ON
OPENED_AT [--float AMOUNT] [--threshold AMOUNT] [--performance ID]`
opens a shift. One live session per operator and per till at a
venue; a linked performance must be at the venue, fall on the
business date, and not be cancelled. The variance threshold
defaults to $5.00.

`movement-add SESSION CODE pay_in|pay_out|refund_payout|safe_drop
AMOUNT OCCURRED_AT [--tender cash|card|voucher|other] [--reference
REF]` records money moving. Safe drops are cash only; refund
payouts and safe drops need a reference. A movement that would take
expected money for its tender below zero is refused. `movements
SESSION` lists them; `sessions` filters by venue, status, operator
and business date.

`session-count CODE COUNTED_AT [--cash A] [--card A] [--voucher A]
[--other A] [--explanation TEXT]` counts each tender (unmentioned
tenders count as zero). Variance is counted minus expected per
tender. A recount replaces the count and clears any sign-off.
`session-explain CODE TEXT` records the written explanation.
`session-signoff CODE SIGNER DATETIME` is the second-person check:
the signer is never the operator, and an over-threshold variance
must be explained first. `session-close CODE DATETIME` closes a
counted session; when the largest tender variance or the total
exceeds the threshold, explanation and sign-off are both required.
`session-void CODE REASON` voids an open session with no movements.

## Banking

`bank-add CODE VENUE BANK_REFERENCE DEPOSIT_ON SESSION...` sweeps
closed sessions at one venue into a deposit. Each session banks its
counted cash less the opening float retained in the safe; a session
with no cash above its float cannot bank, and a session is banked
once only. Bank references are unique per venue. `banks` and
`bank-show` list batches and their sessions.

## Card settlement

`settlement-add CODE VENUE PROVIDER FROM TO GROSS [--fee-percent P]
[--no-chargebacks]` opens an acquirer period. Periods for one venue
and provider may not overlap. Pending chargebacks from earlier
settlements of the same venue and provider are deducted unless
`--no-chargebacks` is given: net = gross - fee (basis points,
rounded half up) - chargebacks, and may go negative when
chargebacks dominate. `settlement-settle CODE ON REFERENCE` marks
it paid, never before the period ends. `settlement-void CODE
REASON` voids a pending settlement and returns its applied
chargebacks to pending.

`chargeback-add CODE SETTLEMENT AMOUNT RECEIVED_ON REASON` records
a chargeback against an earlier settlement, pending deduction from
a later one; chargebacks against a settlement may not exceed its
gross. `chargebacks` filters by status and settlement;
`chargeback-void` voids a pending one, for example after a won
representment.

## Reports

- `cashoffice unbanked [--venue CODE]` — closed-but-unbanked cash
  by venue with the oldest business date, plus expected cash in
  live tills (exit 1 while anything is unbanked).
- `cashoffice variance FROM TO [--operator NAME]` — variance
  history by operator: net and absolute variance, over-threshold
  counts, worst session.
- `cashoffice unsettled [--venue CODE]` — pending settlements by
  provider with gross, fees and net, plus pending chargebacks.
- `cashoffice digest AS_OF` — live tills, sessions still open past
  their performance (or business) date, unbanked cash, unsettled
  card money, and items needing attention (exit 1 while any).

Cash-office tables are included in export/import (schema 73).
