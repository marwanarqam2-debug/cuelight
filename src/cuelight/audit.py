"""Append-only audit trail.

Every mutation records who did what to which entity, inside the same
transaction as the change itself. There is deliberately no update or
delete path for audit rows.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import timedelta
from typing import Any

from cuelight import records
from cuelight.db import require_registered_actor, rows_list
from cuelight.validation import parse_date, parse_datetime

# Every operator _bound can return; the interpolation below is
# allowlist-checked against this set before any SQL is built.
_OPERATORS = frozenset({"<", "<=", ">="})


def record(
    conn: sqlite3.Connection,
    actor: str,
    action: str,
    entity: str,
    entity_id: int | None,
    detail: dict[str, Any] | None = None,
) -> None:
    """Append one audit row; call inside :func:`cuelight.db.mutate`.

    This is the actor-bearing chokepoint of every mutation: when the
    ``require_operator`` setting is on, an actor who is not an active
    registered operator is refused here, and because the audit row
    shares the mutation's transaction the refusal rolls the whole
    change back. With the setting off this is exactly the historical
    append.
    """
    require_registered_actor(conn, actor)
    conn.execute(
        "INSERT INTO audit_log (actor, action, entity, entity_id, detail) "
        "VALUES (?, ?, ?, ?, ?)",
        (actor, action, entity, entity_id, json.dumps(detail or {}, sort_keys=True)),
    )


def _bound(value: str, field: str, *, upper: bool) -> tuple[str, str]:
    """Normalise a date/datetime filter bound to (operator, timestamp).

    A bare date covers the whole day: ``since`` starts at its midnight,
    ``until`` ends at the next midnight (exclusive). A datetime is taken
    at minute precision, inclusive at both ends.
    """
    text = value.strip()
    if len(text) == 10:
        day = parse_date(text, field)
        if upper:
            return "<", f"{(day + timedelta(days=1)).isoformat()}T00:00:00"
        return ">=", f"{day.isoformat()}T00:00:00"
    moment = parse_datetime(text, field)
    if upper:
        return "<=", moment.strftime("%Y-%m-%dT%H:%M:59")
    return ">=", moment.strftime("%Y-%m-%dT%H:%M:00")


def list_audit(
    conn: sqlite3.Connection,
    *,
    entity: str | None = None,
    entity_id: int | None = None,
    actor: str | None = None,
    action: str | None = None,
    since: str | None = None,
    until: str | None = None,
    limit: int = 50,
) -> list[dict[str, Any]]:
    """Return the most recent audit rows, newest first, optionally filtered.

    ``action`` matches a prefix, so ``finance.`` finds every finance
    action. ``since``/``until`` accept a date (whole day) or a datetime.
    """
    clauses: list[str] = []
    params: list[Any] = []
    if entity is not None:
        clauses.append("entity = ?")
        params.append(entity)
    if entity_id is not None:
        clauses.append("entity_id = ?")
        params.append(entity_id)
    if actor is not None:
        clauses.append("actor = ?")
        params.append(actor)
    if action is not None:
        clauses.append("action LIKE ? ESCAPE '\\'")
        escaped = action.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        params.append(escaped + "%")
    if since is not None:
        operator, stamp = _bound(since, "since", upper=False)
        records.require_identifier(operator, _OPERATORS, "operator")
        clauses.append(f"created_at {operator} ?")
        params.append(stamp)
    if until is not None:
        operator, stamp = _bound(until, "until", upper=True)
        records.require_identifier(operator, _OPERATORS, "operator")
        clauses.append(f"created_at {operator} ?")
        params.append(stamp)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    params.append(max(1, min(limit, 500)))
    rows = conn.execute(
        f"SELECT id, actor, action, entity, entity_id, detail, created_at "
        f"FROM audit_log {where} ORDER BY id DESC LIMIT ?",
        params,
    ).fetchall()
    result = rows_list(rows)
    for entry in result:
        entry["detail"] = json.loads(str(entry["detail"]))
    return result
