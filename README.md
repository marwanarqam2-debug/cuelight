# Cuelight

Performing-arts venue and live-production operations, as a single
stdlib-only Python CLI backed by SQLite. Cuelight runs the house side and
the stage side of a theatre together: venues and seating plans, seasons
and productions, casting and contracts, rehearsals, props and costumes,
cue sheets, box office, royalties, front of house, and touring.

New here? Start with [docs/architecture.md](docs/architecture.md) for
how the layers fit together, and [CONTRIBUTING.md](CONTRIBUTING.md)
for the development setup and quality gates.

## Quick start

```bash
pip install .
cuelight --db house.db --actor "Sam Stage" init
cuelight --db house.db --actor "Sam Stage" venue add GRAND "Grand Theatre" --city Cairo
cuelight --db house.db --actor "Sam Stage" stage add GRAND MAIN "Main House" \
    --licensed-capacity 450
cuelight --db house.db --actor "Sam Stage" section add GRAND MAIN STALLS Stalls
cuelight --db house.db --actor "Sam Stage" seat add-row GRAND MAIN STALLS A 24 \
    --accessible 1,24 --companion 2,23
cuelight --db house.db venue list
```

Every mutation requires `--actor` and is written to an append-only audit
trail in the same transaction as the change. Add `--json` before the
command for machine-readable output, `--verbose` for structured
JSON-lines logs on stderr, and run `doctor` to check the database
file itself (see [docs/operations.md](docs/operations.md)).

## Conventions

- **Exit codes:** `0` answered, `1` negative answer (not found, conflict,
  illegal state change), `2` unusable input.
- **Money** is integer USD cents everywhere; the CLI accepts `12.50`.
- **Database** files are created `0600`; schema migrations are append-only
  and upgrade any earlier database in place.
- **Errors** carry stable machine-readable codes (`venue_not_found`,
  `over_licensed_capacity`, ...), shown as `error [code]: message` or in
  JSON as `{"error": code, "message": ...}`.

## Commands

