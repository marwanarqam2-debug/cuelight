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
command for machine-readable output.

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
| `audit` | the append-only audit trail |
| `init` | create/migrate the database and report its state |

See [docs/venues.md](docs/venues.md) for the seating-plan rules and
[docs/productions.md](docs/productions.md) for seasons and productions,
[docs/people.md](docs/people.md) for contracts and casting, [docs/rehearsals.md](docs/rehearsals.md) for scheduling and attendance,
[docs/boxoffice.md](docs/boxoffice.md) for sales, holds and refunds,
[docs/stock.md](docs/stock.md) for props and costumes, and
[docs/cues.md](docs/cues.md) for cue sheets,
[docs/subscriptions.md](docs/subscriptions.md) for passes and memberships, and
[docs/show.md](docs/show.md) for show reports and call sheets, and
[docs/foh.md](docs/foh.md) for front-of-house staffing, and
[docs/finance.md](docs/finance.md) for budgets and invoicing, and
[docs/touring.md](docs/touring.md) for touring and freight, and
[docs/portability.md](docs/portability.md) for export, import, backup,
audit queries and the digest, and
[docs/safety.md](docs/safety.md) for safety and compliance, and
[docs/access.md](docs/access.md) for accessibility services, and
[docs/education.md](docs/education.md) for education and outreach,
and [docs/hire.md](docs/hire.md) for venue hire, and
[docs/giving.md](docs/giving.md) for fundraising, and
[docs/marketing.md](docs/marketing.md) for marketing, and
[docs/pricing.md](docs/pricing.md) for dynamic pricing, and
[docs/cover.md](docs/cover.md) for understudy and swing cover,
[docs/waitlist.md](docs/waitlist.md) for ticket returns and the waitlist,
[docs/choreo.md](docs/choreo.md) for choreography safety, and
[docs/musichire.md](docs/musichire.md) for music hire agreements, and
[docs/notes.md](docs/notes.md) for production notes, and
[docs/rig.md](docs/rig.md) for the lighting rig and patch, and
[docs/travel.md](docs/travel.md) for company travel and lodging, and
[docs/groups.md](docs/groups.md) for group sales contracts, and
[docs/patron.md](docs/patron.md) for patron services cases, and
[docs/press.md](docs/press.md) for press nights and reviews, and
[docs/dressing.md](docs/dressing.md) for dressing rooms,
[docs/fx.md](docs/fx.md) for special effects, and
[docs/sound.md](docs/sound.md) for sound and RF, and
[docs/projection.md](docs/projection.md) for projection and video, and
[docs/health.md](docs/health.md) for company health, and
[docs/automation.md](docs/automation.md) for stage automation, and
[docs/sustainability.md](docs/sustainability.md) for sustainability, and
[docs/archive.md](docs/archive.md) for the production archive, and
[docs/licensing.md](docs/licensing.md) for venue licensing, and
[docs/insurance.md](docs/insurance.md) for insurance and claims, and
[docs/volunteers.md](docs/volunteers.md) for the volunteer programme, and
[docs/grants.md](docs/grants.md) for grants and funding agreements, and
[docs/immigration.md](docs/immigration.md) for artist immigration, and
[docs/privacy.md](docs/privacy.md) for privacy governance, and
[docs/armoury.md](docs/armoury.md) for the stage armoury, and
[docs/animals.md](docs/animals.md) for animal performers and welfare, and
[docs/weather.md](docs/weather.md) for outdoor weather operations, and
[docs/surtitles.md](docs/surtitles.md) for surtitles and captions, and
[docs/cloakroom.md](docs/cloakroom.md) for cloakroom and lost property, and
[docs/wigs.md](docs/wigs.md) for the wig, hair and makeup department, and
[docs/merch.md](docs/merch.md) for merchandise and programme retail, and
[docs/literary.md](docs/literary.md) for literary management and new writing, and
[docs/hospitality.md](docs/hospitality.md) for corporate hospitality and premium packages, and
[docs/sponsorship.md](docs/sponsorship.md) for corporate sponsorship, and
[docs/festival.md](docs/festival.md) for festival programming and settlements, and
[docs/commissioning.md](docs/commissioning.md) for new-work commissioning, and
[docs/residency.md](docs/residency.md) for artist and company residencies, and
[docs/governance.md](docs/governance.md) for charity and board governance, and
[docs/parking.md](docs/parking.md) for venue car-park operations, and
[docs/cashoffice.md](docs/cashoffice.md) for the box-office cash office, and
[docs/security.md](docs/security.md) for venue security, and
[docs/pyro.md](docs/pyro.md) for pyrotechnics and stage effects, and
[docs/agents.md](docs/agents.md) for artist agents and commissions, and
[docs/taxrelief.md](docs/taxrelief.md) for production tax relief, and
[docs/settlements.md](docs/settlements.md) for visiting-company settlements, and
[docs/childlicence.md](docs/childlicence.md) for child licensing and chaperones, and
[docs/rf.md](docs/rf.md) for licensed spectrum and RF coordination.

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
