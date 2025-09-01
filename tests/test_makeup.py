"""Makeup & prosthetics: designs, patch gate, sessions, hygiene, changes."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable

import pytest

from cuelight import boxoffice, makeup, people, portability, productions, venues
from cuelight.db import MIGRATIONS, SCHEMA_VERSION, connect, current_version
from cuelight.errors import ConflictError, NotFoundError, StateError, ValidationError
from tests.conftest import ACTOR


def house(conn: sqlite3.Connection) -> int:
    """Production, people and one performance; returns performance id."""
    venues.add_venue(conn, ACTOR, code="grand", name="Grand Theatre")
    venues.add_stage(conn, ACTOR, venue_code="GRAND", code="main", name="Main Stage")
    productions.add_production(conn, ACTOR, code="hamlet", title="Hamlet", runtime_minutes=120)
    productions.add_production(conn, ACTOR, code="othello", title="Othello")
    productions.add_role(conn, ACTOR, production_code="HAMLET", code="ghost", name="Ghost")
    productions.set_production_status(conn, ACTOR, "HAMLET", "approved")
    people.add_person(
        conn,
        ACTOR,
        code="ada",
        name="Ada Actor",
        email="ada@example.com",
        disciplines=("actor",),
    )
    people.add_person(
        conn,
        ACTOR,
        code="mia",
        name="Mia Makeup",
        email="mia@example.com",
        disciplines=("designer",),
    )
    people.add_person(
        conn,
        ACTOR,
        code="ben",
        name="Ben Actor",
        email="ben@example.com",
        disciplines=("actor",),
    )
    performance = boxoffice.add_performance(
        conn,
        ACTOR,
        production_code="HAMLET",
        venue_code="GRAND",
        stage_code="MAIN",
        starts_at="2026-03-02T19:30",
    )
    return int(performance["id"])


def design(conn: sqlite3.Connection, code: str = "d1", **overrides: object) -> dict:
    values: dict[str, object] = {
        "code": code,
        "production_code": "HAMLET",
        "character_name": "Ghost",
        "application_minutes": 45,
        "role_code": "GHOST",
        "designer_code": "MIA",
        "removal_minutes": 15,
        "prosthetic": True,
    }
    values.update(overrides)
    return makeup.add_design(conn, ACTOR, **values)  # type: ignore[arg-type]


def product(conn: sqlite3.Connection, code: str = "glue", **overrides: object) -> dict:
    values: dict[str, object] = {
        "code": code,
        "name": "Prosthetic adhesive",
        "category": "adhesive",
        "unit": "ml",
        "requires_patch_test": True,
        "reorder_level": 5,
    }
    values.update(overrides)
    return makeup.add_product(conn, ACTOR, **values)  # type: ignore[arg-type]


def batch(conn: sqlite3.Connection, code: str = "b1", **overrides: object) -> dict:
    values: dict[str, object] = {
        "code": code,
        "product_code": "GLUE",
        "lot": "LOT-1",
        "received_on": "2026-01-01",
        "expires_on": "2026-06-01",
        "quantity": 20,
        "unit_cost_cents": 150,
    }
    values.update(overrides)
    return makeup.add_batch(conn, ACTOR, **values)  # type: ignore[arg-type]


def session(conn: sqlite3.Connection, code: str = "s1", **overrides: object) -> dict:
    values: dict[str, object] = {
        "code": code,
        "production_code": "HAMLET",
        "person_code": "ADA",
        "artist_code": "MIA",
        "chair": "Chair 1",
        "starts_at": "2026-03-02T17:00",
        "ends_at": "2026-03-02T18:00",
    }
    values.update(overrides)
    return makeup.add_session(conn, ACTOR, **values)  # type: ignore[arg-type]


def running(conn: sqlite3.Connection) -> dict:
    makeup.start_session(conn, ACTOR, "S1", at="2026-03-02T17:00")
    return makeup.get_session(conn, "S1")


# ------------------------------------------------------------------ designs


def test_design_lifecycle_and_self_approval(conn: sqlite3.Connection) -> None:
    house(conn)
    made = design(conn)
    assert made["status"] == "draft"
    assert made["prosthetic"] is True
    assert made["role_code"] == "GHOST"
    with pytest.raises(ConflictError) as exc:
        design(conn)
    assert exc.value.code == "makeup_design_exists"
    with pytest.raises(StateError) as exc:
        makeup.approve_design(conn, "Mia Makeup", "D1")
    assert exc.value.code == "design_self_approval"
    approved = makeup.approve_design(conn, ACTOR, "D1")
    assert approved["status"] == "approved"
    assert approved["approved_by"] == ACTOR
    with pytest.raises(StateError):
        makeup.approve_design(conn, ACTOR, "D1")
    assert makeup.archive_design(conn, ACTOR, "D1")["status"] == "archived"
    with pytest.raises(StateError):
        makeup.archive_design(conn, ACTOR, "D1")
    assert [d["code"] for d in makeup.list_designs(conn, production_code="HAMLET")] == ["D1"]
    with pytest.raises(NotFoundError) as exc:
        makeup.get_design(conn, "NOPE")
    assert exc.value.code == "makeup_design_not_found"


def test_design_validation(conn: sqlite3.Connection) -> None:
    house(conn)
    with pytest.raises(ValidationError):
        design(conn, application_minutes=0)
    with pytest.raises(ValidationError):
        design(conn, removal_minutes=999)
    with pytest.raises(NotFoundError):
        design(conn, role_code="NOPE")
    productions.cut_role(conn, ACTOR, "HAMLET", "GHOST")
    with pytest.raises(StateError) as exc:
        design(conn)
    assert exc.value.code == "role_cut"


def test_archive_refused_with_live_session(conn: sqlite3.Connection) -> None:
    house(conn)
    design(conn)
    makeup.approve_design(conn, ACTOR, "D1")
    session(conn, design_code="D1")
    with pytest.raises(StateError) as exc:
        makeup.archive_design(conn, ACTOR, "D1")
    assert exc.value.code == "design_in_use"
    makeup.cancel_session(conn, ACTOR, "S1", reason="cast change")
    assert makeup.archive_design(conn, ACTOR, "D1")["status"] == "archived"


# --------------------------------------------------------- products / batches


def test_product_and_batch_rules(conn: sqlite3.Connection) -> None:
    house(conn)
    made = product(conn)
    assert made["on_hand"] == 0
    assert made["low_stock"] is True
    with pytest.raises(ConflictError):
        product(conn)
    with pytest.raises(ValidationError) as exc:
        product(conn, "wipes", category="single_use", single_use=False)
    assert exc.value.code == "bad_product_flags"
    with pytest.raises(ValidationError):
        product(conn, "x", category="bogus")
    stocked = batch(conn)
    assert stocked["value_cents"] == 20 * 150
    assert makeup.get_product(conn, "GLUE")["on_hand"] == 20
    assert makeup.get_product(conn, "GLUE")["low_stock"] is False
    with pytest.raises(ConflictError) as exc:
        batch(conn, "b2")
    assert exc.value.code == "makeup_lot_exists"
    with pytest.raises(ConflictError):
        batch(conn, "b1", lot="LOT-2")
    with pytest.raises(ValidationError) as exc:
        batch(conn, "b3", lot="LOT-3", expires_on="2025-12-31")
    assert exc.value.code == "bad_batch_dates"
    with pytest.raises(ValidationError):
        batch(conn, "b3", lot="LOT-3", quantity=0)
    assert [b["code"] for b in makeup.list_batches(conn, product_code="GLUE")] == ["B1"]
    quarantined = makeup.set_batch_status(conn, ACTOR, "B1", "quarantined")
    assert quarantined["status"] == "quarantined"
    assert makeup.get_product(conn, "GLUE")["on_hand"] == 0
    with pytest.raises(StateError):
        makeup.set_batch_status(conn, ACTOR, "B1", "quarantined")
    makeup.set_batch_status(conn, ACTOR, "B1", "active")
    discarded = makeup.set_batch_status(conn, ACTOR, "B1", "discarded")
    assert discarded["quantity_on_hand"] == 0
    with pytest.raises(StateError) as exc:
        makeup.set_batch_status(conn, ACTOR, "B1", "active")
    assert exc.value.code == "batch_discarded"
    assert makeup.discontinue_product(conn, ACTOR, "GLUE")["status"] == "discontinued"
    with pytest.raises(StateError):
        makeup.discontinue_product(conn, ACTOR, "GLUE")
    with pytest.raises(StateError) as exc:
        batch(conn, "b9", lot="LOT-9")
    assert exc.value.code == "product_discontinued"
    with pytest.raises(NotFoundError):
        makeup.get_product(conn, "NOPE")
    with pytest.raises(NotFoundError):
        makeup.get_batch(conn, "NOPE")
    assert len(makeup.list_products(conn, category="adhesive")) == 1


# -------------------------------------------------------------- patch tests


def patch(conn: sqlite3.Connection, code: str = "p1", **overrides: object) -> dict:
    values: dict[str, object] = {
        "code": code,
        "person_code": "ADA",
        "product_code": "GLUE",
        "tested_on": "2026-02-01",
        "result": "pass",
    }
    values.update(overrides)
    return makeup.record_patch_test(conn, ACTOR, **values)  # type: ignore[arg-type]


def test_patch_test_record_and_expiry(conn: sqlite3.Connection) -> None:
    house(conn)
    product(conn)
    made = patch(conn)
    assert made["expires_on"] == "2026-07-31"  # 180 days after 1 Feb
    with pytest.raises(ConflictError):
        patch(conn)
    with pytest.raises(ValidationError):
        patch(conn, "p2", result="maybe")
    with pytest.raises(ValidationError):
        patch(conn, "p2", valid_days=0)
    assert [t["code"] for t in makeup.list_patch_tests(conn, person_code="ADA")] == ["P1"]
    assert makeup.get_patch_test(conn, "P1")["product_code"] == "GLUE"
    with pytest.raises(NotFoundError):
        makeup.get_patch_test(conn, "NOPE")


def test_patch_gate_missing_failed_expired(conn: sqlite3.Connection) -> None:
    house(conn)
    product(conn)
    batch(conn)
    session(conn)
    running(conn)
    with pytest.raises(StateError) as exc:
        makeup.apply_product(conn, ACTOR, "S1", "GLUE", quantity=2, at="2026-03-02T17:10")
    assert exc.value.code == "patch_test_missing"
    patch(conn, result="fail")
    with pytest.raises(StateError) as exc:
        makeup.apply_product(conn, ACTOR, "S1", "GLUE", quantity=2, at="2026-03-02T17:10")
    assert exc.value.code == "patch_test_failed"
    # A later pass clears the gate.
    patch(conn, "p2", tested_on="2026-02-15", result="pass")
    applied = makeup.apply_product(conn, ACTOR, "S1", "GLUE", quantity=2, at="2026-03-02T17:10")
    assert applied["product_cost_cents"] == 300
    # A still later fail closes it again.
    patch(conn, "p3", tested_on="2026-03-01", result="fail")
    with pytest.raises(StateError) as exc:
        makeup.apply_product(conn, ACTOR, "S1", "GLUE", quantity=1, at="2026-03-02T17:20")
    assert exc.value.code == "patch_test_failed"


def test_patch_gate_expired_pass(conn: sqlite3.Connection) -> None:
    house(conn)
    product(conn)
    batch(conn)
    patch(conn, tested_on="2025-08-01", valid_days=180)  # expires 2022-01-28
    session(conn)
    running(conn)
    with pytest.raises(StateError) as exc:
        makeup.apply_product(conn, ACTOR, "S1", "GLUE", quantity=1, at="2026-03-02T17:10")
    assert exc.value.code == "patch_test_expired"
    # Products without the flag need no test.
    product(
        conn,
        "powder",
        name="Setting powder",
        category="powder",
        requires_patch_test=False,
        reorder_level=0,
    )
    batch(conn, "b2", product_code="POWDER", lot="P-1", quantity=5, unit_cost_cents=80)
    applied = makeup.apply_product(conn, ACTOR, "S1", "POWDER", quantity=1, at="2026-03-02T17:15")
    assert applied["product_cost_cents"] == 80


# ----------------------------------------------------------------- sessions


def test_session_conflicts(conn: sqlite3.Connection) -> None:
    performance_id = house(conn)
    design(conn)
    makeup.approve_design(conn, ACTOR, "D1")
    made = session(conn, design_code="D1", performance_id=performance_id)
    assert made["status"] == "scheduled"
    # Artist double-booked.
    with pytest.raises(ConflictError) as exc:
        session(
            conn,
            "s2",
            person_code="BEN",
            chair="Chair 2",
            starts_at="2026-03-02T17:30",
            ends_at="2026-03-02T18:30",
        )
    assert exc.value.code == "artist_double_booked"
    # Subject double-booked (different artist and chair).
    people.add_person(conn, ACTOR, code="kim", name="Kim", email="kim@example.com")
    with pytest.raises(ConflictError) as exc:
        session(
            conn,
            "s2",
            artist_code="KIM",
            chair="Chair 2",
            starts_at="2026-03-02T17:30",
            ends_at="2026-03-02T18:30",
        )
    assert exc.value.code == "subject_double_booked"
    # Chair double-booked (case-insensitive).
    with pytest.raises(ConflictError) as exc:
        session(
            conn,
            "s2",
            person_code="BEN",
            artist_code="KIM",
            chair="chair 1",
            starts_at="2026-03-02T17:30",
            ends_at="2026-03-02T18:30",
        )
    assert exc.value.code == "chair_double_booked"
    # Back-to-back in the same chair is fine.
    session(conn, "s2", person_code="BEN", starts_at="2026-03-02T18:00", ends_at="2026-03-02T19:00")
    with pytest.raises(ConflictError):
        session(conn, "s1", starts_at="2026-03-02T20:00", ends_at="2026-03-02T21:00")


def test_session_validation(conn: sqlite3.Connection) -> None:
    performance_id = house(conn)
    with pytest.raises(ValidationError) as exc:
        session(conn, artist_code="ADA")
    assert exc.value.code == "artist_is_subject"
    with pytest.raises(ValidationError) as exc:
        session(conn, starts_at="2026-03-02T18:00", ends_at="2026-03-02T18:00")
    assert exc.value.code == "bad_session_times"
    with pytest.raises(ValidationError) as exc:
        session(
            conn,
            performance_id=performance_id,
            starts_at="2026-03-02T19:00",
            ends_at="2026-03-02T19:45",
        )
    assert exc.value.code == "session_after_curtain"
    with pytest.raises(NotFoundError):
        session(conn, performance_id=9999)
    design(conn)
    with pytest.raises(StateError) as exc:
        session(conn, design_code="D1")  # still draft
    assert exc.value.code == "design_not_approved"
    makeup.approve_design(conn, ACTOR, "D1")
    with pytest.raises(ValidationError) as exc:
        session(conn, production_code="OTHELLO", design_code="D1")
    assert exc.value.code == "design_production_mismatch"
    with pytest.raises(ValidationError) as exc:
        session(conn, production_code="OTHELLO", performance_id=performance_id)
    assert exc.value.code == "performance_production_mismatch"


def test_session_lifecycle(conn: sqlite3.Connection) -> None:
    house(conn)
    session(conn)
    with pytest.raises(StateError):
        makeup.complete_session(conn, ACTOR, "S1", at="2026-03-02T18:00")
    started = makeup.start_session(conn, ACTOR, "S1", at="2026-03-02T17:00")
    assert started["status"] == "in_progress"
    with pytest.raises(StateError):
        makeup.start_session(conn, ACTOR, "S1", at="2026-03-02T17:05")
    with pytest.raises(StateError):
        makeup.cancel_session(conn, ACTOR, "S1", reason="too late")
    with pytest.raises(ValidationError):
        makeup.complete_session(conn, ACTOR, "S1", at="2026-03-02T16:00")
    done = makeup.complete_session(conn, ACTOR, "S1", at="2026-03-02T17:55")
    assert done["status"] == "completed"
    session(conn, "s2", starts_at="2026-03-02T18:00", ends_at="2026-03-02T19:00")
    assert makeup.no_show_session(conn, ACTOR, "S2")["status"] == "no_show"
    session(conn, "s3", starts_at="2026-03-02T18:00", ends_at="2026-03-02T19:00")
    cancelled = makeup.cancel_session(conn, ACTOR, "S3", reason="understudy on")
    assert cancelled["cancel_reason"] == "understudy on"
    assert len(makeup.list_sessions(conn, production_code="HAMLET")) == 3
    assert len(makeup.list_sessions(conn, artist_code="MIA", status="completed")) == 1
    with pytest.raises(NotFoundError):
        makeup.get_session(conn, "NOPE")


# -------------------------------------------------------------- applications


def test_apply_fefo_and_cost(conn: sqlite3.Connection) -> None:
    house(conn)
    product(conn, requires_patch_test=False)
    # Later-expiry batch received first; FEFO must still take B2 first.
    batch(conn, "b1", lot="LATE", expires_on="2026-09-01", quantity=10, unit_cost_cents=200)
    batch(conn, "b2", lot="SOON", expires_on="2026-04-01", quantity=6, unit_cost_cents=100)
    batch(conn, "b3", lot="DEAD", expires_on="2026-02-01", quantity=50, unit_cost_cents=50)
    session(conn)
    with pytest.raises(StateError) as exc:
        makeup.apply_product(conn, ACTOR, "S1", "GLUE", quantity=1, at="2026-03-02T17:05")
    assert exc.value.code == "session_not_running"
    running(conn)
    applied = makeup.apply_product(conn, ACTOR, "S1", "GLUE", quantity=8, at="2026-03-02T17:10")
    rows = applied["applications"]
    assert [(r["batch_code"], r["quantity"]) for r in rows] == [("B2", 6), ("B1", 2)]
    assert applied["product_cost_cents"] == 6 * 100 + 2 * 200
    assert makeup.get_batch(conn, "B2")["quantity_on_hand"] == 0
    assert makeup.get_batch(conn, "B1")["quantity_on_hand"] == 8
    # Expired stock does not count as available: 8 usable left.
    with pytest.raises(StateError) as exc:
        makeup.apply_product(conn, ACTOR, "S1", "GLUE", quantity=9, at="2026-03-02T17:20")
    assert exc.value.code == "insufficient_stock"
    assert makeup.get_batch(conn, "B1")["quantity_on_hand"] == 8
    # Quarantined stock is not applied either.
    makeup.set_batch_status(conn, ACTOR, "B1", "quarantined")
    with pytest.raises(StateError):
        makeup.apply_product(conn, ACTOR, "S1", "GLUE", quantity=1, at="2026-03-02T17:25")


def test_return_product_rules(conn: sqlite3.Connection) -> None:
    house(conn)
    product(conn, requires_patch_test=False)
    batch(conn, quantity=10)
    session(conn)
    running(conn)
    makeup.apply_product(conn, ACTOR, "S1", "GLUE", quantity=6, at="2026-03-02T17:10")
    returned = makeup.return_product(conn, ACTOR, "S1", "GLUE", quantity=2)
    assert returned["product_cost_cents"] == 4 * 150
    assert makeup.get_batch(conn, "B1")["quantity_on_hand"] == 6
    with pytest.raises(StateError) as exc:
        makeup.return_product(conn, ACTOR, "S1", "GLUE", quantity=5)
    assert exc.value.code == "return_exceeds_applied"
    # Single-use product never comes back.
    product(
        conn,
        "wipes",
        name="Wipes",
        category="single_use",
        single_use=True,
        requires_patch_test=False,
        reorder_level=0,
    )
    batch(conn, "b2", product_code="WIPES", lot="W-1", quantity=10, unit_cost_cents=20)
    makeup.apply_product(conn, ACTOR, "S1", "WIPES", quantity=3, at="2026-03-02T17:30")
    with pytest.raises(StateError) as exc:
        makeup.return_product(conn, ACTOR, "S1", "WIPES", quantity=1)
    assert exc.value.code == "single_use_no_return"


# -------------------------------------------------------------------- tools


def tool(conn: sqlite3.Connection, code: str = "brush1", **overrides: object) -> dict:
    values: dict[str, object] = {
        "code": code,
        "name": "Foundation brush",
        "kind": "brush",
    }
    values.update(overrides)
    return makeup.add_tool(conn, ACTOR, **values)  # type: ignore[arg-type]


def test_tool_hygiene_cycle(conn: sqlite3.Connection) -> None:
    house(conn)
    made = tool(conn)
    assert made["status"] == "clean"
    with pytest.raises(ConflictError):
        tool(conn)
    with pytest.raises(ValidationError):
        tool(conn, "x", kind="chainsaw")
    session(conn)
    with pytest.raises(StateError) as exc:
        makeup.checkout_tool(conn, ACTOR, "S1", "BRUSH1", at="2026-03-02T17:00")
    assert exc.value.code == "session_not_running"
    running(conn)
    out = makeup.checkout_tool(conn, ACTOR, "S1", "BRUSH1", at="2026-03-02T17:05")
    assert out["status"] == "in_use"
    assert out["uses"] == 1
    with pytest.raises(StateError) as exc:
        makeup.checkout_tool(conn, ACTOR, "S1", "BRUSH1", at="2026-03-02T17:06")
    assert exc.value.code == "tool_not_clean"
    with pytest.raises(StateError) as exc:
        makeup.complete_session(conn, ACTOR, "S1", at="2026-03-02T17:55")
    assert exc.value.code == "tools_still_out"
    back = makeup.return_tool(conn, ACTOR, "S1", "BRUSH1", at="2026-03-02T17:50")
    assert back["status"] == "dirty"
    with pytest.raises(StateError) as exc:
        makeup.return_tool(conn, ACTOR, "S1", "BRUSH1", at="2026-03-02T17:51")
    assert exc.value.code == "tool_not_checked_out"
    # A failed clean leaves it dirty; a pass makes it issuable.
    failed = makeup.clean_tool(
        conn, ACTOR, "BRUSH1", at="2026-03-02T18:00", method="soap", result="fail"
    )
    assert failed["status"] == "dirty"
    assert failed["cleanings"] == 1
    passed = makeup.clean_tool(
        conn, ACTOR, "BRUSH1", at="2026-03-02T18:10", method="soap + UV", result="pass"
    )
    assert passed["status"] == "clean"
    assert passed["last_cleaned_at"] == "2026-03-02T18:10"
    with pytest.raises(StateError) as exc:
        makeup.clean_tool(
            conn, ACTOR, "BRUSH1", at="2026-03-02T18:20", method="soap", result="pass"
        )
    assert exc.value.code == "tool_not_dirty"
    makeup.complete_session(conn, ACTOR, "S1", at="2026-03-02T18:30")
    assert makeup.retire_tool(conn, ACTOR, "BRUSH1")["status"] == "retired"
    with pytest.raises(StateError):
        makeup.retire_tool(conn, ACTOR, "BRUSH1")
    assert len(makeup.list_tools(conn, kind="brush")) == 1
    with pytest.raises(NotFoundError):
        makeup.get_tool(conn, "NOPE")


def test_single_use_tool_discarded(conn: sqlite3.Connection) -> None:
    house(conn)
    tool(conn, "sponge1", name="Sponge", kind="sponge", single_use=True)
    session(conn)
    running(conn)
    makeup.checkout_tool(conn, ACTOR, "S1", "SPONGE1", at="2026-03-02T17:05")
    back = makeup.return_tool(conn, ACTOR, "S1", "SPONGE1", at="2026-03-02T17:50")
    assert back["status"] == "discarded"
    session(conn, "s2", starts_at="2026-03-02T18:00", ends_at="2026-03-02T19:00")
    makeup.start_session(conn, ACTOR, "S2", at="2026-03-02T18:00")
    with pytest.raises(StateError) as exc:
        makeup.checkout_tool(conn, ACTOR, "S2", "SPONGE1", at="2026-03-02T18:05")
    assert exc.value.code == "tool_not_clean"


# ------------------------------------------------------------ quick changes


def change(conn: sqlite3.Connection, code: str = "q1", **overrides: object) -> dict:
    values: dict[str, object] = {
        "code": code,
        "production_code": "HAMLET",
        "person_code": "ADA",
        "from_label": "Ghost",
        "to_label": "Player King",
        "starts_at": "2026-03-02T20:15",
        "available_seconds": 180,
    }
    values.update(overrides)
    return makeup.add_quick_change(conn, ACTOR, **values)  # type: ignore[arg-type]


def test_quick_change_feasibility(conn: sqlite3.Connection) -> None:
    house(conn)
    made = change(conn)
    assert made["feasible"] is False  # no steps yet
    with pytest.raises(StateError) as exc:
        makeup.verify_quick_change(conn, ACTOR, "Q1")
    assert exc.value.code == "change_no_steps"
    makeup.add_quick_change_step(
        conn,
        ACTOR,
        "Q1",
        sequence=1,
        description="Strip prosthetic",
        seconds=90,
        artist_code="MIA",
    )
    plotted = makeup.add_quick_change_step(
        conn,
        ACTOR,
        "Q1",
        sequence=2,
        description="Repaint",
        seconds=60,
        artist_code="MIA",
    )
    assert plotted["required_seconds"] == 150
    assert plotted["margin_seconds"] == 30
    assert plotted["feasible"] is True
    with pytest.raises(ConflictError) as exc:
        makeup.add_quick_change_step(conn, ACTOR, "Q1", sequence=2, description="Again", seconds=10)
    assert exc.value.code == "quick_change_step_exists"
    verified = makeup.verify_quick_change(conn, ACTOR, "Q1")
    assert verified["status"] == "verified"
    with pytest.raises(StateError):
        makeup.verify_quick_change(conn, ACTOR, "Q1")
    with pytest.raises(StateError) as exc:
        makeup.add_quick_change_step(conn, ACTOR, "Q1", sequence=3, description="Late", seconds=10)
    assert exc.value.code == "change_not_planned"
    assert makeup.cancel_quick_change(conn, ACTOR, "Q1")["status"] == "cancelled"
    with pytest.raises(StateError):
        makeup.cancel_quick_change(conn, ACTOR, "Q1")
    with pytest.raises(NotFoundError):
        makeup.get_quick_change(conn, "NOPE")


def test_quick_change_infeasible_and_gaps(conn: sqlite3.Connection) -> None:
    house(conn)
    change(conn, available_seconds=120)
    makeup.add_quick_change_step(conn, ACTOR, "Q1", sequence=1, description="Strip", seconds=90)
    makeup.add_quick_change_step(conn, ACTOR, "Q1", sequence=3, description="Repaint", seconds=60)
    with pytest.raises(StateError) as exc:
        makeup.verify_quick_change(conn, ACTOR, "Q1")
    assert exc.value.code == "change_step_gap"
    makeup.add_quick_change_step(conn, ACTOR, "Q1", sequence=2, description="Wipe", seconds=10)
    # 160s needed in a 120s window.
    with pytest.raises(StateError) as exc:
        makeup.verify_quick_change(conn, ACTOR, "Q1")
    assert exc.value.code == "change_infeasible"
    plotted = makeup.get_quick_change(conn, "Q1")
    assert plotted["margin_seconds"] == -40
    assert plotted["feasible"] is False
    assert len(makeup.list_quick_changes(conn, status="planned")) == 1


def test_quick_change_artist_and_subject_conflicts(conn: sqlite3.Connection) -> None:
    house(conn)
    change(conn)
    makeup.add_quick_change_step(
        conn, ACTOR, "Q1", sequence=1, description="Strip", seconds=60, artist_code="MIA"
    )
    makeup.verify_quick_change(conn, ACTOR, "Q1")
    # Same artist, overlapping window, different subject.
    change(conn, "q2", person_code="BEN", starts_at="2026-03-02T20:16")
    makeup.add_quick_change_step(
        conn, ACTOR, "Q2", sequence=1, description="Paint", seconds=60, artist_code="MIA"
    )
    with pytest.raises(ConflictError) as exc:
        makeup.verify_quick_change(conn, ACTOR, "Q2")
    assert exc.value.code == "artist_double_booked"
    # Same subject overlapping, no artist named.
    change(conn, "q3", starts_at="2026-03-02T20:16")
    makeup.add_quick_change_step(conn, ACTOR, "Q3", sequence=1, description="Wig swap", seconds=30)
    with pytest.raises(ConflictError) as exc:
        makeup.verify_quick_change(conn, ACTOR, "Q3")
    assert exc.value.code == "subject_double_booked"
    # After the window, the same artist is free again.
    change(conn, "q4", person_code="BEN", starts_at="2026-03-02T20:30")
    makeup.add_quick_change_step(
        conn, ACTOR, "Q4", sequence=1, description="Paint", seconds=60, artist_code="MIA"
    )
    assert makeup.verify_quick_change(conn, ACTOR, "Q4")["status"] == "verified"


# ------------------------------------------------------------------ reports


def test_reports_and_digest(conn: sqlite3.Connection) -> None:
    performance_id = house(conn)
    product(conn)
    batch(conn, "b1", lot="OLD", expires_on="2026-02-15", quantity=4, unit_cost_cents=100)
    batch(conn, "b2", lot="SOON", expires_on="2026-03-20", quantity=3, unit_cost_cents=100)
    patch(conn, tested_on="2025-09-20", valid_days=180)  # expires 2022-03-19
    patch(conn, "p2", person_code="BEN", result="fail")
    design(conn)
    makeup.approve_design(conn, ACTOR, "D1")
    session(conn, design_code="D1", performance_id=performance_id)
    tool(conn)
    running(conn)
    makeup.checkout_tool(conn, ACTOR, "S1", "BRUSH1", at="2026-03-02T17:05")
    makeup.return_tool(conn, ACTOR, "S1", "BRUSH1", at="2026-03-02T17:50")
    makeup.apply_product(conn, ACTOR, "S1", "GLUE", quantity=2, at="2026-03-02T17:10")
    change(conn, performance_id=performance_id, available_seconds=60)
    makeup.add_quick_change_step(conn, ACTOR, "Q1", sequence=1, description="Strip", seconds=90)

    patch_report = makeup.patch_expiry_report(conn, as_of="2026-03-02", within_days=30)
    assert patch_report["expiring_count"] == 1
    assert patch_report["failed_count"] == 1
    assert patch_report["expired_count"] == 0
    stock = makeup.stock_report(conn, as_of="2026-03-02", within_days=30)
    assert stock["expired_count"] == 1
    assert stock["expiring_count"] == 1
    # On hand counts both live batches: 4 + (3 - 2 applied) = 5, at the
    # reorder level of 5, so the product is low.
    assert stock["low_stock_count"] == 1
    assert stock["shelf_value_cents"] == 4 * 100 + 1 * 100
    assert stock["usable_value_cents"] == 100

    plot = makeup.performance_plot(conn, performance_id)
    assert plot["production_code"] == "HAMLET"
    assert [s["code"] for s in plot["sessions"]] == ["S1"]
    assert plot["total_product_cost_cents"] == 200
    assert plot["infeasible_changes"] == 1
    assert plot["chair_overlaps"] == []

    session(
        conn,
        "s2",
        person_code="BEN",
        chair="Chair 2",
        starts_at="2026-03-02T18:00",
        ends_at="2026-03-02T18:30",
    )
    digest = makeup.digest(conn, at="2026-03-02T12:00")
    assert digest["patch_expiring_count"] == 1
    assert digest["patch_failed_count"] == 1
    assert digest["stock_expired_count"] == 1
    assert digest["dirty_tool_count"] == 1
    assert digest["infeasible_count"] == 1
    assert digest["sessions_next_24h"] == 1


def test_actor_required(conn: sqlite3.Connection) -> None:
    with pytest.raises(ValidationError) as exc:
        makeup.add_tool(conn, "", code="x", name="X", kind="brush")
    assert exc.value.code == "actor_required"


def test_schema_and_export_tables(conn: sqlite3.Connection, tmp_path) -> None:  # type: ignore[no-untyped-def]
    assert SCHEMA_VERSION >= 83
    assert [number for number, _script in MIGRATIONS] == list(range(1, SCHEMA_VERSION + 1))
    for table_name in (
        "makeup_ops_designs",
        "makeup_ops_products",
        "makeup_ops_batches",
        "makeup_ops_patch_tests",
        "makeup_ops_sessions",
        "makeup_ops_applications",
        "makeup_ops_tools",
        "makeup_ops_tool_checkouts",
        "makeup_ops_cleaning_log",
        "makeup_ops_quick_changes",
        "makeup_ops_quick_change_steps",
    ):
        assert table_name in portability.EXPORT_TABLES
    performance_id = house(conn)
    product(conn)
    batch(conn)
    patch(conn)
    design(conn)
    makeup.approve_design(conn, ACTOR, "D1")
    session(conn, design_code="D1", performance_id=performance_id)
    tool(conn)
    running(conn)
    makeup.checkout_tool(conn, ACTOR, "S1", "BRUSH1", at="2026-03-02T17:05")
    makeup.apply_product(conn, ACTOR, "S1", "GLUE", quantity=2, at="2026-03-02T17:10")
    change(conn, performance_id=performance_id)
    makeup.add_quick_change_step(
        conn, ACTOR, "Q1", sequence=1, description="Strip", seconds=60, artist_code="MIA"
    )
    exported = portability.build_export(conn)
    fresh = connect(tmp_path / "fresh.db")
    try:
        assert current_version(fresh) == SCHEMA_VERSION
        portability.import_document(fresh, ACTOR, exported)
        assert makeup.get_session(fresh, "S1")["product_cost_cents"] == 300
        assert makeup.get_quick_change(fresh, "Q1")["required_seconds"] == 60
    finally:
        fresh.close()


# ----------------------------------------------------------------------- CLI


def test_cli_round_trip(run: Callable[..., int], capsys: pytest.CaptureFixture[str]) -> None:
    assert run("production", "add", "hamlet", "Hamlet") == 0
    assert run("person", "add", "ada", "Ada Actor", "ada@example.com") == 0
    assert run("person", "add", "mia", "Mia Makeup", "mia@example.com") == 0
    assert (
        run(
            "makeup",
            "design-add",
            "d1",
            "hamlet",
            "Ghost",
            "45",
            "--designer",
            "mia",
            "--removal-minutes",
            "15",
            "--prosthetic",
        )
        == 0
    )
    # The designer cannot approve their own design via the actor name.
    assert run("makeup", "design-approve", "d1", actor="Mia Makeup") == 1
    assert run("makeup", "design-approve", "d1") == 0
    assert (
        run(
            "makeup",
            "product-add",
            "glue",
            "Prosthetic adhesive",
            "adhesive",
            "--unit",
            "ml",
            "--patch-test",
            "--reorder-level",
            "5",
        )
        == 0
    )
    assert (
        run(
            "makeup",
            "batch-add",
            "b1",
            "glue",
            "LOT-1",
            "2026-01-01",
            "2026-06-01",
            "20",
            "--unit-cost",
            "1.50",
        )
        == 0
    )
    assert (
        run(
            "makeup",
            "session-add",
            "s1",
            "hamlet",
            "ada",
            "mia",
            "Chair 1",
            "2026-03-02T17:00",
            "2026-03-02T18:00",
            "--design",
            "d1",
        )
        == 0
    )
    assert run("makeup", "session-start", "s1", "2026-03-02T17:00") == 0
    # No patch test yet: refused with exit 1.
    assert run("makeup", "apply", "s1", "glue", "2", "2026-03-02T17:10") == 1
    assert run("makeup", "patch-test", "p1", "ada", "glue", "2026-02-01", "pass") == 0
    assert run("makeup", "apply", "s1", "glue", "2", "2026-03-02T17:10") == 0
    assert run("makeup", "tool-add", "brush1", "Foundation brush", "brush") == 0
    assert run("makeup", "tool-checkout", "s1", "brush1", "2026-03-02T17:05") == 0
    assert run("makeup", "session-complete", "s1", "2026-03-02T17:55") == 1
    assert run("makeup", "tool-return", "s1", "brush1", "2026-03-02T17:50") == 0
    assert run("makeup", "return-product", "s1", "glue", "1") == 0
    assert run("makeup", "session-complete", "s1", "2026-03-02T17:55") == 0
    assert run("makeup", "tool-clean", "brush1", "2026-03-02T18:00", "soap", "pass") == 0
    assert (
        run(
            "makeup",
            "change-add",
            "q1",
            "hamlet",
            "ada",
            "Ghost",
            "Player King",
            "2026-03-02T20:15",
            "180",
        )
        == 0
    )
    assert (
        run(
            "makeup",
            "change-step",
            "q1",
            "1",
            "Strip prosthetic",
            "90",
            "--artist",
            "mia",
        )
        == 0
    )
    assert run("makeup", "change-verify", "q1") == 0
    capsys.readouterr()
    assert run("--json", "makeup", "session-show", "s1") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["product_cost_cents"] == 150
    for argv in (
        ("makeup", "designs"),
        ("makeup", "design-show", "d1"),
        ("makeup", "products"),
        ("makeup", "product-show", "glue"),
        ("makeup", "batches"),
        ("makeup", "batch-show", "b1"),
        ("makeup", "patch-tests"),
        ("makeup", "patch-show", "p1"),
        ("makeup", "sessions"),
        ("makeup", "tools"),
        ("makeup", "tool-show", "brush1"),
        ("makeup", "changes"),
        ("makeup", "change-show", "q1"),
        ("makeup", "patch-report", "2026-03-02"),
        ("makeup", "stock-report", "2026-03-02"),
        ("makeup", "digest", "2026-03-02T12:00"),
    ):
        assert run(*argv) == 0, argv
    assert run("makeup", "batch-status", "b1", "quarantined") == 0
    assert run("makeup", "batch-status", "b1", "active") == 0
    assert run("makeup", "change-cancel", "q1") == 0
    assert run("makeup", "tool-retire", "brush1") == 0
    assert run("makeup", "design-archive", "d1") == 0
    assert run("makeup", "product-discontinue", "glue") == 0
    assert run("makeup", "design-show", "nope") == 1
    assert run("makeup", "product-add", "wipes", "Wipes", "single_use") == 2


def test_cli_session_cancel_and_no_show(
    run: Callable[..., int], capsys: pytest.CaptureFixture[str]
) -> None:
    assert run("production", "add", "hamlet", "Hamlet") == 0
    assert run("person", "add", "ada", "Ada Actor", "ada@example.com") == 0
    assert run("person", "add", "mia", "Mia Makeup", "mia@example.com") == 0
    assert (
        run(
            "makeup",
            "session-add",
            "s1",
            "hamlet",
            "ada",
            "mia",
            "Chair 1",
            "2026-03-02T17:00",
            "2026-03-02T18:00",
        )
        == 0
    )
    assert run("makeup", "session-cancel", "s1", "cast change") == 0
    assert (
        run(
            "makeup",
            "session-add",
            "s2",
            "hamlet",
            "ada",
            "mia",
            "Chair 1",
            "2026-03-02T17:00",
            "2026-03-02T18:00",
        )
        == 0
    )
    assert run("makeup", "session-no-show", "s2") == 0
    capsys.readouterr()
