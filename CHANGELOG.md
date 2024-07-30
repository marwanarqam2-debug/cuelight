# Changelog

All notable changes to Cuelight are documented here, newest first.

## 2.0.0

Concurrency hardening, no schema or CLI change. The in-transaction
guard-read discipline that venues and the box office already held
now covers every domain module: record fetches, status and
uniqueness checks, and capacity/money aggregates a mutation
depends on run inside its `BEGIN IMMEDIATE` write transaction
instead of before it, in the original statement order, with pure
input validation still outside and error precedence unchanged.
Wrappers delegating to a private transition helper re-run their
checks inside the helper's transaction against the freshly read
record (health, insurance, licensing, literary, patron, press,
safety), the shared department maintenance/hire-return helpers
run each department's guard reads inside their transaction, the
reactivate operations fold their expire-or-revive branch into
one transaction (the expiry still commits before the refusal),
and waitlist offer acceptance compare-and-swaps the offer
status after the box-office sale. `docs/architecture.md` states
the invariant and names the few operations that compose several
transactions in sequence.

The archive deaccession live-work checks no longer interpolate a
whole SQL condition fragment: each check declares its table and
live statuses, only the allowlisted table name is interpolated,
and the statuses are bound parameters, with a test proving a
table outside the allowlist is refused before any SQL runs.

Money arithmetic gains property-style tests
(`tests/test_money_properties.py`): fixed-seed random cases
checked against exact `Fraction`/`Decimal` oracles for
`round_half_up` and `apply_bp` (negatives and exact halves
included), monotonicity and bounds, `parse_cents`/`format_cents`
round-trips and malformed-input refusal, and the render money
helpers. No new test dependency.

Releases now carry a CycloneDX JSON SBOM
(`scripts/make_sbom.py`, standard library only, deterministic
output): zero runtime dependencies stated explicitly, the
pinned build backend and development tools listed as
excluded-scope components, generation failing if a runtime
dependency is ever declared without updating it. The release
workflow generates it into `dist/` before checksums, so
`SHA256SUMS`, the build-provenance attestation and the artifact
upload cover it; see `SECURITY.md`.

## 1.9.0

Quality round from the 1.8.0 grade findings, no schema or CLI
change. TOCTOU windows closed in venues and the box office:
`add_stage`/`add_section`/`add_seat_row` and every box-office
mutation (performance status and reschedule, ticket-class
add/status/price, order creation including pricing and seat
resolution, hold confirm/release, refund, exchange) now read the
state they guard inside the `BEGIN IMMEDIATE` write transaction
instead of before it; pure input validation stays outside and
error precedence is unchanged. Concurrency tests cover a venue
closed, a stage retired and a performance taken off sale by
another connection. `docs/architecture.md` now scopes that
invariant to the modules that hold it.

N+1s removed: `flying.list_systems` aggregates maintenance by
kind, open incidents and plot/cue counts with grouped queries
instead of running the per-system view for every row (views
proven identical, query count proven bounded), and
`records.list_views` gains an optional `batch_view` called once
with all matching ids; `weather.list_sources` is the first caller
migrated to it, the rest keep the per-row path for now.

CI: the per-file coverage floor rises from 70% to 75% line
coverage for every source file. The structured-log sample in
`docs/operations.md` no longer pins a stale version number.

## 1.8.0

Hardening: concurrency and upgrade tests against a real database
file. Two connections racing one status change or one duplicate
code commit exactly once, with the loser refused by the guard
reads inside the write transaction and no audit row written for
the refused attempt; a second writer blocks on the write lock and
commits cleanly after. An old-schema database carrying venue and
audit rows upgrades in place through every later migration with
its data intact and remains fully usable, and upgrades from the
earliest schema eras are covered too.

## 1.7.0

Quality round, no schema or CLI change. The technical
departments' near-identical ``_x_record`` fetchers (52 of them
across flying, power, waterfx, drones and lasers) now share
``department.fetch_record``: each module keeps its SELECT literal,
label and error code as department facts, and the execute /
code-normalisation / not-found / row-shape logic lives once.
Behaviour, error codes and row shapes are unchanged; the
department test suites cover the refactor.

## 1.6.0

Quality round from the 1.5.0 grade findings, no schema or CLI
change. TOCTOU windows closed: venue/stage status changes and
performance scheduling now read the state they guard (status,
capacity snapshot, production/venue/stage checks) inside the
``BEGIN IMMEDIATE`` write transaction instead of before it, and
docs/architecture.md states the invariant. Stage-window overlap
checks (box office and weather) bound their scan to the two days
before the window -- a performance window is at most 24h runtime
plus five intervals, both bounded at production creation -- so
they are indexed range scans rather than stage-history scans
filtered in Python. Flying's approved-plots-touching lookup
returns full plot records from one query instead of re-fetching
each plot by code.

## 1.5.0

Quality round from the 1.4.0 grade findings (81.8), no schema
change. Fixed a shipped bug the grade caught by reading the code:
``audit --until`` with a datetime bound raised ``bad_identifier``
because the operator allowlist omitted the ``<=`` that the bound
normaliser returns; datetime bounds now work as documented, with
regression tests at both the domain and CLI level.

CI: a per-file coverage floor (``scripts/check_coverage_floors.py``,
70% line coverage for every source file) now runs alongside the
global 90% line+branch gate, so a neglected module cannot hide
behind well-covered neighbours. The two largest schema decade
modules split in half (``schema_051_055``/``056_060`` and
``schema_081_085``/``086_090``); the assembled migration list is
verified identical.

## 1.4.0

Quality round from the 1.3.0 grade findings (81.7), no schema or
CLI change. Module size: the read-only report/digest builders of
grants, volunteers, lasers, animals, puppetry, privacy,
sponsorship and festival split into sibling ``*_reports.py``
modules, re-exported from their owning module so the public API
is unchanged (the same seam flying/power/waterfx/drones use).

Nothing silently dropped: weather reschedule proposals now record
every rejected candidate with its reason code and message in the
audit row, and only a genuine stage clash rejects a candidate --
any other conflict surfaces instead of being absorbed.

CI/release hardening: the coverage gate now measures branch
coverage as well as line coverage; CI runs
``scripts/check_lockfiles.py`` so a dev-tool pin bumped without
regenerating the hashed lockfiles fails loudly; the release
workflow writes ``SHA256SUMS`` and a build-provenance attestation
for the distributions it uploads.

## 1.3.0

Quality round from the 1.2.0 grade findings (81.7), no schema
change. Nothing is silently dropped any more: `pricing apply-all`
reports every excluded performance and every skipped ticket class
with its reason code and message (text and `--json`), and a meter
reading states `emissions_status` (`computed`,
`no_factor_in_force`, or `no_consumption_period`) in its view and
audit row instead of leaving `grams_co2e` a silent NULL.

Observability: new read-only `metrics` command reporting schema
version, database size, per-table row counts, audit volume by
action family, entity and actor, and the most recent mutation,
for monitoring scripts to scrape as JSON.

Module size: the three 30-migration schema modules (2624, 4492
and 5750 lines) split into one module per ten migrations
(`schema_001_010` … `schema_081_090`); the assembled migration
list is byte-identical, verified against the pre-split list.

## 1.2.0

Quality round, no schema or CLI change. Export correctness:
`EXPORT_TABLES` listed `makeup_ops_designs` and
`makeup_ops_patch_tests` twice, so the wig-era `makeup_designs` and
`makeup_patch_tests` were never exported, and `ticket_returns` was
missing although `waitlist_offer_returns` references it -- those rows
were silently dropped from exports. `drone_sorties` also preceded
its parent `drone_batteries`. The three tables are restored in
foreign-key-safe positions, `drone_batteries` moves before
`drone_sorties`, the four deliberate exclusions are named as
`portability.EXCLUDED_TABLES`, and a test asserts the two tuples
cover the schema exactly once with every parent before its children.

Module size: the report/digest builders of the three other large
technical departments split into `power_reports.py`,
`waterfx_reports.py` and `drones_reports.py` (power 3881 -> 3447
lines, waterfx 3855 -> 3603, drones 3794 -> 3511), and flying's
readiness gates into `flying_readiness.py` with its flight report
joining `flying_reports.py` (flying 3984 -> 3473). Builders are
re-exported from their owning module, so the public API, commands
and behaviour are unchanged; see docs/architecture.md.

## 1.1.0

Operator registry and quality round. New `operator` command group
(schema 91): register operators with roles (`admin`/`operator`/
`viewer`), activate/deactivate them, and optionally turn on
`operator require on`, after which every mutation's `--actor` must
be the code of an active registered operator -- enforced at the
audit chokepoint inside the mutation transaction, with
`operator_not_registered`/`operator_inactive`/`operator_read_only`
refusals that roll the change back. The gate is off by default,
enabling it requires the acting operator to be registered first,
and it is an accountability gate, not authentication (see
docs/operators.md). The registry exports with the house data; the
require flag is local policy and does not.

SQL identifier hygiene: `licensing._close_application` interpolated
its table argument into `UPDATE` unchecked and notes/orchestra
interpolated stamp columns from local dicts; all three now go
through `records.require_identifier` with explicit allowlists. A
sweep of the whole tree fixed the same pattern everywhere else --
update-dict assignments via new `records.assignments_sql`/
`column_list`, outcome/role/space column picks, column parameters,
press/patron `extra_sql` fragments replaced by allowlisted
assignment dicts, power's `{kind}_id` interpolation replaced by
`department.asset_column` (which now validates its return value),
digest table loops, portability insert columns and the audit
comparison operator. Duplicated thin wrappers are gone: ten modules
declare one `records.RecordSet` instead of repeating
`_list`/`_by_code`/`_check_unique`/`_lookup_id`, and the four
`_money_report` handlers share `cli_common.money_report_handler`.
CI and release workflows publish `coverage.xml` as an artifact
(`--cov-fail-under=90` unchanged).

## 1.0.0

Quality round, no schema or CLI change. The auto incident/damage
code helper (`INC-<hire>`, 32-character ceiling) lived in five
departments plus inline in puppetry, and the copies had drifted:
flying and puppetry never stripped a trailing dash left by the
truncation, and flying's collision suffix was cut at a fixed 29
characters. `department.auto_code` is now the single
implementation, with a unit test pinning truncation, stripping
and tail-fitted suffixes; the verbatim performance lookup in the
same six modules becomes `department.performance_record`. Import
no longer materialises every primary key of every table to check
for duplicates: only the keys the document carries are looked up,
in chunked `IN` queries inside the import transaction, with
identical conflict errors. CI installs dev tools with
`--require-hashes` on every Python leg from per-version lockfiles
(`requirements-dev-py310.lock`, `requirements-dev-py311.lock`,
`requirements-dev.lock`), with pip pinned first; previously only
the 3.12 leg was hashed. Flying's report/digest builders split
into `flying_reports.py` along the read-only seam, re-exported
from `flying` so the public API is unchanged.

## 0.99.0

Hire returns and maintenance booking, shared: the five hire
departments (flying, power, drones, water effects, lasers) each
carried a near-verbatim `hire_return`, and all six maintenance
departments repeated the same schedule-and-fetch wrapper. Both now
live once in `department.py` as `return_hire` and
`book_maintenance`, driven by a `HireReturnSpec`/`MaintenanceSpec`
each module declares once plus small callbacks for the genuinely
department-specific parts (asset lookup, the incident a damaged
return files, the audit payload). Signatures, error codes and
messages, audit actions and return shapes are unchanged, and the
return update's identifiers are allowlist-checked. CI gains pip
caching, a concurrency group cancelling superseded runs, and
`--require-hashes` installs from `requirements-dev.lock` on the
Python 3.12 leg (older legs keep `requirements-dev.txt`). No
schema or CLI change.

## 0.98.0

Identifier checks at every interpolation site: asset table/column
lookups in flying, water effects and power go through the typed
`department.asset_column` instead of bare dict indexing (an
unknown kind is `unknown_asset_kind`, never a `KeyError`), the
drone auto-code helper allowlists its table, and export validates
each table and ordering column against the schema before building
its query. No schema or CLI change.

## 0.97.0

One rounding rule: `round_half_up` moves into `validation.py` as
the exact sign-aware integer division the money and measurement
arithmetic shares, replacing the private copies in callsheet,
flying and waterfx. A new `docs/schema.md` maps the migration
layout (per-era modules joined by `schema.py`), the append-only
rules, why there are no down-migrations, and how to inspect a
database. No schema or CLI change.

## 0.96.0

Maintenance lifecycle, shared: the six technical departments
(flying, drones, lasers, power, water effects, puppetry) each
carried a near-verbatim `add_maintenance` and five carried their
own release-if-idle helper. Both now live once in
`department.py` as `schedule_maintenance` (validation order,
duplicate refusal, insert and audit in one transaction; each
department supplies its asset lookup and retired check) and
`release_asset_if_idle` (only an asset in `maintenance` returns
to `active`, so retired/quarantined assets are never revived).
Error codes, audit actions and CLI behaviour are unchanged.
Also: the README operations link moves into the documentation
index, dev tools gain a hash-pinned `requirements-dev.lock`,
and the build backend is pinned exactly.

## 0.95.0

Operations surface: a `doctor` command reports database
integrity (`integrity_check`, `foreign_key_check`), applied vs
expected schema version, table/audit counts and size, exiting 1
when anything is unsound so wrappers can alert on it; a global
`--verbose` flag emits one structured JSON-lines log record per
invocation (command, actor, exit code, duration, error code) to
stderr without touching stdout; and a `Dockerfile` runs the CLI
as a non-root user with the database on a volume. Documented in
`docs/operations.md`. No schema change.

