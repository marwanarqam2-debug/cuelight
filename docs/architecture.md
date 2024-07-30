# Architecture

Cuelight is a single-process, stdlib-only Python CLI over one SQLite
database file. It is built for a venue office machine: no server, no
network, no runtime dependencies.

## Layers

- **Domain modules** (`venues.py`, `boxoffice.py`, `licensing.py`,
  `insurance.py`, ...) hold the rules for one area of theatre
  operations. They take a `sqlite3.Connection` plus plain values,
  return plain dicts, and raise typed errors. They never parse
  arguments or print.
- **Report modules**: the largest departments split their
  read-only report/digest builders into a sibling module --
  `flying_reports.py`, `power_reports.py`, `waterfx_reports.py`,
  `drones_reports.py`, `grants_reports.py`, `volunteers_reports.py`,
  `lasers_reports.py`, `animals_reports.py`, `puppetry_reports.py`,
  `privacy_reports.py`, `sponsorship_reports.py` and
  `festival_reports.py`, plus `flying_readiness.py` for flying's
  readiness gates. The builders aggregate the owning module's views
  and mutate nothing; they are re-exported from the owning module
  (`power.digest`, `flying.readiness`, ...) so the public API is the
  domain module, and each builder imports its owner inside the
  function to avoid a circular top-level import.
- **Command modules** (`commands_<area>.py`) are the thin argparse
  layer: they declare flags, call one domain function, and render the
  result as text or `--json` through `cli_common.Result`.
- **Shared plumbing**: `db.py` (connection, the `mutate()`
  transaction wrapper; the append-only migrations themselves live
  in per-decade `schema_*.py` modules joined by `schema.py`), `validation.py` (boundary
  normalisation: codes, text, dates, money, choices), `errors.py`
  (typed errors with stable codes), `render.py` (tables and
  key/value output), `audit.py` (the append-only audit trail) and
  `portability.py` (export/import/backup).

## Shared helpers

Small helpers live once, in the plumbing layer, instead of being
copied into each domain or command module:

- `validation.bounded_cents(value, field, minimum=..., maximum=...)`
  is the one money range check; modules pass their own ceiling
  instead of wrapping `bounded_int` in a private `_money`.
- `render.money_rows`, `render.money_field_row` (render cent fields
  in place, keeping `None`) and `render.money_suffix_row` (render
  `amount_cents` as `amount` alongside the integer) are the money
  formatting loops for text tables.
- `records.py` holds the generic record lookups (`by_code`,
  `check_unique`, `lookup_id`, `list_views`). SQL identifiers
  cannot be bound parameters, so every table, ordering and column
  identifier interpolated by these helpers is first checked against
  an explicit frozenset allowlist declared in the calling module
  (`_CODE_TABLES`, `_LIST_FROM`, `_LIST_ORDERS`, ...); anything
  outside the set is refused with a typed `bad_identifier` error
  before any SQL is built. Values are always bound parameters.
- `department.py` holds the plumbing the technical departments
  (flying, drones, lasers, power, water effects, puppetry,
  makeup, intimacy) share: `active_person`, `unique_code`,
  `maintenance_totals`, `asset_column` and
  `certification_state`. Department facts (table names,
  conflict codes, maintenance kinds) stay in the owning
  module and are passed in; unknown tables or asset kinds
  are typed errors, never bare `KeyError`s.
- `errors.require_not_none(value, name)` narrows an internal
  invariant, raising a typed `invariant_violated` `StateError`
  instead of a bare `assert ... is not None`, so the check holds in
  optimised runs too.

## Invariants

- Every mutation runs in one `BEGIN IMMEDIATE` transaction together
  with its audit row, so the trail can never describe a change that
  did not happen, and the guard reads a mutation depends on --
  record fetches, status and uniqueness checks, capacity and
  money aggregates, overlap windows, pricing and seat resolution --
  happen inside that same transaction in every domain module, so
  the state checked is the state committed against. Pure input
  validation (codes, text, dates, choices, ranges on the
  arguments) stays outside, ahead of the transaction, and error
  precedence is unchanged. Where a wrapper delegates to a private
  transition helper, its checks run once before the call and
  again inside the helper's transaction against the freshly read
  record; the shared department helpers (`schedule_maintenance`,
  `return_hire`) likewise run each department's asset/hire guard
  reads inside their transaction. A few operations compose
  several such transactions in sequence instead of one --
  `waitlist.return_ticket`/`join` then `allocate`,
  `waitlist.accept_offer` (box-office sale, then acceptance by
  compare-and-swap on the offer status),
  `immigration.charge_quoted_fees`, `patron.sweep_breaches`,
  `festival.promote_next_waitlisted`, `insurance.renew_policy`
  and `payroll.rate_from_contract` -- so for those the invariant
  holds per constituent transaction, not across the whole
  operation. The `--actor` is an accountability label, not
  authentication; see `SECURITY.md` for the trust model.
- Money is integer USD cents; percentages are basis points; rounding
  is explicit (half up) at the point of calculation.
- Schema migrations are append-only and versioned in `schema_meta`;
  a database newer than the build is refused rather than guessed at.
  Database, export and backup files are created `0600`.
- Exit codes are part of the interface: 0 answered, 1 a negative
  answer (a compliance gate saying no), 2 unusable input. `--json`
  mirrors the same answers for scripting.

## Data flow

`cli.main` builds the parser from every `commands_*` module, opens
the database (migrating if needed), dispatches to the command, and
renders its `Result`. Domain functions validate at the boundary,
enforce cross-entity rules inside the transaction (overlap checks,
capacity gates, state machines, money caps), and return the new
state; nothing is cached between invocations.
