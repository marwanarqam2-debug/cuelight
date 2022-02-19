# Box office: performances, classes, holds, sales

## Performances

A performance puts a production on a stage at a curtain time; doors
default to 45 minutes before. Capacity is snapshotted from the
stage's sellable seats when the performance is created. The running
window is the advertised runtime plus 20 minutes per interval (150
minutes when no runtime is advertised), and it cannot overlap another
performance or a rehearsal on the same stage. Preview performances
need the production in tech, previews or running.

Lifecycle:

```
scheduled -> on_sale -> performed
     \-> postponed -> (reschedule) -> scheduled / on_sale
     \-> cancelled
```

Going on sale requires an active ticket class and sellable seats.
Cancelling refunds every sold ticket in full **including** the booking
fee (the house cancelled) and voids holds. Rescheduling keeps tickets
and holds; a postponed performance with sold tickets returns to
on sale.

## Ticket classes

A class prices a production in integer cents, may be restricted to one
seating section (premium stalls), and may cap tickets per order
(concessions). Repricing affects future sales only; sold tickets keep
their snapshot price, which is what makes exchange balances real.
Retired classes cannot sell.

## Holds and sales

Orders are seat-level: seats are named `SECTION:LABEL`. A partial
unique index guarantees a seat is never held or sold twice for one
performance. Holds expire after a chosen number of minutes; expired
holds are released lazily before any sale and by
`boxoffice expire-holds`, and house reports count them as available
as of `--now` without sweeping.

Rules at the till:

- companion seats require an accessible seat in the same order;
  accessible seats require `--accessible-confirmed`; restricted-view
  seats require `--restricted-ack`;
- group orders (10+ seats, named group) get 10% off, 20+ get 15%,
  applied per ticket and rounded half up;
- comp orders require a zero-price class;
- money is integer cents: `total = subtotal - discount + fee`.

`boxoffice best PERFORMANCE COUNT` finds the best contiguous run of
free seats (earliest row, most central run).

## Refunds and exchanges

Refunds follow time to curtain: **72h+ full, 24–72h 75%, inside 24h
nothing** unless a manager override (`--override-percent`) is given.
The booking fee is retained on buyer-initiated refunds. Partial
refunds name ticket ids; refunded seats return to sale immediately.

Exchanges move a whole sold order to another on-sale performance of
the same production, defaulting to the same seats. The new order is
priced at current class prices with group discount re-applied, and
the balance is reported: positive means the buyer owes the
difference, negative means a refund is due.

## Reports

`performance house ID` shows capacity, sold, held, available, gross,
refunded and occupancy, broken down by section. `boxoffice summary
PRODUCTION` rolls the same numbers across the whole run.
