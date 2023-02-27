# Waitlist: ticket returns and allocation

Sold-out nights still move. Patrons hand tickets back into a returns
pool; other patrons queue on a waitlist; the allocation engine
matches the two and makes time-boxed offers.

## Policy

Each production sets how long an offer stays open and the handling
fee kept from a return's credit (defaults: 120 minutes, no fee).
Changing the policy never moves an offer already made or a credit
already given.

```bash
cuelight waitlist policy-set HAMLET --offer-window-minutes 60 --return-fee-percent 10
cuelight waitlist policy-show HAMLET
```

## Returns

```bash
cuelight waitlist return 42 --now 2022-09-30T10:00
cuelight waitlist returns --performance-id 1 --status pooled
cuelight waitlist withdraw 3
```

Returning a sold ticket before curtain refunds the original order
the credit — price paid less the handling fee, exact to the cent —
and pools the seat at its snapshot price for its performance and
ticket class. A pooled return can be withdrawn back to general
sale; one already offered or allocated cannot.

## Joining the queue

```bash
cuelight waitlist join 1 "Queued Patron" --email q@example.com \
    --party-size 2 --tier member --max-price 60 --joined-at 2022-09-30T10:00
cuelight waitlist entries --performance-id 1
cuelight waitlist cancel 5
```

An entry names a party size, an optional ticket class (any class if
omitted), an optional per-ticket price cap, an accessibility need,
and a priority tier: members first, then subscribers, then the
public, first-come-first-served inside a tier. One live entry per
email per performance and class.

## Offers

Allocation runs automatically when a ticket is returned or a patron
joins, and can be run by hand:

```bash
cuelight waitlist allocate 1 --now 2022-09-30T10:00
cuelight waitlist offers --performance-id 1 --status offered
cuelight waitlist accept 7 --now 2022-09-30T10:30
cuelight waitlist decline 7 --now 2022-09-30T10:30
cuelight waitlist expire --performance-id 1 --now 2022-09-30T12:00
```

An offer bundles pooled returns of one class that exactly fit the
party, every seat at or under the price cap. Accessible seats are
reserved for parties that need them, and such a party must receive
at least one. Offers expire after the policy window; declining or
expiring re-queues the entry and cascades the seats to the next
party. A party is never re-offered a seat it already declined or
let expire.

Accepting sells the seats through the ordinary box-office path, so
section, accessibility and restricted-view rules are re-checked by
the same code as a counter sale. The sale prices at the ticket
class's current price; the offer keeps its snapshot total, and any
drift between the two is reported, never hidden. Accepting an
offer past its window expires and cascades it instead of selling.

## Report

```bash
cuelight waitlist report 1 --now 2022-09-30T10:30 --expiring-within-minutes 30
```

Queue depth by tier and class, pool state and value, credits given
and fees kept, offer conversion, and offers expiring soon or
already overdue.
