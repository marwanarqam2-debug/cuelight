# Data portability, backup, audit and digest

```bash
cuelight data export house.json
cuelight data import house.json --dry-run
cuelight data import house.json --on-conflict skip
cuelight data backup house-2026-10-01.db
cuelight data runs
cuelight data digest --as-of 2022-10-01 --days 14
cuelight audit --action finance. --actor "Sam Stage" \
    --since 2022-09-01 --until 2022-09-30
```

## Export and import

`data export` writes every domain table — venues through tour rosters —
to one JSON document in foreign-key order, row ids preserved, with a
format marker and per-table counts. The audit trail, schema metadata,
transfer log and settings table are deliberately excluded
(`portability.EXCLUDED_TABLES`): an export is the house's data, not
its history or local policy. Every other table in the schema appears
exactly once, parents before children, so an import can insert in
export order with foreign keys on. The file is created `0600` and never silently
overwritten (`--force` replaces it).

`data import` validates the whole document before writing anything:
format marker and version, known tables and columns only, scalar
(string/integer/null) values, and unique integer ids per table. Rows
are then inserted parents-first in one transaction, so foreign keys
hold throughout. A row whose id already exists is handled by the
conflict policy: `skip` (the default) leaves existing rows alone —
including rows that clash on a unique value such as a venue code —
while `fail` refuses the entire import. `--dry-run` performs the real
inserts and rolls them back, so its inserted/skipped counts are exact
and nothing is recorded. Every real export, import and backup is
recorded in the transfer log (`data runs`) and the audit trail.

## Backup

`data backup` copies the live database with SQLite's online backup
into a fresh `0600` file. It refuses to overwrite an existing file and
refuses the live database path itself, then runs `integrity_check` on
the copy; a copy that fails verification is deleted and the command
fails. The result reports size, table count and schema version.

## Audit queries

`audit` filters by `--entity`, `--entity-id`, `--actor-filter`,
`--action` (a prefix, so `finance.` finds every finance action and
`touring.freight` narrows to freight), and `--since` / `--until`,
which accept a date (the whole day) or a datetime. `--limit` caps the
rows returned, newest first.

## Digest

`data digest` is the morning report for a window starting `--as-of`
(default today) lasting `--days` (default 14): performances coming up,
front-of-house cover that is short (including missing house managers),
invoices already overdue with their total balance, rights licences and
signed/active contracts expiring inside the window, and tour legs
starting. Counts headline the report; each non-empty section lists its
rows.
