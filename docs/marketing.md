# Marketing

The `marketing` command group tracks campaigns and their channel
spend, promo codes and the revenue they attribute, and press reviews.

## Campaigns and spend

A campaign promotes a production (or the house) over a window with a
budget, walking `draft -> active -> completed` (or `cancelled`).
Spend lines record channel (`print`, `outdoor`, `social`, `email`,
`radio`, `tv`, `partnership`, `other`), amount, date and supplier;
a live campaign refuses spend beyond its remaining budget, and a
completed or cancelled campaign takes no more spend.

```bash
cuelight --actor "Sam Stage" marketing campaign-add HAMLET-PUSH "Hamlet autumn push" 2000 2022-09-01 2022-11-30 --production HAMLET
cuelight --actor "Sam Stage" marketing campaign-status HAMLET-PUSH active
cuelight --actor "Sam Stage" marketing spend-add HAMLET-PUSH outdoor 1200 2022-09-05 --description "Bus shelters"
```

## Promo codes

A promo code carries a percentage (`--percent`) or fixed (`--fixed`)
discount, an optional per-redemption `--cap`, a validity window, a
redemption limit, a minimum basket, and optional campaign and
production scoping. Redeeming computes the discount — percentage of
the basket, capped, never more than the basket itself — and
attributes the basket revenue to the code's campaign.

Redemption is refused when the code is retired, outside its window,
below the minimum basket, scoped to a different production, or out
of redemptions.

```bash
cuelight --actor "Sam Stage" marketing promo-add EARLY20 --percent 20 --cap 30 \
    --campaign HAMLET-PUSH --production HAMLET \
    --valid-from 2022-09-01 --valid-until 2022-10-31 --max-redemptions 100
cuelight --actor "Sam Stage" marketing promo-redeem EARLY20 100 2022-09-10 --production HAMLET
```

## Campaign performance

Each campaign reports budget, spend, redemptions, attributed basket
revenue, discounts given, net (attributed − discounts − spend), cost
per redemption and return on spend (attributed ÷ spend).
`marketing report performance` ranks every campaign by net;
`marketing report channels --since DATE --until DATE` breaks spend
down by channel with shares.

## Press reviews

Reviews record outlet, critic, star rating in halves (0–5), date and
a pull-quote per production. `marketing review-summary PRODUCTION`
derives the average and the four-star-plus share; nothing is typed
twice.

```bash
cuelight --actor "Sam Stage" marketing review-add HAMLET "The Gazette" 4.5 2022-10-03 --critic "Ada Critic" --quote "A triumph"
cuelight marketing review-summary HAMLET
```
