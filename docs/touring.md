# Touring and freight

A **tour leg** is one production visiting one venue over a date range,
with a venue fee, an optional box-office guarantee and a company
capacity (0 means uncapped). **Freight** moves the physical show
between venues. The **company roster** puts people on a leg with a
daily allowance.

```bash
cuelight tour leg-add ALEX HAMLET ROYAL 2022-11-02 2022-11-08 \
    --capacity 24 --venue-fee 2000 --guarantee 5000
cuelight tour roster-add ALEX ALICE --daily-allowance 50 \
    --accommodation "Hotel Cecil"
cuelight tour roster-status 1 confirmed
cuelight tour freight-add SET1 HAMLET GRAND ROYAL 2022-10-30 \
    --arrive-by 2022-11-01 --to-leg ALEX --cost 750
cuelight tour freight-item-add SET1 "Castle flat" --quantity 4 \
    --weight-grams 25000 --volume-litres 300 --fragile
cuelight tour freight-status SET1 booked --carrier "Nile Freight"
cuelight tour freight-status SET1 in_transit --on 2022-10-30
cuelight tour freight-status SET1 delivered --on 2022-11-01
cuelight tour leg-status ALEX confirmed
cuelight tour summary HAMLET
```

## Legs

Legs of the same production may not overlap, and the venue must be
open (a dark or closed house cannot receive a tour). A leg walks
`planned -> confirmed -> completed`, or is cancelled from planned or
confirmed. Only planned legs can be rescheduled, and rescheduling
re-checks the overlap rule and every live roster member's conflicts
against the new window. Cancelling is refused while freight tied to
the leg is in transit; completing is refused while inbound freight is
still undelivered.

## Freight

A shipment names its production, origin and destination venues, and
optionally the leg it leaves and the leg it serves — each leg must
belong to the production and sit at the named venue, and freight tied
to a leg must be due no later than the day that leg opens. Items carry
quantity, per-piece weight (grams) and volume (litres) and a fragile
flag, so totals describe a truck, not just a bill.

Shipments walk `planned -> booked -> in_transit -> delivered`.
Booking needs at least one item and a carrier. Shipping cannot predate
the planned ship date, delivery cannot predate shipping, and a delivery
after its `arrive_by` date is flagged late. Once in transit a shipment
cannot be cancelled and its items are fixed; planned or booked
shipments can still be cancelled.

## Company roster

Assigning a person checks, in order: the leg is not completed or
cancelled, the person is active, they are not already on the leg, the
company capacity is not full, and the person is free in the window —
no other live tour leg, no recorded unavailability, and no rehearsal
or performance call for a *different* production (calls for the
touring production itself are the point of the leg). Entries walk
`invited -> confirmed`, or `declined` / `withdrawn`; declining frees
the capacity slot, and re-inviting re-checks capacity and conflicts.
A declined or withdrawn person can be assigned again.

## Money

Allowances are a daily rate times the leg's days, counted for
confirmed members only. A leg's cost is its venue fee plus inbound
(non-cancelled) freight plus confirmed allowances, reported against
its guarantee as a net figure. `tour summary` rolls the whole tour
up — legs, cities, days, peak confirmed company, freight by status
with total weight and volume, and the money — counting each shipment
once from the shipment list, so cancelled freight never inflates it.
