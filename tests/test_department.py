"""The shared technical-department helpers in ``department.py``."""

from __future__ import annotations

import sqlite3
from datetime import date

import pytest

from cuelight import people
from cuelight.department import (
    HireReturnSpec,
    active_person,
    asset_column,
    auto_code,
    certification_state,
    maintenance_totals,
    performance_record,
    return_hire,
    unique_code,
)
from cuelight.errors import ConflictError, NotFoundError, StateError, ValidationError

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


def test_schedule_and_release_maintenance(conn: sqlite3.Connection) -> None:
    from cuelight import drones

    unit = drones.add_unit(
        conn,
        ACTOR,
        code="D1",
        name="Drone One",
        serial="SN1",
        aircraft_class="light",
        max_takeoff_weight_g=3500,
        max_speed_kmh=60,
        max_altitude_m=120,
    )
    job = drones.add_maintenance(
        conn,
        ACTOR,
        code="M1",
        unit_code="D1",
        kind="repair",
        scheduled_on="2026-03-01",
        cost_cents=5000,
        technician="Tech",
    )
    assert job["status"] == "scheduled"
    assert job["cost_cents"] == 5000
    with pytest.raises(ConflictError) as exc:
        drones.add_maintenance(
            conn,
            ACTOR,
            code="M1",
            unit_code="D1",
            kind="repair",
            scheduled_on="2026-03-02",
        )
    assert exc.value.code == "drone_maintenance_exists"
    drones.start_maintenance(conn, ACTOR, "M1")
    assert drones.get_unit(conn, "D1")["status"] == "maintenance"
    drones.complete_maintenance(conn, ACTOR, "M1", completed_on="2026-03-03", cost_cents=6200)
    assert drones.get_unit(conn, "D1")["status"] == "active"
    assert unit["code"] == "D1"


def test_release_asset_if_idle_refuses_bad_identifiers(conn: sqlite3.Connection) -> None:
    from cuelight.department import release_asset_if_idle

    with pytest.raises(ValidationError) as exc:
        release_asset_if_idle(
            conn,
            asset_table="drone_units; DROP TABLE drone_units",
            maintenance_table="drone_maintenance",
            asset_column_name="unit_id",
            asset_id=1,
            allowed_tables=frozenset({"drone_units", "drone_maintenance"}),
            allowed_columns=frozenset({"unit_id"}),
        )
    assert exc.value.code == "bad_identifier"
    # Unknown asset id is simply nothing to release.
    assert (
        release_asset_if_idle(
            conn,
            asset_table="drone_units",
            maintenance_table="drone_maintenance",
            asset_column_name="unit_id",
            asset_id=999999,
            allowed_tables=frozenset({"drone_units", "drone_maintenance"}),
            allowed_columns=frozenset({"unit_id"}),
        )
        is False
    )


def _hire_spec(**overrides: object) -> HireReturnSpec:
    fields: dict[str, object] = {
        "table": "scratch_hires",
        "label": "scratch hire",
        "not_out_code": "scratch_hire_not_out",
        "conditions": ("good", "worn", "damaged"),
        "audit_action": "scratch.hire_return",
        "audit_entity": "scratch_hire",
        "allowed_tables": frozenset({"scratch_hires"}),
    }
    fields.update(overrides)
    return HireReturnSpec(**fields)  # type: ignore[arg-type]


def _scratch_hires(conn: sqlite3.Connection) -> None:
    conn.execute(
        "CREATE TABLE scratch_hires (id INTEGER PRIMARY KEY, code TEXT,"
        " status TEXT, condition_in TEXT)"
    )
    conn.execute(
        "INSERT INTO scratch_hires (code, status) VALUES ('H1', 'out'), ('H2', 'returned')"
    )
    conn.commit()


def _fetch_scratch_hire(conn: sqlite3.Connection, code: str) -> dict[str, object]:
    row = conn.execute("SELECT * FROM scratch_hires WHERE code = ?", (code,)).fetchone()
    return dict(row)


