# Environmental sustainability

The house counts what it emits in integer grams of CO2e — quantities in
milli-units, money in cents, rates in basis points, no floats. An
**emission factor** converts one whole unit of a source (a kWh of grid
electricity, a litre of diesel, a passenger-kilometre flown, a kilogram
of waste landfilled) into grams, and carries the dates it is in force.
Ranges for the same source and unit may not overlap, so the factor on any
date is exactly one row or an honest refusal.

```bash
cuelight sustainability factor-add grid26 "Grid electricity 2022" \
    grid_electricity kwh 207 2022-01-01 --effective-to 2022-12-31
cuelight sustainability factor-add flight26 "Short-haul flight" \
    flight passenger_km 255 2022-01-01
cuelight sustainability meter-add GRAND elec1 electricity kwh 2022-09-01 \
    --serial M-100
cuelight sustainability reading-add ELEC1 2022-09-01 10000
cuelight sustainability reading-add ELEC1 2022-10-01 11250
cuelight sustainability activity-add HAMLET grid_electricity kwh \
    2022-10-01 1250.5 "Rig and house power"
cuelight sustainability activity-add HAMLET waste_recycling kg \
    2022-10-02 600 "Cardboard and cans"
cuelight sustainability budget-set HAMLET 300kg --alert-at 80
cuelight sustainability footprint HAMLET
cuelight sustainability waste HAMLET
cuelight sustainability venue-energy GRAND --since 2022-09-01
cuelight sustainability initiative-add led1 "LED rig conversion" energy \
    2022-09-05 --production HAMLET --estimated-saving 2t --cost 4500.00
cuelight sustainability initiative-status LED1 approved 2022-09-07
cuelight sustainability initiative-status LED1 in_progress 2022-09-10
cuelight sustainability initiative-status LED1 completed 2022-10-01 \
    --verified-saving 1.8t --note "Metered against September baseline"
cuelight sustainability offset-buy off26a "Reforest Co" \
    "Highland planting" 2025 300kg 2022-09-15 --price 900.00
cuelight sustainability offset-retire OFF26A 258.854kg 2022-10-05 \
    --production HAMLET --reference RET-1
cuelight sustainability net-position HAMLET
cuelight sustainability offset-ledger
cuelight sustainability budget-list
```

Masses are written `500g`, `12.5kg` or `2t` and stored as exact grams;
quantities are decimals with at most three places (`1250.5` kWh).

## Meters and readings

Each venue utility meter (electricity, gas, water, diesel — each with its
proper unit) takes dated readings. Readings must advance in time, so
periods never overlap, and the dial must not run backwards unless it
wraps at a declared `--rollover-at` point, in which case the wrap is
computed. An estimated reading may not follow an estimated one. The
first reading is a baseline and consumes nothing. When a factor for the
meter's utility is in force on the reading date, the reading carries its
grams; when none is, the grams stay empty and reports name the reading
as unconverted rather than guessing. A retired meter takes no readings.

## Activities, budgets and waste

An **activity** attributes an emission to a production: energy, travel,
freight, materials, waste, water. It converts through the factor in
force on the day it happened and snapshots the grams, so re-pricing
carbon later never restates a past show. A mistaken activity is voided
with a reason (`activity-void`), not deleted, and drops out of every
report.

Each production may carry a **carbon budget** with an alert threshold
(default 80%): `ok`, then `warning` once the threshold is crossed, then
`exceeded` past the budget itself. Revising a budget counts the
revision. Waste activities double as the diversion ledger — recycling,
compost and reuse count as diverted, landfill does not — and `waste`
reports the diversion rate in exact basis points.

## Initiatives and offsets

**Reduction initiatives** walk `proposed -> approved -> in_progress ->
completed` (or `rejected` / `abandoned`). Completing one demands a
verified saving figure and a written verification note: estimated
savings are a hope, verified savings are the report. `initiatives`
totals verified savings against what they cost, per tonne.

**Offsets** are bought in batches (provider, project, vintage, price)
and retired against exactly one production or one season, never more
than the batch still holds — the same tonne cannot neutralise two shows.
`net-position` gives a production's gross, offsets retired and net, and
says when it is carbon neutral; `--season` rolls up the season's
productions plus retirements made against the season itself.
`offset-ledger` is the whole book: bought, retired, held, spend and
price per tonne.

## Reports

`footprint` breaks a production down by category and source with shares,
its budget state, diversion rate and net position. `venue-energy`
divides metered consumption by performed performances on the venue's
stages, in a window if given. `budget-list` ranks every budget by how
much is used, closest to the wire first.
