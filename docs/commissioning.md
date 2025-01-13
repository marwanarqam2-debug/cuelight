# New-work commissioning

The `commissioning` command group contracts new work: a commissioner
(a venue, company, festival, funder or individual) commissions an
artist (an individual, company or collective, optionally linked to a
roster person) to create a named work against a written brief for a
fee. It is distinct from literary management, where scripts are
submitted to one house and read there: here the unit is the contract
itself, its draft milestones, its payment tranches and its premiere
promise. Money is integer USD cents throughout.

## Parties and proposals

`commissioning commissioner-add CODE NAME CONTACT_EMAIL` and
`commissioning artist-add CODE NAME CONTACT_EMAIL [--person CODE]`
register the two sides. `commissioner-status` / `artist-status` move
a party between `active`, `inactive` and `blocked`: blocking needs a
reason, and a party with live (contracted, in-development or
delivered) commissions cannot be deactivated until they premiere or
are cancelled.

`commissioning create CODE TITLE COMMISSIONER ARTIST BRIEF FEE DATE`
proposes a commission. Both parties must be active, and one
commissioner cannot commission the same-titled work from the same
artist twice while the first is live. `terms` renegotiates fee,
brief or form while proposed — the fee may never drop below the
milestones already scheduled — and freezes once contracted.

## Milestones and tranches

`commissioning milestone-add CODE COMMISSION SEQ TITLE DUE AMOUNT`
schedules a draft milestone (outline, draft, workshop,
rehearsal draft, final) carrying its own payment tranche. Due dates
may not run backwards in sequence order, and the scheduled total may
never exceed the fee.

`transition CODE contracted DATE` is the money gate: milestones must
exist and sum **exactly** to the fee, so every cent is attached to a
dated deliverable before anyone is bound. The lifecycle then runs
`in_development` → `delivered` → `premiered`, with `cancelled`
reachable from any state before the premiere. Delivery needs every
milestone approved or waived (at least one approved); cancelling
needs a reason, a second approver once money has been paid, and
cancels scheduled readings with it.

`milestone-state CODE submitted|approved|rejected|waived DATE` drives
each deliverable. Submission needs a contracted or in-development
commission; approval and rejection need a second pair of eyes (the
decider differs from the submitter); rejection and waiving need a
reason; a rejected milestone may be resubmitted. Waiving releases a
tranche — it is how a reduced scope settles for less than the fee.

`commissioning pay MILESTONE AMOUNT DATE REFERENCE` pays a tranche
against an **approved** milestone only. A payment can never exceed
the milestone's unpaid remainder, may not predate approval, and
references are unique per commission, so the ledger can never
overpay a milestone or the fee; fully approved and fully paid means
payments sum to the fee exactly. `payments COMMISSION` is the ledger.

## Premiere promise and readings

`commissioning premiere CODE --venue VENUE --exclusivity-starts DATE
--exclusivity-ends DATE` promises the premiere. The same work (same
artist, same title) may be co-commissioned for the same venue, but
it cannot be promised to two different venues in overlapping
exclusivity windows; windows that merely touch are fine, and
cancelling releases a promise. The check runs when the promise is
made, when it moves, and again at contracting. `--clear` removes it.
The premiere itself must fall inside its window when one is set.

`reading-add CODE COMMISSION DATETIME [--venue VENUE]` schedules a
workshop reading of the work in progress. The window is protected
for both the venue and the artist — neither can be double-booked,
though back-to-back readings that merely touch are fine.
`reading-reschedule` re-validates the same rules,
`reading-complete CODE AUDIENCE OUTCOME` records the audience
against capacity plus an outcome note, and `reading-cancel` frees
the window.

## Reports

- `commissioning pipeline` — commissions by state and form, with fee
  weight per state.
- `commissioning overdue AS_OF` — pending, submitted or rejected
  milestones past due on live commissions (exit 1 while any is
  overdue).
- `commissioning money` — committed (contracted-or-later fees)
  versus approved versus paid, proposed pipeline money, waived
  tranches, and the per-commissioner position.
- `commissioning digest AS_OF` — one-screen position (exit 1 while
  milestones are overdue).

Commissioning tables are included in export/import (schema 69).
