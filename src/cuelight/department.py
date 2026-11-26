"""Shared plumbing for the technical departments.

The safety departments (flying, drones, lasers, power, water
effects, puppetry, makeup, intimacy) each grew the same helpers:
fetch a joined record by code, fetch a person and refuse them
when inactive, refuse a duplicate
record code, mint an auto incident/damage code from a hire or
transport code, fetch a performance, total completed maintenance
spend per kind, classify
an operator certification against a date, book a maintenance job,
and take a hire back. Copying them per department meant a fix in
one module never reached the others, so they live here once.
Department-specific facts -- the table names, the conflict error
codes, the maintenance kinds, the incident a damaged hire files --
stay in the owning module, declared once in a ``MaintenanceSpec``
or ``HireReturnSpec`` and in small callbacks; identifiers are
checked against the caller's own allowlists before any SQL is
built, and an unknown table or asset kind is a typed error, never
a bare ``KeyError``.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from cuelight import audit, people
from cuelight.db import mutate
from cuelight.errors import ConflictError, NotFoundError, StateError, ValidationError
from cuelight.records import assignments_sql, require_identifier
from cuelight.validation import (
    bounded_cents,
    choice,
    clean_code,
    clean_text,
    parse_date,
    require_actor,
)

#: Ceiling every department puts on a maintenance estimate/actual.
MAX_MAINTENANCE_COST_CENTS = 100_000_000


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


def auto_code(
    conn: sqlite3.Connection,
    table: str,
    prefix: str,
    source_code: str,
    allowed_tables: frozenset[str],
) -> str:
    """First free ``<prefix>-<source_code>`` code in ``table``, max 32 chars.

    The base is truncated to the 32-character code ceiling and any
    trailing ``-``/``_`` left dangling by the cut is stripped. When
    the base is taken, ``-2``, ``-3`` ... suffixes are tried, each
    time shortening the base so base plus suffix still fits the
    ceiling. This lived as a private copy in five departments (and
    inline in a sixth) and the copies had drifted: flying dropped
    the strip and fixed the suffix cut at 29 characters, so a long
    hire code could yield a trailing-dash incident code or, past
    suffix 99, one over the ceiling.
    """
    require_identifier(table, allowed_tables, "table")
    base = f"{prefix}-{source_code}"[:32].rstrip("-_")
    candidate = base
    suffix = 2
    while conn.execute(f"SELECT id FROM {table} WHERE code = ?", (candidate,)).fetchone():
        tail = f"-{suffix}"
        candidate = base[: 32 - len(tail)] + tail
        suffix += 1
    return candidate


def performance_record(
    conn: sqlite3.Connection, performance_id: int, *, with_runtime: bool = False
) -> dict[str, Any]:
    """A performance row plus its production code, or a typed refusal.

    Every department carried this lookup verbatim; puppetry alone
    also needs the production's ``runtime_minutes``, hence the flag
    (the extra column is only selected when asked for, so callers'
    row shapes are unchanged).
    """
    runtime = ", pr.runtime_minutes" if with_runtime else ""
    row = conn.execute(
        f"SELECT pf.*, pr.code AS production_code{runtime} FROM performances pf"
        " JOIN productions pr ON pr.id = pf.production_id WHERE pf.id = ?",
        (performance_id,),
    ).fetchone()
    if row is None:
        raise NotFoundError(
            f"performance #{performance_id} not found", code="performance_not_found"
        )
    return dict(row)


def fetch_record(
    conn: sqlite3.Connection,
    sql: str,
    key: str | int,
    *,
    label: str,
    error_code: str,
    transform: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Fetch one joined record by code (or id), or a typed refusal.

    Every technical department carried a dozen near-identical
    ``_x_record`` fetchers differing only in their SELECT, label and
    error code. The SELECT stays in the owning module as a literal
    (its joins are department facts); the execute / not-found /
    dict shape lives here once. A string ``key`` is normalised as a
    code under ``label``; an integer key is bound as an id.
    ``transform`` post-processes the row (asset/equipment naming).
    """
    bound: str | int = clean_code(key, f"{label} code") if isinstance(key, str) else key
    row = conn.execute(sql, (bound,)).fetchone()
    if row is None:
        shown = key if isinstance(key, str) else f"#{key}"
        raise NotFoundError(f"{label} {shown} not found", code=error_code)
    view = dict(row)
    return transform(view) if transform is not None else view


def asset_column(columns: Mapping[str, str], asset_kind: str) -> str:
    """The foreign-key column/table for an asset kind, or a typed error.

    The mapping is the allowlist: the returned identifier is checked
    against the mapping's own values through
    :func:`cuelight.records.require_identifier` before any caller
    interpolates it into SQL.
    """
    column = columns.get(asset_kind)
    if column is None:
        raise ValidationError(f"unknown asset kind {asset_kind!r}", code="unknown_asset_kind")
    return require_identifier(column, frozenset(columns.values()), "identifier")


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


