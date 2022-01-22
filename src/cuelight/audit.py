"""Append-only audit trail.

Every mutation records who did what to which entity, inside the same
transaction as the change itself. There is deliberately no update or
delete path for audit rows.
"""

from __future__ import annotations

import json
import sqlite3
from typing import Any

from cuelight.db import rows_list


def record(
    conn: sqlite3.Connection,
    actor: str,
    action: str,
    entity: str,
    entity_id: int | None,
    detail: dict[str, Any] | None = None,
) -> None:
    """Append one audit row; call inside :func:`cuelight.db.mutate`."""
    conn.execute(
        "INSERT INTO audit_log (actor, action, entity, entity_id, detail) "
        "VALUES (?, ?, ?, ?, ?)",
        (actor, action, entity, entity_id, json.dumps(detail or {}, sort_keys=True)),
    )


def list_audit(
    conn: sqlite3.Connection,
    *,
    entity: str | None = None,
    entity_id: int | None = None,
    actor: str | None = None,
    limit: int = 50,
) -> list[dict[str, Any]]:
    """Return the most recent audit rows, newest first."""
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
