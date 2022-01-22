"""SQLite storage: connection handling and append-only migrations.

Rules every domain module relies on:

* One database file, created with ``0600`` permissions.
* Foreign keys always on; rows come back as ``sqlite3.Row``.
* Migrations are append-only: a shipped migration never changes, new
  schema arrives as the next numbered migration, and any older database
  upgrades through every step in order.
* Every mutation runs inside ``BEGIN IMMEDIATE`` (see :func:`mutate`)
  together with its audit row, so state and history commit atomically.
"""

from __future__ import annotations

import os
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from cuelight.errors import ValidationError

# Each entry: (version, SQL script). Append only; never edit a shipped entry.
MIGRATIONS: list[tuple[int, str]] = [
    (
        1,
        """
        CREATE TABLE schema_meta (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        );
        CREATE TABLE audit_log (
            id INTEGER PRIMARY KEY,
            actor TEXT NOT NULL,
            action TEXT NOT NULL,
            entity TEXT NOT NULL,
            entity_id INTEGER,
            detail TEXT NOT NULL DEFAULT '{}',
            created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S', 'now'))
        );
        CREATE INDEX idx_audit_entity ON audit_log (entity, entity_id);
        CREATE INDEX idx_audit_actor ON audit_log (actor, id);

        CREATE TABLE venues (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            city TEXT NOT NULL DEFAULT '',
            address TEXT NOT NULL DEFAULT '',
            timezone TEXT NOT NULL DEFAULT 'UTC',
            status TEXT NOT NULL DEFAULT 'open'
                CHECK (status IN ('open', 'dark', 'closed')),
            created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S', 'now'))
        );

        CREATE TABLE stages (
            id INTEGER PRIMARY KEY,
            venue_id INTEGER NOT NULL REFERENCES venues (id),
            code TEXT NOT NULL,
            name TEXT NOT NULL,
            stage_type TEXT NOT NULL DEFAULT 'proscenium'
                CHECK (stage_type IN
                    ('proscenium', 'thrust', 'in_the_round', 'black_box', 'outdoor')),
            width_cm INTEGER NOT NULL DEFAULT 0 CHECK (width_cm >= 0),
            depth_cm INTEGER NOT NULL DEFAULT 0 CHECK (depth_cm >= 0),
            licensed_capacity INTEGER NOT NULL DEFAULT 0
                CHECK (licensed_capacity >= 0),
            status TEXT NOT NULL DEFAULT 'active'
                CHECK (status IN ('active', 'maintenance', 'retired')),
            UNIQUE (venue_id, code)
        );
        CREATE INDEX idx_stages_venue ON stages (venue_id);

        CREATE TABLE seating_sections (
            id INTEGER PRIMARY KEY,
            stage_id INTEGER NOT NULL REFERENCES stages (id),
            code TEXT NOT NULL,
            name TEXT NOT NULL,
            kind TEXT NOT NULL DEFAULT 'stalls'
                CHECK (kind IN ('stalls', 'circle', 'balcony', 'box', 'gallery',
                                'standing')),
            sort_order INTEGER NOT NULL DEFAULT 0,
            UNIQUE (stage_id, code)
        );
        CREATE INDEX idx_sections_stage ON seating_sections (stage_id);

        CREATE TABLE seats (
            id INTEGER PRIMARY KEY,
            section_id INTEGER NOT NULL REFERENCES seating_sections (id),
            row_label TEXT NOT NULL,
            seat_number INTEGER NOT NULL CHECK (seat_number >= 1),
            label TEXT NOT NULL,
            accessible INTEGER NOT NULL DEFAULT 0 CHECK (accessible IN (0, 1)),
            companion INTEGER NOT NULL DEFAULT 0 CHECK (companion IN (0, 1)),
            restricted_view INTEGER NOT NULL DEFAULT 0
                CHECK (restricted_view IN (0, 1)),
            status TEXT NOT NULL DEFAULT 'available'
                CHECK (status IN ('available', 'out_of_service', 'removed')),
            UNIQUE (section_id, label)
        );
        CREATE INDEX idx_seats_section ON seats (section_id, status);
        """,
    ),
]

SCHEMA_VERSION = MIGRATIONS[-1][0]


def default_db_path() -> Path:
    """Where the database lives when ``--db`` is not given."""
    override = os.environ.get("CUELIGHT_DB")
    if override:
        return Path(override)
    return Path.home() / ".cuelight" / "cuelight.db"


def connect(path: Path) -> sqlite3.Connection:
    """Open (creating if needed) the database and migrate it."""
    if str(path) != ":memory:":
        path.parent.mkdir(parents=True, exist_ok=True)
        existed = path.exists()
        conn = sqlite3.connect(path, isolation_level=None)
        if not existed:
            os.chmod(path, 0o600)
    else:
        conn = sqlite3.connect(path, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 5000")
    try:
        migrate(conn)
    except sqlite3.DatabaseError as exc:
        conn.close()
        raise ValidationError(f"cannot open database {path}: {exc}", code="bad_db") from None
    return conn


def current_version(conn: sqlite3.Connection) -> int:
    """Return the applied schema version (0 for a fresh database)."""
    row = conn.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table' AND name = 'schema_meta'"
    ).fetchone()
    if row is None:
        return 0
    found = conn.execute("SELECT value FROM schema_meta WHERE key = 'schema_version'").fetchone()
    return int(found["value"]) if found is not None else 0


def migrate(conn: sqlite3.Connection) -> int:
    """Apply every pending migration in order; return the new version."""
    version = current_version(conn)
    if version > SCHEMA_VERSION:
        raise ValidationError(
            f"database schema {version} is newer than this build ({SCHEMA_VERSION})",
            code="schema_too_new",
        )
    for number, script in MIGRATIONS:
        if number <= version:
            continue
        # executescript implicitly commits any open transaction first, so
        # the transaction lives inside the script itself; the version row
        # commits atomically with the schema change.
        stamp = (
            "INSERT INTO schema_meta (key, value) "
            f"VALUES ('schema_version', '{number}') "
            "ON CONFLICT (key) DO UPDATE SET value = excluded.value;"
        )
        try:
            conn.executescript(f"BEGIN IMMEDIATE;\n{script}\n{stamp}\nCOMMIT;")
        except BaseException:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
        version = number
    return version


@contextmanager
def mutate(conn: sqlite3.Connection) -> Iterator[None]:
    """Run a mutation atomically under ``BEGIN IMMEDIATE``."""
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    conn.execute("COMMIT")


def row_dict(row: sqlite3.Row | None) -> dict[str, Any] | None:
    """Convert a row to a plain dict (or pass ``None`` through)."""
    return dict(row) if row is not None else None


def rows_list(rows: list[sqlite3.Row]) -> list[dict[str, Any]]:
    """Convert rows to plain dicts for rendering / JSON."""
    return [dict(row) for row in rows]
