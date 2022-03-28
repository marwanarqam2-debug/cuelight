# Subscriptions and memberships

Houses sell commitment: flex passes (a bundle of ticket credits),
fixed series (credits tied to one season) and memberships (a fee for
a standing discount, optionally with credits).

```bash
cuelight subs plan-add FLEX6 "Flex 6" flex_pass 240 2022-09-01 2027-06-30 \
    --credits 6 --max-per-performance 2
cuelight subs subscribe PAT1 FLEX6 Pat pat@example.com 2022-09-15
cuelight subs redeem PAT1 12 2 2022-09-20T10:00
cuelight subs cancel-redemption 1 2022-09-25T10:00
cuelight subs member-price MEM1 50
cuelight subs renew PAT1 2027-07-15
cuelight subs report 2027-06-01
```

## Plans

A plan fixes price, credits, member discount, a per-performance seat
cap, a validity window and optionally a season. Flex passes and fixed
series must carry credits; a fixed series must name its season; a
membership needs a discount or credits. Retired plans keep their
subscribers but take no new ones.

## Subscribers

Buying snapshots the plan's credits. The subscription window runs from
the later of the plan start and the purchase date to the plan end;
buying after the window closed is refused, as is a second active
subscription for the same email on the same plan. Subscribers move
between active, suspended, expired and cancelled (terminal).

## Redemption

Spending credits checks: subscriber active, performance bookable and
inside the subscription window, season match for season plans, enough
credits remaining, and the per-performance cap across live
redemptions. A redemption may reference the box-office order it paid
for. Cancelling before curtain returns the credits; after curtain it
is a no-show and the credits stay spent (a house-cancelled performance
is the exception).

## Renewal and liability

Renewal extends the window by the plan's term length from the later
of the current end and the renewal date, tops credits up by the plan
amount and charges the plan price again. Expired subscriptions may
renew; cancelled and suspended may not. `subs report` shows credits
sold, redeemed and still outstanding (the seat liability), the
redemption rate, revenue, and subscriptions expiring soon with
credits still in hand.
