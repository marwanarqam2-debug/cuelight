# Dynamic pricing

Yield management for the box office: prices move with demand, inside
guardrails the house approved in advance.

## Policies

A pricing policy belongs to one production and carries:

- an **effective window** of performance dates it may price;
- **guardrails**: maximum uplift and maximum discount (basis points),
  plus an optional absolute floor/ceiling price band;
- a lifecycle: `draft -> approved -> active -> retired`.

Rules are editable only in draft. Approval requires at least one rule
and a different actor than the creator. Only one policy per
production may be active over an overlapping window. Retiring a
policy stops all of its price snapshots from applying (tickets
already sold keep their price).

```bash
cuelight pricing policy-add YIELD-OCT HAMLET 2022-10-01 2022-10-31 \
    --max-uplift 50 --max-discount 30
cuelight --actor "Pat Producer" pricing policy-status YIELD-OCT approved
cuelight pricing policy-status YIELD-OCT active --as-of 2022-10-01
```

## Rules

A rule fires when a performance's occupancy — sold plus live-held
seats over its snapshotted capacity — sits inside its band:

```bash
# 10% early-bird discount while the house is at most 30% full
cuelight pricing rule-add YIELD-OCT 0 -10 --max-occupancy 30
# 20% uplift once 70% full, never above $55
cuelight pricing rule-add YIELD-OCT 70 +20 --cap 55.00
```

Rules may target one ticket class (`--ticket-class`) or all of them,
carry a `--priority`, and clamp with `--floor`/`--cap`. An adjustment
outside the policy guardrails is refused. Two rules with the same
scope, same priority and overlapping bands are ambiguous and refused;
otherwise precedence is priority, then class-specific over generic,
then oldest first.

## Quoting and applying

`pricing quote POLICY PERFORMANCE CLASS` previews the arithmetic in
any policy status, writing nothing. Applying snapshots the adjusted
price for a performance/class:

```bash
cuelight pricing apply YIELD-OCT 1 STANDARD
cuelight pricing apply-all YIELD-OCT        # every open performance
cuelight pricing performance 1              # base vs effective
cuelight pricing revert 3                   # back to the class price
```

Sales, holds and exchanges price through the snapshot while its
policy is active. Re-applying supersedes the previous snapshot;
applying the same price twice is refused. A performance outside the
policy window, already started, or whose occupancy matches no rule
cannot be priced. `apply-all` skips unchanged/unmatched classes and
counts them instead of failing.

## Reports

- `pricing report policy CODE` — rules, applied/superseded/reverted
  snapshots, average and extreme changes.
- `pricing report yield PRODUCTION` — occupancy and effective prices
  per open performance, plus the remaining uplift still on the table
  (per-seat change × seats still available).
