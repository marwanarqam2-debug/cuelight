# Cloakroom and lost property

The cloakroom is where front of house holds other people's property
and money changes hands in small amounts all evening. The `cloakroom`
group runs both halves of that trust: deposits against tickets, and
the lost-property cupboard behind them.

## Points and deposits

A **point** belongs to a venue with a capacity counted in items, a
separate valuables safe capacity, and its fee schedule: per-item fee,
valuables fee, lost-ticket surcharge, and a per-day storage fee that
must carry a cap. All money is integer USD cents.

A **deposit** takes a ticket code (unique among open deposits at the
point — a collected ticket number can be reused), a category (`coat`,
`bag`, `umbrella`, `valuables`, `other`), an item count, owner and
description, and optionally the performance being attended (which
must be at the same venue). Capacity and safe space are enforced when
the items are handed over, and the fee is computed from the schedule,
per item, valuables at the valuables rate.

```bash
cuelight cloakroom point-add GRAND MAIN "Main cloakroom" 300 \
    --safe-capacity 20 --fee 2.00 --valuables-fee 5.00 \
    --surcharge 3.00 --storage-per-day 1.00 --storage-cap 10.00
cuelight cloakroom deposit GRAND MAIN T1042 coat 2022-08-14T19:05 \
    --items 2 --owner "A. Patron" --description "black wool coat, red scarf"
cuelight cloakroom collect GRAND MAIN T1042 2022-08-14T22:20
```

Collection needs the ticket; **valuables additionally need an
ID-check note** recording what was seen. A point cannot close while
it still holds open deposits.

## Lost tickets and the end-of-night sweep

A patron without their ticket opens a **lost-ticket claim** with
their name and a description of the items. Collection is refused
until a named manager approves — and the manager cannot be the person
who took the claim, nor the claimant. Approval adds the surcharge;
rejection returns the deposit to the rail.

`sweep` moves deposits older than a threshold (default 12 hours) to
`uncollected`. Storage accrues per started day beyond the deposit
day, capped at the point's cap, and is settled on collection. The
`aging` report lists what is held, how old it is, and the storage
accrued so far.

```bash
cuelight cloakroom lost-ticket GRAND MAIN T1042 "A. Patron" "black wool coat, red scarf"
cuelight cloakroom lost-ticket-decide 7 approve "M. Manager"
cuelight cloakroom sweep 2022-08-15T09:00
cuelight cloakroom aging 2022-08-16T09:00
```

## Lost property

Found items are registered with where they were found (venue,
optionally stage and performance), category, description and finder.
**Cash is counted by two people**: the recorder and a different
verifier, and is later released exact to the cent. Retention runs by
category — perishables a day, documents a week, umbrellas a
fortnight, most things a month, electronics two months, cash and
jewellery ninety days.

A **claim** records the claimant, their proof description and the ID
reference seen. One live claim per item; the claimant cannot decide
their own claim; release needs an approved claim and marks the item
claimed. Rejected claims free the item for the next claimant.

**Disposal** needs retention elapsed, no live claim, and an approver
who is not who recorded the item. Method rules: identity documents
only return to the issuing authority or are destroyed; unclaimed cash
is never auctioned, donated or destroyed through this workflow;
perishables cannot be auctioned; auctions record proceeds, other
methods record none. Donations land as their own status.

```bash
cuelight cloakroom found-add GRAND LP1 cash "brown wallet, notes only" 2022-08-14 \
    --cash 47.50 --cash-verified-by "V. Verifier"
cuelight cloakroom claim-add LP1 "A. Patron" "brown wallet, gym card inside" "DL-1234"
cuelight cloakroom claim-decide 1 approve "M. Manager" 2022-08-15
cuelight cloakroom claim-release 1 2022-08-15
cuelight cloakroom dispose LP9 donate "M. Manager" 2022-09-20
```

## Reports

- `cloakroom occupancy GRAND` — items and safe usage per point.
- `cloakroom aging <when>` — uncollected deposits, age, accrued
  storage; exits 1 while anything is held.
- `cloakroom inventory <date>` — stored items by category, cash held,
  and the overdue-disposal list; exits 1 while disposals are overdue.
- `cloakroom money` — collected fees, surcharges and storage, auction
  proceeds, and cash released to claimants.
