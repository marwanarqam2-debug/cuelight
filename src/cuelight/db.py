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

from cuelight.errors import StateError, ValidationError
from cuelight.schema import MIGRATIONS, SCHEMA_VERSION

__all__ = [
    "MIGRATIONS",
    "SCHEMA_VERSION",
    "connect",
    "current_version",
    "default_db_path",
    "migrate",
    "mutate",
    "operator_required",
    "require_registered_actor",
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


def operator_required(conn: sqlite3.Connection) -> bool:
    """Whether mutations require a registered operator (default off).

    The flag lives in the ``settings`` table (migration 91). A
    database that predates that migration -- or has no flag row --
    reads as off, which is exactly the historical behaviour.
    """
    row = conn.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table' AND name = 'settings'"
    ).fetchone()
    if row is None:
        return False
    found = conn.execute("SELECT value FROM settings WHERE key = 'require_operator'").fetchone()
    return found is not None and str(found["value"]) == "1"


def require_registered_actor(conn: sqlite3.Connection, actor: str) -> None:
    """Refuse ``actor`` unless operator registration allows the mutation.

    No-op while the ``require_operator`` setting is off. When it is
    on, the actor string must be the ``code`` of an active row in
    ``operators`` (matched case-insensitively, since codes are
    stored upper-case) and that operator must not be a read-only
    ``viewer``. This is an accountability gate, not authentication:
    anyone with shell access can still edit the database file (see
    SECURITY.md).
    """
    if not operator_required(conn):
        return
    row = conn.execute(
        "SELECT code, role, active FROM operators WHERE code = ?",
        (actor.strip().upper(),),
    ).fetchone()
    if row is None:
        raise StateError(
            f"actor {actor!r} is not a registered operator; "
            "register one with 'operator add' or use a registered code as --actor",
            code="operator_not_registered",
        )
    if not int(row["active"]):
        raise StateError(
            f"operator {row['code']} is deactivated and cannot mutate",
            code="operator_inactive",
        )
    if str(row["role"]) == "viewer":
        raise StateError(
            f"operator {row['code']} is a viewer and cannot mutate",
            code="operator_read_only",
        )


@contextmanager
def mutate(conn: sqlite3.Connection, actor: str | None = None) -> Iterator[None]:
    """Run a mutation atomically under ``BEGIN IMMEDIATE``.

    A failing ``COMMIT`` (for example a deferred foreign-key
    violation surfacing only at commit time) attempts a
    ``ROLLBACK`` before re-raising, so the connection is never
    left holding an open transaction after the error.

    When ``actor`` is given it is checked with
    :func:`require_registered_actor` before the transaction opens.
    Call sites that do not pass it are still covered: every mutation
    records its actor through ``audit.record`` inside this
    transaction, and that is the actor-bearing chokepoint which
    performs the same check -- a refusal there rolls the whole
    mutation back.
    """
    if actor is not None:
        require_registered_actor(conn, actor)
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
