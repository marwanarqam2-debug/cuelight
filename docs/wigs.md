# Wig, hair and makeup

The `wig` command group runs the wig room: individual pieces,
performer assignments, makeup designs, consumable stock with patch
tests, and care jobs.

## Pieces

`wig piece-add CODE KIND NAME MATERIAL ACQUIRED_ON` registers a wig,
hairpiece, facial-hair piece or prosthetic with colour, lace type,
optional production, purchase price and weekly hire fee (money is
integer USD cents at the domain layer), a lifespan counted in uses
and a cleaning interval counted in uses since the last clean. The
cleaning interval may not exceed the lifespan. Pieces move
`in_stock -> fitting -> assigned -> in_use` through assignments and
back through `cleaning` or `repair`; `wig piece-status` handles
cleaning/repair/stock/retired directly and refuses to retire, clean
or repair a piece with a live assignment.

## Assignments and hygiene

`wig assign PIECE PERSON PRODUCTION ROLE START END` reserves a piece.
The piece cannot be double-booked, one performer cannot wear two
pieces for the same production over overlapping dates, worn-out
pieces (uses at lifespan) and pieces in cleaning/repair/retired are
refused. `wig fitting ID DATE HEAD_MM` records the fitting that must
precede `wig activate ID`; activation is refused when the piece is
due a clean. `wig return ID DATE --uses N` counts the uses, charges
the hire fee by started weeks, and routes the piece to cleaning when
the interval is reached, otherwise back to stock.

## Makeup designs

`wig design-add PRODUCTION PERSON ROLE DESIGNER APPLICATION_MINUTES`
drafts a look with removal minutes, allergen notes and products. One
live design per performer/role/production. `wig design-decide`
approves or archives; the designer cannot approve their own design.
`wig design-archive` archives an approved design (for example after
a recast).

## Stock and patch tests

`wig stock-add` registers consumables with unit cost, reorder level,
expiry date, allergen flags and whether a patch test is required.
`wig stock-move STOCK KIND UNITS DATE` ledgers restock, issue,
return and waste movements. Issuing expired stock is refused, issuing
more than the shelf holds is refused, and patch-tested stock can only
be issued to a named person whose latest patch test
(`wig patch-test`) is a pass still inside its 180-day validity.

## Care jobs and reports

`wig care-add PIECE KIND DUE` schedules a clean, restyle or repair
(one open job per kind per piece) with vendor and cost.
`wig care-done` completes it: a clean resets uses-since-clean and
returns a cleaning piece to stock; a repair may extend the lifespan
(`--lifespan-extension`).

- `wig readiness PRODUCTION` — unfitted assignments, unapproved
  designs, pieces due a clean, performers without an approved design,
  total application minutes. Exit 1 when not ready.
- `wig hygiene AS_OF` — pieces due a clean, worn-out pieces, expired
  and low stock, patch tests expiring within 30 days, overdue care.
- `wig money` — purchase value, live piece value, hire fees charged,
  care costs, makeup movements and shelf value at cost.

Wig and makeup tables are included in export/import (schema 63).
