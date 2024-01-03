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
- **Command modules** (`commands_<area>.py`) are the thin argparse
  layer: they declare flags, call one domain function, and render the
  result as text or `--json` through `cli_common.Result`.
- **Shared plumbing**: `db.py` (connection, append-only migrations,
  the `mutate()` transaction wrapper), `validation.py` (boundary
  normalisation: codes, text, dates, money, choices), `errors.py`
  (typed errors with stable codes), `render.py` (tables and
  key/value output), `audit.py` (the append-only audit trail) and
  `portability.py` (export/import/backup).

## Invariants

- Every mutation runs in one `BEGIN IMMEDIATE` transaction together
  with its audit row, so the trail can never describe a change that
  did not happen. The `--actor` is an accountability label, not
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