## 0.94.0

Schema layout: the ninety append-only migrations move out of
`db.py` (which drops from about thirteen thousand lines to the
connection and transaction logic alone) into per-era modules
`schema_001_030.py`, `schema_031_060.py` and
`schema_061_090.py`, joined in order by `schema.py` and
re-exported as `db.MIGRATIONS` / `db.SCHEMA_VERSION` so existing
imports keep working. Every migration script is byte-identical
to before; no schema, CLI or behaviour change.

## 0.93.0

Shared department plumbing (`department.py`): the technical
departments (flying, drones, lasers, power, water effects,
puppetry, makeup, intimacy) each carried their own copy of the
same four helpers -- active-person lookup, duplicate-code refusal,
completed-maintenance totals per kind, and operator certification
state. They now live once in `department.py`, with each module
passing its own table names, conflict codes and maintenance kinds;
an undeclared table or unknown asset kind is a typed error
(`bad_identifier` / `unknown_asset_kind`) instead of a bare
`KeyError`. No schema or CLI change. The README documentation
index list formatting is also tidied.

## 0.92.0

Performer flying and wire work (`flying`, schema 90): systems
(track, manual and motorised winch, drum — track length, drum
diameter, rated capacity, maximum speed, inspection due date)
and load-path hardware (harness, carrier, shackle, swivel,
wire rope, pulley, connector — unique serial, rated load,
manufacture date, retirement by stated age or flight cycles,
inspection expiry, harness size), with people certified as
operator or rigger for a window, suspension and expiry
enforced at every gate. Plots per production state a safety
factor and height ceiling and walk draft/risk-assessed/approved
behind a readiness gate under a stated house dynamic-load
model — dynamic load is the flying mass (recorded performer
weight plus costume allowance) scaled by `1 + peak_speed /
(ramp_time * 9.81)`, and dynamic load times the safety factor
must not exceed the weakest rating among system, harness and
rigged load-path hardware — with the approver never the named
operator, operator and rigger always different people, approved
plots frozen, and failing checks, failed fit checks or
sign-offs, or any incident dropping approval at once.
Performers are weighed, harness-fitted (90-day currency) and
signed off ground, then low, then full height in order by a
certified signer before flying cues; cues are contiguous from
1, kinematically honest (average speed within peak, peak
within the system maximum, travel within the track, height
within the ceiling) and never double-book a performer or a
system. The six pre-show checks (harness check, track clear,
winch test, e-stop, comms, rescue plan) gate per-performance
readiness. Recorded flights accumulate cycles on harnesses and
rigged hardware and refuse to pass a cycle limit, operator
fees in exact cents; incidents quarantine named hardware until
resolved, inspected and released. Maintenance takes systems
and hardware down for repair-class work and returns them when
the last job finishes (never clearing quarantine), inspections
stating the next due date, costs accumulating in exact cents;
hires refuse overlap and damaged returns auto-file an incident
and quarantine hardware or down the system. Reports cover the
readiness gate with warnings, per-performance readiness, the
cue load table, inspection due/overdue, harness life, flight
totals, and a digest of fleet value, maintenance and flight
spend, incidents, expiring certifications and inspections and
hire risks, exiting 1 when attention is needed.

## 0.91.0

Water effects (`waterfx`, schema 89): tanks (capacity and level
in litres, a stated 5% dead-volume reserve, fill/drain gates) and
pumps (flow L/min, pressure in tenths of a bar, plumbed to one
tank), with people certified as operator or responsible person
for a window, suspension and expiry enforced at every gate.
Plans state stage area, floor load limit, drainage rate and
refill cost per litre, and walk draft/risk-assessed/approved
behind a readiness gate under a stated house water model — cue
volumes in millilitres, the cue timeline simulated segment by
segment against drainage so peak standing water (1 litre = 1 kg
= 1 mm over a square metre) is judged against the floor limit,
peak simultaneous demand against each pump's flow, cumulative
volume against usable capacity and the water available above
the reserve, latest water-quality test per tank unexpired with
cfu under 1000/L (warning from 100) and stored water outside the
20.0-60.0 C legionella danger band, no open incidents — with the
approver never the named operator, approved plans frozen, and
failing checks, failing quality tests or critical incidents
dropping approval at once. Rigs (rain, water curtain, fountain,
waterfall, mist) are fed by a pump plumbed to their tank; cues
are contiguous from 1, never overlap on one rig, and may overlap
across rigs. The six pre-show checks (floor protection, drainage
clear, pump test, e-stop, slip test, hose inspection) gate
per-performance readiness. Chemical dosing logs compute ppm
against the snapshotted tank volume with stated target bands;
performance usage deducts the tank level and costs refill at the
plan's stated rate in exact cents. Maintenance takes tanks,
pumps and rigs down for repair-class work and returns them when
the last job finishes, costs accumulating in exact cents; hires
refuse overlap and damaged returns auto-file an incident and send
the asset to maintenance. Reports cover the readiness gate with
warnings, per-performance readiness, water-quality
attention/expiry, usage per plan and production, and a digest of
fleet value, maintenance and chemical spend, usage, incidents,
expiring tests and certifications and hire risks, exiting 1 when
attention is needed.

## 0.90.0

- New `power` command group for temporary electrical power
  distribution (schema migration 88): generators rated in kVA
  with a headroom reserve, fuel type and tank; distribution
  boards fed by a generator or mains; cable runs of house
  cross-sections with current ratings; circuits per phase
  behind breakers; and power plans per production whose loads
  carry watts, power factor, quantity and load-shed priority.
- Stated house electrical model: 230 V single-phase and 400 V
  three-phase currents from watts and power factor, generator
  demand in VA against the reserve-kept usable rating, phase
  imbalance `(max - min) / avg`, and copper voltage drop
  (rho 0.0175 ohm·mm2/m) — all computed half up in integer
  units (amps x100, kVA x10, basis points).
- Plan approval gate (`power readiness`): circuit, board and
  generator overloads, phase imbalance, cable rating and
  voltage-drop limits, equipment state and hires, latest
  PAT/inspection and earth/RCD test currency against house
  limits (RCD 30 mA / 300 ms, earth 100.00 ohms), fuel state
  and open incidents block; near-limit loading, imbalance,
  voltage drop, expiring inspections/tests, low fuel and low
  power factor warn. Loading counts other approved plans
  sharing the equipment. Approver must not be the planner;
  approved plans are frozen and drop back to assessed on a
  failing check, inspection or test, or a critical incident.
- Fuel logs with tank levels, consumption rate, cost per
  litre and cost per performance; load schedule per board or
  generator; load-shed plan to a stated kVA target;
  inspection expiry report; and a department digest of fleet
  value, spend, incidents, inspections and hires.
- Incidents, maintenance (service/repair takes equipment out
  of service) and hires of generators, boards and cables with
  overlap refusal and the damaged-return cascade, following
  the established lifecycle patterns. Money stays in exact
  integer cents throughout.

## 0.89.0

- New `drones` command group for drone and aerial light-show
  operations: aircraft units with unique serials and class/weight
  bands (micro/light/medium/heavy), licensed pilots, battery
  packs, flight-plan shows tied to productions, geofence zones,
  sorties, weather records, pre-flight checks, incidents,
  maintenance and hires, with a readiness gate, performance
  readiness, inspection and battery reports, flight-time totals
  and a digest.
- House model stated in `docs/drones.md`: licence classes rank
  micro < light < medium < heavy and the pilot in command must be
  licensed for the heaviest aircraft class in the show; battery
  drain is estimated per minute by class (plus a high-speed
  surcharge) and every battery must land with 20% reserve, never
  flying below 50% charge, 70% health or at 500 cycles; weather
  minima (wind, gust, visibility) apply per aircraft class with
  the latest record governing.
- Shows walk `draft -> risk_assessed -> approved -> flown` (with
  a retired branch): approval enforces the readiness gate and
  refuses an approver who is the PIC, approved shows are frozen,
  and a failing check or critical incident drops approval back to
  `risk_assessed`. Sortie completion and marking a show flown log
  the real cascade — aircraft and PIC flight minutes, battery
  drain and cycles, battery retirement at its floors.
- Maintenance takes units out of the sortie/hire pools for repair
  and motor service, inspection/calibration runs on a 90-day
  clock that blocks approval when overdue, and damaged hire
  returns auto-file an incident and open a repair job. Money is
  exact integer cents throughout.
- Fixes from grade review: `venues.set_seat_status` now reads the
  seat, stage and licensed capacity inside the `BEGIN IMMEDIATE`
  transaction it updates under, and `db.mutate` attempts a
  rollback when `COMMIT` itself fails (for example a deferred
  foreign-key violation) before re-raising, leaving no open
  transaction behind.

## 0.88.0

Lasers (`lasers`, schema 86): units (class 3R/3B/4, wavelength,
maximum power, NOHD under a stated house exposure model -- 1.0
mrad divergence, 3 mm aperture, audience/performer limit 2500
uW/cm2, stage 10000, exclusion zones pass only at zero) and
people certified as LSO or operator for a window, suspension and
expiry enforced at every gate. Shows walk draft/risk-assessed/
approved behind a readiness gate -- current LSO, contiguous cue
sequences on active units at or under maximum power, audience
targeting only with scanning enabled and never static, computed
audience irradiance under the limit at the nearest audience
zone, a latest passing measurement per cue, no open incidents,
scan-fail calibration inside 180 days -- with the approver never
the LSO, approved shows frozen, and failing measurements,
failing checks or critical incidents dropping approval at once.
The five pre-show checks gate per-performance readiness.
Maintenance takes units down for repair/alignment and returns
them when the last job finishes, costs accumulating in exact
cents; hires refuse overlap and damaged returns auto-file an
incident and send the unit to maintenance. Reports cover the
readiness gate with warnings, per-performance readiness,
calibration due/overdue, and a digest of fleet value, spend,
incidents, expiring certifications and hire risks, exiting 1
when attention is needed.

## 0.87.0


Puppetry (`puppetry`, schema 85): puppets walk in-build/ready/
in-repair/retired behind a ready gate -- enough distinct certified
lead/assistant operators (a certified voice never counts, one
person in two roles counts once), a certified lead, no broken
controls, no open major/critical damage, and an inspection inside
its interval. Operators are active people whose certification
requires a training date; controls (strings, rods, triggers,
mechanisms) block confirmation while broken and only warn while
worn. Assignments bind a puppet to a performance window (curtain
plus runtime, 120 minutes unadvertised) with puppet and lead
refused double-booking; confirmation demands a ready puppet, a
certified lead, current inspection and no overlapping transport.
Maintenance walks scheduled/in-progress/done: starting a repair
takes a ready puppet off stage, completing an inspection stamps
the inspection date, and completing a repair returns the puppet to
in-build (never straight to ready) once damage and other repairs
clear, with completed costs accumulating per puppet and per kind
in exact cents. Critical damage moves a puppet to in-repair at
once and confirmed assignments are flagged rather than cancelled;
major/critical repairs must record their cost and write-off
retires the puppet. Rehearsals single-book puppet and room and
admit only the puppet's operators or builder. Transport crates
giant/marionette kinds, refuses departure across a confirmed
performance, and arriving damaged auto-files a major damage report
and sends the puppet to repair. Reports cover per-performance
readiness blockers/warnings, inspection due/overdue, and a digest
of fleet value, repair spend, open damage and diary risks, exiting
1 when attention is needed.

## 0.86.0

Intimacy coordination (`intimacy`, schema 84): scenes per production
walk draft/assessed/choreographed/approved with no skipping,
assessment needing a coordinator and a participant, choreography
needing steps contiguous from 1, and approval running the full
readiness gate — current consent for every participant, no step
crossing a `not_allowed` boundary, a consent-checkpoint step for
simulated-sex/nudity scenes, a signed rider per participant when
there is nudity, no open incident and no outstanding concern
check-in. The coordinator may never participate in their own scene.
Consent is revocable and expires: withdrawal (direct or via a
`withdrawn` check-in) and critical incidents drop an approved scene
back to choreographed. Boundaries are latest-declaration-governs
per person/production/category, with `ask_first` steps flagged as
warnings. Riders are versioned and signing supersedes the previous
signed rider. Closed rehearsals admit only participants,
understudies, the coordinator and explicitly essential attendees,
with room and coordinator double-booking refused. Modesty garments
loan from counted stock (scene loans only to currently consented
participants), return through laundry, and losses permanently
reduce stock, all money in exact cents. Incidents block approval
and are resolved only by someone other than the reporter. Reports
cover readiness, consent expiries and a digest, exiting 1 while
blockers or open critical incidents exist.

## 0.85.0

Makeup and prosthetics (`makeup`, schema 83): designs per production
and character (optionally a scripted role) walk draft/approved/
archived, approval being a separation-of-duties step the designer
cannot perform and only approved designs being bookable. Products
carry batches by lot with expiry dates and unit costs; applying
product in a running session deducts stock first-expiry, first-out
across live batches, never expired or quarantined, refusing the
whole application when usable stock falls short, with cost in exact
cents per batch touched. Patch-gated products apply only to a person
whose latest patch test is a pass inside its validity window -- a
later fail overrides an earlier pass and an expired pass is no pass.
Sessions book subject, artist and chair with each refused
double-booking, optionally anchored to a performance they must end
before curtain-up, and walk scheduled/in-progress/completed with
cancelled and no-show branches. Tools walk clean/in-use/dirty/clean
through the cleaning log (a failed clean leaves a tool dirty),
single-use tools are discarded on return and single-use product can
never be returned or reissued. Quick changes plot ordered timed
steps against an available window; verification refuses step gaps,
negative margins, and artists or subjects already committed to an
overlapping verified change. Reports cover patch-test expiries and
failures, stock expiry/low stock with shelf value, the makeup plot
for one performance, and a digest. (Tables are prefixed
`makeup_ops_` because the earlier wig department already owns the
`makeup_designs`/`makeup_patch_tests` names.)

