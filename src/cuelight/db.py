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
from contextlib import contextmanager, suppress
from pathlib import Path
from typing import Any

from cuelight.errors import ValidationError
from cuelight.schema import MIGRATIONS, SCHEMA_VERSION

__all__ = [
    "MIGRATIONS",
    "SCHEMA_VERSION",
    "connect",
    "current_version",
    "default_db_path",
    "migrate",
    "mutate",
    "row_dict",
    "rows_list",
]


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
    if version == 0 and MIGRATIONS:
        # A fresh database has no intermediate state worth preserving, so
        # every migration lands in one transaction: one fsync instead of
        # one per migration, and a failure leaves no half-built schema.
        # Upgrades of an existing database keep the per-migration path
        # below, so each step still commits (and can be resumed) alone.
        body = "\n".join(script for _number, script in MIGRATIONS)
        stamp = (
            "INSERT INTO schema_meta (key, value) "
            f"VALUES ('schema_version', '{SCHEMA_VERSION}') "
            "ON CONFLICT (key) DO UPDATE SET value = excluded.value;"
        )
        try:
            conn.executescript(f"BEGIN IMMEDIATE;\n{body}\n{stamp}\nCOMMIT;")
        except BaseException:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
        return SCHEMA_VERSION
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
    """Run a mutation atomically under ``BEGIN IMMEDIATE``.

    A failing ``COMMIT`` (for example a deferred foreign-key
    violation surfacing only at commit time) attempts a
    ``ROLLBACK`` before re-raising, so the connection is never
    left holding an open transaction after the error.
    """
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    try:
        conn.execute("COMMIT")
    except BaseException:
        with suppress(sqlite3.Error):
            conn.execute("ROLLBACK")
        raise


def row_dict(row: sqlite3.Row | None) -> dict[str, Any] | None:
    """Convert a row to a plain dict (or pass ``None`` through)."""
    return dict(row) if row is not None else None


def rows_list(rows: list[sqlite3.Row]) -> list[dict[str, Any]]:
    """Convert rows to plain dicts for rendering / JSON."""
    return [dict(row) for row in rows]
