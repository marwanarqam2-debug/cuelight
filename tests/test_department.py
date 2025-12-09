"""The shared technical-department helpers in ``department.py``."""

from __future__ import annotations

import sqlite3
from datetime import date

import pytest

from cuelight import people
from cuelight.department import (
    active_person,
    asset_column,
    certification_state,
    maintenance_totals,
    unique_code,
)
from cuelight.errors import ConflictError, StateError, ValidationError

ACTOR = "Sam Stage"


def test_active_person_returns_active_and_refuses_inactive(
    conn: sqlite3.Connection,
) -> None:
    people.add_person(conn, ACTOR, code="ADA", name="Ada", email="ada@example.com")
    assert active_person(conn, "ADA", "operator")["code"] == "ADA"
    people.set_person_status(conn, ACTOR, "ADA", "inactive")
    with pytest.raises(StateError) as exc:
        active_person(conn, "ADA", "operator")
    assert exc.value.code == "person_inactive"


def test_unique_code_conflict_and_undeclared_table(conn: sqlite3.Connection) -> None:
    people.add_person(conn, ACTOR, code="ADA", name="Ada", email="ada@example.com")
    codes = {"people": "person_exists"}
    unique_code(conn, "people", "GRACE", "person", codes)
    with pytest.raises(ConflictError) as exc:
        unique_code(conn, "people", "ADA", "person", codes)
    assert exc.value.code == "person_exists"
    with pytest.raises(ValidationError) as exc:
        unique_code(conn, "venues", "ADA", "venue", codes)
    assert exc.value.code == "bad_identifier"


def test_asset_column_known_and_unknown() -> None:
    columns = {"tank": "tank_id", "pump": "pump_id"}
    assert asset_column(columns, "pump") == "pump_id"
    with pytest.raises(ValidationError) as exc:
        asset_column(columns, "rig")
    assert exc.value.code == "unknown_asset_kind"


def test_maintenance_totals_exact_cents_and_zero_kinds(
    conn: sqlite3.Connection,
) -> None:
    conn.execute(
        "CREATE TABLE maint (id INTEGER PRIMARY KEY, unit_id INTEGER,"
        " kind TEXT, cost_cents INTEGER, status TEXT)"
    )
    conn.executemany(
        "INSERT INTO maint (unit_id, kind, cost_cents, status) VALUES (?, ?, ?, ?)",
        [
            (1, "repair", 1250, "done"),
            (1, "repair", 750, "done"),
            (1, "inspection", 400, "scheduled"),
            (2, "repair", 999, "done"),
        ],
    )
    total, by_kind = maintenance_totals(
        conn,
        "maint",
        "unit_id",
        1,
        ("inspection", "repair"),
        allowed_tables=frozenset({"maint"}),
        allowed_columns=frozenset({"unit_id"}),
    )
    assert total == 2000
    assert by_kind == {"inspection": 0, "repair": 2000}
    with pytest.raises(ValidationError) as exc:
        maintenance_totals(
            conn,
            "maint; DROP TABLE maint",
            "unit_id",
            1,
            ("repair",),
            allowed_tables=frozenset({"maint"}),
            allowed_columns=frozenset({"unit_id"}),
        )
    assert exc.value.code == "bad_identifier"


def test_certification_state_boundaries() -> None:
    base = {"status": "active", "certified_on": "2026-01-01", "expires_on": "2027-01-01"}
    assert certification_state(base, date(2026, 6, 1)) == "current"
    assert certification_state(base, date(2027, 1, 1)) == "current"
    assert certification_state(base, date(2027, 1, 2)) == "expired"
    assert certification_state(base, date(2025, 12, 31)) == "not_yet_valid"
    assert certification_state({**base, "status": "suspended"}, date(2026, 6, 1)) == ("suspended")
    assert certification_state({**base, "status": "expired"}, date(2026, 6, 1)) == ("expired")