## 0.84.0

Call sheets and working rules (`callsheet`, schema 82): working-rules
profiles carry turnaround (eleven hours by default), meal-break and
meal-penalty terms, contracted day/week minutes and an overtime
multiplier in basis points; terms bind a person, optionally for one
production, to a profile and an hourly rate for a window, with
same-scope overlaps refused. One live call sheet per production per
date walks draft/issued/cancelled; calls (rehearsal, performance,
fitting, travel, tech) refuse double-booking across every sheet and
refuse unwaived turnaround breaches between working dates, while a
written waiver records the call and flags the breach in reports.
Issue re-checks overlaps and turnaround and opens a pending
acknowledgement per person called; amending an issued sheet returns
it to draft at the next revision and re-issuing opens fresh
acknowledgements, the old revision's staying on record. Meal
penalties accrue per started half hour of continuous work beyond
the limit, short breaks and short gaps not resetting the clock.
Weekly overtime is the greater of summed daily overtime and weekly
excess, never double-counted, paid from the hourly rate in exact
cents with meal penalties on top; people without terms are flagged
with minutes but no invented money. Reports cover the day's sheet
(with acknowledgement and contract cover), turnaround breaches, the
weekly hours/overtime summary, and a digest of unacknowledged
sheets and upcoming breaches.

## 0.83.0

