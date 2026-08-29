"""Operator registry: who may mutate, when the house asks for it.

By default ``--actor`` is a self-declared accountability label and
anyone who can run the CLI can mutate (see SECURITY.md). A house
that wants a tighter gate registers its operators here and turns
``require_operator`` on: from then on every mutation's actor must be
the ``code`` of an active registered operator, enforced at the
audit chokepoint (:func:`cuelight.db.require_registered_actor`).
``viewer`` operators are read-only even while active. The setting
is off by default and turning it on is itself guarded -- the actor
enabling it must already be registered and active, so a house
cannot lock itself out by flipping the switch first.
"""

from __future__ import annotations

import sqlite3
from typing import Any

from cuelight import audit
from cuelight.db import mutate, operator_required, row_dict, rows_list
from cuelight.errors import ConflictError, NotFoundError, StateError
from cuelight.validation import choice, clean_code, clean_text, require_actor

ROLES = ("admin", "operator", "viewer")


def _view(row: dict[str, Any]) -> dict[str, Any]:
    view = dict(row)
    view["active"] = bool(int(view["active"]))
    return view


def _record(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT * FROM operators WHERE code = ?", (clean_code(code, "operator code"),)
    ).fetchone()
    view = row_dict(row)
    if view is None:
        raise NotFoundError(f"operator {code} does not exist", code="operator_not_found")
    return _view(view)


def get_operator(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """One registered operator by code."""
    return _record(conn, code)


def list_operators(
    conn: sqlite3.Connection,
    *,
    active: bool | None = None,
    role: str | None = None,
) -> list[dict[str, Any]]:
    """Registered operators, optionally filtered, ordered by code."""
    clauses: list[str] = []
    params: list[Any] = []
    if active is not None:
        clauses.append("active = ?")
        params.append(1 if active else 0)
    if role is not None:
        clauses.append("role = ?")
        params.append(choice(role, ROLES, "role"))
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(f"SELECT * FROM operators {where} ORDER BY code", params).fetchall()
    return [_view(row) for row in rows_list(rows)]


def add_operator(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    name: str,
    role: str = "operator",
) -> dict[str, Any]:
    """Register an operator; codes are unique and stored upper-case."""
    actor = require_actor(actor)
    operator_code = clean_code(code, "operator code")
    operator_name = clean_text(name, "name")
    operator_role = choice(role, ROLES, "role")
    with mutate(conn, actor=actor):
        if conn.execute("SELECT id FROM operators WHERE code = ?", (operator_code,)).fetchone():
            raise ConflictError(f"operator {operator_code} already exists", code="operator_exists")
        cursor = conn.execute(
            "INSERT INTO operators (code, name, role) VALUES (?, ?, ?)",
            (operator_code, operator_name, operator_role),
        )
        audit.record(
            conn,
            actor,
            "operator.add",
            "operator",
            int(cursor.lastrowid or 0),
            {"code": operator_code, "role": operator_role},
        )
    return _record(conn, operator_code)


def set_operator_active(
    conn: sqlite3.Connection, actor: str, code: str, *, active: bool
) -> dict[str, Any]:
    """Activate or deactivate an operator.

    While ``require_operator`` is on an operator cannot deactivate
    themselves: the audit chokepoint re-checks the actor inside the
    transaction, sees the now-inactive row, and rolls the change
    back -- so the last active operator can never lock the house
    out, and deactivation is always done by somebody else.
    """
    actor = require_actor(actor)
    with mutate(conn, actor=actor):
        operator = _record(conn, code)
        if bool(operator["active"]) == active:
            state = "active" if active else "deactivated"
            raise StateError(f"operator {operator['code']} is already {state}", code="no_change")
        conn.execute(
            "UPDATE operators SET active = ?,"
            " deactivated_at = CASE WHEN ? THEN NULL"
            " ELSE strftime('%Y-%m-%dT%H:%M:%S', 'now') END,"
            " updated_at = strftime('%Y-%m-%dT%H:%M:%S', 'now')"
            " WHERE code = ?",
            (1 if active else 0, 1 if active else 0, operator["code"]),
        )
        audit.record(
            conn,
            actor,
            "operator.activate" if active else "operator.deactivate",
            "operator",
            int(operator["id"]),
            {"code": operator["code"]},
        )
    return _record(conn, str(operator["code"]))


def require_status(conn: sqlite3.Connection) -> dict[str, Any]:
    """Whether registered operators are required, and registry size."""
    counts = conn.execute(
        "SELECT COUNT(*) AS total,"
        " COALESCE(SUM(active), 0) AS active,"
        " COALESCE(SUM(active = 1 AND role != 'viewer'), 0) AS active_mutators"
        " FROM operators"
    ).fetchone()
    return {
        "require_operator": operator_required(conn),
        "operators": int(counts["total"]),
        "active_operators": int(counts["active"]),
        "active_mutators": int(counts["active_mutators"]),
    }


def set_require_operator(conn: sqlite3.Connection, actor: str, *, enabled: bool) -> dict[str, Any]:
    """Turn the registered-operator requirement on or off.

    Bootstrap rule: enabling requires the acting ``--actor`` to
    already be an active, non-viewer registered operator, so the
    switch can never be flipped by (or for) nobody. Disabling while
    the requirement is on likewise only works for an actor who
    passes it -- enforced by :func:`cuelight.db.mutate` before the
    flag is touched.
    """
    actor = require_actor(actor)
    with mutate(conn, actor=actor):
        current = operator_required(conn)
        if current == enabled:
            state = "on" if enabled else "off"
            raise StateError(f"require_operator is already {state}", code="no_change")
        if enabled:
            row = conn.execute(
                "SELECT role, active FROM operators WHERE code = ?",
                (actor.strip().upper(),),
            ).fetchone()
            if row is None or not int(row["active"]) or str(row["role"]) == "viewer":
                raise StateError(
                    "register the acting operator first: --actor must be the code of "
                    "an active, non-viewer operator before require can be turned on",
                    code="operator_not_registered",
                )
        conn.execute(
            "INSERT INTO settings (key, value) VALUES ('require_operator', ?)"
            " ON CONFLICT (key) DO UPDATE SET value = excluded.value,"
            " updated_at = strftime('%Y-%m-%dT%H:%M:%S', 'now')",
            ("1" if enabled else "0",),
        )
        audit.record(
            conn,
            actor,
            "operator.require_on" if enabled else "operator.require_off",
            "settings",
            None,
            {"require_operator": enabled},
        )
    return require_status(conn)
