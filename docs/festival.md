# Festival programming and settlements

The `festival` command group programmes one edition of a festival at
one venue: visiting companies submit shows, accepted shows are
scheduled into slots on the venue's stages, box office is recorded
per slot, and each company is settled against its split, slot fees
and guarantee. It is distinct from productions/box office (the
house's own shows and seat sales), touring (taking a show out) and
venue hire (renting a room): here the unit is a visiting company's
slot in a programmed edition. Money is integer USD cents; the
company's box-office split is basis points.

## Festivals and companies

`festival festival-add CODE NAME EDITION_YEAR VENUE STARTS ENDS
DEADLINE` registers an edition in `draft`, with default turnaround
minutes, default company split percent and default slot fee that
future slots snapshot. The submission deadline must fall on or
before opening day. `festival-status` walks `draft` →
`open_for_submissions` → `programming` → `on_sale` → `live` →
`completed`, with `cancelled` reachable from any live state.
Programming may reopen for submissions, and on-sale may step back to
programming; going on sale needs at least one programmed slot, going
live must fall inside the dates, and completing needs no slot still
upcoming. Cancelling is refused once anything has performed or a
settlement has been issued; otherwise it cancels every upcoming
slot with it. `festival-defaults` changes the defaults while the
festival is still being built; programmed slots keep theirs.

`festival company-add CODE NAME CONTACT_EMAIL` registers a visiting
company (`invited`, `applied` or `confirmed`, with home city/country).
`company-status` moves it between invited, applied, confirmed,
withdrawn and blacklisted: blacklisting needs a reason, and a
company with upcoming slots cannot withdraw or be blacklisted until
those slots are cancelled. Submitting moves an invited company to
applied; acceptance confirms it.

## Submissions

`festival submit CODE FESTIVAL COMPANY TITLE RUNTIME SIZE DATE`
enters a show while the festival is `open_for_submissions` and on or
before its deadline, with genre and an asking guarantee. One live
submission per company, title and festival: a rejected or withdrawn
entry may be resubmitted under a new code. `submission-state` decides
it — `under_review`, `shortlisted`, `accepted`, `rejected` (reason
required), `waitlisted`, `withdrawn`. Acceptance is possible while
the festival is open, programming or on sale; it fixes the agreed
guarantee (defaulting to the asking guarantee) and confirms the
company. Withdrawing an accepted show is refused while it holds
upcoming slots. `waitlist FESTIVAL` shows the queue in promotion
order (earliest submission first) and `promote-waitlisted FESTIVAL
DATE` accepts the longest-waiting show, e.g. after a withdrawal.

## Slots and box office

`festival slot-add CODE FESTIVAL SUBMISSION STAGE STARTS ENDS`
programmes an accepted show onto a stage of the festival's venue,
while the festival is programming, on sale or live. The window must
sit fully inside the festival dates and fit the show's runtime plus
its turnaround. Each slot protects its window extended by its
turnaround on **both** sides, so back-to-back slots on one stage
need a gap of at least the sum of both turnarounds — exactly that
gap is allowed, one minute less is a conflict. The same protection
applies to the company: it cannot be double-booked on another stage
either. Capacity defaults to the stage's licensed capacity and may
never exceed it; a stage with no licence needs an explicit
`--capacity`. Ticket price, slot fee, split percent and turnaround
can be overridden per slot and are snapshotted. `slot-reschedule`
moves an upcoming slot (possibly to another stage) re-validating
every rule; `slot-terms` renegotiates capacity, price, fee, split
and turnaround; `slot-confirm` confirms, `slot-cancel` cancels with
a reason and frees the stage and the company.

`festival boxoffice CODE GROSS TICKETS DATETIME --refunds AMOUNT`
records a slot's final box office. The slot must be performed, or
confirmed with its end already passed — recording then marks it
performed, which is how a live festival closes each show. Tickets
may not exceed capacity and refunds may not exceed gross.
Corrections are allowed until the slot is frozen into an issued
settlement.

## Settlements

`festival settlement-create CODE FESTIVAL COMPANY AS_OF` drafts one
company's settlement. It is refused while the company still has
upcoming slots (unless the festival is over, when unresolved slots
must be resolved first), when the company performed nothing, and
while any performed slot lacks box office. Each performed slot
contributes a line: net is gross minus refunds, the company share
is the split applied to net (half-up, exact to the cent), and the
slot fee is deducted. The guarantee — by default the agreed
guarantees of the company's performed shows — floors the share
before fees, adding a top-up line to the totals. The amount due is
**signed**: positive means the festival owes the company, negative
means slot fees outran the share and the company owes the festival.

`settlement-recompute` rebuilds a draft from corrected box office;
`settlement-issue CODE ISSUED DUE` freezes the lines (a zero amount
due issues straight to `paid`). `settlement-pay CODE AMOUNT DATE
REFERENCE` ledgers a payment in whichever direction the sign
dictates, never overpaying the absolute outstanding, moving the
settlement `issued` → `part_paid` → `paid`. One live settlement per
company per festival: `settlement-void CODE REASON APPROVER` voids
a draft or issued settlement with no payments yet (approver neither
creator nor recorder) so the pair can be reissued under a new code.

## Reports

- `festival schedule FESTIVAL` — the programme by day, then stage,
  chronologically (`--stage`, `--on-date`, `--include-cancelled`).
- `festival utilisation FESTIVAL` — per stage, live-slot minutes
  against the whole festival window, tickets sold against performed
  capacity, and net box office; empty stages appear at zero.
- `festival company-summary FESTIVAL` — per company: submissions,
  slots, tickets, net, share, fees and settlement position.
- `festival settlement-summary AS_OF [--festival]` — exposure both
  ways and overdue settlements (exit 1 while any is overdue).
- `festival pipeline FESTIVAL` — submissions by state and genre,
  acceptance rate of decided entries, and the waitlist.
- `festival digest FESTIVAL AS_OF` — one-screen position (exit 1
  while performed slots lack box office or settlements are overdue).

Festival tables are included in export/import (schema 68).
