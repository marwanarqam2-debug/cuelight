# Merchandise and programme retail

The `merch` command group runs the front-of-house shop: products,
stalls, shelf stock, sales, refunds, stock counts and royalty
settlement. Money is integer USD cents; royalty, tax and discounts
are basis points.

## Products and stalls

`merch product-add CODE NAME CATEGORY PRICE` registers a line
(programme, apparel, poster, recording, book, souvenir) with cost,
optional production, family/variant (sizes are separate lines),
royalty and tax rates and a reorder level. Products start `draft`,
go `on_sale`, can be `withdrawn`, and can only be `discontinued`
with no stock anywhere. `merch stall-add VENUE CODE NAME --float`
opens a selling point with its cash float.

## Stock

Stock is held per stall and every movement is ledgered:
`merch deliver`, `merch transfer` between stalls at a venue, sales,
refunds, `merch write-off` (reason plus an approver who is not the
person writing off) and count adjustments. Stock cannot go negative.
`merch stock VENUE STALL` shows the shelf with low-stock flags;
`merch movements` is the ledger.

## Sales and refunds

`merch sell VENUE STALL METHOD SOLD_AT CODE:UNITS[:DISCOUNT%]...`
takes a multi-line sale, optionally against a performance. Lines
snapshot price, cost, royalty and tax; line discounts are capped at
50%. Cash must cover the total and change is computed; card settles
exact; comp needs a reason and an authoriser who is not the seller.
`merch refund SALE PRODUCT UNITS DATE` pro-rates money, royalty and
tax (exact on the final refund), returns units to the shelf unless
`--damaged`, and moves the sale to `part_refunded`/`refunded`.
`merch void` reverses a mistaken sale with a second authoriser.

## Counts and royalty

`merch count-start` snapshots the ledger for a stall (one open count
per stall); `merch count-line` records physical counts;
`merch count-post` writes the variance movements with an approver
who did not count. Royalty accrues per sale line on the discounted
net, reverses on refunds, and `merch royalty` shows the position per
production; `merch royalty-settle` records a payment and refuses to
overpay what is due.

## Reports

- `merch takings VENUE STALL DATE` — takings by method, refunds and
  expected cash (float + cash − refunds).
- `merch margin` — per product: units kept, net, royalty, tax, cost
  and margin, net of refunds and excluding voids.
- `merch royalty` — accrued/reversed/settled/due per production
  (exit 1 while money is due).
- `merch low-stock` — shelves at or below reorder level.

Merchandise tables are included in export/import (schema 64).