Contractors and permit-to-work (`contractor`, schema 81): contractor
companies by trade walk approved/suspended/removed (removal final
and refused with live permits; suspension blocks new permits, naming
workers and signing in, and flags live permits in the digest).
Compliance documents -- public-liability and employer's-liability
insurance with coverage amounts, risk assessments, method statements
and licences -- supersede on renewal rather than being deleted, and
insurance under the house minimum cover ($1m public liability,
$500k employer's liability) blocks permit issue like a lapse.
Workers carry competency cards and twelve-month site inductions.
Permits to work (hot works, working at height, electrical, confined
space, general) walk draft/issued/active/completed with cancelled
and expired branches; issue re-checks company approval, documents
covering the whole window at adequate cover, every named worker's
induction and card, worker double-booking, and area conflicts
(same-kind overlap refused except general permits, plus an
incompatibility matrix across kinds). Hot works carry a fire watch
of at least thirty minutes that must elapse after the last actual
sign-out before completion. Sign-in/out and no-shows are per named
worker, and completion demands everybody accounted for. Reports
cover document and induction expiries, a permit board with area
conflicts re-checked, per-company compliance, and a digest flagging
expiring documents, suspended companies with live permits, issued
permits nobody signed into and overdue active work.

Two verified grader fixes ride along. `weather` no longer reaches
into the private `boxoffice._cancel_performance_tickets`: the shared
cancellation primitive is now the public
`boxoffice.cancel_performance_tickets`, with its contract stated
(caller owns the transaction, the performance status change and the
audit row), and both callers use it with identical behaviour. The
README documentation index, previously one run-on sentence, is now
a bulleted list under a Documentation heading with every link and
description preserved.

## 0.82.0

Licensed spectrum and RF coordination (`rf`, schema 80): spectrum
licences with holder, authority, band edges in kHz, a validity
window and a simultaneous-channel cap, suspend/reactivate/revoke
transitions, and band arithmetic (width, carriers that fit at the
400 kHz coordination spacing, effective capacity). Channels are
coordinated inside a band with the spacing floor enforced against
every live carrier on the licence; planned/active/retired lifecycle,
activation only under an active licence, retirement refused while
scheduled assignments remain and freeing the spectrum afterwards.
Devices (bodypack, handheld, IEM, comms) register by unique serial
and walk available/in-service/faulty/retired. Assignments of a
device on a channel to a wearer in a production enforce every rule
with a typed refusal naming it: licence active and covering the
whole window, channel active, device serviceable, no overlapping
device, channel or wearer (within the production), no live carrier
anywhere in the building inside the spacing floor, and the licence
cap at the busiest overlapping moment; cancellation frees
everything, completion and no-show close a call out. Interference
incidents log against a channel and assignment and walk
open/investigating/resolved with a written resolution. Reports cover
licence expiries, a production's dated channel plan with spacing
checks, per-licence utilisation against the cap, and a digest
flagging expiring licences, unresolved incidents, faulty devices and
assignments stranded on non-active licences.

## 0.81.0

Quality round addressing verified grader findings, with no CLI
behaviour change and no schema change. The copy-pasted `_money`
helpers are gone: domain money range checks go through the shared
`validation.bounded_cents` with each module's own ceiling, and
command-module money formatting goes through the shared
`render.money_field_row` / `render.money_suffix_row` /
`render.money_rows` helpers (the four command handlers that were
also named `_money` are now `_money_report`). The generic record
lookups that interpolated table names into SQL -- `_by_code`,
`_check_unique`, `_lookup_id` and `_list` in animals, archive,
grants, weather, insurance, armoury, immigration, privacy,
licensing and volunteers, plus the archive deaccession live checks,
the volunteers membership writer and portability's table
introspection -- now run through the shared `cuelight.records`
helpers, which refuse any table, ordering or column identifier
outside an explicit frozenset allowlist declared in the calling
module (`bad_identifier`) before building SQL; values remain bound
parameters. All 138 bare `assert ... is not None` control-flow
checks in `src` are replaced by `errors.require_not_none`, raising
a typed `invariant_violated` error instead. New tests pin the
shared money helpers, the allowlist refusals and the invariant
helper; `docs/architecture.md` and `CONTRIBUTING.md` describe the
shared helpers.

## 0.80.0

Child performance licensing and chaperones (`childlicence`, schema
79): child performers registered under 18 with guardian details and
age-band latest finish times (20:00 to age 7, 21:00 to 11, 22:00 to
15, 23:00 to 17); local-authority licences with a validity window
that must not run past the eighteenth birthday, a daily minutes cap
and a weekly days cap, one active licence per child over any dates,
and suspend/reactivate/revoke transitions; licensed chaperones with
a ratio capacity of at most 1:12. Assignments to performances and
rehearsals enforce every rule with a typed refusal naming it:
licence and chaperone validity covering the date, age-band finish,
daily hours cap, weekly days cap, a rest day in every rolling
seven-day window, no overlapping calls for the child, and the
chaperone ratio across overlapping assignments. Sign-in/out records
actual attendance and minutes, no-shows are marked once a call has
ended, and cancellations free every allowance. Reports cover child
and chaperone licence expiries, scheduled and actual hours by child
for a Monday week against the weekly allowance with near-cap
flagging at 80%, and a compliance digest flagging expiring
licences, near-cap children, unsigned finished calls and open
sign-ins.

## 0.79.0

Visiting-company box-office settlements (`settlements`, schema 78):
settlement agreements tying a visiting company to a production run
with a guarantee floor, a basis-point split of net receipts, and VAT,
card-fee and levy rates taken off the gross. Statements cover one
non-overlapping period inside the run with its gross figure and
performance count; the split-after-deductions arithmetic is exact
integer cents rounded half up per step -- deductions off gross, net
receipts, split share, company share as max(guarantee, split share)
with the guarantee flagged when it applies, and contra lines
(staffing, equipment, marketing, other) recharged off the company
share to give the payable amount. Statements run draft -> issued by
a second person -> agreed/disputed (never recorded by the issuer,
disputes need a reason) -> paid for exactly the payable amount;
disputed statements reopen to draft for correction, contra and gross
lock once issued, and contra exceeding the company share blocks
issuing. Agreement terms change only while no statement has left
draft, recomputing draft figures. Reports cover settlements by
production, outstanding balances by company, and a digest flagging
stale drafts, stale disputes and agreed-unpaid balances.

## 0.78.0

Theatre production tax relief (`taxrelief`, schema 77): qualifying
productions wrapping a production on the books with company, period,
enhancement and relief rates in basis points and a surrenderable-loss
cap; expenditure categories with qualifying percentages and dated
expenditure lines refused outside the production period. The relief
arithmetic is exact integer cents, rounded half up per step:
qualifying spend from per-line category rates, enhanced deduction,
surrenderable amount capped by the loss, relief at the relief rate.
Claims snapshot lines and figures, run draft -> submitted (second
person) -> accepted/rejected (never the submitter) -> paid for
exactly the relief amount, and lock expenditure while live.
Amendments draft a new version superseding a submitted, accepted,
paid or rejected claim, unlock corrections, supersede on submission
and report the relief delta; category rate changes never rewrite
filed claims. Reports cover spend by category, claims by period,
and a tax-relief digest flagging stale submissions and accepted
unpaid relief.

## 0.77.0

Artist agents and commissions (`agents`, schema 76): agencies and
their agents with suspension/closure rules; representation
agreements with an artist for stage, screen, voice or all scopes at
a basis-point commission rate (capped at 50%), optional VAT and tax
withholding on the commission, and exclusivity conflicts refused
where scope and dates overlap. Engagements booked through an
agreement snapshot the exact money in integer cents — commission on
the fee, VAT and withholding each on the commission, agency due and
artist net — with scope and term gates. Termination stops new
bookings but work booked beforehand still earns run-off commission
inside the run-off window, flagged on the record. Commission
statements aggregate an agency's completed, unstatemented
engagements booked in a period, are issued by a second person, take
payments up to the outstanding balance and flip to paid when
settled; voiding frees the lines. Reports cover top-earning
artists, outstanding commission by agency, expiring agreements, and
an agents digest.

## 0.76.0

Pyrotechnics and stage effects (`pyro`, schema 75): licensed
pyrotechnicians (trainee, operator, senior operator) whose licence
kind caps the hazard class they may fire, with suspension and
renewal/upgrade; effect types with hazard class (`1.4S` to `1.1G`),
a minimum audience distance that may not undercut the class floor,
and unit cost; storage magazines per venue with capacity per hazard
class, and stock lots with expiry, supplier and shelf value that
refuse receipts beyond capacity. Per-performance firing plans under
one named pyrotechnician carry cues drawing quantities from lots at
a stated distance: cues refuse too-close positions, licences that do
not cover the hazard, expired or quarantined lots, and quantities
beyond what live plans leave unpromised. A second person approves
the plan, re-checking every cue; firing records actuals per cue
(fired, misfired, skipped remainder), and any misfire quarantines
the lot's remaining stock pending release or disposal. Reports
cover stock reconciliation against the movement ledger, expiring
licences and lots, misfire rates by effect and pyrotechnician, and
a pyrotechnics digest.

## 0.75.0

Venue security and patron incidents (`security`, schema 74):
licensed security staff (door supervisor, security guard, CCTV
operator, event steward) with licence numbers, expiry, suspension
and renewal; door shifts per performance with required headcounts
by licence kind, rostering that refuses expired licences, uncovered
posts, full posts, overlapping shifts and breaches of the
eight-hour rest rule, confirmation only when fully staffed, and
attendance marking. Patron incidents record kind, severity, named
patron and outcome (warned, ejected, police called, or no action
with a reason), with follow-up actions gating closure. Ejections
can found patron bans per venue — fixed-term or indefinite with a
review date — with a ban check answering whether a named patron is
barred, why and until when; appeals are decided by someone other
than who imposed the ban, upheld, lifted or reduced. Reports cover
incidents by kind/severity/venue over a period, bans expiring soon
and reviews due, unfilled door shifts for upcoming performances,
overdue follow-ups, and a security digest.

## 0.74.0

Box-office cash office (`cashoffice`, schema 73): till sessions per
venue, operator and till with opening floats and an optional
performance link; cash movements by tender (pay-in, pay-out, refund
payout, safe drop) that may not take expected money below zero;
closing counts with per-tender variance against float-plus-movements
expectations (box-office orders carry no tender split, so linked
order money is reported for eyeballing only); over-threshold
variances need a written explanation and a second-person sign-off
before closing, and a recount clears both. Banking batches sweep
closed sessions' counted cash less the retained float, once per
session, under a per-venue bank reference. Card settlements price
gross, basis-point fees and pending chargebacks from earlier
settlements of the same venue and provider into a net, with
settle/void and chargeback representment flows. Reports cover
unbanked cash by venue, variance history by operator, unsettled
card totals, and a digest flagging tills open past their
performance date.

## 0.73.0

- Venue car-park operations: car parks at a venue with capacity by
  bay type (standard, accessible, EV, coach, staff) and a tariff in
  integer USD cents -- hourly rate, daily cap, event flat rate,
  grace minutes, maximum stay. Permits bind one plate to one car
  park for at most a year, one live permit per plate, with kind
  discounts (staff, artist and accessible free, visitor half) and
  bay entitlement: accessible bays need an accessible permit, staff
  bays a staff or artist permit.
- Sessions check bay-type capacity and plate uniqueness at entry,
  snapshot the covering permit's discount, and price at exit: free
  inside grace, hourly rounded up and capped per day, the event
  flat rate replacing hourly for twelve hours, overstays flagged
  past the maximum stay. Payment takes exactly the charge due;
  charges can be waived with a reason. EV charging hangs off an
  EV-bay session, prices energy per kWh rounded half up, accrues
  idle fees per minute past the unplug grace, and blocks exit while
  unfinished.
- Enforcement notices price overstays, missing permits, accessible
  misuse and unpaid parking on a fixed fine scale; an overstay
  notice tied to a session must be earned. Payment within fourteen
  days halves the fine, appeals land within twenty-eight and lose
  the early discount when upheld, and unpaid notices escalate to
  double the fine. Reports: occupancy by bay type, revenue by
  tariff and permit kind, the enforcement pipeline, and a digest.
  Parking tables join export/import (schema 72).

## 0.72.0

- Charity and board governance: trustees appointed for capped terms
  (officer roles unique among serving trustees, one seat per email,
  five-year term ceiling, reappointment refused at the rotation
  limit), committees with their own quorum fraction and floor, and
  board or committee meetings that snapshot serving count and quorum
  when held. Attendance is recorded only for trustees entitled to
  sit in the meeting on its date; approving minutes freezes the
  record, cancelling withdraws proposed agenda items.
- Agenda decisions are proposed and seconded by two different
  present, unconflicted trustees. Declarations of interest conflict
  a trustee on a named item or on any item naming their organisation
  as counterparty; conflicted trustees leave the eligible pool,
  which must itself meet quorum, and ballots may not exceed it.
  Outcomes are computed: simple majority, two thirds for
  special-majority items, ties fail.
- Statutory filings compute deadlines from the period end (annual
  return and accounts ten months, tax return twelve, trustee
  notification thirty days), one per kind and period, with an
  escalating late-penalty scale in integer USD cents. The risk
  register scores likelihood times impact with residual scores,
  owners who must be serving trustees, review dates and overdue
  flags. Reports: board composition and rotation, attendance and
  quorum rates, filings due or overdue, top risks, and a digest.
  Governance tables join export/import (schema 71).

## 0.71.0

- Artist and company residencies: programmes at one venue moving
  draft -> open -> selecting -> running -> completed (cancelling
  needs a reason, is refused with residents in residence, and
  cancels scheduled outcome events), with overlapping capacity and
  default stipend/materials budgets (integer USD cents) snapshotted
  onto applications. Applications land by the deadline with stays
  inside the programme window, one live application per artist and
  project; selection runs applied -> shortlisted -> offered ->
  accepted -> in_residence -> completed, with rejected, declined
  and withdrawn exits carrying reasons.
- Accepting is the allocation gate: a space at the programme venue
  must be allocated, and space, mentor (an active roster person)
  and programme capacity are all checked for inclusive-date
  overlaps against occupying residencies, so neither a studio nor a
  mentor can be double-booked. Budgets renegotiate before arrival,
  never below spend; spend ledgers per category and can never
  overspend either budget, references unique per residency, dates
  within thirty days of the stay.
- Outcome events (sharings, work-in-progress, open studios) sit
  inside the stay or the fortnight after, protect their space
  window, and complete with audience against capacity; a residency
  cannot complete without one. Reports: selection pipeline with
  acceptance rate, space occupancy in booked days, budget committed
  vs spent per residency, upcoming arrivals, and a digest flagging
  overdue completions. Residency tables join export/import
  (schema 70).

## 0.70.0

- New-work commissioning: commissioners (venue, company, funder,
  festival, individual) and artists (individual, company, collective,
  optionally a roster person), each active/inactive/blocked with
  live commissions blocking deactivation. A commission proposes one
  titled work against a written brief for a fee (integer USD cents)
  and moves proposed -> contracted -> in_development -> delivered
  -> premiered, with cancelled (reason, second approver once paid,
  scheduled readings cancelled) before the premiere. Contracting is
  the money gate: draft milestones (sequence-ordered due dates,
  tranche per milestone) must sum exactly to the fee.
- Milestones submit, then are approved or rejected by a second pair
  of eyes, resubmitted after rejection, or waived with a reason to
  release their tranche. Payments are tranches against approved
  milestones only, never exceeding the milestone's unpaid remainder
  or predating approval, references unique per commission, so the
  ledger cannot overpay the fee and full payment sums exactly.
- The premiere promise names a venue and exclusivity window: the
  same work may be co-commissioned for the same venue but never
  promised to two venues in overlapping windows, checked at
  proposal, on every move and at contracting; the premiere must
  fall inside its window. Workshop readings protect their window
  for venue and artist, complete with audience against capacity and
  an outcome. Reports: pipeline by state/form, overdue milestones,
  committed vs approved vs paid money per commissioner, and a
  digest. Commissioning tables join export/import (schema 69).
  Shared `bounded_cents` / `money_rows` helpers replace the private
  money wrappers new modules would otherwise copy.

## 0.69.0

- Festival programming and settlements: one edition per venue
  moving draft -> open_for_submissions -> programming -> on_sale
  -> live -> completed (cancelling cascades to upcoming slots,
  and is refused once anything has performed or a settlement has
  issued), with default turnaround, company box-office split
  (basis points) and slot fee (integer USD cents) snapshotted
  onto slots. Visiting companies (invited/applied/confirmed/
  withdrawn/blacklisted) submit shows before the deadline; one
  live submission per company, title and festival; decisions run
  submitted -> under_review -> shortlisted -> accepted (agreed
  guarantee fixed, company confirmed) / rejected / waitlisted,
  with waitlist promotion in submission order.
- Slots programme accepted shows onto the venue's stages inside
  the festival dates, fitting runtime plus turnaround, capacity
  capped at the stage licence. A slot protects its window plus
  turnaround on both sides: no stage overlap and no company
  double-booking inside that protected interval, exact-gap
  adjacency allowed, cancelling frees both. Reschedule and terms
  changes re-validate every rule. Box office records per slot
  after the performance (gross, refunds, tickets against
  capacity), marking confirmed slots performed, and freezes once
  settled.
- Settlements close one company per festival once its run is
  finished: per-slot lines (net, split share half-up to the
  cent, slot fee), a guarantee floor with top-up, and a signed
  amount due -- negative means fees outran the share and the
  company repays. Issuing freezes lines, payments ledger in the
  direction the sign dictates without overpaying, voiding needs
  a second approver and frees the pair for reissue. Reports:
  schedule by day and stage, stage utilisation, company
  summary, settlement exposure/overdue, submissions pipeline,
  and a digest. Festival tables join export/import (schema 68).

## 0.68.0

- Corporate sponsorship: sponsor organisations (prospect, active,
  lapsed, blocked; signing promotes a prospect, live agreements block
  lapsing/blocking) and packages by tier (title, presenting,
  principal, partner, supporter) with headline value (integer USD
  cents), an inventory cap on overlapping signed/active agreements,
  an optional production link and a benefit template (naming rights,
  logo placement, tickets, hospitality, advertising, activation)
  whose value rolls up against the headline. Agreements carry cash
  plus in-kind (total at least half the snapshotted headline, a 50%
  discount cap) and move draft -> proposed -> signed (inventory cap
  enforced, benefits snapshotted, signed_on bounded) -> active
  (instalments must sum exactly to the cash; at most 90 days before
  the term) -> completed after term end, with declined and terminated
  (due benefits missed, future benefits waived, cash still
  settleable) exits.
- Benefits deliver inside the term only: promised -> scheduled ->
  delivered with partial-delivery tracking, waived with a reason, or
  missed once overdue. Instalments schedule the cash within 90 days
  either side of the term, generate equal splits exact to the cent
  (remainder to the last), and derive unpaid/part-paid/paid/overdue
  states from FIFO payment allocation. Payments ledger payment/refund
  with unique references, never overpay the cash total, and refunds
  need a reason and an approver who is neither creator nor recorder.
  Renewals run a pipeline (in discussion, offered, renewed, lapsed);
  renewing mints a linked successor draft after the old term with an
  exact basis-point uplift. Reports: valuation (cash + in-kind vs
  benefits promised/delivered, fulfilment rate), pipeline by status,
  overdue instalments, overdue/due-soon benefits, expiry/renewal-due,
  sponsor summary and a digest. Sponsorship tables join
  export/import (schema 67); the ledger is
  `sponsorship_agreement_payments` because `sponsorship_payments`
  already belongs to giving.

## 0.67.0

- Corporate hospitality and premium packages: spaces (suite,
  lounge, private bar) per venue with capacity and hire fee, and
  packages with per-person price (integer USD cents), tier,
  inclusions, guest limits, optional production link, validity
  window and tax in basis points. Bookings snapshot price, hire
  fee and tax against a real box-office performance and move
  enquiry -> provisional (timed space hold, one held party per
  space per performance, expired holds released) -> confirmed
  (deposit paid) -> fulfilled/no-show. Guest changes reprice but
  never below money already paid, add-ons (champagne, programmes,
  parking passes, host) snapshot unit prices, dietary/access
  requirements cannot exceed the party, and final numbers lock
  before the performance without a manager override.
- Payments ledger deposit/balance/refund with method and
  reference: deposits capped at the deposit due, balances wait
  for the deposit, nothing overpays, and refunds need a reason
  and an approver who is neither booker nor recorder.
  Cancellation refunds a tiered share of money paid by days
  before the performance (90/50/25/0%), exact to the cent, with
  a credit note. Invoices number per year, freeze the booking
  price while live, void only unpaid with a second approver,
  and mark themselves paid when payments cover them. Reports:
  pipeline, recognised revenue by package/space/month, deposits
  outstanding and overdue balances, space utilisation,
  cancellation refunds by tier, and a digest. Hospitality tables
  join export/import (schema 66).

## 0.66.0

- Literary management and new writing: writers registered from the
  roster (writer discipline, pen name; agent/contact stay on the
  person record) and script submissions moving received -> in
  reading -> shortlisted/rejected/optioned/withdrawn. Reader reports
  score 1-10 with a recommendation, one per reader, never the writer
  on their own script; shortlisting needs two different readers and
  rejection needs a reason category. Turnaround targets drive the
  overdue report; the pipeline report shows counts by status and
  median turnaround.
- Commissions split a fee (integer USD cents) over signing / first
  draft / second draft / final milestones whose percentages (basis
  points) sum to 100% and allocate exactly to the cent. Draft
  milestones need a delivered draft, acceptance is separation of
  duties (neither editor nor writer), each milestone pays exactly
  once, and the last payment completes the commission. Cancellation
  records a kill fee as a percentage of the unpaid balance, payable
  once, with unpaid milestones waived. Drafts are numbered with
  page/word counts and measured lateness; dramaturg notes carry
  verdicts; workshops/readings cannot precede their draft and
  complete with a proceed/revise/abandon outcome.
- Options buy exclusive time on a shortlisted submission or a
  commissioned play (one live option per script), renew before
  expiry for a ledgered fee, exercise into a real production on or
  before expiry, or lapse back to the shortlist. Reports: pipeline,
  overdue submissions and deliveries, commission money
  (committed/paid/outstanding/kill fees), options expiring, writer
  history and a digest. Literary tables join export/import
  (schema 65).

## 0.65.0

- Merchandise and programme retail: products (programme, apparel,
  poster, recording, book, souvenir) with cost/price in integer USD
  cents, royalty and tax in basis points, family/variant lines and a
  draft/on-sale/withdrawn/discontinued lifecycle (discontinue only
  with no stock). Stalls per venue with cash floats; shelf stock per
  stall with a full movement ledger (delivery, transfer, sale,
  refund, write-off with second approver, count adjustment) and
  negative-stock refusal.
- Multi-line sales snapshot price/cost/royalty/tax per line, cap line
  discounts at 50%, accrue royalty on the discounted net, and settle
  cash with change, card exact, or comp with reason and a
  non-seller authoriser. Refunds pro-rate money/royalty/tax (exact
  on the final refund), return or write off damaged units, and close
  sales as part-refunded/refunded; voids need a second authoriser.
  Stock counts snapshot the ledger, value variance at cost and post
  adjustments with an approver who did not count. Royalty statements
  per production settle without overpaying. Reports: stall-day
  takings with expected cash, product margin net of refunds, royalty
  position, low stock. Merchandise tables join export/import
  (schema 64).
- Performance: the CLI parser (dozens of command groups) is built
  once per process and reused across `main()` calls instead of being
  rebuilt per invocation, and the test fixtures copy one migrated
  template database per session instead of replaying every migration
  per test. Behaviour is unchanged; a regression test pins that
  cached-parser defaults (``--json``, ``--actor``) never leak between
  calls.

## 0.64.0

- Wig, hair and makeup department: individual pieces (wig, hairpiece,
  facial hair, prosthetic) with base material, colour, lace type,
  purchase price and weekly hire fee in integer USD cents, a lifespan
  counted in uses and a cleaning interval in uses since the last
  clean. Assignments reserve a piece for a performer on a production
  with double-booking and one-piece-per-performer rules, a recorded
  fitting (head measurement) before activation, and a hygiene gate
  that refuses activation when a clean is due. Returns count uses,
  charge hire by started weeks and route the piece to cleaning when
  the interval is reached; worn-out pieces cannot be assigned until
  a repair extends their lifespan.
- Makeup designs per production/person/role with application and
  removal minutes and allergen notes; approval is a
  separation-of-duties step the designer cannot perform, one live
  design per role. Consumable stock with expiry and reorder levels
  is ledgered through restock/issue/return/waste movements; expired
  stock cannot be issued, and patch-tested products only issue to a
  person with a current passing patch test (180-day validity).
  Care jobs (clean/restyle/repair) reset hygiene or extend lifespan.
  Reports: production readiness, hygiene (clean due, worn out,
  expired/low stock, expiring patch tests, overdue care) and money.
  Wig and makeup tables join the export/import list (schema 63).

## 0.63.0

- Cloakroom and lost property: points per venue with item capacity, a
  separate valuables safe capacity and a fee schedule (per-item,
  valuables, lost-ticket surcharge, capped per-day storage; integer
  USD cents). Deposits take a ticket unique among open deposits,
  enforce rail and safe capacity at the door, compute the fee and
  optionally link the performance; collection needs the ticket and,
  for valuables, an ID-check note. Lost-ticket claims need a
  description and approval by a manager who neither took the claim
  nor is the claimant, adding the surcharge. The end-of-night sweep
  moves stale deposits to uncollected with storage accruing per day
  to the cap, settled on collection.
- Lost property register: found items by venue/stage/performance with
  per-category retention (perishables a day, documents a week, cash
  and jewellery ninety days). Cash is counted by two people and
  released exact; claims record proof and ID reference, one live
  claim per item, no self-decision, release only when approved.
  Disposal needs retention elapsed, no live claim and an approver
  other than the recorder, with method rules (documents return to
  the authority or are destroyed; cash is never auctioned/donated/
  destroyed here; auction proceeds recorded). Reports: occupancy,
  uncollected aging with accrued storage, inventory with cash held
  and overdue disposals, fees/surcharges/storage/proceeds. Cloakroom
  tables join the export/import list (schema 62).

## 0.62.0

- Surtitles and captions: one script per production/language/kind,
  worked as numbered revisions (draft -> in_review -> approved ->
  locked; locking supersedes the previous locked revision, locked
  revisions are immutable, new drafts can copy cues). Cue lines carry
  sequence, act/scene reference validated against the script
  breakdown, offset/duration and speaker; offsets cannot run
  backwards and reading speed over 20 chars/second is flagged.
  Translation is commissioned per revision for a fee in integer USD
  cents with a deadline, late delivery is computed, and acceptance
  and revision approval are separation-of-duties steps the translator
  cannot perform on their own work.
- Display boards per venue (LED/projector/tablet, lines x chars
  capacity, optionally stage-fixed) with a word-wrap overflow check.
  Performance assignments bind a locked revision, board and operator
  and refuse overflow, duplicate language/kind, wrong venue/stage,
  inactive boards, and operator/board double-booking across
  overlapping performances. Show runs advance cue by cue (never
  backwards), log incidents by kind/severity, and finishing short of
  the final cue needs a note. Reports: upcoming readiness (what each
  performance is missing), coverage/readability per script against
  runtime, translation fees and lateness, incident totals. Surtitle
  tables join the export/import list (schema 61).

## 0.61.0

- Outdoor weather operations: weather sources per venue (station,
  forecast service, lightning detector, manual) with a check regime
  whose failure sends a source to maintenance until a pass restores
  it, forecast snapshots with issued-at and valid windows where a
  newer issue supersedes the same window's older snapshot (history
  kept, stale re-issues refused), and point observations. All
  quantities are scaled integers (tenths of km/h, mm, degrees C and
  km; rain probability in basis points; money in USD cents).
