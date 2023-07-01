# Special effects

Effects are the part of a show that can hurt people, so every step
is gated. An effect — pyrotechnic, flame, firearm blank, haze, fog,
confetti, CO2 jet, laser, strobe — belongs to a production and walks
`designed -> approved -> installed -> retired`. Approval is a
recorded risk sign-off by a named approver, with conditions; there
is no way to approve anonymously or skip the step.

```bash
cuelight fx certificate-add PYE pyro PYRO-123 2022-01-01 2027-01-01
cuelight fx store-add GRAND MAG "Pyro Magazine" 5000 --licence LIC-9
cuelight fx effect-add HAMLET FLASH "Flash pot" pyrotechnic --cue "LXQ 42"
cuelight fx effect-approve HAMLET FLASH SUE 2022-09-01 \
    --conditions "2m exclusion zone"
cuelight fx effect-status HAMLET FLASH installed
cuelight fx batch-add HAMLET FLASH GRAND MAG B1 10 100 2022-09-01 2027-03-01
cuelight fx firing-log HAMLET FLASH 1 PYE fired 2022-09-15T20:40 \
    --batch 1 --units 2
cuelight fx plan HAMLET 2022-09-15
cuelight fx compliance 2022-09-15
```

## Certificates

Whoever fires an effect needs a current certificate for its family:
pyro, flame, firearms, laser or atmospheric (haze, fog, confetti,
CO2 and strobe). An expired certificate is the same as none, and
the firing log refuses rather than warns. `certificate-list
--expiring-before DATE` shows what is about to lapse.

## Licensed stores and batches

Consumables arrive in batches with a unit weight and an expiry, and
live in a licensed store. The total energetic weight in a store may
not exceed its licence limit — receiving a batch that would breach
it is refused — and a store cannot close while it still holds
stock. Expired batches cannot be fired and are named in the plan
and compliance reports while they remain in stock.

## Firing log and incidents

Each performance gets one log entry per effect: fired, misfired or
aborted, by whom, consuming how many units from which batch (stock
decrements, never below zero). The performance must belong to the
effect's production and must not be cancelled. A misfire opens a
high-severity incident automatically, and an open incident blocks
further firings — and retirement — of that effect until it is
resolved in writing. Incidents can also be reported manually
against any firing.