def schedule_maintenance(
    conn: sqlite3.Connection,
    actor: str,
    *,
    table: str,
    label: str,
    exists_codes: Mapping[str, str],
    code: str,
    kind: str,
    kinds: Sequence[str],
    scheduled_on: str,
    cost_cents: int | None,
    technician: str | None,
    notes: str,
    audit_action: str,
    allowed_columns: frozenset[str],
    prepare: Callable[[], tuple[Mapping[str, Any], Mapping[str, Any]]],
) -> str:
    """Validate and insert one scheduled maintenance job; return its code.

    The shared half of every department's ``add_maintenance``: actor,
    code, kind, date and cost are validated in that order, then
    ``prepare`` (the department's own asset lookup and retired
    check) supplies the asset foreign-key values and the audit
    details. ``cost_cents``/``technician`` of ``None`` mean the
    department's table has no such column. ``prepare`` runs inside
    the write transaction, so the asset state it checks is the
    state the insert commits against; the duplicate-code refusal,
    insert and audit row share that transaction.
    """
    actor = require_actor(actor)
    job_code = clean_code(code, "maintenance code")
    choice(kind, tuple(kinds), "kind")
    scheduled = parse_date(scheduled_on, "scheduled_on")
    if cost_cents is not None:
        bounded_cents(cost_cents, "cost_cents", maximum=MAX_MAINTENANCE_COST_CENTS)
    with mutate(conn):
        asset_values, audit_details = prepare()
        columns: dict[str, Any] = {"code": job_code, **asset_values, "kind": kind}
        if technician is not None:
            columns["technician"] = clean_text(technician, "technician", allow_empty=True)
        columns["scheduled_on"] = scheduled.isoformat()
        if cost_cents is not None:
            columns["cost_cents"] = cost_cents
        columns["notes"] = clean_text(notes, "notes", max_length=1000, allow_empty=True)
        for column in columns:
            require_identifier(column, allowed_columns, "column")
        names = ", ".join(columns)
        placeholders = ", ".join("?" for _ in columns)
        unique_code(conn, table, job_code, label, exists_codes)
        cursor = conn.execute(
            f"INSERT INTO {table} ({names}) VALUES ({placeholders})",
            tuple(columns.values()),
        )
        audit.record(
            conn,
            actor,
            audit_action,
            table,
            int(cursor.lastrowid or 0),
            {"code": job_code, **audit_details, "kind": kind},
        )
    return job_code


def release_asset_if_idle(
    conn: sqlite3.Connection,
    *,
    asset_table: str,
    maintenance_table: str,
    asset_column_name: str,
    asset_id: int,
    allowed_tables: frozenset[str],
    allowed_columns: frozenset[str],
) -> bool:
    """Return a maintenance asset to active when no job is running.

    Call inside ``mutate``, after the finishing job has left
    ``in_progress``. Only an asset actually in ``maintenance`` is
    released, so a retired or quarantined asset is never revived
    by completing work on it.
    """
    require_identifier(asset_table, allowed_tables, "table")
    require_identifier(maintenance_table, allowed_tables, "table")
    require_identifier(asset_column_name, allowed_columns, "column")
    row = conn.execute(f"SELECT status FROM {asset_table} WHERE id = ?", (asset_id,)).fetchone()
    if row is None or row["status"] != "maintenance":
        return False
    running = conn.execute(
        f"SELECT id FROM {maintenance_table}"
        f" WHERE {asset_column_name} = ? AND status = 'in_progress'",
        (asset_id,),
    ).fetchone()
    if running is not None:
        return False
    conn.execute(f"UPDATE {asset_table} SET status = 'active' WHERE id = ?", (asset_id,))
    return True


@dataclass(frozen=True)
class MaintenanceSpec:
    """One department's maintenance table, declared once by its module.

    ``exists_codes`` doubles as the table allowlist (see
    ``unique_code``); ``allowed_columns`` bounds every column the
    insert may name.
    """

    table: str
    label: str
    exists_codes: Mapping[str, str]
    kinds: Sequence[str]
    audit_action: str
    allowed_columns: frozenset[str]