| Group | Purpose |
|---|---|
| `venue` | venues: add, list, show, status (open/dark/closed) |
| `stage` | stages within a venue, with licensed capacity |
| `section` | seating sections (stalls, circle, balcony, box, ...) |
| `seat` | physical seats, generated row by row with accessibility flags |
| `season` | seasons with forward-only lifecycle |
| `production` | productions and their lifecycle state machine |
| `script` | acts and scenes with page/minute roll-ups |
| `role` | characters with casting requirements |
| `person` | company roster by discipline |
| `contract` | engagement contracts with fees and exclusivity |
| `casting` | principal/understudy/alternate/swing casting and gaps |
| `availability` | unavailability records and conflict checks |
| `room` | rehearsal rooms with capacity, piano and mirrors |
| `rehearsal` | sessions, calls, attendance, agendas and reports |
| `performance` | performances, lifecycle and house reports |
| `ticketclass` | ticket classes, section restrictions, repricing |
| `order` | seat-level sales, holds, refunds and exchanges |
| `boxoffice` | hold expiry sweep, best seats, sales summary |
| `stock` | props/costumes: assignments, fittings, care, checkouts, charges |
| `cue` | department cue sheets, locking, execution and calling reports |
| `rights` | licensors, licences, royalty statements and payments |
| `subs` | flex passes, fixed series, memberships and credit redemption |
| `show` | show reports, incidents, performance calls and reliability |
| `foh` | front-of-house shifts, assignments, coverage and payroll |
| `finance` | budgets, variance, invoices, payments and aging |
| `tour` | tour legs, freight shipments and company rosters |
| `data` | JSON export/import, database backup, transfer runs, digest |
| `safety` | risk assessments, hazards, corrective actions, inspections |
| `access` | accessibility provisions, requests, equipment, providers |
| `education` | outreach programmes, sessions, enrolments and fees |
| `hire` | venue hire spaces, clients, bookings, deposits and refunds |
| `giving` | donors, campaigns, donations, pledges and sponsorships |
| `marketing` | campaigns, channel spend, promo codes and press reviews |
| `audition` | audition sessions, slots, panel scores, callbacks, decisions |
| `payroll` | pay rates, timesheets, overtime, pay runs and payslips |
| `concessions` | bar/merch products, FIFO batches, sales, wastage, margins |
| `voucher` | gift voucher designs, issue, redemption, top-ups, breakage |
| `orchestra` | pit chairs, deputies, roster fees, music parts |
| `maintenance` | plant assets, service contracts, work orders, compliance |
| `young` | young performers, performance licences, chaperones, permitted hours |
| `coprod` | co-production partners, pool money, share settlements |
| `capture` | filming, consent gates, streaming windows and sales |
| `pricing` | dynamic pricing policies, occupancy rules, yield reports |
| `cover` | understudy/swing cover, absences, cover fees and board |
| `waitlist` | ticket returns pool, waitlist queue and timed offers |
| `choreo` | fight/intimacy/stunt sequences, consent, checks, clearance |
| `musichire` | publisher hire agreements, fee accrual, deposits |
| `notes` | director/DSM notes sessions, severities, overdue backlog |
| `rig` | lighting positions, fixtures, DMX patch, dimmer loads |
| `travel` | company trips, manifests, rooming, per-diems |
| `group` | group sales contracts, deposits, attrition, settlement |
| `patron` | patron services cases, SLA clocks, escalation, compensation |
| `press` | press nights, embargoes, reviews, pull quotes |
| `dressing` | dressing rooms, allocations, occupants, turnovers, keys |
| `scenic` | scenic workshops, set elements, build tasks, sign-offs, moves |
| `diary` | stage diary holds, options, blackouts, contention, utilisation |
| `fx` | special effects, operator certificates, licensed stores, firing log |
| `sound` | desk channels, wireless packs, RF coordination, soundchecks, handoffs |
| `projection` | surfaces, media assets, playback outputs, content cues, calibration |
| `health` | practitioners, episodes, fitness, appointments, treatment money |
| `automation` | stage machinery axes, plotted moves, inspections, certification |
| `sustainability` | emission factors, meters, carbon budgets, offsets |
| `archive` | accessioned holdings, conservation, loans, digitisation |
| `licensing` | premises licences, conditions, renewals, compliance gate |
| `insurance` | policies, premium instalments, claims, cover gate |
| `volunteer` | volunteer register, onboarding, shifts, expenses |
| `grant` | funders, programmes, applications, awards, tranches, clawback |
| `immigration` | sponsor licences, certificates, visas, right-to-work checks |
| `privacy` | processors, activities, DPIAs, consents, requests, breaches |
| `armoury` | weapon stores, armourers, custody, blank lots, incidents |
| `animals` | animal performers, handlers, welfare gates, appearances |
| `weather` | outdoor weather: forecasts, limits, holds, decisions, proposals |
| `surtitle` | surtitles/captions: scripts, revisions, cues, boards, operators, runs |
| `cloakroom` | cloakroom deposits, lost tickets, lost property, claims, disposal |
| `wig` | wig/hair pieces, fittings, makeup designs, stock, patch tests, care |
| `merch` | merchandise products, stalls, stock, sales, refunds, counts, royalty |
| `literary` | writers, submissions, reader reports, commissions, drafts, options |
| `hospitality` | corporate hospitality spaces, packages, bookings, deposits, invoices |
| `sponsorship` | corporate sponsors, packages, agreements, benefits, instalments, renewals |
| `festival` | festival editions, company submissions, slots, settlements |
| `commissioning` | new-work commissions, milestones, tranches, premieres |
| `residency` | residency programmes, spaces, mentors, budgets, sharings |
| `governance` | trustees, committees, quorum, conflicts, filings, risks |
| `parking` | car parks, permits, sessions, enforcement, EV charging |
| `cashoffice` | till sessions, variance sign-off, banking, card settlement |
| `security` | licensed door staff, patron incidents, bans and appeals |
| `pyro` | pyrotechnicians, effect stock, magazines, firing plans |
| `agents` | artist agencies, representation, commission statements |
| `taxrelief` | qualifying productions, expenditure, relief claims |
| `settlements` | visiting-company agreements, statements, contra, balances |
| `childlicence` | child licences, chaperones, permitted hours, sign-in/out |
| `rf` | spectrum licences, coordinated channels, devices, assignments, interference |
| `contractor` | contractor companies, compliance documents, workers, permits to work |
| `callsheet` | call sheets, working rules, turnaround, meal penalties, overtime |
| `makeup` | makeup/prosthetic designs, patch tests, sessions, tools, quick changes |
| `intimacy` | intimacy scenes, consent, boundaries, riders, closed rehearsals, garments |
| `puppetry` | puppets, certified operators, controls, assignments, maintenance, damage, transport |
| `lasers` | laser units, certified LSOs/operators, shows, cues, zones, measurements, checks, incidents, maintenance, hires |
| `drones` | drone units, licensed pilots, batteries, shows, geofence zones, sorties, weather, checks, incidents, maintenance, hires |
| `power` | generators, distribution boards, cables, circuits, power plans, loads, inspections, earth/RCD tests, fuel, checks, incidents, maintenance, hires |
| `waterfx` | tanks, pumps, certified operators, water plans, rigs, cues, quality tests, dosing, checks, usage, incidents, maintenance, hires |
| `flying` | flying systems, harnesses and load-path hardware, certified operators/riggers, plots, performers, cues, sign-offs, checks, flights, incidents, maintenance, hires |
| `operator` | operator registry and the optional registered-operator mutation gate |
| `audit` | the append-only audit trail |
| `init` | create/migrate the database and report its state |
| `doctor` | database integrity, schema version and size check |
| `metrics` | aggregate operational counts (audit volume, table rows, last mutation) |

