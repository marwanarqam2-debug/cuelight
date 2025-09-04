# Makeup and prosthetics

The `makeup` command group is the application operation in the
makeup room on the day. The `wig` group owns pieces — wigs, facial
hair, prosthetic pieces — and the looks designed around them; this
group decides which design is applied to whom, by which artist, in
which chair, from which batch of product, with which tools, and
enforces the gates that keep skin and stock safe.

## Designs

`makeup design-add CODE PRODUCTION CHARACTER APPLICATION_MINUTES
[--role CODE] [--designer PERSON] [--removal-minutes N]
[--prosthetic] [--allergen-notes TEXT]` drafts a design for one
character, optionally tied to a scripted role of the production.
Designs walk `draft -> approved -> archived`. Approval is a
separation-of-duties step: the named designer cannot approve their
own design. Only an approved design may be booked into a session,
and archiving is refused while live sessions use it.

## Products, batches and patch tests

`makeup product-add CODE NAME CATEGORY [--unit TEXT] [--patch-test]
[--single-use] [--reorder-level N]` registers a product line.
Categories are `foundation`, `powder`, `paint`, `adhesive`,
`remover`, `prosthetic_material`, `single_use` and `other`.
`makeup batch-add CODE PRODUCT LOT RECEIVED_ON EXPIRES_ON QUANTITY
[--unit-cost AMOUNT]` receives one batch/lot onto the shelf; a lot
is recorded once per product. `batch-status CODE
active|quarantined|discarded` quarantines stock for investigation
(never applied, count kept) or discards it (final, count zeroed).
`product-discontinue CODE` closes a line to new batches.

`makeup patch-test CODE PERSON PRODUCT TESTED_ON pass|fail
[--valid-days N] [--tester NAME]` records a patch test, valid for
180 days by default. The latest test governs: a product flagged
`--patch-test` may only be applied to a person whose latest test
for that product is a pass still inside its validity window on the
session date. A later fail overrides an earlier pass, and an
expired pass is no pass.

## Sessions

`makeup session-add CODE PRODUCTION PERSON ARTIST CHAIR STARTS_AT
ENDS_AT [--design CODE] [--performance ID]` books a subject, an
artist and a chair. Subject, artist and chair are each refused
double-booking against live sessions; back-to-back bookings are
fine. An attached design must be approved and belong to the
production; an attached performance must belong to the production
and the session must end by curtain-up.

Sessions walk `scheduled -> in_progress -> completed`, with
`session-cancel CODE REASON` and `session-no-show CODE` branches
from scheduled. Product is applied and tools are checked out only
while a session runs, and completion is refused while tools are
still checked out.

`makeup apply SESSION PRODUCT QUANTITY AT` applies product,
deducting stock first-expiry, first-out across live batches —
never expired, quarantined or discarded stock. If usable stock
cannot cover the quantity the whole application is refused and
nothing is deducted. Cost lands on the session in exact cents, one
application row per batch touched. `makeup return-product SESSION
PRODUCT QUANTITY` returns unused reusable product to the batches it
came from; **single-use product can never be returned or
reissued**.

## Tools and hygiene

`makeup tool-add CODE NAME KIND [--single-use]` registers a brush,
sponge, applicator, palette or airbrush, clean and ready.
`tool-checkout SESSION TOOL AT` issues only a clean tool to a
running session. `tool-return SESSION TOOL AT` brings it back
dirty — or, for a single-use tool, discarded forever.
`tool-clean TOOL AT METHOD pass|fail` logs a cleaning: a pass makes
a dirty tool clean and issuable, a failed clean leaves it dirty.
`tool-retire CODE` retires a tool that is not checked out.

## Quick changes

`makeup change-add CODE PRODUCTION PERSON FROM TO STARTS_AT
AVAILABLE_SECONDS [--performance ID]` plots a timed transformation
between two looks. `change-step CHANGE SEQUENCE DESCRIPTION
SECONDS [--artist PERSON]` adds ordered steps. A change is feasible
when its steps fit the available window; the margin is always
reported in seconds. `change-verify CODE` refuses a change with no
steps, gaps in the step numbering, a negative margin, or an artist
(or the subject) already committed to an overlapping verified
change. `change-cancel CODE` cancels a planned or verified change.

## Reports

- `makeup patch-report AS_OF [--within-days N]` — governing patch
  tests expiring inside the window, already expired, and latest
  results that failed.
- `makeup stock-report AS_OF [--within-days N]` — expired and
  expiring batches, products at or under their reorder level, and
  shelf versus usable value in cents.
- `makeup plot PERFORMANCE_ID` — the makeup plot for one
  performance: sessions in chair order with designs, applications,
  tools and product cost, quick changes with feasibility margins,
  and any chair overlaps.
- `makeup digest AT` — expiring patch tests and stock, dirty
  tools, infeasible quick changes, and sessions in the next day.