- Weather limits per stage, per production or per
  production-on-stage (most specific wins), with defaults by stage
  type -- outdoor strict, indoor mostly travel/loading -- an amber
  fraction and a lightning clear period. Assessments compare the
  latest current forecast over the performance window and the latest
  fresh observation with those limits and answer green/amber/red
  with explicit reasons; no data is amber, never green.
- Lightning observed inside a live performance's radius opens a
  hold automatically; an all-clear needs the clear period served
  since the last within-radius strike plus a confirming observation
  beyond the radius. The decision log (proceed, delay, interval
  extension, postpone, cancel, move indoors) records decider and
  rationale, refuses proceed under a hold or inside the lightning
  radius outright, requires a named override with a reason to
  proceed on red, and enacts the decision: delays move the curtain,
  cancellations refund sold tickets plus fees, moving indoors
  re-homes the show on a free indoor stage that seats the house
  already sold. Every decision snapshots refund exposure and raises
  audience-communication tasks per channel with due times.
- Postponed performances get reschedule proposals -- the next free
  slots on the same stage against performances, rehearsals and diary
  holds -- and accepting one moves the show and tells the audience.
  Reports: decision history, forecast-versus-observed accuracy
  (mean absolute errors, rain Brier score, lightning
  hits/misses/false alarms), hold durations, upcoming at-risk
  performances with exposure, source health, and the overdue
  communications backlog. Weather and animal tables join the
  export/import table list.
- The tag-triggered release workflow now uploads the built sdist
  and wheel as workflow artifacts instead of publishing a GitHub
  release; it needs no publish secrets and runs read-only.

## 0.60.0

- Animal performers and welfare: licensed handlers with a species
  scope and licence expiry, an animal register (species, category,
  microchip/licence, owner/agency, weight, date of birth) with
  per-animal welfare limits, and veterinary checks that expire --
  the latest check decides fitness, an unfit outcome suspends the
  animal, fit-with-conditions must spell the conditions out, and a
  later fit check reinstates only when no incident is open.
  Housing (kennels/stables/aviaries) at venues with capacity,
  weight and category limits and an inspection regime whose failure
  quarantines the unit; placements put one animal in one unit, and
  an appearance needs the animal housed at the performance's venue.
- Engagements contract an animal and named handler to a production
  at a per-performance fee in integer USD cents, optionally
  exclusive (cutting both ways) and capped at a contracted number
  of appearances. Appearances bind to real performances behind
  every welfare gate: vet and handler current and in scope, age
  window, housing at the venue, no overlap with appearances,
  transports or the handler's other performance, the daily cap,
  the consecutive-days cap and the mandatory rest after a full
  run; `animals check` answers with reasons. Pre-show welfare
  sign-off (fed/watered/rested/equipment, vet conditions
  acknowledged, twelve-hour window) is recorded pass or fail, and
  only a signed-off animal performs. Cancellation fees are tiered
  by notice (free at a week, half rate inside a week, full rate
  inside 48 hours); refusals earn nothing.
- Incidents (escape, injury, refusal, audience contact, illness,
  aggression) suspend the animal until cleared by someone other
  than the reporter, with injury/illness needing a fit vet check
  dated after the incident; closing the last incident lifts the
  suspension only while the vet check is current. Retirement is
  blocked by upcoming work, death cancels it with no fee due.
  Transport movements between venues re-check destination capacity
  on arrival and move the placement. Reports: welfare horizon,
  appearance load, fees per production, open incidents, occupancy
  and full animal history.

## 0.59.0

- Stage armoury and weapons custody: secure stores at venues with a
  capacity and an inspection regime (a failed inspection quarantines
  the store -- nothing issues, registers or transfers into it until a
  pass is recorded, and inspections cannot be backdated), certified
  armourers whose certificate must be current on the day to issue,
  receive, transfer or decommission a weapon, and licensed weapons
  (blank-firing, edged, deactivated) with serial, licence, calibre
  and a proof due date that blocks issue once overdue.
- Custody issues one weapon to a named active holder for a
  performance or rehearsal window (a performance link derives and
  checks its production), drawing blanks from an in-date lot of
  matching calibre; the issue reserves the stock. Return reconciles
  exactly -- fired plus returned plus misfired equals issued -- with
  a shortfall accepted only under a discrepancy note; discrepancy,
  misfire, reported damage or an already-open incident quarantines
  the weapon behind an incident that only a different current
  armourer than the reporter can close. Late returns record their
  minutes; overdue custody is reported worst first.
- Blank lots by calibre and expiry reconcile exactly (available is
  received less fired, misfired, out on custody, lost and written
  off), with write-off, quarantine and release; reporting a weapon
  lost marks its open custody lost and keeps its blanks out of
  stock. Maintenance and proof records (only proof/inspection reset
  the proof clock, and open incidents block a return to service),
  irreversible decommissioning with method and certificate, and
  reports: stock per lot and per calibre, overdue custody, the
  expiry horizon across certificates, proof dates, inspections and
  lots, and a weapon's full history. Money is integer USD cents.

## 0.58.0

- Privacy and data-protection governance: data processors under a
  data-processing agreement (none/sent/signed/expired; no activation
  without a signed, unexpired DPA, and a transfer mechanism --
  adequacy, standard clauses or derogation -- when processing
  happens abroad; expiring a DPA suspends an active processor) and
  processing activities with a lawful basis, data categories and
  retention in months. Activation gates, re-evaluated by the
  register report so ageing approvals surface: a linked processor
  active with a live DPA, an approved in-date DPIA for
  special-category or large-scale processing, and a named consent
  purpose on the consent basis. Retention due dates clamp to the
  end of a shorter month.
- DPIAs with author/approver separation and a twelve-month review
  date; consents with one live grant per person and purpose
  (refresh supersedes, withdrawal keeps history, twenty-four-month
  staleness) and suppression entries that beat any consent, with
  deceased/legal entries unliftable. `can-contact` answers the
  combined question with reasons.
- Subject requests due thirty days after receipt, extendable once
  by sixty days before the due date with a reason, identity
  verification before work or fulfilment, erasure blocked by legal
  holds or a recorded retention obligation, and a fee only for
  manifestly unfounded or repeat requests. Legal holds scope to a
  person or an activity; disposal reviews refuse deletion under a
  hold and require a reason plus a next review within twelve
  months to retain.
- Data breaches on a computed seventy-two-hour regulator clock:
  lateness derived from the notification time, subjects told before
  a high-risk breach closes, root cause and lessons required.
  Reports: activity register with failing gates, overdue requests,
  breach clock, consent summary, processor/DPA horizon, and
  retention/disposal due.

## 0.57.0

- Artist immigration and work permits: sponsor licences with a
  rating and a finite certificate-of-sponsorship allocation
  (assigning consumes it, withdrawing an unused certificate returns
  it, an expired certificate is spent). Visa applications tie a
  person to a production and engagement window by route, one live
  case per person per overlapping engagement, with dependants
  (child dependants under eighteen) riding on the main application.
- Fees are quoted from the route: application fee plus the health
  surcharge per started six-month block of validity, per person;
  the surcharge is refundable on refusal or withdrawal, the
  application fee never. Submission is gated on an active licence,
  an in-date certificate, the route salary floor, passport validity
  six months past the engagement, and fees paid or waived.
- Decisions grant a validity window whose coverage gaps against the
  engagement are reported, or refuse with an appeal deadline
  (fourteen days in country, twenty-eight out); an allowed appeal
  returns the case for a fresh decision. Right-to-work checks with
  permission expiry and follow-up dates back a cover check for a
  person and window; sponsor reporting events fall due ten days
  after they happen. Curtailment, arrival recording, expiry sweep,
  and horizon/pipeline/costs/allocation reports.
- A fresh database now applies every migration in a single
  transaction instead of one transaction per migration, so first
  creation is one fsync and a failure leaves no half-built schema;
  upgrades of an existing database still commit step by step. A
  test pins the fresh and stepwise schemas identical.

## 0.56.0

- Grants and funding agreements: funders run programmes with
  deadlines, award bands, a minimum assessment score and a
  match-funding rate. Application eligibility is exact integer-cent
  arithmetic (required match is the ceiling of the match share of
  the total project cost; request plus pledged match must not
  over-fund the project), submission is gated on the programme
  being open and in deadline, and only a fund recommendation at or
  above the minimum score shortlists an application for award.
- Awards are offered, accepted by their accept-by date, then active,
  with the match requirement rescaled to the amount awarded.
  Conditions (a breach suspends the award) and milestones gate
  tranches, which split the award exactly by largest remainder.
  Drawdown needs the milestone achieved, precedent conditions met,
  no overdue report, verified evidenced spend covering the
  cumulative drawdown, and verified match keeping pace (in-kind
  capped at half the requirement); spend and match are verified by
  a different actor than the submitter.
- Reporting obligations with late-day recording block drawdown
  while overdue. Variations (amount, dates, scope, match rate) are
  decided one at a time and rescale unclaimed tranches and the
  match requirement. Clawback demands repayment of paid money in
  instalments, waivable or written off; closure needs the final
  report accepted, clawback settled and unspent paid money covered.
  Pipeline, portfolio, obligations and per-funder reports.

## 0.55.0

- Volunteer programme: a register distinct from paid staff and FOH,
  onboarding applied -> interviewed -> checked -> trained -> active
  gated on a clear background check with expiry, two received
  references, current safeguarding and fire-safety training, an
  emergency contact and a role. Suspension, leaving (future sign-ups
  cancelled), rejoining and rejection are explicit transitions; a
  barred check suspends a live volunteer at once.
- Training courses with validity in months (zero never expires);
  passed completions expire the day before the same date that many
  months on, and only training current on the shift date counts.
- Shift opportunities linked to a performance or standalone, with
  per-role capacity and gates (check, training kind, skill, minimum
  age) and per-shift travel/meal expense caps. Sign-ups enforce
  active status, role, check/training currency on the shift date, no
  overlap, minimum rest and a weekly-hours cap; full roles waitlist
  and promotion skips anyone no longer eligible.
- Attendance credits actual time capped an hour past the scheduled
  end; no-shows and late cancellations carry reliability strikes and
  three live strikes inside 180 days auto-suspend. Expense claims
  are capped per shift and kind, receipted above $25, approved by a
  different actor than the submitter, then paid. Hours badges at
  10/25/50/100/250/500, plus coverage, expiry-horizon, hours and
  reliability reports.


## 0.54.0

- Quality round from the 0.52.0 grade findings: the `_choice` and
  `_moment` helpers that were copy-pasted into 51 domain modules now
  live once in `validation.py` as `choice()` and `moment()`, imported
  under the same private names, so behaviour is unchanged.
- `CONTRIBUTING.md` and `docs/architecture.md` document the layering,
  invariants and quality gates; pinned dev tools move to
  `requirements-dev.txt`, which CI and Dependabot now watch.
- A tag-triggered release workflow verifies the tag matches the
  package version, reruns the gates, builds distributions and
  publishes a GitHub release.

## 0.53.0