## Documentation

- [docs/venues.md](docs/venues.md) — the seating-plan rules
- [docs/productions.md](docs/productions.md) — seasons and productions
- [docs/people.md](docs/people.md) — contracts and casting
- [docs/rehearsals.md](docs/rehearsals.md) — scheduling and attendance
- [docs/boxoffice.md](docs/boxoffice.md) — sales, holds and refunds
- [docs/stock.md](docs/stock.md) — props and costumes
- [docs/cues.md](docs/cues.md) — cue sheets
- [docs/subscriptions.md](docs/subscriptions.md) — passes and memberships
- [docs/show.md](docs/show.md) — show reports and call sheets
- [docs/foh.md](docs/foh.md) — front-of-house staffing
- [docs/finance.md](docs/finance.md) — budgets and invoicing
- [docs/touring.md](docs/touring.md) — touring and freight
- [docs/portability.md](docs/portability.md) — export, import, backup, audit queries and the digest
- [docs/operations.md](docs/operations.md) — doctor checks, structured logs, Docker
- [docs/schema.md](docs/schema.md) — schema layout and migration rules
- [docs/operators.md](docs/operators.md) — operator registry and the mutation gate
- [docs/safety.md](docs/safety.md) — safety and compliance
- [docs/access.md](docs/access.md) — accessibility services
- [docs/education.md](docs/education.md) — education and outreach
- [docs/hire.md](docs/hire.md) — venue hire
- [docs/giving.md](docs/giving.md) — fundraising
- [docs/marketing.md](docs/marketing.md) — marketing
- [docs/pricing.md](docs/pricing.md) — dynamic pricing
- [docs/cover.md](docs/cover.md) — understudy and swing cover
- [docs/waitlist.md](docs/waitlist.md) — ticket returns and the waitlist
- [docs/choreo.md](docs/choreo.md) — choreography safety
- [docs/musichire.md](docs/musichire.md) — music hire agreements
- [docs/notes.md](docs/notes.md) — production notes
- [docs/rig.md](docs/rig.md) — the lighting rig and patch
- [docs/travel.md](docs/travel.md) — company travel and lodging
- [docs/groups.md](docs/groups.md) — group sales contracts
- [docs/patron.md](docs/patron.md) — patron services cases
- [docs/press.md](docs/press.md) — press nights and reviews
- [docs/dressing.md](docs/dressing.md) — dressing rooms
- [docs/fx.md](docs/fx.md) — special effects
- [docs/sound.md](docs/sound.md) — sound and RF
- [docs/projection.md](docs/projection.md) — projection and video
- [docs/health.md](docs/health.md) — company health
- [docs/automation.md](docs/automation.md) — stage automation
- [docs/sustainability.md](docs/sustainability.md) — sustainability
- [docs/archive.md](docs/archive.md) — the production archive
- [docs/licensing.md](docs/licensing.md) — venue licensing
- [docs/insurance.md](docs/insurance.md) — insurance and claims
- [docs/volunteers.md](docs/volunteers.md) — the volunteer programme
- [docs/grants.md](docs/grants.md) — grants and funding agreements
- [docs/immigration.md](docs/immigration.md) — artist immigration
- [docs/privacy.md](docs/privacy.md) — privacy governance
- [docs/armoury.md](docs/armoury.md) — the stage armoury
- [docs/animals.md](docs/animals.md) — animal performers and welfare
- [docs/weather.md](docs/weather.md) — outdoor weather operations
- [docs/surtitles.md](docs/surtitles.md) — surtitles and captions
- [docs/cloakroom.md](docs/cloakroom.md) — cloakroom and lost property
- [docs/wigs.md](docs/wigs.md) — the wig, hair and makeup department
- [docs/merch.md](docs/merch.md) — merchandise and programme retail
- [docs/literary.md](docs/literary.md) — literary management and new writing
- [docs/hospitality.md](docs/hospitality.md) — corporate hospitality and premium packages
- [docs/sponsorship.md](docs/sponsorship.md) — corporate sponsorship
- [docs/festival.md](docs/festival.md) — festival programming and settlements
- [docs/commissioning.md](docs/commissioning.md) — new-work commissioning
- [docs/residency.md](docs/residency.md) — artist and company residencies
- [docs/governance.md](docs/governance.md) — charity and board governance
- [docs/parking.md](docs/parking.md) — venue car-park operations
- [docs/cashoffice.md](docs/cashoffice.md) — the box-office cash office
- [docs/security.md](docs/security.md) — venue security
- [docs/pyro.md](docs/pyro.md) — pyrotechnics and stage effects
- [docs/agents.md](docs/agents.md) — artist agents and commissions
- [docs/taxrelief.md](docs/taxrelief.md) — production tax relief
- [docs/settlements.md](docs/settlements.md) — visiting-company settlements
- [docs/childlicence.md](docs/childlicence.md) — child licensing and chaperones
- [docs/rf.md](docs/rf.md) — licensed spectrum and RF coordination
- [docs/contractors.md](docs/contractors.md) — contractors and permit-to-work
- [docs/callsheet.md](docs/callsheet.md) — call sheets and working rules
- [docs/makeup.md](docs/makeup.md) — makeup and prosthetics
- [docs/intimacy.md](docs/intimacy.md) — intimacy coordination
- [docs/puppetry.md](docs/puppetry.md) — the puppetry department
- [docs/lasers.md](docs/lasers.md) — laser effects safety and operation
- [docs/drones.md](docs/drones.md) — drone and aerial light-show operations

- [docs/power.md](docs/power.md) — temporary electrical power distribution
- [docs/waterfx.md](docs/waterfx.md) — stage water effects safety and operation

- [docs/flying.md](docs/flying.md) — performer flying and wire-work safety

## Development

```bash
python -m pytest -q --cov=src/cuelight --cov-fail-under=90
ruff check src tests && ruff format src tests
mypy src
```

Requires Python 3.10+. No runtime dependencies. See
[docs/architecture.md](docs/architecture.md) for how the layers fit
together and [CONTRIBUTING.md](CONTRIBUTING.md) for the conventions
and quality gates.

## Licence

MIT, Copyright (c) 2022 Marwan Othman.
