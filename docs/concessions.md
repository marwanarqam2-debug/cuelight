# Concessions and merchandise

The `concessions` command group is the foyer till — bar, snacks,
merchandise and programmes — distinct from props/costume stock (see
[stock.md](stock.md)).

## Products and batches

A product carries a category (`bar`, `snack`, `merch`, `programme`,
`other`), cost and selling price, a reorder level and a perishable
flag. Stock arrives in batches with their own unit cost (defaulting
to the product cost) and supplier; perishable products refuse a batch
without an expiry date. Retired products do not sell; repricing
affects future sales only.

```bash
cuelight --actor "Sam Stage" concessions product-add WINE "House red" bar 9 \
    --cost 3 --perishable --reorder-level 6
cuelight --actor "Sam Stage" concessions batch-add WINE B1 10 2022-09-25 \
    --unit-cost 2.80 --expires-on 2022-10-05
cuelight concessions batch-list WINE
```

Sellable stock on a date is what remains in unexpired batches;
expired stock stays on the books until written off.

## Sales

A sale lists items as `CODE:QTY,...`, optionally against a
performance, with a payment method (`cash`, `card`, `contactless`,
`comp` — comps are free) and a percentage discount. Stock is
allocated first-expiry-first-out across batches, so the sale's cost
is the real batch cost of what left the shelf. A sale that cannot be
filled from sellable stock is refused whole, never part-sold.
Refunding restocks the exact batches the sale drew from and removes
the sale from every report.

```bash
cuelight --actor "Sam Stage" concessions sell WINE:2,PROG:1 2022-10-01 \
    --performance 12 --discount-percent 10
cuelight --actor "Sam Stage" concessions sale-refund 41 2022-10-02 --reason "Wrong order"
```

## Wastage

Wastage writes stock off by reason (`spoilage`, `breakage`, `expiry`,
`theft`, `other`), from a named batch or FIFO, valued at batch cost.

```bash
cuelight --actor "Sam Stage" concessions waste WINE 4 spoilage 2022-10-06
```

## Reports

- `concessions stock DATE` — on-hand vs sellable vs expired per
  product, low-stock alerts against reorder levels, and stock
  valuation by category.
- `concessions expiry DATE [--within-days N]` — batches expired or
  expiring soon, with at-risk value.
- `concessions report performance --performance ID` and
  `report production --production CODE` — transactions, units,
  revenue, cost and margin, split by category and payment method.
- `concessions report period --since DATE --until DATE` — the same
  over a period, plus wastage and margin after wastage.
- `concessions report best --since DATE --until DATE` — best sellers
  by units with line margin.
