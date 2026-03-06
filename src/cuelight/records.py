"""Shared record lookups with explicit identifier allowlists.

Several domain modules grew the same three helpers -- fetch a row by
its ``code``, refuse a duplicate ``code``, and list ids through a
view function -- each interpolating a table name into SQL with an
f-string. Table, column and ordering identifiers cannot be bound
parameters, so the only safe way to interpolate one is to check it
against an explicit allowlist first. This module is that shared
implementation: every caller passes the frozenset of identifiers its
own module is allowed to use, and anything outside the set is
refused with a typed error before any SQL is built. Values are
always bound parameters, never interpolated.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable, Iterable
from typing import Any

from cuelight.db import row_dict
from cuelight.errors import ConflictError, NotFoundError, ValidationError
from cuelight.validation import clean_code


def require_identifier(value: str, allowed: frozenset[str], kind: str) -> str:
    """Return ``value`` if it is an allowlisted SQL identifier."""
    if value not in allowed:
        raise ValidationError(
            f"{kind} {value!r} is not an allowed identifier",
            code="bad_identifier",
        )
    return value


def assignments_sql(columns: Iterable[str], allowed: frozenset[str]) -> str:
    """``col = ?, ...`` for an UPDATE, every column allowlisted first.

    Callers build an ``updates`` dict with literal keys and pass its
    keys (or the dict itself) here; a key the module did not declare
    in ``allowed`` is refused before any SQL is built, so an update
    dict can never smuggle an identifier into the statement. Values
    stay bound parameters at the call site, in dict order.
    """
    return ", ".join(f"{require_identifier(column, allowed, 'column')} = ?" for column in columns)


def column_list(columns: Iterable[str], allowed: frozenset[str]) -> str:
    """Comma-joined column names for INSERT/SELECT, allowlisted first."""
    return ", ".join(require_identifier(column, allowed, "column") for column in columns)


def by_code(
    conn: sqlite3.Connection,
    table: str,
    code: str,
    label: str,
    *,
    allowed: frozenset[str],
    field: str | None = None,
) -> dict[str, Any]:
    """Fetch one row by ``code`` from an allowlisted table."""
    require_identifier(table, allowed, "table")
    row = conn.execute(
        f"SELECT * FROM {table} WHERE code = ?",
        (clean_code(code, field or f"{label} code"),),
    ).fetchone()
    view = row_dict(row)
    if view is None:
        raise NotFoundError(f"{label} {code} does not exist", code=f"{label}_not_found")
    return view


def check_unique(
    conn: sqlite3.Connection,
    table: str,
    code: str,
    label: str,
    *,
    allowed: frozenset[str],
) -> None:
    """Refuse ``code`` if an allowlisted table already holds it."""
    require_identifier(table, allowed, "table")
    if conn.execute(f"SELECT id FROM {table} WHERE code = ?", (code,)).fetchone():
        raise ConflictError(f"{label} {code} already exists", code=f"{label}_exists")


def lookup_id(
    conn: sqlite3.Connection,
    table: str,
    code: str,
    label: str,
    *,
    allowed: frozenset[str],
) -> int:
    """Resolve a ``code`` in an allowlisted table to its id."""
    require_identifier(table, allowed, "table")
    row = conn.execute(
        f"SELECT id FROM {table} WHERE code = ?",
        (clean_code(code, f"{label} code"),),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"{label} {code} does not exist", code=f"{label}_not_found")
    return int(row["id"])


def list_views(
    conn: sqlite3.Connection,
    from_sql: str,
    clauses: list[str],
    params: list[Any],
    order: str,
    view: Callable[[int], dict[str, Any]],
    *,
    allowed_from: frozenset[str],
    allowed_orders: frozenset[str],
    id_column: str = "id",
    allowed_id_columns: frozenset[str] = frozenset({"id"}),
) -> list[dict[str, Any]]:
    """List rows through ``view``, identifiers allowlisted first.

    ``from_sql`` and ``order`` are checked against the caller's
    allowlists; ``clauses`` are internal fragments whose values are
    always bound through ``params``.
    """
    require_identifier(from_sql, allowed_from, "table")
    require_identifier(order, allowed_orders, "ordering")
    require_identifier(id_column, allowed_id_columns, "column")
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"SELECT {id_column} AS id FROM {from_sql} {where} ORDER BY {order}",
        params,
    )
    return [view(int(row["id"])) for row in rows.fetchall()]