def book_maintenance(
    conn: sqlite3.Connection,
    actor: str,
    spec: MaintenanceSpec,
    *,
    code: str,
    kind: str,
    scheduled_on: str,
    cost_cents: int | None,
    technician: str | None,
    notes: str,
    prepare: Callable[[], tuple[Mapping[str, Any], Mapping[str, Any]]],
    fetch: Callable[[sqlite3.Connection, str], dict[str, Any]],
) -> dict[str, Any]:
    """Book one maintenance job from ``spec`` and return its record.

    The whole of every department's ``add_maintenance`` except the
    asset lookup in ``prepare``: validation order, duplicate-code
    refusal, insert and audit row are ``schedule_maintenance``'s,
    and the returned view is the department's own ``fetch``.
    ``cost_cents``/``technician`` of ``None`` mean the table has
    no such column.
    """
    job_code = schedule_maintenance(
        conn,
        actor,
        table=spec.table,
        label=spec.label,
        exists_codes=spec.exists_codes,
        code=code,
        kind=kind,
        kinds=spec.kinds,
        scheduled_on=scheduled_on,
        cost_cents=cost_cents,
        technician=technician,
        notes=notes,
        audit_action=spec.audit_action,
        allowed_columns=spec.allowed_columns,
        prepare=prepare,
    )
    return fetch(conn, job_code)


@dataclass(frozen=True)
class HireReturnSpec:
    """One department's hire table and return wording, declared once.

    ``label`` heads the not-out refusal (``"flying hire FLY-1 is
    returned"`` plus ``not_out_suffix``); ``allowed_tables`` and
    ``allowed_columns`` bound the identifiers the return update
    may interpolate.
    """

    table: str
    label: str
    not_out_code: str
    conditions: Sequence[str]
    audit_action: str
    audit_entity: str
    allowed_tables: frozenset[str]
    allowed_columns: frozenset[str] = field(
        default_factory=lambda: frozenset({"status", "condition_in"})
    )
    not_out_suffix: str = "; only an out hire can return"


def return_hire(
    conn: sqlite3.Connection,
    actor: str,
    code: str,
    spec: HireReturnSpec,
    *,
    condition_in: str,
    fetch_hire: Callable[[sqlite3.Connection, str], dict[str, Any]],
    on_damaged: Callable[[str, dict[str, Any], dict[str, Any]], Mapping[str, Any]],
    audit_details: Callable[[dict[str, Any], dict[str, Any], Mapping[str, Any]], Mapping[str, Any]],
    result_defaults: Mapping[str, Any],
    pre_fetch: Callable[[dict[str, Any]], None] | None = None,
    prepare: Callable[[dict[str, Any], dict[str, Any]], None] | None = None,
    extra_update: Callable[[dict[str, Any]], Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    """Take one hire back; the shared skeleton of ``hire_return``.

    Order is the departments' original one: actor, condition,
    ``pre_fetch`` (extra input validation, e.g. a return date) --
    then, in one transaction, fetch, refuse a hire that is not
    out, ``prepare`` (resolve the asset, extra hire checks), mark
    the hire returned (plus any ``extra_update`` columns), run
    ``on_damaged`` when the condition is ``damaged`` (file the
    incident, down the asset), and write the audit row. The guard
    reads share the write transaction, so the state checked is
    the state committed against. Callbacks share a context dict
    for values resolved along the way. ``on_damaged`` returns
    result extras (incident code and kin) merged over
    ``result_defaults`` into the re-fetched hire view;
    ``audit_details`` builds the audit payload from the hire, the
    context and those extras.
    """
    actor = require_actor(actor)
    choice(condition_in, tuple(spec.conditions), "condition_in")
    context: dict[str, Any] = {}
    if pre_fetch is not None:
        pre_fetch(context)
    extras: dict[str, Any] = dict(result_defaults)
    with mutate(conn):
        hire = fetch_hire(conn, code)
        if hire["status"] != "out":
            raise StateError(
                f"{spec.label} {hire['code']} is {hire['status']}{spec.not_out_suffix}",
                code=spec.not_out_code,
            )
        if prepare is not None:
            prepare(hire, context)
        require_identifier(spec.table, spec.allowed_tables, "table")
        columns: dict[str, Any] = {"status": "returned", "condition_in": condition_in}
        if extra_update is not None:
            columns.update(extra_update(context))
        for column in columns:
            require_identifier(column, spec.allowed_columns, "column")
        assignments = assignments_sql(columns, spec.allowed_columns)
        conn.execute(
            f"UPDATE {spec.table} SET {assignments} WHERE id = ?",
            (*columns.values(), hire["id"]),
        )
        if condition_in == "damaged":
            extras.update(on_damaged(actor, hire, context))
        audit.record(
            conn,
            actor,
            spec.audit_action,
            spec.audit_entity,
            int(hire["id"]),
            dict(audit_details(hire, context, extras)),
        )
    view = fetch_hire(conn, code)
    view.update(extras)
    return view