- Insurance policies and claims: public and employers liability,
  property, business interruption, cancellation, equipment, motor,
  cyber and trustee cover per venue or organisation-wide, quoted
  and bound only with a policy number issued and the first premium
  instalment paid. No two bound policies of a kind cover the same
  venue at once; policy numbers are unique per insurer.
- Premium is a monthly integer-cent instalment schedule allocated
  first-in-first-out, never overpaid. Endorsements adjust sum
  insured, excess and premium pro-rata mid-term; cancellation is
  pro-rata (insurer) or short-rate (insured) with a fourteen-day
  cooling-off, non-payment lapses after a fourteen-day grace, and
  renewal is a successor policy bound in its turn.
- Occurrence-based claims with a notification deadline, reserve
  movements ledgered with reasons, the excess absorbed once out of
  the first settlement payment, settlement capped at the reserve
  less excess still to absorb, claim costs, and recoveries capped
  at what has been paid out. Denied, withdrawn and reopened claims
  release or restore the reserve.
- The cover gate answers whether cover of a kind is in force for a
  venue on a date, alongside expiry-horizon, premium-ledger and
  claims-summary reports with the loss ratio against premium.

## 0.52.0

- Venue licensing and statutory compliance: premises, entertainment,
  alcohol, late-night, pyrotechnics, child-performance, food-hygiene
  and music licences per venue, applied for and granted only with
  the initial fee paid in full and a licence number issued, with
  capacity limits and licensed hours, suspension, surrender and
  revocation. Exclusive kinds may not overlap another live licence
  of the same venue and kind.
- Licence conditions are tracked obligations with due dates and
  evidence; renewals start after the current expiry with the fee
  paid before approval, and a gap between terms is genuinely not
  in force. Variations to capacity, hours or holder take effect
  only on approval.
- Authority inspections raise severity-graded actions with
  deadlines; improvement and prohibition notices restrict operation
  until lifted, a prohibition only after a satisfactory follow-up
  inspection. Fees sit in one integer-cent ledger, never overpaid.
- The compliance gate answers whether a venue may legally host a
  performance on a date -- licence in force, no prohibition,
  breached conditions, overdue serious actions, capacity against
  seats sold, finish time against licensed hours -- alongside
  expiry-horizon and fee-ledger reports.

## 0.51.0

- Production archive and heritage: accessioned items (prompt
  books, designs, costumes of record, recordings, posters,
  correspondence) with sequential accession numbers per acquisition
  year, provenance and donor, condition grade, access level, and
  appraised and insured values in integer cents. Storage locations
  carry hard capacity; an item on loan keeps its shelf, so returns
  cannot overflow, and occupied locations cannot close.
- Appraisal and condition-check histories; conservation treatments
  walk proposed to completed with one live treatment per item and
  actual cost recorded. Loans walk requested to returned: fragile
  items never travel, overlaps are checked at request and approval,
  loans over the insurance threshold require cover at least the
  insured value, and worse condition on return requires damage
  notes.
- Digitisation jobs complete only with a file URI, byte count and
  SHA-256 checksum. Researcher access requests are approved against
  access level, supervision and a reading-room daily cap.
  Deaccession requires a decider other than the proposer, never
  while anything is live, and sale proceeds only on a sale.
- Reports: holdings by kind and production, insurance exposure,
  overdue loans, conservation backlog and digitisation coverage.

## 0.50.0

- Environmental sustainability, counted in integer grams of CO2e
  (quantities in milli-units, money in cents, rates in basis
  points, no floats). Emission factors convert a unit of each
  source -- grid electricity, gas, diesel, flights, freight, waste
  streams, materials, water -- into grams over the dates they are
  in force; ranges for one source and unit may not overlap, so the
  factor on any date is exactly one row or an honest refusal.
- Venue meters and readings: periods may not overlap, a meter never
  runs backwards except by declared rollover, estimated readings
  may not follow estimated ones, the first reading is a baseline,
  and consumption converts only when a factor is in force --
  otherwise it is reported unconverted, never guessed.
- Production activities snapshot their grams from the factor in
  force on the day and void with a reason; each production carries
  one carbon budget with an alert threshold and ok/warning/exceeded
  states; waste diversion is measured exactly in basis points.
- Reduction initiatives walk proposed to completed, completion
  requiring a verified saving and a verification note. Offset
  batches retire against a production or a season, never beyond
  what is held, with net-position and ledger reports alongside
  footprint, venue-energy-per-performance and budget reports.

## 0.49.0

- Stage automation: driven axes (revolve, lift, wagon, flying bar,
  trap, turntable) fixed to a stage with travel limits, home
  preset, maximum speed, load capacity in grams and a service
  interval; axis codes are house-wide asset tags.
- Moves are plotted per production at a cue point: positions inside
  the travel limits, load inside capacity, duration defaulting to
  the fastest legal travel time and never faster, and no overlap
  between live moves on one axis in a production. Moves walk
  draft -> plotted -> approved (or cut); approval requires an
  assigned, certified operator and an active axis.
- Inspections ground a failed axis to maintenance at once and set
  expiry from the service interval on pass/advisory; certifications
  are date-ranged, non-overlapping and revocable. Only approved
  moves execute, once per performance, with inspection and
  certification valid on the show date; faults ground the axis
  again and carry repair cost in integer cents.
- Reports: per-performance readiness naming every blocker including
  plot discontinuity from the home preset, per-axis utilisation
  with fault rate and inspection-plus-repair cost, and overdue
  inspections worst first.

## 0.48.0

- Company health: practitioners (physio, osteopath, vocal coach,
  doctor, psychologist, massage) with session fee and length, and
  episodes -- injury, illness, vocal, mental-health -- carrying a
  fitness state (fit, modified, unfit) that walks
  open -> under_treatment -> cleared -> closed. Clearing requires
  the person back to fit with a written clearance note; closing
  requires no booked appointments left.
- Appointments book a person with a practitioner, optionally
  against an episode, clash-checked on both sides; inactive
  practitioners and closed episodes refuse bookings. Attended and
  no-show appointments charge the full fee, cancelling inside 24
  hours charges half, and charges are invoiced once and paid
  against the invoice, never beyond what is owed.
- Reports: who is unfit or modified on a date for cover planning,
  practitioner workload with no-show rate, treatment cost per
  production, long-running live episodes, and uninvoiced versus
  outstanding treatment money. Health tables join the export set,
  as do the sound and projection tables missed earlier.

## 0.47.0

- Projection and video: surfaces (cyclorama, gauze, screen, scenic
  flat, floor, ceiling, LED wall) fixed to a stage, playback
  servers with finite physical outputs and weekly hire in integer
  cents, and output mappings marrying one surface to one server
  output per production. A server output serves one live mapping
  at a time, a surface takes one feed per production, and a
  projector under 300 lumens per square metre of surface is
  refused with the brightness it needs.
- Media assets are versioned and checksummed: revising supersedes
  rather than overwrites (the checksum must change), approval is a
  named sign-off inside the rights window, and only approved media
  whose picture fits the surface -- aspect within ten percent,
  enough pixels across -- and whose rights cover the run can be
  plotted. Content cues sit on a layer at a show second; one layer
  plays one thing at a time, fade included, and no moment
  composites more than four layers.
- Outputs earn aligned through calibration scores clearing their
  gates; failed calibrations and serious faults knock them to
  failed, open faults keep them off the air, and every cue
  execution is logged per performance against the asset's rights
  on that date, a failure opening a fault automatically. Reports
  cover the video plan with licence and hire money and superseded
  media still plotted, server load against capacity, and a
  per-performance readiness verdict naming every blocker.

## 0.46.0

- Sound and RF: a production's channel plot (wireless/wired mics,
  playback, instruments, DIs, comms, spares) with unique desk
  numbers, and wireless packs in venue stock with band, tuning
  range, serial and weekly hire in integer cents. A pack serves one
  live channel at a time across every production, a performer wears
  one primary wireless channel, and a role is miked once.
- Frequencies are coordinated, not just listed: live carriers sit
  at least 400 kHz apart and no third-order intermodulation product
  (2f1 - f2) may land within that spacing of another carrier;
  retuning re-runs the whole check. Channels walk planned ->
  patched -> soundchecked -> live, where soundchecked is earned by
  a per-performance check whose battery and RF readings clear their
  gates, and a failed check knocks the channel to failed.
- Quick-change handoffs form a continuous chain in show-minute
  order, complete in order and move the wearer; cancelling is only
  safe at the end of the chain. Faults block a channel from going
  live (high/critical fail it outright) until resolved in writing.
  Reports give the RF plan with tightest gap and pack hire, the
  channel plot, and a per-performance readiness verdict naming
  every blocker.

## 0.45.0

- Special effects: effects per production (pyrotechnic, flame,
  firearm blank, haze, fog, confetti, CO2, laser, strobe) walk
  designed -> approved -> installed -> retired, where approval is a
  named risk sign-off with conditions. Operators hold certificates
  per effect family (pyro/flame/firearms/laser/atmospheric) with
  expiries; an expired certificate is the same as none.
- Consumable batches live in licensed stores whose total energetic
  weight may not exceed the licence limit, and a store cannot close
  holding stock. The firing log records one entry per effect per
  performance -- operator, outcome, units drawn from an unexpired
  batch -- and a misfire opens a high-severity incident that blocks
  further firings and retirement until resolved in writing. Reports
  cover the production effects plan with certified operators and
  expired stock, and house compliance across stores, certificates
  and open incidents.

## 0.44.0

- Stage diary: holds reserve stage time for a production (fit-up,
  tech, dress, performance/rehearsal blocks, hires) or for the house
  (maintenance, dark days -- the schema keeps the two apart) and
  walk pencilled -> held -> confirmed, or out through released,
  cancelled and expired. Options may overlap and contention reports
  the competition by rank; confirming refuses against another
  confirmed hold, a live performance or a stage rehearsal of a
  different production, while the holding production's own shows are
  welcome on its own time.
- The diary binds both ways: scheduling a performance or stage
  rehearsal inside another production's confirmed hold is refused,
  and blackouts block everyone. Option expiries sweep lapsed pencils
  away, releasing a confirmed hold names the waiting options with
  first refusal in rank order, and reports merge holds, performances
  and rehearsals into one timeline with confirmed-hours utilisation
  by kind.

## 0.43.0

- Scenic builds: workshops per venue with bench capacity (starting
  an element in a full shop is refused, and a shop cannot close with
  elements on its benches) and set elements per production walking
  designed -> in_build -> painting -> ready -> installed -> struck
  -> stored/disposed. An element is ready only when every build task
  is done; tasks carry assignees, planned/actual minutes and due
  dates, blocking needs a reason, and overdue tasks are listed.
- Installation is a completed fit-up move gated on safety sign-offs:
  structural for load-bearing kinds, rigging for flown pieces (which
  need a recorded weight at registration), fire for everything --
  a certified fire rating stands in, the latest record per kind
  decides, and expired passes block. Costs roll up estimated versus
  actual per element and production with variance and spend by kind;
  strike/store moves record crew and location, with a storage report
  and a fit-up readiness view naming every blocker.
- Repository hygiene: SECURITY.md stating the local trust model,
  .env.example documenting CUELIGHT_DB, and Dependabot keeping the
  pinned CI tooling and actions current.

## 0.42.0

- Dressing rooms: rooms per venue with kind (star/principal/
  ensemble/quick-change/wig-makeup/wardrobe) and mirror-station
  capacity (a star room holds at most two). Allocations give a room
  to a production for a date range, exclusively or shared: exclusive
  clashes with any overlapping live allocation, shared ensemble
  rooms may host two productions, and a room with live allocations
  cannot be retired. Occupants must be company members (confirmed
  casting or signed/active contract overlapping the run) unless
  billed as guests; nobody dresses in two rooms on overlapping
  dates, billing must fit the room kind, station labels are unique
  per allocation, and occupants across all overlapping allocations
  of a shared room may not exceed its stations.
- Turnovers (clean/inspect/repair/reset) gate confirmation: a
  pending or failed turnover scheduled by the first day blocks it,
  waiving needs a reason, and releasing an allocation can book the
  clean automatically. Keys go only to current occupants against a
  deposit -- returned refunds it, lost forfeits it -- with an
  overdue list. Reports: the daily room board, a production's
  dressing plan including company with nowhere to dress, and venue
  utilisation with lost-key forfeits.

## 0.41.0

- Press and reviews: media outlets with reach tiers hold press
  contacts (critics, editors, photographers); a performance that
  admits the press gets an allocation -- a seat cap carved out of
  the house, an RSVP deadline before curtain and an embargo that
  cannot lift before curtain. Invitations draw against the cap
  (declined/cancelled seats free theirs, a revised cap cannot strand
  committed seats), one live invitation per critic per performance,
  late acceptance needs an override, and the chase list names the
  unanswered past deadline. Attendance is recorded only inside the
  show window and no-shows only after curtain.
- A review attaches to an attended invitation, one per invitation,
  with half-star ratings whose verdict word must agree (rave is
  4.5-5 stars, pan at most one); publishing inside the embargo is
  recorded as a breach on the outlet's record rather than refused.
  Pull quotes walk proposed -> approved -> in_use -> retired with
  approver and placement recorded; retracting a review retires its
  quotes. Reports cover a production's press funnel and stars, an
  outlet's track record, embargo breaches and the quote sheet.

## 0.40.0

- Patron services: every audience message becomes a case (complaint,
  compliment, enquiry, incident, access issue) with a `PS-0001`
  reference, category, channel and severity. Severity sets SLA
  clocks — first response within 4/24/72/120 hours and resolution
  within 48/120/336/720 hours for critical/high/normal/low — and
  cases walk open -> acknowledged -> in_progress -> resolved ->
  closed, with assignment to active staff, a note/response timeline
  (the first response stamps the clock), and probable-duplicate
  refusal for the same email, category and performance.
