"""Shared plumbing for the technical departments.

The safety departments (flying, drones, lasers, power, water
effects, puppetry, makeup, intimacy) each grew the same four
helpers: fetch a person and refuse them when inactive, refuse a
duplicate record code, total completed maintenance spend per kind,
and classify an operator certification against a date. Copying
them per department meant a fix in one module never reached the
others, so they live here once. Department-specific facts -- the
table names, the conflict error codes, the maintenance kinds --
stay in the owning module and are passed in; identifiers are
checked against the caller's own mapping before any SQL is built,
and an unknown table or asset kind is a typed error, never a bare
``KeyError``.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Mapping, Sequence
from datetime import date
from typing import Any

from cuelight import people
from cuelight.errors import ConflictError, StateError, ValidationError
from cuelight.records import require_identifier
from cuelight.validation import parse_date


def active_person(conn: sqlite3.Connection, code: str, role: str) -> dict[str, Any]:
    """Fetch a person by code, refusing anyone not currently active."""
    person = people.get_person(conn, code)
    if person["status"] != "active":
        raise StateError(f"{role} {person['code']} is inactive", code="person_inactive")
    return dict(person)


def unique_code(
    conn: sqlite3.Connection,
    table: str,
    code: str,
    label: str,
    exists_codes: Mapping[str, str],
) -> None:
    """Refuse ``code`` when ``table`` already holds it.

    ``exists_codes`` is the owning module's table-to-error-code
    mapping and doubles as the identifier allowlist: a table the
    module did not declare is refused with a typed error before
    any SQL is built.
    """
    require_identifier(table, frozenset(exists_codes), "table")
    if conn.execute(f"SELECT id FROM {table} WHERE code = ?", (code,)).fetchone():
        raise ConflictError(f"{label} {code} already exists", code=exists_codes[table])


def asset_column(columns: Mapping[str, str], asset_kind: str) -> str:
    """The foreign-key column for an asset kind, or a typed error."""
    column = columns.get(asset_kind)
    if column is None:
        raise ValidationError(f"unknown asset kind {asset_kind!r}", code="unknown_asset_kind")
    return column


def maintenance_totals(
    conn: sqlite3.Connection,
    table: str,
    column: str,
    asset_id: int,
    kinds: Sequence[str],
    *,
    allowed_tables: frozenset[str],
    allowed_columns: frozenset[str],
) -> tuple[int, dict[str, int]]:
    """Completed maintenance spend for one asset, total and per kind.

    Money stays exact integer cents; kinds with no completed work
    report zero so callers can render a stable breakdown.
    """
    require_identifier(table, allowed_tables, "table")
    require_identifier(column, allowed_columns, "column")
    by_kind = {kind: 0 for kind in kinds}
    rows = conn.execute(
        "SELECT kind, COALESCE(SUM(cost_cents), 0) AS total"
        f" FROM {table} WHERE {column} = ? AND status = 'done'"
        " GROUP BY kind",
        (asset_id,),
    ).fetchall()
    for row in rows:
        by_kind[str(row["kind"])] = int(row["total"])
    return sum(by_kind.values()), by_kind


def certification_state(operator: dict[str, Any], as_of: date) -> str:
    """``current``, ``suspended``, ``expired`` or ``not_yet_valid``."""
    if operator["status"] == "suspended":
        return "suspended"
    if operator["status"] == "expired" or parse_date(str(operator["expires_on"])) < as_of:
        return "expired"
    if parse_date(str(operator["certified_on"])) > as_of:
        return "not_yet_valid"
    return "current"
