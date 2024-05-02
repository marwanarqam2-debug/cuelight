# Animal performers and welfare

Young human performers live in [young.md](young.md) and company
health in [health.md](health.md); animal performers — the panto
dog, the history-play horse, the opera doves — live here, and every
appearance is gated on welfare, not just availability.

A **handler** holds a licence with a species scope (`all`, `dog`,
`cat`, `horse`, `bird`, `livestock`, `exotic`, `other`) and an
expiry; only a handler whose licence is current on the day and
whose scope covers the animal's category may be named on an
engagement, appearance, sign-off or transport. An **animal**
carries species, category, breed, sex, date of birth, weight in
grams, microchip and licence numbers, owner/agency, and its own
welfare limits: appearances per day, consecutive working days
before a mandatory rest, minimum rest days after a full run, and
minimum/maximum working age.

**Veterinary checks** expire (182 days by default). The latest
check on or before a date decides fitness: `unfit` suspends the
animal, `fit_with_conditions` must spell the conditions out, and a
later fit check lifts a vet suspension only when no incident is
open. Checks cannot be backdated past the latest recorded one.

```bash
cuelight animals handler-add h1 "Hana One" LIC-H1 2022-01-01 2028-01-01
cuelight animals animal-add rex Rex Dog dog --born-on 2022-01-01 \
    --weight-grams 20000 --microchip CHIP-1 --handler H1 \
    --owner "Omar Owner" --agency "Stage Paws"
cuelight animals vet-record REX 2022-01-05 --vet "Dr Vet" \
    --expires-on 2027-01-05 --cost 80
```

## Housing and placements

**Housing** (kennels, stables, aviaries) sits at a venue with a
capacity, an optional weight limit, allowed categories and an
inspection regime: a failed inspection quarantines it — nothing
new is placed there, and an animal already inside cannot appear
until a pass is recorded. **Placements** put one animal in one
unit at a time; an appearance needs the animal housed at the
performance's venue on the day, so touring an animal means
recording a transport (below). Recording a new weight that would
bust the current unit's limit is refused until the animal moves.

```bash
cuelight animals housing-add ken1 "Stage-door kennels" GRAND \
    --capacity 2 --max-weight-grams 40000 --category dog --category cat
cuelight animals housing-inspect KEN1 2022-01-10 pass --inspector Licensing
cuelight animals place REX KEN1 2022-08-01
cuelight animals occupancy
```

## Engagements and appearances

An **engagement** contracts an animal and a named handler to a
production for a date range at a per-performance fee (integer USD
cents, entered as `150` or `150.00`), with a rehearsal fee, a
cancellation-fee rate, an optional contracted appearance cap and
an optional exclusivity clause that cuts both ways against
overlapping engagements. Activation re-checks the welfare gates:
animal active, no open incidents, vet check and handler licence
current at the start date.

An **appearance** binds an engagement to a real performance and is
refused unless every gate passes — `animals check` answers the
same question with reasons and exit code 1:

- engagement active, performance in its production and date range,
  not cancelled/postponed/performed, contracted cap not reached;
- animal active, no open incidents, vet check current on the day;
- handler licensed, in date and in scope;
- age inside the working window;
- housed at the performance's venue in non-quarantined housing;
- no duplicate, no overlapping appearance or transport, and the
  handler is not already at an overlapping performance (two
  animals in the *same* performance is fine);
- the daily cap, the consecutive-days cap, and the mandatory rest
  after a full run (four days on, one rest day, then day six is
  fine; with two rest days required, day six is refused too).

```bash
cuelight animals engagement-add eng1 REX HAMLET H1 \
    2022-09-01 2022-09-30 --fee 150 --cancel-fee-percent 50
cuelight animals engagement-activate ENG1 2022-08-15
cuelight animals check ENG1 12
cuelight animals appearance-schedule ENG1 12 --scene-note "Act 2 entrance"
```

Before the show a licensed handler records a **welfare sign-off**
in the twelve hours before curtain: fed, watered, rested and
equipment checked, with any vet conditions explicitly
acknowledged. The checklist is recorded either way — a fail (exit
code 1) leaves the animal off stage with the failed items on
record; a pass moves the appearance to `signed_off`, and only a
signed-off animal can be marked performed, when the fee falls due.

Cancellation fees are tiered by notice: free at a week's notice,
half the contracted rate inside a week, the full rate inside 48
hours. A refusal (the animal will not go on) and a no-show earn
nothing — welfare refusals are never penalised. Cancelling an
engagement cancels its upcoming appearances at the same tiers.

```bash
cuelight animals signoff 1 2022-09-10T18:00 --handler H1
cuelight animals perform 1 2022-09-10T20:00
cuelight animals appearance-decide 2 cancelled 2022-09-18T10:00 \
    --note "Scene cut"
```

## Incidents, retirement and death

**Incidents** — escape, injury, refusal, audience contact,
illness, aggression — suspend the animal at once: no scheduling,
no sign-off. Closing needs clearance from someone other than the
reporter; injury and illness additionally need a fit vet check
dated on or after the incident. Closing the last open incident
lifts the suspension only when the vet check is still current;
otherwise the animal stays suspended until a fresh check passes.

**Retirement** is planned: it is blocked by upcoming appearances
and active engagements, and ends the placement. **Death** is not:
upcoming appearances and transports are cancelled with no fee due,
engagements are cancelled and the placement ends. Both are
irreversible.

```bash
cuelight animals incident-record REX injury 2022-09-10T20:00 \
    --severity major --description "Cut paw on a set edge"
cuelight animals incident-advance 1 closed 2022-09-13 \
    --cleared-by "Dr Vet" --note "Paw healed; set edge padded"
cuelight animals animal-retire REX 2022-10-02 --note "Retired to the owner"
```

## Transport

A **transport** movement takes an animal between venues/housing
with a licensed handler. The destination must fit the animal
(category, weight) and have a place; the window may not overlap a
live appearance or another transport. Arrival re-checks capacity
(the place may have been taken meanwhile), records lateness, and
moves the placement: the old unit ends the day before the new one
opens. A venue-only destination (going home to the owner) ends
the placement on arrival.

```bash
cuelight animals transport-schedule REX 2022-09-11T09:00 2022-09-11T11:00 \
    --handler H1 --to-housing KENA --vehicle "Animal van" --cost 120
cuelight animals transport-depart 1 2022-09-11T09:05
cuelight animals transport-arrive 1 2022-09-11T11:40
```

## Reports

`horizon` lists handler licences, vet checks (including animals
with none) and housing inspections expiring within a window,
overdue first. `load FROM TO` gives appearance load per animal —
appearances, working days, longest consecutive run, fees earned,
scheduled and cancellation fees. `fees` totals animal fees per
production, `open-incidents` lists suspensions oldest first with
whether vet clearance is needed, `occupancy` shows housing places
and occupants, and `history` prints an animal's full record.

```bash
cuelight animals horizon 2022-12-01 --within-days 60
cuelight animals load 2022-09-01 2022-09-30
cuelight animals fees
cuelight animals open-incidents 2022-09-21
cuelight animals history REX
```