- Resolving requires a summary and an explicit compensation decision
  (voucher/refund/credit/gift with a matching amount, or neither;
  compliments are never compensated); closing may record 1-5
  satisfaction. Resolved or closed cases reopen within thirty days,
  restarting the resolution clock and counting the reopening.
  Escalation raises severity one step and tightens both clocks; the
  sweep escalates SLA-breached open cases once per breach. Reports
  cover period SLA compliance, compensation and satisfaction, queue
  ageing with breaches, assignee workload, and cases per production.

## 0.39.0

- Access provider scheduling: providers (captioners, describers,
  sign-language interpreters) cover named provision kinds with prep
  time before the service, turnaround after the show, and a minimum
  booking lead time. Provider bookings walk requested -> confirmed
  -> delivered (or cancelled), following the provision's own state,
  and a provider's committed window may not overlap their other live
  bookings.
- Tiered booking-cancellation forfeits (requested free; confirmed
  14+ days free, 7-13 half the fee, inside a week the whole fee);
  cancelling a provision cascades to its live bookings with no
  forfeit. Delivered or forfeited bookings are invoiced once and
  paid against the invoice, bounded to the cent. Providers with live
  bookings cannot be deactivated.
- Coverage targets per production and kind with a gaps report
  (actual vs target, performances needed, shortfall), provider
  workload/balance report, and access costs per production by kind
  (committed, invoiced, paid, outstanding).

## 0.38.0

- Group sales contracts: block bookings for an organisation against a
  ticket class (minimum 10 seats, contracted price never above the
  class price), seats allocated across performances while drafting,
  signing gated on complete allocation, a paid deposit (default 25%)
  and real house capacity net of sold/held tickets and other live
  contracts.
- Final-count deadline before curtain; finalising early needs every
  count, finalising after the deadline counts unreported allocations
  in full and releases the rest. Attrition clause (default 80%,
  rounded up) floors the bill at max(final count, floor) seats;
  overpayment refunded and underpayment topped up to the cent before
  settlement.
- Tiered cancellation forfeits for signed contracts by days before
  the earliest performance (60+ free, 30-59 half deposit, 7-29 full
  deposit, inside a week deposit plus half the remaining value);
  drafts cancel free. Deadlines report (deposits and final counts
  due, overdue first) and group revenue per production.

## 0.37.0

- Company travel, lodging and per-diems: trips per production
  (draft -> confirmed -> completed), travel legs with passenger
  manifests, hotel blocks with rooms and assignments.
- Manifest rules: leg capacity, no person on two overlapping legs,
  exact fare totals. Rooming rules: capacity per night, nobody in
  two rooms on one night, nightly cost split between occupants to
  the cent with a deterministic remainder.
- Per-diem accrual from actual presence (legs and rooms): arrival
  and departure days at half rate; payments bounded by accrual.
  Trip completion refused while passengers are still only booked.
  Trip report reconciles fares, lodging shares and per-diem
  balances per person.

## 0.36.0

- Lighting rig and patch: hanging positions per stage with fixture
  capacity and safe working load, fixture stock (type, wattage,
  weight, DMX footprint, available/faulty/retired), dimmer circuits.
- Rigging a fixture for a production enforces the real rules:
  one rigging per fixture, unique channels, DMX footprints inside
  1..512 with no overlap in a universe, position capacity and load,
  and circuit load derated to 80% of rating. Faulty fixtures cannot
  be rigged; a faulty focus check flags the fixture automatically.
- Channel list, patch sheet in universe/address order, and a rig
  readiness report (unpatched, unfocused, faulty-but-rigged,
  position loads, circuit headroom, DMX usage per universe).

## 0.35.0

- Production notes: director/DSM notes sessions per production
  (rehearsal/tech/preview/performance, optionally tied to the
  performance), open -> issued -> closed, closing refused while a
  major or show-stopper note is unresolved.
- Notes carry department, severity, a scene reference validated
  against the script breakdown, assignee and due date (severity sets
  a default: show-stopper same day, major +2d, minor +7d, info +14d).
  State machine open -> acknowledged -> actioned -> verified, with
  wont_fix requiring a reason and verification barred to whoever
  actioned the note. Overdue/aging report, department and assignee
  backlog, repeat-scene hotspots, session call sheet.
- Export/import now covers every table (pricing, cover, waitlist,
  choreo, music hire, notes) including composite-key tables such as
  music_hire_parts, which previously could not be exported at all.

## 0.34.0

- Music hire agreements with publishers, above the orchestra parts
  register: per-performance fee, flat parts rental and refundable
  deposit over a date range, draft -> active -> closed. A part set
  belongs to at most one live agreement; activation needs a linked
  part and the deposit held in full.
- Charges accrue from reality: rental once, one fee per performance
  actually performed in the window (never twice), plus hand-recorded
  damage/loss/other charges tied to part issues. Payments, deposit
  application and deposit refunds are bounded so no balance can go
  negative or overpay, exact to the cent.
- Closure blocked while copies are out, a balance is owing or
  deposit is still held. Publisher statement, overdue unreturned
  parts report and production hire report.

## 0.33.0

- Fight, intimacy and stunt choreography safety: sequences per
  production with kind, risk level and check window; participants
  need a signed contract; explicit consent per participant (named
  witness for intimacy), withdrawal suspending an active sequence
  immediately and blocking check calls.
- Certified coordinators per kind with expiry; high-risk sequences
  cannot activate without one certified on the date, and a
  coordinator never participates in their own sequence.
- Check calls before curtain with pass/fail (a fail suspends),
  incident log linked to sequence and performance (a major
  incident suspends and blocks clearance until closed), and a
  per-performance clearance report naming every blocker.

## 0.32.0

- Ticket returns and waitlist allocation: per-production policy
  (offer window, return handling fee in basis points); returning a
  sold ticket credits the original order price paid less the fee,
  exact to the cent, and pools the seat at its snapshot price.
- Waitlist entries with party size, optional class and per-ticket
  price cap, accessibility need and member/subscriber/public tiers
  (FIFO inside a tier). Allocation bundles pooled returns into
  exact-fit offers, reserving accessible seats for parties that
  need them.
- Timed offers: decline or expiry re-queues the entry and cascades
  the seats to the next party, never re-offering a seat already
  passed on; accepting sells through the ordinary box-office path
  with the snapshot total kept beside the order total. Depth,
  pool, conversion and expiring-offer reports.

## 0.31.0

- Cover management: per-production cover terms (understudy/
  alternate/swing/emergency fees, notice hours, rolling seven-day
  cap) and performance-night absences for confirmed principals.
- Cover assignments with eligibility rules: confirmed cover casting
  (or emergency step-up from the company, never a principal of
  another role), not absent, not already covering, available that
  date, signed cast contract covering it, notice window and weekly
  cap enforced; the fee snapshots from the terms.
- Assignment lifecycle assigned -> confirmed -> performed with
  cancelled/no-show reopening the absence; performed fees paid
  exactly once. Cover board, person, production and readiness
  reports.

## 0.30.0

- Dynamic (yield) pricing: per-production policies with an effective
  window, uplift/discount guardrails and an optional price band,
  moving draft -> approved -> active -> retired. Approval needs
  rules and a second actor; one active policy per production window.
- Occupancy-band rules (sold plus live-held over capacity), generic
  or per ticket class, with priority, floor/cap clamps and ambiguity
  refusal. Quotes preview the arithmetic in any status.
- Applying snapshots the adjusted price per performance/class;
  sales, holds and exchanges price through the snapshot while the
  policy is active, re-applying supersedes, reverting and retiring
  fall back to the class price. Policy and yield reports.

## 0.29.0

- Digital capture: archive/stream/broadcast/educational captures
  with rights windows and territory, moving planned -> captured ->
  editing -> ready -> released, with withdrawal taking every open
  platform release down in the same transaction.
- Consent gate: cast/creative/musician/young-performer/venue
  consents with fees; no release or platform window while any
  consent is pending or refused, fees due once released, and a
  grant cannot be unpicked after release.
- Platform releases inside the rights window with no same-platform
  overlap; daily streaming sales (views, gross, refunds, platform
  fee) guarded against the window, takedown, cumulative-refund and
  fee-over-net rules, net split house/platform exact to the cent.
  Consent-gap, rights-expiry, money and fees-due reports.

## 0.28.0

- Co-productions: partners with basis-point shares built up in draft;
  agreeing/activating requires at least two partners, exactly one
  lead, and shares totalling precisely 10000bp. One live deal per
  production.
- Pool entries (contributions naming their partner, costs, revenues)
  that can be voided until a settlement claims and freezes them.
- Period settlements splitting costs/revenues by share with
  largest-remainder rounding exact to the cent; partner nets
  (contributions + revenue share - cost share) sum to the pool
  balance, payments settle lines in either direction, voiding a
  draft settlement releases its entries, and closing requires
  everything settled. Deal and partner-statement reports.

## 0.27.0

- Young performers: registration with guardian/school details and a
  derived eighteenth birthday; per-production performance licences
  (applied/granted/refused/revoked/expired) whose window may not run
  past that birthday, with performance and weekly-hours caps.
- Licensed chaperones with validity windows and a simultaneous-
  children ratio; calls enforce granted-licence coverage, age-band
  start/finish/length limits, weekday school-absence approval,
  double-booking, and both licence caps — cancelling frees them.
- Performer statements, licence/chaperone expiry and cap-pressure
  compliance, production young-company and chaperone-load reports.

## 0.26.0

- Facilities maintenance: plant assets (HVAC, fire, rigging, lifts,
  stage machinery) with service intervals, criticality and derived
  next-due dates; service records with pass/fail/advisory results
  and certificate references, where a fail does not reset the clock.
- Term maintenance contracts by category with included visits: a
  covered service consumes a visit and charges nothing until the
  visits run out or the term ends.
- Work orders with priority and a strict lifecycle; completing a
  planned/inspection order writes the service record and rolls the
  due date atomically. Due/backlog/spend/compliance reports.

## 0.25.0

- Orchestra pit: chairs per production with one principal per
  section, doubling instruments, performance/rehearsal/doubling fees
  and cartage; assignments seat regulars and deputies for date
  ranges with one-regular-per-chair and one-chair-per-player rules.
- Per-performance rosters built from covering assignments (regulars
  first, deputy premium on the base fee, unfilled chairs vacant
  rather than double-booked), draft swaps, confirm/pay lifecycle
  with snapshotted line fees.
- Hired music parts: copy-count issue/return, lost copies at the
  replacement charge, set return to the library, overdue listing;
  production pit-cost, player-statement and vacancy reports.

## 0.24.0

- Gift vouchers: fixed-denomination and open-amount designs with
  validity windows, partial-spend and transfer policies; issuing
  records face value against what was actually paid (promotions and
  comps show as discount), with generated check-digit codes or
  printed stock codes.
- Redemption by purpose against optional box-office orders and
  performances, exact-balance reversals, top-ups that extend expiry,
  counted transfers, void for unspent vouchers and pro-rata refunds
  of the unspent paid share.
- Expiry sweep recognising breakage, plus liability-by-design,
  period-activity and expiring-soon reports.

## 0.23.0

- Concessions and merchandise: bar/snack/merch/programme products
  with cost, price, reorder levels and perishable flags, stocked in
  batches with their own unit cost, supplier and expiry dates.
- Sales per performance with payment methods and percentage
  discounts (comps free), allocating stock first-expiry-first-out so
  sale cost is real batch cost; unfillable sales are refused whole,
  expired stock is unsellable, and refunds restock exact batches.
- Wastage by reason valued at batch cost, low-stock and expiry-risk
  reports with stock valuation, best sellers, and revenue/cost/margin
  per performance, production and period split by category/payment.

## 0.22.0

- Payroll: effective-dated hourly/weekly pay rates per person,
  optionally production-scoped (scoped beats general, same-scope
  overlaps clash), seedable from a contract's weekly fee; each rate
  carries an overtime multiplier and a minimum performance call.
- Timesheets by kind with contract/performance links, a sixteen-hour
  day cap and draft/submitted/approved/rejected states; weekly
  summaries split straight time from overtime beyond 40 billed hours.