def test_return_hire_damaged_merges_extras_and_audits(conn: sqlite3.Connection) -> None:
    _scratch_hires(conn)
    seen: list[str] = []

    def on_damaged(actor: str, hire: dict, context: dict) -> dict[str, object]:
        seen.append(actor)
        return {"incident_code": "INC-H1"}

    view = return_hire(
        conn,
        ACTOR,
        "H1",
        _hire_spec(),
        condition_in="damaged",
        fetch_hire=_fetch_scratch_hire,
        on_damaged=on_damaged,
        audit_details=lambda hire, context, extras: {
            "code": hire["code"],
            "incident": extras["incident_code"],
        },
        result_defaults={"incident_code": None},
    )
    assert view["status"] == "returned"
    assert view["condition_in"] == "damaged"
    assert view["incident_code"] == "INC-H1"
    assert seen == [ACTOR]
    row = conn.execute(
        "SELECT action, entity FROM audit_log WHERE action = 'scratch.hire_return'"
    ).fetchone()
    assert tuple(row) == ("scratch.hire_return", "scratch_hire")


def test_return_hire_refuses_not_out_and_bad_table(conn: sqlite3.Connection) -> None:
    _scratch_hires(conn)
    kwargs = {
        "condition_in": "good",
        "fetch_hire": _fetch_scratch_hire,
        "on_damaged": lambda actor, hire, context: {},
        "audit_details": lambda hire, context, extras: {},
        "result_defaults": {"incident_code": None},
    }
    with pytest.raises(StateError) as exc:
        return_hire(conn, ACTOR, "H2", _hire_spec(), **kwargs)
    assert exc.value.code == "scratch_hire_not_out"
    assert "scratch hire H2 is returned; only an out hire can return" in str(exc.value)
    with pytest.raises(ValidationError) as exc:
        return_hire(conn, ACTOR, "H1", _hire_spec(table="scratch_hires; DROP TABLE x"), **kwargs)
    assert exc.value.code == "bad_identifier"
    # The refused return left the hire untouched.
    assert _fetch_scratch_hire(conn, "H1")["status"] == "out"


def test_auto_code_truncation_strip_and_collision_suffixes(
    conn: sqlite3.Connection,
) -> None:
    conn.execute("CREATE TABLE codes (id INTEGER PRIMARY KEY, code TEXT)")
    allowed = frozenset({"codes"})
    # Short source: plain prefix, no truncation.
    assert auto_code(conn, "codes", "INC", "HIRE-1", allowed) == "INC-HIRE-1"
    # The 32-char cut lands on a dash: it is stripped, not left dangling
    # (the drifted flying copy returned the trailing dash).
    source = "A" * 27 + "-BBBB"
    base = "INC-" + "A" * 27
    assert len(base) == 31
    assert auto_code(conn, "codes", "INC", source, allowed) == base
    # Collision: -2 is fitted inside the ceiling by shortening the base.
    conn.execute("INSERT INTO codes (code) VALUES (?)", (base,))
    assert auto_code(conn, "codes", "INC", source, allowed) == base[:30] + "-2"
    # Two-digit suffixes shorten the base further, never exceeding 32.
    for suffix in range(2, 10):
        conn.execute("INSERT INTO codes (code) VALUES (?)", (base[:30] + f"-{suffix}",))
    candidate = auto_code(conn, "codes", "INC", source, allowed)
    assert candidate == base[:29] + "-10"
    assert len(candidate) == 32
    # A table the caller did not declare is refused before any SQL.
    with pytest.raises(ValidationError) as exc:
        auto_code(conn, "venues", "INC", "HIRE-1", allowed)
    assert exc.value.code == "bad_identifier"


def test_performance_record_found_runtime_and_missing(
    conn: sqlite3.Connection,
) -> None:
    from tests.test_show import add_performance, make_house

    make_house(conn)
    performance_id = add_performance(conn)
    row = performance_record(conn, performance_id)
    assert row["production_code"]
    assert "runtime_minutes" not in row
    with_runtime = performance_record(conn, performance_id, with_runtime=True)
    assert isinstance(with_runtime["runtime_minutes"], int)
    with pytest.raises(NotFoundError) as exc:
        performance_record(conn, 999999)
    assert exc.value.code == "performance_not_found"
