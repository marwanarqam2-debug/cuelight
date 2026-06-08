# Contributing to Cuelight

Cuelight is a stdlib-only Python 3.10+ CLI backed by SQLite. There are
no runtime dependencies and none should be added: everything is built
on the standard library so the tool installs anywhere Python does.

## Development setup

```bash
python3 -m venv .venv
. .venv/bin/activate
pip install -r requirements-dev.txt
pip install -e .
```

Development tools are pinned in `requirements-dev.txt` and
hash-locked per Python version: `requirements-dev.lock` (3.12),
`requirements-dev-py311.lock` and `requirements-dev-py310.lock`.
CI installs each matrix leg from its own lockfile with
`--require-hashes` (pip itself is pinned in the workflow first),
so no leg resolves unhashed. After changing a pin, regenerate
all three locks:

```bash
pip-compile --generate-hashes -o requirements-dev.lock requirements-dev.txt
uv pip compile --python-version 3.11 --generate-hashes \
  --no-emit-package pip -o requirements-dev-py311.lock requirements-dev.txt
uv pip compile --python-version 3.10 --generate-hashes \
  --no-emit-package pip -o requirements-dev-py310.lock requirements-dev.txt
```

The per-version locks exist because the resolved graph genuinely
differs by version (for example coverage and filelock cap lower
on 3.10, and exceptiongroup/tomli only appear there); a single
3.12 lock cannot be installed with hashes on the older legs.
`--no-emit-package pip` matches pip-compile, which never emits
pip itself. CI runs `python scripts/check_lockfiles.py`, which
fails if any lockfile no longer pins the tools at the versions
`requirements-dev.txt` names, so a forgotten regeneration is
caught instead of passing silently.

## Quality gates

Every change must pass the same gates CI runs:

```bash
ruff check src tests
ruff format src tests
mypy src
python scripts/check_lockfiles.py
python -m pytest -q --cov=src/cuelight --cov-branch --cov-fail-under=90
pip-audit
```

## Conventions

- One domain module per area (`src/cuelight/<area>.py`) holding the
  rules, plus a thin `commands_<area>.py` that only parses arguments
  and renders. Domain modules never import argparse.
- Every mutation runs inside `db.mutate()` (BEGIN IMMEDIATE) and
  writes an audit row naming the required `--actor`.
- Money is integer USD cents everywhere; never floats. Dates are ISO
  `YYYY-MM-DD`, timestamps ISO 8601.
- Errors are typed (`errors.py`) with stable codes. Exit codes: 0
  answered, 1 negative answer (for example a gate that says no), 2
  unusable input.
- Schema changes are append-only migrations: append the next
  numbered entry to the newest `schema_*.py` era module (joined
  by `schema.py`, re-exported as `db.MIGRATIONS`); never edit a
  shipped migration. New tables are added to
  `portability.EXPORT_TABLES` in foreign-key order.
- Shared helpers live in `validation.py`, `cli_common.py`,
  `render.py`, `records.py`, `department.py` and `errors.py` —
  reuse them instead of
  copying small functions into a new module. In particular: money
  range checks go through `validation.bounded_cents`, money table
  formatting through the `render.money_*` helpers, generic
  by-code/unique/list lookups through `records.py` with an explicit
  identifier allowlist declared in your module, and internal
  invariants through `errors.require_not_none` rather than bare
  `assert ... is not None`.
- Each release bumps the version in `pyproject.toml` and
  `src/cuelight/__init__.py`, adds a `CHANGELOG.md` entry, updates the
  README command table, ships a `docs/<area>.md` guide, and is tagged
  `v<version>`. Commits follow Conventional Commits.

## Tests

Tests live in `tests/test_<area>.py`, one file per domain area, using
the `conn` and `run` fixtures from `tests/conftest.py`. Assert exact
cent arithmetic and state-machine refusals, not just happy paths, and
cover the CLI surface (including `--json`) for each new command group.
