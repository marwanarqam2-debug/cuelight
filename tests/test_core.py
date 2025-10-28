"""Core helpers: validation, money, rendering, migrations, audit."""

from __future__ import annotations

import os
import sqlite3
import stat
from pathlib import Path

import pytest

from cuelight import audit
from cuelight.db import MIGRATIONS, SCHEMA_VERSION, connect, current_version, migrate
from cuelight.errors import ValidationError
from cuelight.render import key_values, table
from cuelight.validation import (
    apply_bp,
    clean_email,
    format_bp,
    format_cents,
    parse_cents,
    parse_date,
    parse_datetime,
    parse_percent_bp,
    parse_time,
    require_actor,
)


def test_money_round_trip() -> None:
    assert parse_cents("12") == 1200
    assert parse_cents("12.5") == 1250
    assert parse_cents("$0.99") == 99
    assert format_cents(1250) == "$12.50"
    assert format_cents(-99) == "-$0.99"
    for bad in ("-1", "1.234", "1,000", "abc", ""):
        with pytest.raises(ValidationError):
            parse_cents(bad)


def test_percent_bp() -> None:
    assert parse_percent_bp("7.5") == 750
    assert parse_percent_bp("10%") == 1000
    assert format_bp(750) == "7.50%"
    assert apply_bp(1000, 750) == 75
    assert apply_bp(333, 1000) == 33
    with pytest.raises(ValidationError):
        parse_percent_bp("101")


def test_dates_and_times() -> None:
    assert parse_date("2026-12-24").day == 24
    assert parse_time("19:30").hour == 19
    assert parse_datetime("2026-12-24 19:30").minute == 30
    with pytest.raises(ValidationError):
        parse_date("24/12/2026")
    with pytest.raises(ValidationError):
        parse_datetime("2026-12-24T19:30+02:00")


def test_email_and_actor() -> None:
    assert clean_email(" Sam@Example.COM ") == "sam@example.com"
    with pytest.raises(ValidationError):
        clean_email("not-an-email")
    assert require_actor(" Sam ") == "Sam"
    with pytest.raises(ValidationError):
        require_actor(None)
    with pytest.raises(ValidationError):
        require_actor("   ")


def test_render_table_and_key_values() -> None:
    assert table([], [("a", "A")]) == "(none)"
    text = table(
        [{"code": "GRAND", "seats": 10, "open": True, "note": None}],
        [("code", "Code"), ("seats", "Seats"), ("open", "Open"), ("note", "Note")],
    )
    assert "GRAND" in text and "yes" in text and "-" in text
    kv = key_values({"code": "GRAND", "city": ""}, [("code", "Code"), ("city", "City")])
    assert "GRAND" in kv


def test_database_file_permissions_and_migration(tmp_path: Path) -> None:
    path = tmp_path / "nested" / "house.db"
    conn = connect(path)
    try:
        assert current_version(conn) == SCHEMA_VERSION
        mode = stat.S_IMODE(os.stat(path).st_mode)
        assert mode == 0o600
    finally:
        conn.close()
    # Reopening is a no-op migration.
    conn = connect(path)
    try:
        assert current_version(conn) == SCHEMA_VERSION
    finally:
        conn.close()


def test_fresh_database_matches_stepwise_upgrade(tmp_path: Path) -> None:
    # A fresh database applies every migration in one transaction; an
    # existing one upgrades step by step. Both must land on the exact
    # same schema, or the fast path would silently drift from upgrades.
    fresh = connect(tmp_path / "fresh.db")
    try:
        fresh_schema = fresh.execute(
            "SELECT type, name, tbl_name, sql FROM sqlite_master ORDER BY type, name"
        ).fetchall()
    finally:
        fresh.close()
    stepped = sqlite3.connect(tmp_path / "stepped.db", isolation_level=None)
    stepped.row_factory = sqlite3.Row
    try:
        for number, script in MIGRATIONS:
            stamp = (
                "INSERT INTO schema_meta (key, value) "
                f"VALUES ('schema_version', '{number}') "
                "ON CONFLICT (key) DO UPDATE SET value = excluded.value;"
            )
            stepped.executescript(f"BEGIN IMMEDIATE;\n{script}\n{stamp}\nCOMMIT;")
        assert migrate(stepped) == SCHEMA_VERSION
        stepped_schema = stepped.execute(
            "SELECT type, name, tbl_name, sql FROM sqlite_master ORDER BY type, name"
        ).fetchall()
    finally:
        stepped.close()
    assert [tuple(row) for row in fresh_schema] == [tuple(row) for row in stepped_schema]


def test_audit_trail(conn: sqlite3.Connection) -> None:
    from cuelight import venues
    from cuelight.db import mutate

    with mutate(conn):
        audit.record(conn, "Sam", "test.event", "venue", 1, {"k": "v"})
    venues.add_venue(conn, "Sam", code="grand", name="Grand")
    rows = audit.list_audit(conn)
    assert rows[0]["action"] == "venue.add"
    assert rows[1]["detail"] == {"k": "v"}
    filtered = audit.list_audit(conn, entity="venue", actor="Sam")
    assert len(filtered) == 2
    assert audit.list_audit(conn, actor="Nobody") == []


def test_mutate_rolls_back_when_commit_fails(conn: sqlite3.Connection) -> None:
    # A deferred foreign key only bites at COMMIT time. mutate()
    # must attempt a ROLLBACK then, re-raise, and leave no open
    # transaction (or partial row) behind.
    from cuelight.db import mutate

    conn.execute("CREATE TABLE commit_parent (id INTEGER PRIMARY KEY)")
    conn.execute(
        "CREATE TABLE commit_child ("
        " id INTEGER PRIMARY KEY,"
        " parent_id INTEGER REFERENCES commit_parent (id)"
        " DEFERRABLE INITIALLY DEFERRED)"
    )
    with pytest.raises(sqlite3.IntegrityError), mutate(conn):
        conn.execute("INSERT INTO commit_child (id, parent_id) VALUES (1, 999)")
    assert not conn.in_transaction
    assert conn.execute("SELECT COUNT(*) FROM commit_child").fetchone()[0] == 0
    # The connection is usable for a fresh mutation afterwards.
    with mutate(conn):
        conn.execute("INSERT INTO commit_parent (id) VALUES (999)")
        conn.execute("INSERT INTO commit_child (id, parent_id) VALUES (1, 999)")
    assert conn.execute("SELECT COUNT(*) FROM commit_child").fetchone()[0] == 1
