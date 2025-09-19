"""Puppetry: ready gate, assignments, maintenance, damage, transport."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable
from pathlib import Path

import pytest

from cuelight import boxoffice, people, portability, productions, puppetry, venues
from cuelight.db import MIGRATIONS, SCHEMA_VERSION, connect, current_version
from cuelight.errors import ConflictError, NotFoundError, StateError, ValidationError
from tests.conftest import ACTOR


def house(conn: sqlite3.Connection) -> dict[str, int]:
    """Venues, productions, people and performances; returns perf ids.

    Hamlet runs 120 minutes: matinee 14:00-16:00, evening 19:30-21:30.
    Othello advertises no runtime, so its 20:00 curtain uses the
    120-minute default and overlaps the Hamlet evening.
    """
    venues.add_venue(conn, ACTOR, code="grand", name="Grand Theatre")
    venues.add_stage(conn, ACTOR, venue_code="GRAND", code="main", name="Main Stage")
    venues.add_venue(conn, ACTOR, code="annex", name="Annex")
    venues.add_stage(conn, ACTOR, venue_code="ANNEX", code="main", name="Annex Stage")
    productions.add_production(conn, ACTOR, code="hamlet", title="Hamlet", runtime_minutes=120)
    productions.add_production(conn, ACTOR, code="othello", title="Othello")
    productions.set_production_status(conn, ACTOR, "HAMLET", "approved")
    productions.set_production_status(conn, ACTOR, "OTHELLO", "approved")
    for code, name in (
        ("ada", "Ada Lead"),
        ("ben", "Ben Assistant"),
        ("kim", "Kim Voice"),
        ("mia", "Mia Builder"),
        ("sam", "Sam Technician"),
        ("ivy", "Ivy Inactive"),
    ):
        people.add_person(conn, ACTOR, code=code, name=name, email=f"{code}@example.com")
    people.set_person_status(conn, ACTOR, "IVY", "inactive")
    performances = {}
    for label, production, venue, starts in (
        ("matinee", "HAMLET", "GRAND", "2026-03-02T14:00"),
        ("evening", "HAMLET", "GRAND", "2026-03-02T19:30"),
        ("overlap", "OTHELLO", "ANNEX", "2026-03-02T20:00"),
        ("next", "HAMLET", "GRAND", "2026-03-03T19:30"),
    ):
        made = boxoffice.add_performance(
            conn,
            ACTOR,
            production_code=production,
            venue_code=venue,
            stage_code="MAIN",
            starts_at=starts,
        )
        performances[label] = int(made["id"])
    return performances


def puppet(conn: sqlite3.Connection, code: str = "ghost", **overrides: object) -> dict:
    values: dict[str, object] = {
        "code": code,
        "name": "The Ghost",
        "kind": "bunraku",
        "production_code": "HAMLET",
        "builder_code": "MIA",
        "operators_required": 2,
        "weight_grams": 4200,
        "value_cents": 125_050,
        "inspection_interval_days": 90,
        "last_inspected_on": "2026-02-01",
    }
    values.update(overrides)
    return puppetry.add_puppet(conn, ACTOR, **values)  # type: ignore[arg-type]


def crew(conn: sqlite3.Connection, code: str = "GHOST") -> None:
    """Certified lead + assistant: exactly the two hands required."""
    puppetry.add_operator(
        conn,
        ACTOR,
        puppet_code=code,
        person_code="ADA",
        role="lead",
        trained_on="2026-01-10",
        certified=True,
    )
    puppetry.add_operator(
        conn,
        ACTOR,
        puppet_code=code,
        person_code="BEN",
        role="assistant",
        trained_on="2026-01-12",
        certified=True,
    )


def ready_puppet(conn: sqlite3.Connection, code: str = "ghost", **overrides: object) -> dict:
    made = puppet(conn, code, **overrides)
    crew(conn, str(made["code"]))
    return puppetry.mark_ready(conn, ACTOR, str(made["code"]), as_of="2026-03-01")


# ------------------------------------------------------------------ puppets


def test_puppet_registration_and_validation(conn: sqlite3.Connection) -> None:
    house(conn)
    made = puppet(conn)
    assert made["status"] == "in_build"
    assert made["production_code"] == "HAMLET"
    assert made["builder_code"] == "MIA"
    assert made["inspection_due_on"] == "2026-05-02"  # 1 Feb + 90 days
    assert made["maintenance_cost_cents"] == 0
    with pytest.raises(ConflictError) as exc:
        puppet(conn)
    assert exc.value.code == "puppet_exists"
    with pytest.raises(ValidationError):
        puppet(conn, "x1", kind="sock")
    with pytest.raises(ValidationError):
        puppet(conn, "x1", operators_required=0)
    with pytest.raises(ValidationError):
        puppet(conn, "x1", operators_required=11)
    with pytest.raises(ValidationError):
        puppet(conn, "x1", inspection_interval_days=731)
    with pytest.raises(ValidationError):
        puppet(conn, "x1", value_cents=-1)
    with pytest.raises(ValidationError):
        puppet(conn, "x1", last_inspected_on="01/02/2026")
    with pytest.raises(StateError) as exc:
        puppet(conn, "x1", builder_code="IVY")
    assert exc.value.code == "person_inactive"
    with pytest.raises(NotFoundError):
        puppet(conn, "x1", production_code="NOPE")
    puppet(conn, "witch", name="Witch", kind="rod", production_code=None)
    assert [p["code"] for p in puppetry.list_puppets(conn, kind="rod")] == ["WITCH"]
    assert len(puppetry.list_puppets(conn, production_code="HAMLET")) == 1
    assert len(puppetry.list_puppets(conn, status="in_build")) == 2
    with pytest.raises(NotFoundError) as exc:
        puppetry.get_puppet(conn, "NOPE")
    assert exc.value.code == "puppet_not_found"


def test_ready_gate_operators(conn: sqlite3.Connection) -> None:
    house(conn)
    puppet(conn)
    with pytest.raises(StateError) as exc:
        puppetry.mark_ready(conn, ACTOR, "GHOST", as_of="2026-03-01")
    assert exc.value.code == "puppet_not_ready"
    assert "0 certified" in exc.value.message
    assert "no certified lead" in exc.value.message
    # A certified voice never counts toward the hands required.
    puppetry.add_operator(
        conn,
        ACTOR,
        puppet_code="GHOST",
        person_code="KIM",
        role="voice",
        trained_on="2026-01-10",
        certified=True,
    )
    puppetry.add_operator(
        conn,
        ACTOR,
        puppet_code="GHOST",
        person_code="ADA",
        role="lead",
        trained_on="2026-01-10",
        certified=True,
    )
    with pytest.raises(StateError) as exc:
        puppetry.mark_ready(conn, ACTOR, "GHOST", as_of="2026-03-01")
    assert "1 certified" in exc.value.message
    # The same person holding a second certified role still counts once.
    puppetry.add_operator(
        conn,
        ACTOR,
        puppet_code="GHOST",
        person_code="ADA",
        role="assistant",
        trained_on="2026-01-10",
        certified=True,
    )
    with pytest.raises(StateError):
        puppetry.mark_ready(conn, ACTOR, "GHOST", as_of="2026-03-01")
    # An uncertified assistant does not count either; certifying does.
    puppetry.add_operator(conn, ACTOR, puppet_code="GHOST", person_code="BEN", role="assistant")
    with pytest.raises(StateError):
        puppetry.mark_ready(conn, ACTOR, "GHOST", as_of="2026-03-01")
    with pytest.raises(ValidationError) as exc:
        puppetry.certify_operator(conn, ACTOR, "GHOST", "BEN", "assistant")
    assert exc.value.code == "certification_untrained"
    certified = puppetry.certify_operator(
        conn, ACTOR, "GHOST", "BEN", "assistant", trained_on="2026-02-20"
    )
    assert certified["certified"] is True
    with pytest.raises(StateError) as exc:
        puppetry.certify_operator(conn, ACTOR, "GHOST", "BEN", "assistant")
    assert exc.value.code == "no_change"
    ready = puppetry.mark_ready(conn, ACTOR, "GHOST", as_of="2026-03-01")
    assert ready["status"] == "ready"
    assert ready["certified_operators"] == 2
    assert ready["certified_leads"] == 1
    with pytest.raises(StateError):
        puppetry.mark_ready(conn, ACTOR, "GHOST", as_of="2026-03-01")


def test_ready_gate_needs_a_lead(conn: sqlite3.Connection) -> None:
    house(conn)
    puppet(conn, operators_required=1)
    puppetry.add_operator(
        conn,
        ACTOR,
        puppet_code="GHOST",
        person_code="BEN",
        role="assistant",
        trained_on="2026-01-12",
        certified=True,
    )
    with pytest.raises(StateError) as exc:
        puppetry.mark_ready(conn, ACTOR, "GHOST", as_of="2026-03-01")
    assert "no certified lead" in exc.value.message
    assert "certified lead/assistant" not in exc.value.message


def test_operator_rules(conn: sqlite3.Connection) -> None:
    house(conn)
    puppet(conn)
    with pytest.raises(StateError) as exc:
        puppetry.add_operator(conn, ACTOR, puppet_code="GHOST", person_code="IVY", role="lead")
    assert exc.value.code == "person_inactive"
    with pytest.raises(ValidationError) as exc:
        puppetry.add_operator(
            conn,
            ACTOR,
            puppet_code="GHOST",
            person_code="ADA",
            role="lead",
            certified=True,
        )
    assert exc.value.code == "certification_untrained"
    puppetry.add_operator(conn, ACTOR, puppet_code="GHOST", person_code="ADA", role="lead")
    with pytest.raises(ConflictError) as exc:
        puppetry.add_operator(conn, ACTOR, puppet_code="GHOST", person_code="ADA", role="lead")
    assert exc.value.code == "puppet_operator_exists"
    # A second role for the same person is a different row.
    puppetry.add_operator(conn, ACTOR, puppet_code="GHOST", person_code="ADA", role="voice")
    assert len(puppetry.list_operators(conn, puppet_code="GHOST")) == 2
    assert len(puppetry.list_operators(conn, person_code="ADA", role="voice")) == 1
    with pytest.raises(NotFoundError):
        puppetry.get_operator(conn, "GHOST", "BEN", "lead")


def test_ready_gate_controls_damage_inspection(conn: sqlite3.Connection) -> None:
    house(conn)
    puppet(conn)
    crew(conn)
    puppetry.add_control(
        conn, ACTOR, puppet_code="GHOST", name="left arm rod", kind="rod", status="worn"
    )
    # Worn is a warning only: the gate still passes.
    assert puppetry.mark_ready(conn, ACTOR, "GHOST", as_of="2026-03-01")["status"] == "ready"
    puppetry.mark_repair(conn, ACTOR, "GHOST")
    puppetry.set_control_status(conn, ACTOR, "GHOST", "left arm rod", "broken")
    with pytest.raises(StateError) as exc:
        puppetry.mark_ready(conn, ACTOR, "GHOST", as_of="2026-03-01")
    assert "broken control(s): left arm rod" in exc.value.message
    # Replacing the control unblocks.
    puppetry.set_control_status(conn, ACTOR, "GHOST", "left arm rod", "replaced")
    assert puppetry.mark_ready(conn, ACTOR, "GHOST", as_of="2026-03-01")["status"] == "ready"
    with pytest.raises(ConflictError):
        puppetry.add_control(conn, ACTOR, puppet_code="GHOST", name="Left Arm Rod", kind="rod")
    with pytest.raises(StateError):
        puppetry.set_control_status(conn, ACTOR, "GHOST", "left arm rod", "replaced")
    # Open major damage blocks the gate from in_repair.
    puppetry.add_damage(
        conn,
        ACTOR,
        code="d1",
        puppet_code="GHOST",
        reported_by="Ada Lead",
        severity="major",
        description="Head joint cracked",
    )
    puppetry.mark_repair(conn, ACTOR, "GHOST")
    with pytest.raises(StateError) as exc:
        puppetry.mark_ready(conn, ACTOR, "GHOST", as_of="2026-03-01")
    assert "open major/critical damage: D1 (major)" in exc.value.message
    puppetry.repair_damage(conn, ACTOR, "D1", resolved_on="2026-03-01", repair_cost_cents=4500)
    assert puppetry.mark_ready(conn, ACTOR, "GHOST", as_of="2026-03-01")["status"] == "ready"


def test_ready_gate_inspection_dates(conn: sqlite3.Connection) -> None:
    house(conn)
    # Inspected 1 Jan, 90-day interval: due 1 Apr inclusive.
    puppet(conn, last_inspected_on="2026-01-01")
    crew(conn)
    with pytest.raises(StateError) as exc:
        puppetry.mark_ready(conn, ACTOR, "GHOST", as_of="2026-04-02")
    assert "inspection ran out 2022-04-01" in exc.value.message
    assert puppetry.mark_ready(conn, ACTOR, "GHOST", as_of="2026-04-01")["status"] == "ready"
    # Never inspected is its own blocker.
    puppet(conn, "witch", name="Witch", kind="rod", last_inspected_on=None)
    crew(conn, "WITCH")
    with pytest.raises(StateError) as exc:
        puppetry.mark_ready(conn, ACTOR, "WITCH", as_of="2026-03-01")
    assert "never inspected" in exc.value.message


def test_lifecycle_and_retired_is_terminal(conn: sqlite3.Connection) -> None:
    performances = house(conn)
    ready_puppet(conn)
    assert puppetry.mark_repair(conn, ACTOR, "GHOST")["status"] == "in_repair"
    with pytest.raises(StateError):
        puppetry.mark_repair(conn, ACTOR, "GHOST")
    # in_repair -> ready re-checks the same gate.
    assert puppetry.mark_ready(conn, ACTOR, "GHOST", as_of="2026-03-01")["status"] == "ready"
    assert puppetry.retire_puppet(conn, ACTOR, "GHOST")["status"] == "retired"
    with pytest.raises(StateError):
        puppetry.retire_puppet(conn, ACTOR, "GHOST")
    refusals = (
        lambda: puppetry.mark_ready(conn, ACTOR, "GHOST", as_of="2026-03-01"),
        lambda: puppetry.mark_repair(conn, ACTOR, "GHOST"),
        lambda: puppetry.add_assignment(
            conn,
            ACTOR,
            code="a1",
            puppet_code="GHOST",
            performance_id=performances["evening"],
        ),
        lambda: puppetry.add_rehearsal(
            conn,
            ACTOR,
            code="r1",
            puppet_code="GHOST",
            starts_at="2026-03-01T10:00",
            ends_at="2026-03-01T11:00",
            room="Studio",
        ),
        lambda: puppetry.add_maintenance(
            conn,
            ACTOR,
            code="m1",
            puppet_code="GHOST",
            kind="cleaning",
            scheduled_on="2026-03-05",
        ),
        lambda: puppetry.add_transport(
            conn,
            ACTOR,
            code="t1",
            puppet_code="GHOST",
            from_location="Store",
            to_location="Stage",
            departs_at="2026-03-05T09:00",
            arrives_at="2026-03-05T10:00",
        ),
        lambda: puppetry.add_operator(
            conn, ACTOR, puppet_code="GHOST", person_code="KIM", role="voice"
        ),
        lambda: puppetry.add_damage(
            conn,
            ACTOR,
            code="d1",
            puppet_code="GHOST",
            reported_by="Ada",
            severity="minor",
            description="Scuff",
        ),
    )
    for refuse in refusals:
        with pytest.raises(StateError) as exc:
            refuse()
        assert exc.value.code == "puppet_retired"


# -------------------------------------------------------------- assignments


def test_assignment_planned_then_confirmed(conn: sqlite3.Connection) -> None:
    performances = house(conn)
    puppet(conn)  # still in build: planning allowed, confirming not
    planned = puppetry.add_assignment(
        conn,
        ACTOR,
        code="a1",
        puppet_code="GHOST",
        performance_id=performances["evening"],
    )
    assert planned["status"] == "planned"
    assert planned["window_starts_at"] == "2026-03-02T19:30"
    assert planned["window_ends_at"] == "2026-03-02T21:30"  # +120 runtime
    with pytest.raises(StateError) as exc:
        puppetry.confirm_assignment(conn, ACTOR, "A1")
    assert exc.value.code == "puppet_not_ready"
    crew(conn)
    puppetry.mark_ready(conn, ACTOR, "GHOST", as_of="2026-03-01")
    with pytest.raises(StateError) as exc:
        puppetry.confirm_assignment(conn, ACTOR, "A1")
    assert exc.value.code == "assignment_no_lead"
    with pytest.raises(StateError) as exc:
        puppetry.confirm_assignment(conn, ACTOR, "A1", lead_operator_code="BEN")
    assert exc.value.code == "lead_not_certified"
    confirmed = puppetry.confirm_assignment(conn, ACTOR, "A1", lead_operator_code="ADA")
    assert confirmed["status"] == "confirmed"
    assert confirmed["lead_operator_code"] == "ADA"
    with pytest.raises(StateError):
        puppetry.confirm_assignment(conn, ACTOR, "A1")
    performed = puppetry.mark_assignment_performed(conn, ACTOR, "A1")
    assert performed["status"] == "performed"
    with pytest.raises(StateError):
        puppetry.cancel_assignment(conn, ACTOR, "A1")
    with pytest.raises(ConflictError):
        puppetry.add_assignment(
            conn,
            ACTOR,
            code="a1",
            puppet_code="GHOST",
            performance_id=performances["next"],
        )


def test_assignment_confirm_gates(conn: sqlite3.Connection) -> None:
    performances = house(conn)
    ready_puppet(conn)
    puppetry.add_control(conn, ACTOR, puppet_code="GHOST", name="jaw trigger", kind="trigger")
    puppetry.add_assignment(
        conn,
        ACTOR,
        code="a1",
        puppet_code="GHOST",
        performance_id=performances["evening"],
        lead_operator_code="ADA",
    )
    puppetry.set_control_status(conn, ACTOR, "GHOST", "jaw trigger", "broken")
    with pytest.raises(StateError) as exc:
        puppetry.confirm_assignment(conn, ACTOR, "A1")
    assert exc.value.code == "broken_controls"
    puppetry.set_control_status(conn, ACTOR, "GHOST", "jaw trigger", "worn")
    # Major damage on a ready puppet blocks confirmation too.
    puppetry.add_damage(
        conn,
        ACTOR,
        code="d1",
        puppet_code="GHOST",
        reported_by="Ada",
        severity="major",
        description="Arm rod bent",
    )
    assert puppetry.get_puppet(conn, "GHOST")["status"] == "ready"
    with pytest.raises(StateError) as exc:
        puppetry.confirm_assignment(conn, ACTOR, "A1")
    assert exc.value.code == "open_damage"
    puppetry.repair_damage(conn, ACTOR, "D1", resolved_on="2026-03-01", repair_cost_cents=900)
    # A live transport across curtain blocks confirmation.
    puppetry.add_transport(
        conn,
        ACTOR,
        code="t1",
        puppet_code="GHOST",
        from_location="Store",
        to_location="Annex",
        departs_at="2026-03-02T18:00",
        arrives_at="2026-03-02T20:00",
    )
    with pytest.raises(StateError) as exc:
        puppetry.confirm_assignment(conn, ACTOR, "A1")
    assert exc.value.code == "puppet_in_transit"
    puppetry.cancel_transport(conn, ACTOR, "T1")
    assert puppetry.confirm_assignment(conn, ACTOR, "A1")["status"] == "confirmed"


def test_assignment_confirm_inspection_at_performance(conn: sqlite3.Connection) -> None:
    performances = house(conn)
    # Due 1 Apr; a performance after that cannot be confirmed.
    ready_puppet(conn, last_inspected_on="2026-01-01")
    late = boxoffice.add_performance(
        conn,
        ACTOR,
        production_code="HAMLET",
        venue_code="GRAND",
        stage_code="MAIN",
        starts_at="2026-04-05T19:30",
    )
    puppetry.add_assignment(
        conn,
        ACTOR,
        code="a1",
        puppet_code="GHOST",
        performance_id=int(late["id"]),
        lead_operator_code="ADA",
    )
    with pytest.raises(StateError) as exc:
        puppetry.confirm_assignment(conn, ACTOR, "A1")
    assert exc.value.code == "inspection_overdue"
    puppetry.add_assignment(
        conn,
        ACTOR,
        code="a2",
        puppet_code="GHOST",
        performance_id=performances["evening"],
        lead_operator_code="ADA",
    )
    assert puppetry.confirm_assignment(conn, ACTOR, "A2")["status"] == "confirmed"


def test_assignment_double_booking(conn: sqlite3.Connection) -> None:
    performances = house(conn)
    ready_puppet(conn)
    puppetry.add_assignment(
        conn,
        ACTOR,
        code="a1",
        puppet_code="GHOST",
        performance_id=performances["evening"],
        lead_operator_code="ADA",
    )
    # Othello 20:00 + default 120 overlaps Hamlet 19:30-21:30.
    with pytest.raises(ConflictError) as exc:
        puppetry.add_assignment(
            conn,
            ACTOR,
            code="a2",
            puppet_code="GHOST",
            performance_id=performances["overlap"],
            lead_operator_code="ADA",
        )
    assert exc.value.code == "puppet_double_booked"
    # The matinee (14:00-16:00) does not overlap the evening.
    matinee = puppetry.add_assignment(
        conn,
        ACTOR,
        code="a2",
        puppet_code="GHOST",
        performance_id=performances["matinee"],
        lead_operator_code="ADA",
    )
    assert matinee["window_ends_at"] == "2026-03-02T16:00"
    # Another puppet, same lead, overlapping window: lead refused.
    ready_puppet(conn, "witch", name="Witch", kind="rod")
    with pytest.raises(ConflictError) as exc:
        puppetry.add_assignment(
            conn,
            ACTOR,
            code="a3",
            puppet_code="WITCH",
            performance_id=performances["overlap"],
            lead_operator_code="ADA",
        )
    assert exc.value.code == "lead_operator_double_booked"
    # Back-to-back is fine: a 21:30 curtain starts as Hamlet ends.
    late = boxoffice.add_performance(
        conn,
        ACTOR,
        production_code="HAMLET",
        venue_code="GRAND",
        stage_code="MAIN",
        starts_at="2026-03-02T21:30",
    )
    puppetry.add_assignment(
        conn,
        ACTOR,
        code="a3",
        puppet_code="GHOST",
        performance_id=int(late["id"]),
        lead_operator_code="ADA",
    )
    # Cancelling frees the window (evening and late both held ADA).
    puppetry.cancel_assignment(conn, ACTOR, "A1")
    puppetry.cancel_assignment(conn, ACTOR, "A3")
    puppetry.add_assignment(
        conn,
        ACTOR,
        code="a4",
        puppet_code="WITCH",
        performance_id=performances["overlap"],
        lead_operator_code="ADA",
    )
    assert len(puppetry.list_assignments(conn, status="planned")) == 2
    assert len(puppetry.list_assignments(conn, puppet_code="GHOST")) == 3


def test_assignment_performance_not_live(conn: sqlite3.Connection) -> None:
    performances = house(conn)
    ready_puppet(conn)
    boxoffice.set_performance_status(conn, ACTOR, performances["next"], "cancelled")
    with pytest.raises(StateError) as exc:
        puppetry.add_assignment(
            conn,
            ACTOR,
            code="a1",
            puppet_code="GHOST",
            performance_id=performances["next"],
            lead_operator_code="ADA",
        )
    assert exc.value.code == "performance_not_live"
    # Performed via the box office needs on-sale seats; set it directly.
    conn.execute(
        "UPDATE performances SET status = 'performed' WHERE id = ?",
        (performances["matinee"],),
    )
    with pytest.raises(StateError):
        puppetry.add_assignment(
            conn,
            ACTOR,
            code="a1",
            puppet_code="GHOST",
            performance_id=performances["matinee"],
            lead_operator_code="ADA",
        )
    # Planned, then the performance is cancelled under it.
    puppetry.add_assignment(
        conn,
        ACTOR,
        code="a2",
        puppet_code="GHOST",
        performance_id=performances["evening"],
        lead_operator_code="ADA",
    )
    boxoffice.set_performance_status(conn, ACTOR, performances["evening"], "cancelled")
    with pytest.raises(StateError) as exc:
        puppetry.confirm_assignment(conn, ACTOR, "A2")
    assert exc.value.code == "performance_not_live"
    with pytest.raises(NotFoundError):
        puppetry.add_assignment(conn, ACTOR, code="a3", puppet_code="GHOST", performance_id=9999)


# -------------------------------------------------------------- maintenance


def maintenance(conn: sqlite3.Connection, code: str = "m1", **overrides: object) -> dict:
    values: dict[str, object] = {
        "code": code,
        "puppet_code": "GHOST",
        "kind": "repair",
        "scheduled_on": "2026-03-05",
        "technician_code": "SAM",
        "cost_cents": 10_000,
    }
    values.update(overrides)
    return puppetry.add_maintenance(conn, ACTOR, **values)  # type: ignore[arg-type]


def test_maintenance_repair_cycle_and_costs(conn: sqlite3.Connection) -> None:
    house(conn)
    ready_puppet(conn)
    job = maintenance(conn)
    assert job["status"] == "scheduled"
    # Estimates are not spend.
    assert puppetry.get_puppet(conn, "GHOST")["maintenance_cost_cents"] == 0
    with pytest.raises(StateError):
        puppetry.complete_maintenance(conn, ACTOR, "M1", completed_on="2026-03-06")
    started = puppetry.start_maintenance(conn, ACTOR, "M1", started_on="2026-03-05")
    assert started["status"] == "in_progress"
    # Starting a repair took the ready puppet off stage.
    assert puppetry.get_puppet(conn, "GHOST")["status"] == "in_repair"
    with pytest.raises(ValidationError):
        puppetry.complete_maintenance(conn, ACTOR, "M1", completed_on="2026-03-04")
    done = puppetry.complete_maintenance(
        conn, ACTOR, "M1", completed_on="2026-03-07", cost_cents=12_345
    )
    assert done["cost_cents"] == 12_345  # actual replaces the estimate
    # Back to in_build, never straight to ready: the gate runs again.
    assert puppetry.get_puppet(conn, "GHOST")["status"] == "in_build"
    assert puppetry.mark_ready(conn, ACTOR, "GHOST", as_of="2026-03-08")["status"] == "ready"
    # A second kind accumulates per-kind and in total, exact cents.
    maintenance(conn, "m2", kind="stringing", cost_cents=2_500)
    puppetry.start_maintenance(conn, ACTOR, "M2", started_on="2026-03-09")
    puppetry.complete_maintenance(conn, ACTOR, "M2", completed_on="2026-03-09")
    view = puppetry.get_puppet(conn, "GHOST")
    assert view["maintenance_cost_cents"] == 12_345 + 2_500
    assert view["maintenance_by_kind_cents"]["repair"] == 12_345
    assert view["maintenance_by_kind_cents"]["stringing"] == 2_500
    assert view["maintenance_by_kind_cents"]["cleaning"] == 0
    # Stringing is not a repair: the ready puppet stayed ready.
    assert view["status"] == "ready"
    with pytest.raises(StateError):
        puppetry.cancel_maintenance(conn, ACTOR, "M2")
    assert len(puppetry.list_maintenance(conn, puppet_code="GHOST", status="done")) == 2


def test_maintenance_inspection_stamps_date(conn: sqlite3.Connection) -> None:
    house(conn)
    puppet(conn, last_inspected_on=None)
    crew(conn)
    maintenance(conn, kind="inspection", cost_cents=3_000)
    puppetry.start_maintenance(conn, ACTOR, "M1", started_on="2026-03-01")
    puppetry.complete_maintenance(conn, ACTOR, "M1", completed_on="2026-03-01")
    view = puppetry.get_puppet(conn, "GHOST")
    assert view["last_inspected_on"] == "2026-03-01"
    assert view["inspection_due_on"] == "2026-05-30"
    assert puppetry.mark_ready(conn, ACTOR, "GHOST", as_of="2026-03-02")["status"] == "ready"


def test_maintenance_repair_return_blocked(conn: sqlite3.Connection) -> None:
    house(conn)
    ready_puppet(conn)
    maintenance(conn, "m1")
    maintenance(conn, "m2", scheduled_on="2026-03-06")
    puppetry.start_maintenance(conn, ACTOR, "M1", started_on="2026-03-05")
    puppetry.start_maintenance(conn, ACTOR, "M2", started_on="2026-03-06")
    # Another repair still in progress: stays in_repair.
    puppetry.complete_maintenance(conn, ACTOR, "M1", completed_on="2026-03-07")
    assert puppetry.get_puppet(conn, "GHOST")["status"] == "in_repair"
    # Open major damage also holds it in repair.
    puppetry.add_damage(
        conn,
        ACTOR,
        code="d1",
        puppet_code="GHOST",
        reported_by="Sam",
        severity="major",
        description="Cracked skull",
    )
    puppetry.complete_maintenance(conn, ACTOR, "M2", completed_on="2026-03-08")
    assert puppetry.get_puppet(conn, "GHOST")["status"] == "in_repair"
    puppetry.repair_damage(conn, ACTOR, "D1", resolved_on="2026-03-09", repair_cost_cents=700)
    # Damage repaired but no repair job completed since: still in_repair,
    # and the ready gate can be passed directly from there.
    assert puppetry.get_puppet(conn, "GHOST")["status"] == "in_repair"
    assert puppetry.mark_ready(conn, ACTOR, "GHOST", as_of="2026-03-10")["status"] == "ready"


def test_maintenance_validation_and_cancel(conn: sqlite3.Connection) -> None:
    house(conn)
    puppet(conn)
    with pytest.raises(ValidationError):
        maintenance(conn, kind="polish")
    with pytest.raises(StateError) as exc:
        maintenance(conn, technician_code="IVY")
    assert exc.value.code == "person_inactive"
    maintenance(conn)
    with pytest.raises(ConflictError):
        maintenance(conn)
    assert puppetry.cancel_maintenance(conn, ACTOR, "M1")["status"] == "cancelled"
    with pytest.raises(StateError):
        puppetry.start_maintenance(conn, ACTOR, "M1", started_on="2026-03-05")
    with pytest.raises(NotFoundError):
        puppetry.get_maintenance(conn, "NOPE")


# ------------------------------------------------------------------- damage


def test_damage_severities_and_resolution(conn: sqlite3.Connection) -> None:
    performances = house(conn)
    ready_puppet(conn)
    puppetry.add_assignment(
        conn,
        ACTOR,
        code="a1",
        puppet_code="GHOST",
        performance_id=performances["evening"],
        lead_operator_code="ADA",
    )
    puppetry.confirm_assignment(conn, ACTOR, "A1")
    minor = puppetry.add_damage(
        conn,
        ACTOR,
        code="d1",
        puppet_code="GHOST",
        reported_by="Ada Lead",
        severity="minor",
        description="Paint scuffed",
        performance_id=performances["evening"],
    )
    assert minor["status"] == "open"
    assert puppetry.get_puppet(conn, "GHOST")["status"] == "ready"
    # Minor damage may honestly cost nothing to repair.
    repaired = puppetry.repair_damage(conn, ACTOR, "D1", resolved_on="2026-03-03")
    assert repaired["repair_cost_cents"] == 0
    assert repaired["resolved_on"] == "2026-03-03"
    # Critical damage takes the puppet off stage at once, but the
    # confirmed assignment is flagged, not silently cancelled.
    puppetry.add_damage(
        conn,
        ACTOR,
        code="d2",
        puppet_code="GHOST",
        reported_by="Sam",
        severity="critical",
        description="Neck mechanism sheared",
    )
    assert puppetry.get_puppet(conn, "GHOST")["status"] == "in_repair"
    assert puppetry.get_assignment(conn, "A1")["status"] == "confirmed"
    digest = puppetry.digest(conn, as_of="2026-03-02")
    assert [entry["code"] for entry in digest["confirmed_at_risk"]] == ["A1"]
    # Critical repair must record its cost.
    with pytest.raises(ValidationError) as exc:
        puppetry.repair_damage(conn, ACTOR, "D2", resolved_on="2026-03-04")
    assert exc.value.code == "repair_cost_required"
    puppetry.start_damage_repair(conn, ACTOR, "D2")
    fixed = puppetry.repair_damage(
        conn, ACTOR, "D2", resolved_on="2026-03-05", repair_cost_cents=48_000
    )
    assert fixed["status"] == "repaired"
    with pytest.raises(StateError):
        puppetry.repair_damage(conn, ACTOR, "D2", resolved_on="2026-03-06")
    assert len(puppetry.list_damage(conn, puppet_code="GHOST", severity="critical")) == 1
    assert len(puppetry.list_damage(conn, status="repaired")) == 2
    with pytest.raises(ConflictError):
        puppetry.add_damage(
            conn,
            ACTOR,
            code="d1",
            puppet_code="GHOST",
            reported_by="Ada",
            severity="minor",
            description="Again",
        )


def test_damage_write_off_retires(conn: sqlite3.Connection) -> None:
    house(conn)
    ready_puppet(conn)
    puppetry.add_damage(
        conn,
        ACTOR,
        code="d1",
        puppet_code="GHOST",
        reported_by="Mia",
        severity="critical",
        description="Frame burnt",
    )
    written = puppetry.write_off_damage(conn, ACTOR, "D1", resolved_on="2026-03-04")
    assert written["status"] == "written_off"
    assert puppetry.get_puppet(conn, "GHOST")["status"] == "retired"
    with pytest.raises(StateError):
        puppetry.write_off_damage(conn, ACTOR, "D1", resolved_on="2026-03-05")
    with pytest.raises(NotFoundError):
        puppetry.get_damage(conn, "NOPE")


# --------------------------------------------------------------- rehearsals


def rehearsal(conn: sqlite3.Connection, code: str = "r1", **overrides: object) -> dict:
    values: dict[str, object] = {
        "code": code,
        "puppet_code": "GHOST",
        "starts_at": "2026-03-01T10:00",
        "ends_at": "2026-03-01T11:30",
        "room": "Studio A",
        "focus": "manipulation",
    }
    values.update(overrides)
    return puppetry.add_rehearsal(conn, ACTOR, **values)  # type: ignore[arg-type]


def test_rehearsal_conflicts(conn: sqlite3.Connection) -> None:
    house(conn)
    ready_puppet(conn)
    ready_puppet(conn, "witch", name="Witch", kind="rod")
    rehearsal(conn)
    with pytest.raises(ConflictError) as exc:
        rehearsal(
            conn,
            "r2",
            puppet_code="WITCH",
            starts_at="2026-03-01T11:00",
            ends_at="2026-03-01T12:00",
            room="studio a",
        )
    assert exc.value.code == "room_double_booked"
    with pytest.raises(ConflictError) as exc:
        rehearsal(
            conn,
            "r2",
            starts_at="2026-03-01T11:00",
            ends_at="2026-03-01T12:00",
            room="Studio B",
        )
    assert exc.value.code == "puppet_double_booked"
    # Back-to-back in the same room is fine.
    rehearsal(conn, "r2", starts_at="2026-03-01T11:30", ends_at="2026-03-01T12:30")
    with pytest.raises(ValidationError):
        rehearsal(conn, "r3", starts_at="2026-03-01T13:00", ends_at="2026-03-01T13:00")
    with pytest.raises(ValidationError):
        rehearsal(conn, "r3", focus="improv")
    # Cancelling frees the room and the puppet.
    puppetry.cancel_rehearsal(conn, ACTOR, "R1", reason="cast ill")
    rehearsal(
        conn,
        "r3",
        puppet_code="WITCH",
        starts_at="2026-03-01T10:30",
        ends_at="2026-03-01T11:00",
    )
    assert len(puppetry.list_rehearsals(conn, room="studio a")) == 3
    assert len(puppetry.list_rehearsals(conn, status="scheduled")) == 2


def test_rehearsal_attendees_and_lifecycle(conn: sqlite3.Connection) -> None:
    house(conn)
    ready_puppet(conn)
    puppetry.add_operator(conn, ACTOR, puppet_code="GHOST", person_code="KIM", role="voice")
    rehearsal(conn)
    # Operators of any role, and the builder, may attend.
    puppetry.add_rehearsal_attendee(conn, ACTOR, "R1", "ADA")
    puppetry.add_rehearsal_attendee(conn, ACTOR, "R1", "KIM")
    view = puppetry.add_rehearsal_attendee(conn, ACTOR, "R1", "MIA")
    assert [a["person_code"] for a in view["attendees"]] == ["ADA", "KIM", "MIA"]
    with pytest.raises(StateError) as exc:
        puppetry.add_rehearsal_attendee(conn, ACTOR, "R1", "SAM")
    assert exc.value.code == "attendee_not_operator"
    with pytest.raises(ConflictError):
        puppetry.add_rehearsal_attendee(conn, ACTOR, "R1", "ADA")
    assert puppetry.complete_rehearsal(conn, ACTOR, "R1")["status"] == "completed"
    with pytest.raises(StateError) as exc:
        puppetry.add_rehearsal_attendee(conn, ACTOR, "R1", "BEN")
    assert exc.value.code == "rehearsal_not_scheduled"
    with pytest.raises(StateError):
        puppetry.cancel_rehearsal(conn, ACTOR, "R1", reason="too late")
    rehearsal(conn, "r2", starts_at="2026-03-01T14:00", ends_at="2026-03-01T15:00")
    with pytest.raises(ValidationError):
        puppetry.cancel_rehearsal(conn, ACTOR, "R2", reason="")
    cancelled = puppetry.cancel_rehearsal(conn, ACTOR, "R2", reason="room flooded")
    assert cancelled["cancel_reason"] == "room flooded"
    with pytest.raises(NotFoundError):
        puppetry.get_rehearsal(conn, "NOPE")


# ---------------------------------------------------------------- transport


def transport(conn: sqlite3.Connection, code: str = "t1", **overrides: object) -> dict:
    values: dict[str, object] = {
        "code": code,
        "puppet_code": "GHOST",
        "from_location": "Workshop",
        "to_location": "Annex",
        "departs_at": "2026-03-04T09:00",
        "arrives_at": "2026-03-04T11:00",
    }
    values.update(overrides)
    return puppetry.add_transport(conn, ACTOR, **values)  # type: ignore[arg-type]


def test_transport_crate_and_overlap(conn: sqlite3.Connection) -> None:
    house(conn)
    puppet(conn, "ogre", name="Ogre", kind="giant")
    with pytest.raises(ValidationError) as exc:
        transport(conn, puppet_code="OGRE")
    assert exc.value.code == "crate_required"
    crated = transport(conn, puppet_code="OGRE", crate_code="crate-7")
    assert crated["crate_code"] == "CRATE-7"
    puppet(conn, "queen", name="Queen", kind="marionette")
    with pytest.raises(ValidationError):
        transport(conn, "t2", puppet_code="QUEEN")
    ready_puppet(conn)
    transport(conn, "t2")
    with pytest.raises(ConflictError) as exc:
        transport(
            conn,
            "t3",
            departs_at="2026-03-04T10:00",
            arrives_at="2026-03-04T12:00",
        )
    assert exc.value.code == "puppet_double_booked"
    # Back-to-back movements are fine.
    transport(conn, "t3", departs_at="2026-03-04T11:00", arrives_at="2026-03-04T12:00")
    with pytest.raises(ValidationError):
        transport(
            conn,
            "t4",
            departs_at="2026-03-05T11:00",
            arrives_at="2026-03-05T10:00",
        )
    assert len(puppetry.list_transports(conn, puppet_code="GHOST")) == 2


def test_transport_depart_blocked_by_confirmed_assignment(
    conn: sqlite3.Connection,
) -> None:
    performances = house(conn)
    ready_puppet(conn)
    puppetry.add_assignment(
        conn,
        ACTOR,
        code="a1",
        puppet_code="GHOST",
        performance_id=performances["evening"],
        lead_operator_code="ADA",
    )
    transport(
        conn,
        departs_at="2026-03-02T18:00",
        arrives_at="2026-03-02T23:00",
    )
    # A merely planned assignment does not block departure.
    assert puppetry.depart_transport(conn, ACTOR, "T1")["status"] == "in_transit"
    puppetry.arrive_transport(conn, ACTOR, "T1", condition_in="good")
    puppetry.confirm_assignment(conn, ACTOR, "A1")
    transport(
        conn,
        "t2",
        departs_at="2026-03-02T21:00",
        arrives_at="2026-03-02T23:30",
    )
    with pytest.raises(StateError) as exc:
        puppetry.depart_transport(conn, ACTOR, "T2")
    assert exc.value.code == "puppet_on_stage"
    assert puppetry.cancel_transport(conn, ACTOR, "T2")["status"] == "cancelled"
    with pytest.raises(StateError):
        puppetry.depart_transport(conn, ACTOR, "T2")


def test_transport_arrival_damage_cascade(conn: sqlite3.Connection) -> None:
    house(conn)
    ready_puppet(conn)
    transport(conn)
    with pytest.raises(StateError):
        puppetry.arrive_transport(conn, ACTOR, "T1", condition_in="damaged")
    puppetry.depart_transport(conn, ACTOR, "T1")
    with pytest.raises(StateError):
        puppetry.cancel_transport(conn, ACTOR, "T1")
    arrived = puppetry.arrive_transport(conn, ACTOR, "T1", condition_in="damaged")
    assert arrived["status"] == "arrived"
    assert arrived["damage_code"] == "DMG-T1"
    assert arrived["puppet_status"] == "in_repair"
    damage = puppetry.get_damage(conn, "DMG-T1")
    assert damage["severity"] == "major"
    assert damage["status"] == "open"
    assert damage["reported_by"] == ACTOR
    assert "Workshop to Annex" in damage["description"]
    # Leaving damaged and arriving damaged files no new report.
    transport(
        conn,
        "t2",
        departs_at="2026-03-05T09:00",
        arrives_at="2026-03-05T10:00",
        condition_out="damaged",
    )
    puppetry.depart_transport(conn, ACTOR, "T2")
    arrived = puppetry.arrive_transport(conn, ACTOR, "T2", condition_in="damaged")
    assert arrived["damage_code"] is None
    # Leaving worn and arriving damaged does.
    transport(
        conn,
        "t3",
        departs_at="2026-03-06T09:00",
        arrives_at="2026-03-06T10:00",
        condition_out="worn",
    )
    puppetry.depart_transport(conn, ACTOR, "T3")
    arrived = puppetry.arrive_transport(conn, ACTOR, "T3", condition_in="damaged")
    assert arrived["damage_code"] == "DMG-T3"
    assert len(puppetry.list_damage(conn, status="open")) == 2
    with pytest.raises(NotFoundError):
        puppetry.get_transport(conn, "NOPE")


# ------------------------------------------------------------------ reports


def test_readiness_report(conn: sqlite3.Connection) -> None:
    performances = house(conn)
    ready_puppet(conn)
    puppetry.add_control(
        conn, ACTOR, puppet_code="GHOST", name="jaw trigger", kind="trigger", status="worn"
    )
    puppetry.add_damage(
        conn,
        ACTOR,
        code="d1",
        puppet_code="GHOST",
        reported_by="Ada",
        severity="minor",
        description="Paint scuffed",
    )
    # Nobody assigned yet: not ready, and honestly empty.
    empty = puppetry.readiness(conn, performances["evening"])
    assert empty["ready"] is False
    assert empty["assigned_count"] == 0
    puppetry.add_assignment(
        conn,
        ACTOR,
        code="a1",
        puppet_code="GHOST",
        performance_id=performances["evening"],
        lead_operator_code="ADA",
    )
    planned = puppetry.readiness(conn, performances["evening"])
    assert planned["ready"] is False
    entry = planned["assignments"][0]
    assert [b["code"] for b in entry["blockers"]] == ["assignment_unconfirmed"]
    assert {w["code"] for w in entry["warnings"]} == {"worn_controls", "minor_damage"}
    puppetry.confirm_assignment(conn, ACTOR, "A1")
    ready = puppetry.readiness(conn, performances["evening"])
    assert ready["ready"] is True
    assert ready["blocked_count"] == 0
    assert ready["warning_count"] == 2
    # Breakage after confirmation blocks readiness again.
    puppetry.set_control_status(conn, ACTOR, "GHOST", "jaw trigger", "broken")
    blocked = puppetry.readiness(conn, performances["evening"])
    assert blocked["ready"] is False
    assert "broken_controls" in [b["code"] for b in blocked["assignments"][0]["blockers"]]
    puppetry.set_control_status(conn, ACTOR, "GHOST", "jaw trigger", "replaced")
    # Critical damage: puppet leaves ready, damage blocker named.
    puppetry.add_damage(
        conn,
        ACTOR,
        code="d2",
        puppet_code="GHOST",
        reported_by="Sam",
        severity="critical",
        description="Neck sheared",
    )
    blocked = puppetry.readiness(conn, performances["evening"])
    codes = [b["code"] for b in blocked["assignments"][0]["blockers"]]
    assert "puppet_not_ready" in codes
    assert "open_damage" in codes
    with pytest.raises(NotFoundError):
        puppetry.readiness(conn, 9999)


def test_readiness_blocker_variety(conn: sqlite3.Connection) -> None:
    performances = house(conn)
    # In build, never inspected, no lead: three blockers at once.
    puppet(conn, last_inspected_on=None)
    puppetry.add_assignment(
        conn,
        ACTOR,
        code="a1",
        puppet_code="GHOST",
        performance_id=performances["evening"],
    )
    report = puppetry.readiness(conn, performances["evening"])
    codes = [b["code"] for b in report["assignments"][0]["blockers"]]
    assert codes == [
        "assignment_unconfirmed",
        "puppet_not_ready",
        "no_certified_lead",
        "never_inspected",
    ]
    # Inspection current at ready-marking but out by curtain.
    ready_puppet(conn, "witch", name="Witch", kind="rod", last_inspected_on="2025-12-15")
    late = boxoffice.add_performance(
        conn,
        ACTOR,
        production_code="HAMLET",
        venue_code="GRAND",
        stage_code="MAIN",
        starts_at="2026-03-20T19:30",
    )
    puppetry.add_assignment(
        conn,
        ACTOR,
        code="a2",
        puppet_code="WITCH",
        performance_id=int(late["id"]),
        lead_operator_code="ADA",
    )
    report = puppetry.readiness(conn, int(late["id"]))
    codes = [b["code"] for b in report["assignments"][0]["blockers"]]
    assert "inspection_overdue" in codes  # due 2022-03-15
    # In transit across curtain.
    transport(
        conn,
        puppet_code="WITCH",
        departs_at="2026-03-20T18:00",
        arrives_at="2026-03-20T20:00",
    )
    report = puppetry.readiness(conn, int(late["id"]))
    codes = [b["code"] for b in report["assignments"][0]["blockers"]]
    assert "puppet_in_transit" in codes


def test_inspection_report(conn: sqlite3.Connection) -> None:
    house(conn)
    puppet(conn, last_inspected_on="2026-01-01")  # due 2022-04-01
    puppet(conn, "witch", name="Witch", kind="rod", last_inspected_on=None)
    puppet(conn, "ogre", name="Ogre", kind="giant", last_inspected_on="2026-01-20")
    puppet(conn, "queen", name="Queen", kind="marionette", last_inspected_on="2025-01-01")
    puppetry.retire_puppet(conn, ACTOR, "QUEEN")  # retired: excluded
    report = puppetry.inspection_report(conn, as_of="2026-04-10")
    assert report["overdue_count"] == 2
    by_code = {row["puppet_code"]: row for row in report["overdue"]}
    assert by_code["GHOST"]["days_overdue"] == 9
    assert by_code["GHOST"]["due_on"] == "2026-04-01"
    assert by_code["WITCH"]["days_overdue"] is None
    assert by_code["WITCH"]["due_on"] is None
    # Ogre due 2022-04-20: inside the 14-day window from 10 Apr.
    assert [row["puppet_code"] for row in report["due_soon"]] == ["OGRE"]
    assert report["due_soon"][0]["days_until_due"] == 10
    # On the due date itself a puppet is due soon, not overdue.
    report = puppetry.inspection_report(conn, as_of="2026-04-01")
    ghost = [row for row in report["due_soon"] if row["puppet_code"] == "GHOST"]
    assert ghost and ghost[0]["days_until_due"] == 0


def test_digest_numbers(conn: sqlite3.Connection) -> None:
    performances = house(conn)
    ready_puppet(conn)  # value 125_050
    puppet(conn, "witch", name="Witch", kind="rod", value_cents=40_000)
    puppet(conn, "ogre", name="Ogre", kind="giant", value_cents=900_000)
    puppetry.mark_repair(conn, ACTOR, "OGRE")
    puppet(conn, "queen", name="Queen", kind="marionette", value_cents=77_700)
    puppetry.retire_puppet(conn, ACTOR, "QUEEN")  # excluded from live value
    maintenance(conn, "m1", kind="repair", cost_cents=10_000)
    puppetry.start_maintenance(conn, ACTOR, "M1", started_on="2026-03-01")
    puppetry.complete_maintenance(conn, ACTOR, "M1", completed_on="2026-03-01", cost_cents=11_111)
    maintenance(conn, "m2", kind="cleaning", cost_cents=999)  # estimate only
    # The repair returned Ghost to in_build; pass the gate again.
    puppetry.mark_ready(conn, ACTOR, "GHOST", as_of="2026-03-02")
    puppetry.add_damage(
        conn,
        ACTOR,
        code="d1",
        puppet_code="WITCH",
        reported_by="Ada",
        severity="minor",
        description="Scuff",
    )
    puppetry.add_damage(
        conn,
        ACTOR,
        code="d2",
        puppet_code="WITCH",
        reported_by="Ada",
        severity="major",
        description="Bent rod",
    )
    puppetry.add_assignment(
        conn,
        ACTOR,
        code="a1",
        puppet_code="GHOST",
        performance_id=performances["evening"],
        lead_operator_code="ADA",
    )
    transport(conn, departs_at="2026-03-10T09:00", arrives_at="2026-03-10T11:00")
    transport(
        conn,
        "t2",
        departs_at="2026-04-01T09:00",
        arrives_at="2026-04-01T11:00",
    )
    digest = puppetry.digest(conn, as_of="2026-03-02")
    assert digest["puppet_counts"] == {
        "in_build": 1,
        "ready": 1,
        "in_repair": 1,
        "retired": 1,
    }
    assert digest["fleet_count"] == 3
    assert digest["total_value_cents"] == 125_050 + 40_000 + 900_000
    assert digest["value_in_repair_cents"] == 900_000
    assert digest["maintenance_spend_cents"] == 11_111
    assert digest["maintenance_by_kind_cents"]["repair"] == 11_111
    assert digest["open_damage_by_severity"] == {
        "minor": 1,
        "major": 1,
        "critical": 0,
    }
    # Witch and Ogre inspected 1 Feb (due 2 May): nothing overdue.
    assert digest["overdue_inspection_count"] == 0
    assert digest["upcoming_transport_count"] == 1  # T1 only, inside 14 days
    assert digest["unconfirmed_count"] == 1  # A1, curtain inside 7 days
    assert digest["confirmed_at_risk_count"] == 0
    assert digest["attention_count"] == 0
    # Critical damage on the confirmed puppet raises attention.
    puppetry.confirm_assignment(conn, ACTOR, "A1")
    puppetry.add_damage(
        conn,
        ACTOR,
        code="d3",
        puppet_code="GHOST",
        reported_by="Sam",
        severity="critical",
        description="Neck sheared",
    )
    digest = puppetry.digest(conn, as_of="2026-03-02")
    assert digest["open_damage_by_severity"]["critical"] == 1
    assert digest["confirmed_at_risk_count"] == 1
    assert digest["attention_count"] == 2  # critical + at-risk


def test_actor_required_and_audit(conn: sqlite3.Connection) -> None:
    house(conn)
    with pytest.raises(ValidationError) as exc:
        puppetry.add_puppet(conn, "", code="x", name="X", kind="rod")
    assert exc.value.code == "actor_required"
    ready_puppet(conn)
    rows = conn.execute(
        "SELECT action FROM audit_log WHERE entity LIKE 'puppet%' ORDER BY id"
    ).fetchall()
    actions = [row["action"] for row in rows]
    assert "puppetry.puppet_add" in actions
    assert "puppetry.operator_add" in actions
    assert "puppetry.puppet_ready" in actions


# ------------------------------------------------------- schema / portability

PUPPETRY_TABLES = (
    "puppets",
    "puppet_operators",
    "puppet_controls",
    "puppet_assignments",
    "puppet_maintenance",
    "puppet_rehearsals",
    "puppet_rehearsal_attendees",
    "puppet_damage",
    "puppet_transport",
)


def test_schema_and_export_tables(conn: sqlite3.Connection, tmp_path: Path) -> None:
    assert SCHEMA_VERSION >= 85
    assert [number for number, _script in MIGRATIONS] == list(range(1, SCHEMA_VERSION + 1))
    for table_name in PUPPETRY_TABLES:
        assert table_name in portability.EXPORT_TABLES
    performances = house(conn)
    ready_puppet(conn)
    puppetry.add_control(conn, ACTOR, puppet_code="GHOST", name="jaw", kind="mouth")
    puppetry.add_assignment(
        conn,
        ACTOR,
        code="a1",
        puppet_code="GHOST",
        performance_id=performances["evening"],
        lead_operator_code="ADA",
    )
    puppetry.confirm_assignment(conn, ACTOR, "A1")
    maintenance(conn, "m1", kind="cleaning", cost_cents=1_234)
    puppetry.start_maintenance(conn, ACTOR, "M1", started_on="2026-03-01")
    puppetry.complete_maintenance(conn, ACTOR, "M1", completed_on="2026-03-01")
    rehearsal(conn)
    puppetry.add_rehearsal_attendee(conn, ACTOR, "R1", "ADA")
    puppetry.add_damage(
        conn,
        ACTOR,
        code="d1",
        puppet_code="GHOST",
        reported_by="Ada",
        severity="minor",
        description="Scuff",
    )
    transport(conn)
    exported = portability.build_export(conn)
    fresh = connect(tmp_path / "fresh.db")
    try:
        assert current_version(fresh) == SCHEMA_VERSION
        portability.import_document(fresh, ACTOR, exported)
        view = puppetry.get_puppet(fresh, "GHOST")
        assert view["status"] == "ready"
        assert view["maintenance_cost_cents"] == 1_234
        assert puppetry.get_assignment(fresh, "A1")["status"] == "confirmed"
        assert puppetry.get_rehearsal(fresh, "R1")["attendee_count"] == 1
    finally:
        fresh.close()


def test_migration_from_schema_84(tmp_path: Path) -> None:
    path = tmp_path / "old.db"
    raw = sqlite3.connect(path, isolation_level=None)
    for number, script in MIGRATIONS:
        if number > 84:
            break
        stamp = (
            "INSERT INTO schema_meta (key, value)"
            f" VALUES ('schema_version', '{number}')"
            " ON CONFLICT (key) DO UPDATE SET value = excluded.value;"
        )
        raw.executescript(f"BEGIN IMMEDIATE;\n{script}\n{stamp}\nCOMMIT;")
    raw.execute("INSERT INTO venues (code, name) VALUES ('GRAND', 'Grand')")
    raw.close()
    conn = connect(path)
    try:
        assert current_version(conn) == SCHEMA_VERSION >= 85
        tables = {
            row["name"]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            ).fetchall()
        }
        assert set(PUPPETRY_TABLES) <= tables
        assert conn.execute("SELECT code FROM venues").fetchone()["code"] == "GRAND"
    finally:
        conn.close()


# ----------------------------------------------------------------------- CLI


def test_cli_round_trip(run: Callable[..., int], capsys: pytest.CaptureFixture[str]) -> None:
    assert run("venue", "add", "grand", "Grand Theatre") == 0
    assert run("stage", "add", "GRAND", "main", "Main Stage") == 0
    assert run("production", "add", "hamlet", "Hamlet", "--runtime-minutes", "120") == 0
    assert run("production", "status", "HAMLET", "approved") == 0
    for code, name in (("ada", "Ada Lead"), ("ben", "Ben Assistant"), ("mia", "Mia Builder")):
        assert run("person", "add", code, name, f"{code}@example.com") == 0
    assert run("performance", "add", "HAMLET", "GRAND", "MAIN", "2026-03-02T19:30") == 0
    assert (
        run(
            "puppetry",
            "puppet-add",
            "ghost",
            "The Ghost",
            "bunraku",
            "--production",
            "hamlet",
            "--builder",
            "mia",
            "--operators-required",
            "2",
            "--weight-grams",
            "4200",
            "--value",
            "1250.50",
            "--last-inspected-on",
            "2026-02-01",
        )
        == 0
    )
    # Not ready yet: the gate refuses with exit 1.
    assert run("puppetry", "puppet-ready", "ghost", "2026-03-01") == 1
    assert (
        run(
            "puppetry",
            "operator-add",
            "ghost",
            "ada",
            "lead",
            "--trained-on",
            "2026-01-10",
            "--certified",
        )
        == 0
    )
    assert run("puppetry", "operator-add", "ghost", "ben", "assistant") == 0
    assert run("puppetry", "operator-certify", "ghost", "ben", "assistant") == 2
    assert (
        run(
            "puppetry",
            "operator-certify",
            "ghost",
            "ben",
            "assistant",
            "--trained-on",
            "2026-02-20",
        )
        == 0
    )
    assert run("puppetry", "control-add", "ghost", "jaw trigger", "trigger") == 0
    assert run("puppetry", "puppet-ready", "ghost", "2026-03-01") == 0
    assert run("puppetry", "assignment-add", "a1", "ghost", "1", "--lead", "ada") == 0
    assert run("puppetry", "readiness", "1") == 1  # unconfirmed
    assert run("puppetry", "assignment-confirm", "a1") == 0
    assert run("puppetry", "readiness", "1") == 0
    assert (
        run(
            "puppetry",
            "rehearsal-add",
            "r1",
            "ghost",
            "2026-03-01T10:00",
            "2026-03-01T11:30",
            "Studio A",
        )
        == 0
    )
    assert run("puppetry", "rehearsal-attendee-add", "r1", "ada") == 0
    assert run("puppetry", "rehearsal-attendee-add", "r1", "mia") == 0
    assert run("puppetry", "rehearsal-complete", "r1") == 0
    assert (
        run(
            "puppetry",
            "maintenance-add",
            "m1",
            "ghost",
            "cleaning",
            "2026-03-05",
            "--cost",
            "25.00",
        )
        == 0
    )
    assert run("puppetry", "maintenance-start", "m1", "2026-03-05") == 0
    assert run("puppetry", "maintenance-complete", "m1", "2026-03-05", "--cost", "27.50") == 0
    assert run("puppetry", "damage-add", "d1", "ghost", "Ada", "minor", "Paint scuffed") == 0
    assert run("puppetry", "damage-repair", "d1", "2026-03-06") == 0
    assert (
        run(
            "puppetry",
            "transport-add",
            "t1",
            "ghost",
            "Workshop",
            "Annex",
            "2026-03-04T09:00",
            "2026-03-04T11:00",
        )
        == 0
    )
    assert run("puppetry", "transport-depart", "t1") == 0
    assert run("puppetry", "transport-arrive", "t1", "damaged") == 0
    capsys.readouterr()
    assert run("--json", "puppetry", "puppet-show", "ghost") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["status"] == "in_repair"  # arrival damage cascade
    assert payload["value_cents"] == 125_050
    assert payload["maintenance_cost_cents"] == 2_750
    assert payload["open_damage_count"] == 1
    for argv in (
        ("puppetry", "puppets"),
        ("puppetry", "operators", "--puppet", "ghost"),
        ("puppetry", "controls", "--puppet", "ghost"),
        ("puppetry", "assignments"),
        ("puppetry", "maintenance"),
        ("puppetry", "rehearsals"),
        ("puppetry", "damage"),
        ("puppetry", "transports"),
        ("puppetry", "inspection-report", "2026-03-02"),
    ):
        assert run(*argv) == 0, argv
    # Inspection long overdue and damage open: reports answer 1.
    assert run("puppetry", "inspection-report", "2026-09-01") == 1
    assert run("puppetry", "digest", "2026-09-01") == 1
    # Confirmed assignment at risk (puppet in repair): digest answers 1.
    assert run("puppetry", "digest", "2026-03-02") == 1
    assert run("puppetry", "control-status", "ghost", "jaw trigger", "worn") == 0
    assert run("puppetry", "assignment-performed", "a1") == 0
    assert run("puppetry", "puppet-repair", "ghost") == 1  # already in repair
    assert run("puppetry", "puppet-retire", "ghost") == 0
    assert run("puppetry", "puppet-show", "nope") == 1
    assert run("puppetry", "puppet-add", "x", "X", "rod", "--operators-required", "99") == 2


def test_cli_cancel_paths(run: Callable[..., int], capsys: pytest.CaptureFixture[str]) -> None:
    assert run("venue", "add", "grand", "Grand Theatre") == 0
    assert run("stage", "add", "GRAND", "main", "Main Stage") == 0
    assert run("production", "add", "hamlet", "Hamlet", "--runtime-minutes", "120") == 0
    assert run("production", "status", "HAMLET", "approved") == 0
    assert run("person", "add", "ada", "Ada Lead", "ada@example.com") == 0
    assert run("performance", "add", "HAMLET", "GRAND", "MAIN", "2026-03-02T19:30") == 0
    assert (
        run(
            "puppetry",
            "puppet-add",
            "ghost",
            "The Ghost",
            "rod",
            "--last-inspected-on",
            "2026-02-01",
        )
        == 0
    )
    assert (
        run(
            "puppetry",
            "operator-add",
            "ghost",
            "ada",
            "lead",
            "--trained-on",
            "2026-01-10",
            "--certified",
        )
        == 0
    )
    assert run("puppetry", "puppet-ready", "ghost", "2026-03-01") == 0
    assert run("puppetry", "assignment-add", "a1", "ghost", "1", "--lead", "ada") == 0
    assert run("puppetry", "assignment-cancel", "a1") == 0
    assert (
        run(
            "puppetry",
            "rehearsal-add",
            "r1",
            "ghost",
            "2026-03-01T10:00",
            "2026-03-01T11:00",
            "Studio A",
        )
        == 0
    )
    assert run("puppetry", "rehearsal-cancel", "r1", "cast ill") == 0
    assert run("puppetry", "maintenance-add", "m1", "ghost", "repaint", "2026-03-05") == 0
    assert run("puppetry", "maintenance-cancel", "m1") == 0
    assert (
        run(
            "puppetry",
            "transport-add",
            "t1",
            "ghost",
            "Workshop",
            "Annex",
            "2026-03-04T09:00",
            "2026-03-04T11:00",
        )
        == 0
    )
    assert run("puppetry", "transport-cancel", "t1") == 0
    assert (
        run(
            "puppetry",
            "damage-add",
            "d1",
            "ghost",
            "Ada",
            "critical",
            "Frame burnt",
        )
        == 0
    )
    assert run("puppetry", "damage-write-off", "d1", "2026-03-04") == 0
    capsys.readouterr()
    assert run("--json", "puppetry", "puppets") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload[0]["status"] == "retired"