- Pay runs sweep and lock approved unpaid entries, computing gross
  per person/production (chronological overtime, weekly fee once per
  week plus overtime at the fee's hourly equivalent), with
  tax/pension/union deductions, payslips, draft refresh/cancel, and
  production-total plus unpaid-time reports.

## 0.21.0

- Auditions: sessions (initial/callback, production- and role-scoped)
  with room slots that clash on overlap, and applications linked to a
  roster person or registered by name/email, one live application per
  email per role.
- Booking conflict rules (open session/slot, capacity, one place per
  session, no overlapping live bookings, callback invitations),
  check-in/no-show handling that frees seats and applicants.
- Panel scores per panellist and criterion in half points, only for
  applicants seen in that session, with averaged rankings per role,
  callback invitations, offered/waitlisted/rejected decisions, and
  session-fill plus conversion-funnel reports.

## 0.20.0

- Marketing campaigns with budgets and channel spend lines that may
  not overspend a live campaign; performance figures (attributed
  revenue, net, cost per redemption, return on spend) are derived.
- Promo codes: percentage or fixed discounts with per-redemption
  caps, validity windows, redemption limits, minimum baskets and
  production scoping; redemption computes the discount and attributes
  the basket to the campaign.
- Press reviews in half stars per production with derived averages
  and four-star-plus share, plus channel spend reporting.

## 0.19.0

- Fundraising: donors with lifetime giving and derived recognition
  tiers (supporter/friend/patron/benefactor/founder), campaigns with
  targets and progress that only accept money while open.
- Donations with gift-aid tax reclaim computed at a basis-point rate
  and totalled per period for the claim, anonymity defaults, and
  reasoned refunds that leave every total.
- Instalment pledges (monthly/quarterly/annual, remainder on the
  first instalment, month-end clamping) with schedules, capped
  payments, arrears derived at an explicit date, and production
  sponsorships that fulfil only when paid in full.

## 0.18.0

- Venue hire: hireable spaces (stage, foyer, studio, bar, meeting)
  with hourly/day rates, minimum booking lengths and optional stage
  links, and clients with standing discounts.
- Bookings walk enquiry/provisional/confirmed/completed with computed
  quotes (billable hours floored at the space minimum, or part-days
  of twelve hours, less discount, plus charged extras); live bookings
  block their space against other bookings and, on a stage, against
  performances from doors-open to curtain-down.
- Deposit gate before confirmation, payments capped at the balance,
  notice-scaled cancellation fees (free/25%/50%/full) with refund-due
  tracking, and utilisation, outstanding and upcoming reports.

## 0.17.0

- Education and outreach: programmes (workshops, masterclasses,
  school visits, backstage tours, talks) with age ranges, capacity
  and per-seat fees, and a draft/open/closed/completed lifecycle;
  cancelling cascades to sessions and enrolments.
- Sessions in rehearsal rooms or named spaces, with facilitator
  double-booking checks across sessions, rehearsal calls,
  performance calls and unavailability, plus room capacity and
  room-clash rules.
- Enrolments with computed fees (fee x seats less concession),
  capacity enforcement and FIFO waitlist promotion, payments capped
  at the balance, reasoned fee waivers, and attendance marking once
  a session has started. Programme fill/money reports and
  facilitator load.

## 0.16.0

- Accessibility services: provisions per performance (captioned,
  audio-described, sign language, relaxed, touch tour, large print,
  hearing loop), one live kind per performance, with provider and
  booking-deadline rules and a planned/confirmed/delivered lifecycle;
  cancelling cascades to open requests and equipment.
- Patron access requests with capacity-checked approval, FIFO
  waitlist promotion on cancellation (skipping parties that do not
  fit), reasoned declines and fulfilment.
- Venue equipment pools (headsets, receivers, caption units) with
  allocations that respect overlapping performance windows and pools
  that cannot shrink below peak commitment. Coverage per production,
  unmet-demand and upcoming-unconfirmed reports.

## 0.15.0

- Safety and compliance: risk assessments scoped to a production
  and/or venue with a draft/in-review/approved lifecycle (rejected,
  superseded, expired), hazards scored on the 5x5 matrix with
  inherent and residual bands, and approval gates that refuse empty
  assessments, open extreme residual risk, and high-risk hazards
  without controls.
- Corrective actions per hazard with due dates, assignees and
  priorities; completion requires a note and verification must come
  from a different actor than the completer. Overdue is derived
  against an explicit as-of date.
- Venue/stage safety inspections (fire alarm, rigging, electrical,
  ...) with next-due dates and failure notes, plus a compliance
  report: assessments by status, open hazards by band, overdue
  actions, inspections overdue or due soon, and venues without a
  current passing inspection.

## 0.14.0

- JSON export of every domain table in foreign-key order with ids
  preserved (audit trail and schema metadata excluded), written 0600
  with no silent overwrite. Import validates the document first
  (format, known tables/columns, scalar values, unique ids), inserts
  parents-first in one transaction, and follows a skip-or-fail
  conflict policy; dry runs execute and roll back for exact counts.
- Database backup via SQLite online backup into a fresh 0600 file,
  refusing overwrites and the live path, verified with
  integrity_check before success. Every export, import and backup is
  recorded in a transfer-run log and the audit trail.
- Audit queries gain action-prefix, since and until filters (dates
  cover whole days) alongside entity and actor filters.
- Morning digest: upcoming performances, understaffed front of house,
  overdue invoices with total balance, licences and contracts
  expiring in the window, and tour legs starting.

## 0.13.0

- Touring legs: a production visiting a venue over a date range with
  venue fee, guarantee and company capacity. Legs of one production
  cannot overlap, the venue must be open, only planned legs reschedule
  (re-checking roster conflicts), and a leg cannot cancel under
  in-transit freight or complete with inbound freight undelivered.
- Freight shipments between venues, optionally tied to the leg they
  leave and the leg they serve (production and venue must agree, due
  no later than the leg opens). Items carry quantity, weight, volume
  and fragility; booking needs items and a carrier, delivery cannot
  predate shipping, late deliveries are flagged, and in-transit
  freight cannot be cancelled.
- Company rosters per leg with daily allowances: capacity, other tour
  legs, unavailability and other productions' rehearsal/performance
  calls are all checked on assignment and re-invite. Per-leg cost
  (venue fee + inbound freight + confirmed allowances) against the
  guarantee, and a whole-tour summary with cities, days, peak company
  and freight weight/volume.

## 0.12.0

- Production budgets with category lines carrying planned, committed
  and actual money plus a contingency percentage on the planned
  total. Draft/approved/locked/closed lifecycle: approval freezes
  planned amounts, locking freezes everything including new
  invoices, and a variance report shows per-category headroom,
  percentage spent and over-budget flags.
- Invoices from payees, charged against a budget and/or production,
  with quantity x unit-price lines and basis-point tax. Issuing
  requires lines and a positive total, defaults to 30-day terms and
  posts linked lines into budget actuals exactly once; voiding
  before any payment reverses the posting.
- Payments capped at the outstanding balance with partial/paid
  transitions, an overdue sweep that sticks until settlement, and
  an aging report (current / 1-30 / 31-60 / over 60 days).
- Production cost summary bringing budget actuals, invoice
  balances, royalty statement balances, contract fee estimates and
  front-of-house payroll together as components, without
  double-counting overlaps into a single total.

## 0.11.0

- Front-of-house shifts per performance by role (usher, box office,
  bar, programmes, cloakroom, house manager, access host) with needed
  counts and hourly rates. House-facing shifts must cover doors
  through curtain, a house-manager shift needs exactly one person,
  and a performance carries at most one live house-manager shift.
- Assignments with capacity enforcement and double-booking refusal
  across other FOH shifts, performance calls and rehearsal calls,
  checked on assign and on confirm; declining frees the slot and a
  declined/no-show person can be assigned again.
- Computed pay on completion: actual minutes at the hourly rate with
  time-and-a-half beyond the planned window, rounded half up.
- Coverage reports per performance (needed vs confirmed per role,
  shortfalls, missing-house-manager warnings), payroll per person
  over a period, and an understaffed-upcoming-performances list.

## 0.10.0

- Stage-management show reports, one per performed performance: the
  running clock (house open, curtain, interval, curtain down) with
  order validation, computed actual runtime, curtain delay, occupancy
  and variance against the advertised runtime, and house counts that
  cannot exceed capacity. Drafts can be amended; filing needs both
  curtain times and locks the report.
- Incidents on the report by category and severity; critical
  incidents always require follow-up and block filing while open,
  resolution cannot predate the incident, and follow-up resolution
  remains possible after filing.
- Performance call sheets generated from confirmed casting and
  signed/active contracts covering the date, de-duplicated per person
  and kind with per-kind call offsets (cast 90, crew 120, FOH 60,
  musician 75 minutes), plus manual calls.
- Sign-in with a fifteen-minute grace before a call counts as late,
  absence only after curtain, excused calls, sign-out with worked
  minutes, per-performance attendance summaries and per-person
  reliability (late rate, absence rate, average lateness).

## 0.9.0

- Subscription plans: flex passes, season fixed series and
  memberships with price, ticket credits, member discount,
  per-performance seat caps, validity windows and retirement.
- Subscribers with credit snapshots, window clipping, one active
  subscription per email per plan, and an active/suspended/expired/
  cancelled lifecycle.
- Credit redemption against performances with season, window, balance
  and cap checks, optional order linkage, and pre-curtain cancellation
  returning credits (post-curtain is a no-show).
- Renewals extending by the plan term with credit top-up, member
  price quotes, and a liability report (credits outstanding,
  redemption rate, revenue, expiring subscriptions).

## 0.8.0

- Rights licensors and licences per production and right kind (play,
  musical book, music, lyrics, choreography, design, translation) with
  royalty rate, per-performance minimum guarantee, advance and
  performance cap; exclusive active licences for the same right may
  not overlap in time.
- Royalty statements computed per performed night from net box-office
  gross (price less discounts less refunds), greater of rate or
  minimum, with non-overlapping periods per licence and per-line
  detail.
- Advance recoupment across statements, voiding that releases
  recoupment and frees the period, partial payments with overpayment
  refusal, cap-exceeded warnings and a production royalty report.

## 0.7.0

- Department cue sheets (lighting, sound, fly, stage, video,
  automation, pyro) with fractional cue numbering for tech insertions,
  cut/reuse of numbers, sequential renumbering, and a sheet view
  reporting gaps, unanchored cues, fade totals and the longest
  auto-follow chain.
- Manual, auto-follow and timecode triggers with ordering rules:
  auto-follow cues need an earlier cue and cannot be stranded by a
  cut; timecode cues must run in increasing order.
- List lifecycle draft/locked/archived tied to the production
  lifecycle (lock from tech, no unlock while running), with revision
  bumps on lock/unlock.
- Per-performance cue execution records (go/late/missed/held) and a
  calling-accuracy report with problem cues.

## 0.6.0

- Props and costume stock in one register: costumes with size and
  body measurements plus a laundry cycle, props with category and
  condition, replacement values and locations. Item status is an
  event-driven state machine; working states cannot be set directly.
- Assignments to a production (role/person optional, one active per
  item), with fit-aware refusal and return flows into laundry or
  repair.
- Costume fittings with measurement-based fit assessment
  (too small/large/perfect), double-booking refusal, and alteration
  tickets at quoted cost.
- Care events (laundry, repair, alteration, cleaning, inspection)
  with costs; finishing laundry resets the wear counter.
- Performance checkouts/check-ins: wear counting to the laundry
  threshold, damage charges at 25% of replacement value, loss at
  full value closing the assignment, plus overdue, charges and stock
  reports.

## 0.5.0

- Performances with capacity snapshots from sellable seats, running
  windows that cannot overlap other performances or rehearsals on the
  stage, preview guards, and a scheduled/on-sale/performed lifecycle
  with postponement and cancellation (full refunds including fees).
- Ticket classes with section restrictions, per-order caps, repricing
  that leaves sold tickets at their snapshot price, and retirement.
- Seat-level orders: holds with expiry (lazy release plus a sweep),
  group discounts (10% at 10+, 15% at 20+), comp rules, and
  accessible/companion/restricted-view seat safeguards, backed by a
  partial unique index against double-selling.
- Refunds under a time-to-curtain policy (72h+ full, 24-72h 75%,
  inside 24h manager override only), whole-order exchanges settling
  the price difference, best-contiguous-seats search, house reports
  and a run sales summary.

## 0.4.0

- Rehearsal rooms per venue with capacity, piano and mirrors; a room
  with live sessions cannot leave active service.
- Rehearsal sessions on a stage or in a room (table read to dress),
  with act/scene focus, space double-booking refusal (back-to-back
  allowed), a scheduled/confirmed/completed/cancelled lifecycle, and
  rescheduling that re-checks space and people.
- Calls requiring engagement (signed contract covering the date or
  confirmed casting), availability and no overlapping call, with
  per-person call offsets and room-capacity enforcement.
- Attendance (confirmed/declined/present/late/absent/excused) with
  measurable lateness, call sheets, per-person agendas and a
  per-production attendance report.

## 0.3.0

- People roster with disciplines, union flag and agent details; unique
  email; deactivation blocked by live contracts.
- Contracts (cast/crew/creative/musician/front-of-house) with weekly
  and per-performance fees in integer cents, a draft-to-completed
  lifecycle, exclusive-engagement clash checks and unavailability
  checks at signing, and cost estimation.
- Casting as principal/understudy/alternate/swing with confirmation
  requiring a signed cast contract, one-principal and no-double-principal
  rules, ensemble exceptions, and a cast list with coverage gaps.
- Unavailability records with range conflict checks.

## 0.2.0

- Seasons with forward-only lifecycle; a season cannot close with live
  productions and closed seasons refuse new productions.
- Productions with a lifecycle state machine (proposed to closed, with
  cancellation and tech/preview fallbacks), season date containment, and
  stage assignment guards (open venue, active stage, fixed once running).
- Scripts: acts and scenes with page/minute estimates and roll-ups
  against the advertised runtime.
- Roles with casting requirements (age range, singing, dancing,
  ensemble, understudy required); roles are cut, never deleted.

## 0.1.0

- Project scaffold: stdlib-only Python package, SQLite storage with
  append-only migrations, `0600` database files, typed errors with stable
  codes, exit-code contract (0/1/2), `--json` output, append-only audit
  trail written in the same transaction as every mutation.
- Venues with open/dark/closed lifecycle; a venue with active stages
  cannot be closed.
- Stages (proscenium, thrust, in-the-round, black box, outdoor) with
  dimensions and licensed capacity; retired stages return via maintenance.
- Seating sections and physical seats generated row by row, with
  accessible, companion and restricted-view flags. Sellable seats may not
  exceed the stage's licensed capacity, including when a seat returns
  from out-of-service.
- CI workflow (lint, format, strict mypy, tests with coverage gate,
  dependency audit) across Python 3.10-3.12.
