# Production archive and heritage

The archive is what remains when the set is struck: prompt books,
designs, costumes of record, recordings, posters, programmes,
photographs and correspondence, kept as evidence of the work rather
than as working stock or a streamable capture. Every item is
**accessioned** with a number unique and sequential within its
acquisition year (`2026.001`, `2026.002`, ...), carries its
provenance and donor, a condition grade (`excellent` to `fragile`),
an access level (`open`, `restricted`, `closed`) and an
appraisal/insurance value, and lives in a **storage location** with
a hard capacity. Capacity counts every item still held for a
location — an item out on loan keeps its shelf, so a return can
never overflow the store — and a location holding items cannot be
closed.

```bash
cuelight archive location-add store1 "Archive store" 500 \
    --venue GRAND --climate
cuelight archive item-add "Hamlet prompt book" prompt_book STORE1 \
    2022-09-01 --production HAMLET --appraisal 9000.00 \
    --appraiser "Val Valuer"
cuelight archive item-add "Original set design" design STRONG \
    2022-09-02 --source donation --donor "The Designer Estate" \
    --provenance "Designer's studio sale" \
    --appraisal 9000.00 --appraiser "Val Valuer"
cuelight archive item-list --production HAMLET
cuelight archive item-condition 2022.001 2022-10-02 fair "Ruth Archivist"
cuelight archive item-appraise 2022.001 2022-10-01 "Val Valuer" 12000.00 \
    --insurance 10000.00 --method "comparable sales"
```

A donation or bequest must name its donor, and an appraisal its
appraiser; insurance defaults to the appraised value but may
deliberately sit below it, in which case the insurance report flags
the item rather than hiding the gap. Condition checks update the
item's grade and are refused while it is out on loan — the loan
return is that moment.

## Conservation

Treatments walk `proposed -> approved -> in_progress -> completed`,
cancellable only before work starts, one live treatment per item.
Starting requires a named conservator and moves the item into
conservation (it cannot be lent or moved meanwhile); completing
records the actual cost and the condition after, and the item
returns held at its new grade.

```bash
cuelight archive treatment-propose 2022.001 repair 2022-09-10 \
    --estimate 450.00
cuelight archive treatment-approve 1
cuelight archive treatment-start 1 2022-09-12 \
    --conservator "Con Servator"
cuelight archive treatment-complete 1 2022-10-01 525.00 good
cuelight archive conservation-backlog 2022-10-20
```

## Loans

Loans out to exhibitions and institutions walk
`requested -> approved -> out -> returned` (or `rejected` /
`cancelled` before they go). A fragile item never travels, loans
for one item may not overlap approved or out loans, and a loan
runs at most a year. When an item's value exceeds the insurance
threshold ($5,000), approval requires an insurance reference and
cover at least the item's insured value. Checkout records the
condition out; return records the condition in, and coming back in
a worse grade requires damage notes.

```bash
cuelight archive loan-request 2022.001 "City Museum" exhibition \
    2022-10-01 2022-11-01 2027-01-31 --email loans@museum.example
cuelight archive loan-approve 1 --insurance 9000.00 \
    --insurance-ref POL-1
cuelight archive loan-checkout 1 2022-11-01
cuelight archive overdue-loans 2027-02-15
cuelight archive loan-return 1 2027-02-20 fair \
    --damage-notes "Corner creased in transit"
```

## Digitisation and access

Digitisation jobs walk `queued -> in_progress -> completed`
(`failed` jobs may be re-queued), one live job per item, and
completion requires the file URI, its byte size and a SHA-256
checksum — a surrogate without a verifiable checksum is not a
preservation copy.

Access requests are researcher visits. Asking is always allowed,
so a refusal is on record, but closed material is never approved,
restricted material only for a supervised visit, the item must be
held, and the reading room seats eight approved visits a day.
Approved visits close as completed or no-show.

```bash
cuelight archive digitisation-queue 2022.001 pdf 2022-09-15 \
    --operator "Dee Scanner"
cuelight archive digitisation-start 1 2022-09-16
cuelight archive digitisation-complete 1 2022-09-20 \
    archive://hamlet.pdf <sha256> 4096000 --pages 212
cuelight archive access-request 2022.001 "Dr Reader" \
    reader@uni.example "Hamlet staging history" 2022-10-01 2022-10-10
cuelight archive access-approve 1
cuelight archive access-complete 1 2022-10-10
```

## Deaccession

Removing an item from the holdings is deliberately hard. It can
only be proposed for a held item with nothing live against it — no
loan, treatment, digitisation job or approved visit, and never
while on loan — and the item is frozen pending the decision. The
decision must come from someone other than the proposer; rejection
returns the item to held. Completion records the method (transfer,
sale, destruction, return to donor, disposal): a sale must record
proceeds and a recipient, other methods record no proceeds, and a
transfer names where it went. The shelf space is freed.

```bash
cuelight archive deaccession-propose 2022.004 duplicate \
    "Third copy; two retained" 2022-12-02
cuelight archive deaccession-approve 1 2022-12-03   # another actor
cuelight archive deaccession-complete 1 2022-12-06 sale \
    --recipient Collector --proceeds 15.00
```

## Reports

`holdings` counts items by kind and by production with the
appraised and insured totals; `insurance` lists valuable items
that are uninsured or underinsured; `overdue-loans` lists loans
out past due with days overdue; `conservation-backlog` shows open
treatments, their estimated cost and how many held items are poor
or fragile; `digitisation-coverage` shows the digitised share
overall and by kind.

```bash
cuelight archive holdings
cuelight archive insurance
cuelight archive digitisation-coverage
```
