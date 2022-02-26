# Props and costume stock

One register holds props and costumes. Costumes carry a size label
and/or body measurements (chest/waist/hip/inseam in cm) and a laundry
cycle; props carry category and condition. Every item has a
replacement value in integer cents and a storage location.

Item status is a state machine driven by events, not free editing:

```
available -> assigned -> checked_out -> assigned -> available
    |            |             |
    +-> laundry / maintenance <-+   (wear, damage, alteration)
    +-> lost / retired              (manual moves only)
```

## Assignments

An item has at most one active assignment (enforced by a partial
unique index) to a production, optionally for a role and/or a person,
with an optional due-back date. A costume whose last completed
fitting for that person was `too_small`/`too_large` cannot be
assigned to them until it is altered or refitted. Returning a worn
costume sends it to laundry with a care ticket; returning a damaged
item sends it to maintenance with a repair ticket.

## Fittings

Fittings are costume-only, one hour, and neither the costume nor the
person can double-book. Completing a fitting compares the person's
measurements with the costume's: more than 5cm over on any shared
measure suggests `too_small`, more than 8cm under on every shared
measure suggests `too_large`, otherwise `perfect`. The suggestion can
be overridden, and `alteration_needed` opens an alteration care
ticket at the quoted cost and parks the costume in maintenance.

## Care

Care events — laundry, repair, alteration, cleaning, inspection — are
opened and closed explicitly with dates and costs. Props are cleaned,
not laundered. Finishing laundry resets the wear counter and stamps
`last_laundered_on`; finishing other care can record the improved
condition. The item returns to `assigned` if it still has an active
assignment, otherwise `available`.

## Checkouts and charges

Checkout takes an assigned item out for one performance **of the
production it is assigned to**, due back at the performance end by
default. Check-in:

- counts a wear for costumes; hitting `laundry_after_wears` sends the
  costume to laundry with a ticket;
- `damaged` charges **25% of replacement value** and opens a repair;
- `lost` charges the **full replacement value**, marks the item lost
  and closes its assignment;
- `--charge` overrides the computed charge (manager decision).

`stock charges PRODUCTION` totals damage/loss charges and care costs
for a production; `stock overdue --as-of` lists overdue assignments
and checkouts plus laundry-due costumes; `stock report` summarises
the register by kind and status with total replacement value.
