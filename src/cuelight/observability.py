"""Structured operational logging and database health.

Cuelight is a local CLI, so there is no server to scrape: the
operational surface is the process itself. With ``--verbose`` the
CLI emits one JSON object per line to stderr for each invocation
(command, actor, exit code, duration, error code when one is
raised), which a wrapper script or log collector can parse
without scraping the human output on stdout. Logging is off by
default and never changes stdout, exit codes or the database.

:func:`health` backs the ``doctor`` command: it reports whether
the database passes SQLite's integrity and foreign-key checks,
which schema version it is on, and how much history it holds, so
an operator (or a cron job) can tell a healthy house database
from a damaged one without opening it by hand.
"""

from __future__ import annotations

import json
import logging
import re
import sqlite3
import sys
import time
from typing import Any

from cuelight import __version__
from cuelight.db import SCHEMA_VERSION, current_version

LOGGER = logging.getLogger("cuelight")


class _JsonLinesFormatter(logging.Formatter):
    """Render each record as one JSON object (JSON lines)."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "ts": self.formatTime(record, "%Y-%m-%dT%H:%M:%S%z"),
            "level": record.levelname.lower(),
            "event": record.getMessage(),
        }
        fields = getattr(record, "fields", None)
        if isinstance(fields, dict):
            payload.update(fields)
        return json.dumps(payload, sort_keys=True, default=str)


def configure_logging(verbose: bool) -> None:
    """Send structured logs to stderr when ``verbose``, else silence them."""
    LOGGER.handlers.clear()
    LOGGER.propagate = False
    if not verbose:
        LOGGER.setLevel(logging.CRITICAL)
        return
    handler = logging.StreamHandler(sys.stderr)
    handler.setFormatter(_JsonLinesFormatter())
    LOGGER.addHandler(handler)
    LOGGER.setLevel(logging.INFO)


def log_invocation(
    command: str,
    actor: str | None,
    exit_code: int,
    started: float,
    error_code: str | None = None,
) -> None:
    """Record one finished CLI invocation as a structured event."""
    fields: dict[str, Any] = {
        "command": command,
        "actor": actor,
        "exit_code": exit_code,
        "duration_ms": round((time.monotonic() - started) * 1000, 3),
        "version": __version__,
    }
    if error_code is not None:
        fields["error_code"] = error_code
    LOGGER.info("cli.invocation", extra={"fields": fields})


def health(conn: sqlite3.Connection) -> dict[str, Any]:
    """Integrity, schema and size facts about the open database."""
    integrity = [str(row[0]) for row in conn.execute("PRAGMA integrity_check")]
    fk_violations = len(conn.execute("PRAGMA foreign_key_check").fetchall())
    tables = int(
        conn.execute(
            "SELECT COUNT(*) FROM sqlite_master WHERE type = 'table'"
            " AND name NOT LIKE 'sqlite_%'"
        ).fetchone()[0]
    )
    audit_rows = int(conn.execute("SELECT COUNT(*) FROM audit_log").fetchone()[0])
    page_count = int(conn.execute("PRAGMA page_count").fetchone()[0])
    page_size = int(conn.execute("PRAGMA page_size").fetchone()[0])
    version = current_version(conn)
    ok = integrity == ["ok"] and fk_violations == 0 and version == SCHEMA_VERSION
    return {
        "ok": ok,
        "version": __version__,
        "schema_version": version,
        "expected_schema_version": SCHEMA_VERSION,
        "integrity_check": integrity,
        "foreign_key_violations": fk_violations,
        "tables": tables,
        "audit_rows": audit_rows,
        "database_bytes": page_count * page_size,
    }


_TABLE_NAME = re.compile(r"^[a-z][a-z0-9_]*$")


def _counts(conn: sqlite3.Connection, sql: str) -> dict[str, int]:
    return {str(row[0]): int(row[1]) for row in conn.execute(sql)}


def metrics(conn: sqlite3.Connection) -> dict[str, Any]:
    """Aggregate operational counts for scraping or a status page.

    Read-only. Table names come from ``sqlite_master`` and are
    checked against a strict identifier pattern before use, since
    they cannot be bound as parameters.
    """
    table_rows: dict[str, int] = {}
    names = [
        str(row[0])
        for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table'"
            " AND name NOT LIKE 'sqlite_%' ORDER BY name"
        )
    ]
    for name in names:
        if not _TABLE_NAME.match(name):
            continue
        table_rows[name] = int(conn.execute(f'SELECT COUNT(*) FROM "{name}"').fetchone()[0])
    last = conn.execute(
        "SELECT actor, action, entity, entity_id, created_at FROM audit_log"
        " ORDER BY id DESC LIMIT 1"
    ).fetchone()
    page_count = int(conn.execute("PRAGMA page_count").fetchone()[0])
    page_size = int(conn.execute("PRAGMA page_size").fetchone()[0])
    return {
        "version": __version__,
        "schema_version": current_version(conn),
        "database_bytes": page_count * page_size,
        "tables": len(names),
        "total_rows": sum(table_rows.values()),
        "table_rows": table_rows,
        "audit_rows": table_rows.get("audit_log", 0),
        "audit_by_action_family": _counts(
            conn,
            "SELECT substr(action, 1, instr(action || '.', '.') - 1), COUNT(*)"
            " FROM audit_log GROUP BY 1 ORDER BY 1",
        ),
        "audit_by_entity": _counts(
            conn, "SELECT entity, COUNT(*) FROM audit_log GROUP BY entity ORDER BY entity"
        ),
        "audit_by_actor": _counts(
            conn, "SELECT actor, COUNT(*) FROM audit_log GROUP BY actor ORDER BY actor"
        ),
        "last_mutation": (
            {
                "actor": str(last[0]),
                "action": str(last[1]),
                "entity": str(last[2]),
                "entity_id": last[3],
                "created_at": str(last[4]),
            }
            if last is not None
            else None
        ),
    }
