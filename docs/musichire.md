# Music hire: publisher agreements

The orchestra module tracks the physical parts — copies issued to
players, returned, lost. `musichire` is the commercial layer above
it: the hire agreement with the publisher, and its money.

## Agreements

```bash
cuelight musichire add HAMLET HIRE-1 "Grand Music Library" 2022-09-01 2022-12-31 \
    --per-performance-fee 125 --parts-rental 400 --deposit 500
cuelight musichire link HAMLET HIRE-1 FLUTE-PARTS
cuelight musichire pay HAMLET HIRE-1 deposit 500 --paid-on 2022-09-01
cuelight musichire status HAMLET HIRE-1 active
```

An agreement carries a per-performance fee, a flat parts-rental
charge and a refundable deposit over a date range, and walks
`draft -> active -> closed` (or `cancelled` from draft, once any
held deposit is refunded). A part set belongs to at most one live
agreement, so its charges can never be billed to two publishers.
Activation needs at least one linked part set and the deposit held
in full; deposit lodgements can never exceed the agreed deposit.

## Charges

```bash
cuelight musichire accrue HAMLET HIRE-1 --charged-on 2022-10-05
cuelight musichire charge HAMLET HIRE-1 damage 72.50 \
    --charged-on 2022-10-06 --description "Water damage" --issue-id 3
```

Accrual charges the parts rental once and one per-performance fee
for each performance actually performed inside the agreement
window — scheduled, cancelled and out-of-window performances never
charge, and no performance charges twice. Damage, loss and other
charges are recorded by hand, tied to the part issue when there
is one; an issue from another agreement's parts is refused.

## Payments and the deposit

```bash
cuelight musichire pay HAMLET HIRE-1 payment 97.50 --paid-on 2022-10-07
cuelight musichire pay HAMLET HIRE-1 deposit_applied 500 --paid-on 2022-10-07
cuelight musichire pay HAMLET HIRE-1 deposit_refund 17.50 --paid-on 2022-10-08
```

Every movement is bounded, exact to the cent: a payment cannot
exceed the balance owing, deposit applied cannot exceed the
deposit held or the balance, and a deposit refund returns only
the excess of held deposit over any balance still owing.

## Closure and reports

```bash
cuelight musichire statement HAMLET HIRE-1
cuelight musichire overdue --as-of 2022-12-15 --production HAMLET
cuelight musichire report HAMLET
cuelight musichire status HAMLET HIRE-1 closed
```

Closure is blocked while any linked copy is still out with a
player, while a balance is owing, or while deposit money is still
held — apply or refund it first. Closing therefore always means
the publisher account is truly settled. The statement lists every
charge and payment with the balance; the overdue report names
unreturned copies past their due date (or the agreement end) with
days overdue.
