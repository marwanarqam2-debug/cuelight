# Schema and migrations

Cuelight stores everything in one SQLite file. The schema evolves
through numbered, append-only migrations; this page is the map.

## Layout

- `src/cuelight/schema_001_010.py` … `schema_086_090.py` (one
  module per ten migrations, five where a decade grew large) and
  `schema_091_120.py` — the
  migration scripts, grouped by decade so no single file holds
  the whole history. Each entry is `(version, SQL script)`.
- `src/cuelight/schema.py` — joins the decade modules into the one
  ordered `MIGRATIONS` list and exposes `SCHEMA_VERSION`.
- `src/cuelight/db.py` — connection handling and the migration
  runner (`migrate`), re-exporting `MIGRATIONS`/`SCHEMA_VERSION`.

## Rules

- A shipped migration never changes. New schema is the next
  numbered entry appended to the newest module (a new module
  starts every ten entries).
- Migrations run in order, each in its own transaction, when a
  database is opened; any older database upgrades in place
  through every step. A database newer than the build is refused
  rather than guessed at.
- There are no down-migrations: the file is the record, and the
  safe way back is the backup taken before upgrading (see
  [portability.md](portability.md)). Append-only also means a
  column, once shipped, keeps its meaning; retire it in favour of
  a new column instead of repurposing it.
- New tables are added to `portability.EXPORT_TABLES` in
  foreign-key order so export/import/backup cover them.

## Inspecting a database

```bash
cuelight --db house.db doctor        # integrity, schema version, size
sqlite3 house.db ".tables"           # every table
sqlite3 house.db "SELECT value FROM schema_meta WHERE key='schema_version'"
```

Money columns are integer USD cents (`*_cents`), measurements
carry their unit in the name (`*_kg_x10`, `*_ms_x100`), and every
mutation writes an `audit_log` row in the same transaction as the
change it describes.
