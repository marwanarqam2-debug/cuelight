# Pyrotechnics and stage effects

The `pyro` command group runs licensed pyrotechnicians, effect
stock in magazines, and per-performance firing plans: who may fire
what, how close to the audience, and what is left on the shelf
afterwards.

## Pyrotechnicians

`pyro tech-add CODE NAME trainee|operator|senior_operator
LICENCE_NUMBER EXPIRES_ON` registers a pyrotechnician; licence
numbers are unique. The licence kind caps the hazard class they may
fire: a trainee `1.4S` only, an operator up to `1.4G`, a senior
operator everything including `1.3G` and `1.1G`. `tech-status`
suspends, reinstates or marks someone left (with a reason; leaving
is final). `tech-renew CODE NEW_EXPIRY [--licence-number N]
[--licence-kind KIND]` extends a licence, optionally upgrading the
kind. `techs` and `tech-show` report licence liveness as of a date.

## Effect types

`pyro effect-add CODE NAME HAZARD_CLASS MIN_DISTANCE_CM
[--unit-cost AMOUNT]` defines an effect. Distances are centimetres
from the nearest audience member, and no effect may undercut its
class floor: `1.4S` 100cm, `1.4G` 300cm, `1.3G` 800cm, `1.1G`
2000cm. `effect-status` retires an effect (not while live cues use
it) or returns it to the catalogue. `effects` shows stock on hand,
quarantined and shelf value per type.

## Magazines and stock lots

`pyro magazine-add CODE VENUE NAME [--cap-14s N] [--cap-14g N]
[--cap-13g N] [--cap-11g N] [--location TEXT]` opens a store with a
capacity in units per hazard class. `magazine-capacity CODE
HAZARD N` adjusts one capacity, never below what is already held;
`magazine-close` closes an empty magazine.

`pyro lot-receive CODE MAGAZINE EFFECT QUANTITY RECEIVED_ON
EXPIRES_ON [--supplier NAME] [--unit-cost AMOUNT]` books stock in.
The magazine must take that hazard class and have headroom for the
whole lot; the lot must expire after it arrives. `lots` lists in
expiry order (first-expiry-first-out) with reservations from live
plans and the unpromised balance. `lot-quarantine CODE ON REASON`
holds everything on hand (damage, doubt, recall) unless a live plan
has it promised; `lot-release CODE ON NOTE` returns an inspected,
unexpired lot to stock; `lot-dispose CODE ON REASON [--quantity N]`
destroys quarantined stock, or expired stock, in whole or part.

## Firing plans

`pyro plan-add CODE PERFORMANCE_ID TECHNICIAN` drafts the one live
plan for a performance. The pyrotechnician must be active with a
licence live on the performance date. `cue-add PLAN LABEL EFFECT
LOT QUANTITY DISTANCE_CM [--position TEXT]` adds a cue: the
distance must meet the effect's minimum, the licence must cover the
hazard class, the lot must hold that effect, be active and
unexpired on the night, and the quantity must fit what remains
after every other live plan's reservation. `cue-remove` frees a
draft cue's reservation.

`plan-approve CODE ON` approves the plan — never by the person who
drafted it — re-checking every cue against current stock, expiry,
licence and distances. `plan-cancel CODE REASON` cancels a draft or
approved plan. `plan-fire CODE DATETIME [--actual CUE:FIRED:MISFIRED
...]` fires an approved plan on the performance date: unnamed cues
fired in full, fired and misfired units leave the shelf, the
unspent remainder stays, and any misfire quarantines the lot's
whole remaining stock pending inspection.

## Reports

- `pyro reconcile [--magazine CODE]` — the stock ledger balanced
  against the shelves per lot (received = fired + misfired +
  disposed + on hand + quarantined), with values; exit 1 while any
  lot shows a variance.
- `pyro expiring AS_OF [--within-days N]` — licences and lots
  expired or expiring inside the window, with units at risk
  (exit 1 while anything is already expired).
- `pyro misfires FROM TO` — planned, fired and misfired units over
  a period with the misfire rate, by effect and by pyrotechnician
  (exit 1 while any misfire falls in the period).
- `pyro digest AS_OF` — active pyrotechnicians and expired
  licences, stock on hand and quarantined with value, expired and
  quarantined lots, draft and approved upcoming plans, and items
  needing attention (exit 1 while any).

Pyrotechnics tables are included in export/import (schema 75).
