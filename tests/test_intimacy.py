"""Intimacy coordination: consent, boundaries, riders, garments, gates."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable

import pytest

from cuelight import boxoffice, intimacy, people, portability, productions, venues
from cuelight.db import MIGRATIONS, SCHEMA_VERSION, connect, current_version
from cuelight.errors import ConflictError, NotFoundError, StateError, ValidationError
from tests.conftest import ACTOR

AS_OF = "2026-02-01"


def house(conn: sqlite3.Connection) -> int:
    """Production, people and one performance; returns performance id."""
    venues.add_venue(conn, ACTOR, code="grand", name="Grand Theatre")
    venues.add_stage(conn, ACTOR, venue_code="GRAND", code="main", name="Main Stage")
    productions.add_production(conn, ACTOR, code="hamlet", title="Hamlet", runtime_minutes=120)
    productions.add_production(conn, ACTOR, code="othello", title="Othello")
    productions.set_production_status(conn, ACTOR, "HAMLET", "approved")
    productions.set_production_status(conn, ACTOR, "OTHELLO", "approved")
    for code, name in (
        ("ada", "Ada Actor"),
        ("ben", "Ben Actor"),
        ("ivy", "Ivy Intimacy"),
        ("mia", "Mia Director"),
        ("sam", "Sam Swing"),
        ("pat", "Pat Public"),
    ):
        people.add_person(
            conn,
            ACTOR,
            code=code,
            name=name,
            email=f"{code}@example.com",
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


def scene(conn: sqlite3.Connection, code: str = "kiss1", **overrides: object) -> dict:
    values: dict[str, object] = {
        "code": code,
        "production_code": "HAMLET",
        "title": "The battlements kiss",
        "kind": "kiss",
        "act_scene": "1.4",
        "coordinator_code": "IVY",
    }
    values.update(overrides)
    return intimacy.add_scene(conn, ACTOR, **values)  # type: ignore[arg-type]


def participant(
    conn: sqlite3.Connection, scene_code: str = "KISS1", person: str = "ADA", **kw: object
) -> dict:
    return intimacy.add_participant(conn, ACTOR, scene_code, person, **kw)  # type: ignore[arg-type]


def consent(conn: sqlite3.Connection, person: str, scene_code: str = "KISS1") -> dict:
    return intimacy.record_consent(conn, ACTOR, scene_code, person, on="2026-01-10")


def step(
    conn: sqlite3.Connection,
    sequence: int = 1,
    scene_code: str = "KISS1",
    **overrides: object,
) -> dict:
    values: dict[str, object] = {
        "sequence": sequence,
        "description": f"Beat {sequence}",
        "contact_category": "kissing",
        "duration_seconds": 30,
    }
    values.update(overrides)
    return intimacy.add_step(conn, ACTOR, scene_code, **values)  # type: ignore[arg-type]


def choreographed(conn: sqlite3.Connection, code: str = "kiss1", **scene_kw: object) -> dict:
    """Scene with two consented participants and two steps, choreographed."""
    scene(conn, code, **scene_kw)
    upper = code.upper()
    participant(conn, upper, "ADA", role_name="Hamlet", understudy_code="SAM")
    participant(conn, upper, "BEN", role_name="Horatio")
    consent(conn, "ADA", upper)
    consent(conn, "BEN", upper)
    step(conn, 1, upper)
    step(conn, 2, upper, contact_category="touch_face", duration_seconds=45)
    intimacy.assess_scene(conn, ACTOR, upper)
    return intimacy.choreograph_scene(conn, ACTOR, upper)


def approved(conn: sqlite3.Connection, code: str = "kiss1", **scene_kw: object) -> dict:
    choreographed(conn, code, **scene_kw)
    return intimacy.approve_scene(conn, ACTOR, code.upper(), as_of=AS_OF)


# ------------------------------------------------------------------- scenes


def test_scene_lifecycle_no_skipping(conn: sqlite3.Connection) -> None:
    house(conn)
    made = scene(conn)
    assert made["status"] == "draft"
    assert made["closed_rehearsal"] is True
    assert made["coordinator_code"] == "IVY"
    with pytest.raises(ConflictError) as exc:
        scene(conn)
    assert exc.value.code == "intimacy_scene_exists"
    with pytest.raises(StateError) as exc:
        intimacy.choreograph_scene(conn, ACTOR, "KISS1")
    assert exc.value.code == "bad_intimacy_transition"
    with pytest.raises(StateError):
        intimacy.approve_scene(conn, ACTOR, "KISS1", as_of=AS_OF)
    # Assess needs a participant first.
    with pytest.raises(StateError) as exc:
        intimacy.assess_scene(conn, ACTOR, "KISS1")
    assert exc.value.code == "intimacy_no_participants"
    participant(conn)
    assert intimacy.assess_scene(conn, ACTOR, "KISS1")["status"] == "assessed"
    with pytest.raises(StateError):
        intimacy.assess_scene(conn, ACTOR, "KISS1")
    # Choreograph needs contiguous steps.
    with pytest.raises(StateError) as exc:
        intimacy.choreograph_scene(conn, ACTOR, "KISS1")
    assert exc.value.code == "intimacy_steps_incomplete"
    step(conn, 2)
    with pytest.raises(StateError):
        intimacy.choreograph_scene(conn, ACTOR, "KISS1")
    step(conn, 1)
    assert intimacy.choreograph_scene(conn, ACTOR, "KISS1")["status"] == "choreographed"
    # Approval gate: BEN is not a participant, ADA consent still pending.
    with pytest.raises(StateError) as exc:
        intimacy.approve_scene(conn, ACTOR, "KISS1", as_of=AS_OF)
    assert exc.value.code == "intimacy_not_ready"
    assert "ADA consent is pending" in exc.value.message
    consent(conn, "ADA")
    done = intimacy.approve_scene(conn, ACTOR, "KISS1", as_of=AS_OF)
    assert done["status"] == "approved"
    assert done["approved_by"] == ACTOR
    assert done["total_seconds"] == 60
    with pytest.raises(StateError):
        intimacy.approve_scene(conn, ACTOR, "KISS1", as_of=AS_OF)
    assert intimacy.retire_scene(conn, ACTOR, "KISS1")["status"] == "retired"
    with pytest.raises(StateError) as exc:
        intimacy.retire_scene(conn, ACTOR, "KISS1")
    assert exc.value.code == "no_change"
    with pytest.raises(NotFoundError) as exc:
        intimacy.get_scene(conn, "NOPE")
    assert exc.value.code == "intimacy_scene_not_found"


def test_scene_validation_and_filters(conn: sqlite3.Connection) -> None:
    house(conn)
    with pytest.raises(ValidationError):
        scene(conn, kind="hug")
    with pytest.raises(ValidationError):
        scene(conn, nudity_level="some")
    with pytest.raises(NotFoundError):
        scene(conn, production_code="NOPE")
    people.set_person_status(conn, ACTOR, "PAT", "inactive")
    with pytest.raises(StateError) as exc:
        scene(conn, coordinator_code="PAT")
    assert exc.value.code == "person_inactive"
    scene(conn)
    scene(conn, "hug1", title="Reunion embrace", kind="embrace", coordinator_code=None)
    assert [s["code"] for s in intimacy.list_scenes(conn, production_code="HAMLET")] == [
        "HUG1",
        "KISS1",
    ]
    assert [s["code"] for s in intimacy.list_scenes(conn, kind="embrace")] == ["HUG1"]
    assert [s["code"] for s in intimacy.list_scenes(conn, coordinator_code="IVY")] == ["KISS1"]
    assert intimacy.list_scenes(conn, status="approved") == []
    with pytest.raises(ValidationError):
        intimacy.list_scenes(conn, status="live")
    # No coordinator: assessment refused until one is assigned.
    participant(conn, "HUG1", "ADA")
    with pytest.raises(StateError) as exc:
        intimacy.assess_scene(conn, ACTOR, "HUG1")
    assert exc.value.code == "intimacy_no_coordinator"
    intimacy.set_coordinator(conn, ACTOR, "HUG1", "IVY")
    assert intimacy.assess_scene(conn, ACTOR, "HUG1")["status"] == "assessed"
    with pytest.raises(StateError) as exc:
        intimacy.set_coordinator(conn, ACTOR, "HUG1", "IVY")
    assert exc.value.code == "no_change"


def test_approved_scene_is_frozen(conn: sqlite3.Connection) -> None:
    house(conn)
    approved(conn)
    with pytest.raises(StateError) as exc:
        participant(conn, "KISS1", "MIA")
    assert exc.value.code == "intimacy_scene_frozen"
    with pytest.raises(StateError):
        step(conn, 3)
    with pytest.raises(StateError):
        intimacy.set_coordinator(conn, ACTOR, "KISS1", "MIA")
    # Check-ins and incidents still land on an approved scene.
    intimacy.add_checkin(
        conn,
        ACTOR,
        code="c1",
        scene_code="KISS1",
        person_code="ADA",
        kind="pre_show",
        status="ok",
        checked_at="2026-03-02T18:00",
    )
    intimacy.add_incident(
        conn,
        ACTOR,
        code="i1",
        scene_code="KISS1",
        reported_by="Mia Director",
        severity="low",
        description="Cue light late",
    )
    assert intimacy.get_scene(conn, "KISS1")["status"] == "approved"


def test_retire_from_each_state(conn: sqlite3.Connection) -> None:
    house(conn)
    scene(conn, "d1")
    assert intimacy.retire_scene(conn, ACTOR, "D1")["status"] == "retired"
    choreographed(conn, "c1")
    assert intimacy.retire_scene(conn, ACTOR, "C1")["status"] == "retired"
    with pytest.raises(StateError) as exc:
        participant(conn, "C1", "MIA")
    assert exc.value.code == "intimacy_scene_retired"
    with pytest.raises(StateError):
        intimacy.add_checkin(
            conn,
            ACTOR,
            code="cx",
            scene_code="C1",
            person_code="ADA",
            kind="pre_show",
            status="ok",
            checked_at="2026-03-02T18:00",
        )


# -------------------------------------------------------------- participants


def test_coordinator_never_participant_either_direction(conn: sqlite3.Connection) -> None:
    house(conn)
    scene(conn)
    with pytest.raises(StateError) as exc:
        participant(conn, "KISS1", "IVY")
    assert exc.value.code == "intimacy_coordinator_is_participant"
    participant(conn, "KISS1", "ADA")
    scene(conn, "hug1", coordinator_code=None)
    participant(conn, "HUG1", "BEN")
    with pytest.raises(StateError) as exc:
        intimacy.set_coordinator(conn, ACTOR, "HUG1", "BEN")
    assert exc.value.code == "intimacy_coordinator_is_participant"


def test_participant_rules(conn: sqlite3.Connection) -> None:
    house(conn)
    scene(conn)
    made = participant(conn, role_name="Hamlet", understudy_code="SAM", consent_valid_days=90)
    assert made["consent_status"] == "pending"
    assert made["understudy_code"] == "SAM"
    with pytest.raises(ConflictError) as exc:
        participant(conn)
    assert exc.value.code == "intimacy_participant_exists"
    with pytest.raises(ValidationError) as exc:
        participant(conn, "KISS1", "BEN", understudy_code="BEN")
    assert exc.value.code == "intimacy_understudy_is_participant"
    with pytest.raises(StateError) as exc:
        participant(conn, "KISS1", "BEN", understudy_code="IVY")
    assert exc.value.code == "intimacy_understudy_is_coordinator"
    with pytest.raises(ValidationError):
        participant(conn, "KISS1", "BEN", consent_valid_days=0)
    with pytest.raises(ValidationError):
        participant(conn, "KISS1", "BEN", consent_valid_days=731)
    people.set_person_status(conn, ACTOR, "PAT", "inactive")
    with pytest.raises(StateError) as exc:
        participant(conn, "KISS1", "PAT")
    assert exc.value.code == "person_inactive"
    with pytest.raises(NotFoundError) as exc:
        intimacy.record_consent(conn, ACTOR, "KISS1", "BEN", on="2026-01-10")
    assert exc.value.code == "intimacy_participant_not_found"
    rows = intimacy.list_participants(conn, "KISS1", as_of=AS_OF)
    assert [r["person_code"] for r in rows] == ["ADA"]
    assert rows[0]["effective_consent"] == "pending"


def test_consent_transitions_and_expiry(conn: sqlite3.Connection) -> None:
    house(conn)
    scene(conn)
    participant(conn, consent_valid_days=30)
    participant(conn, "KISS1", "BEN")
    with pytest.raises(StateError) as exc:
        intimacy.withdraw_consent(conn, ACTOR, "KISS1", "ADA")
    assert exc.value.code == "bad_consent_transition"
    given = consent(conn, "ADA")
    assert given["consent_status"] == "consented"
    assert given["consent_expires_on"] == "2026-02-09"
    with pytest.raises(StateError) as exc:
        consent(conn, "ADA")
    assert exc.value.code == "no_change"
    with pytest.raises(StateError):
        intimacy.decline_consent(conn, ACTOR, "KISS1", "ADA")
    # Valid through the expiry date, expired the day after.
    rows = intimacy.list_participants(conn, "KISS1", as_of="2026-02-09")
    assert rows[0]["effective_consent"] == "consented"
    rows = intimacy.list_participants(conn, "KISS1", as_of="2026-02-10")
    assert rows[0]["effective_consent"] == "expired"
    # Expired consent can be renewed with a fresh validity window.
    renewed = intimacy.record_consent(conn, ACTOR, "KISS1", "ADA", on="2026-02-15", valid_days=60)
    assert renewed["consent_expires_on"] == "2026-04-16"
    # Decline from pending, then consent after all.
    assert intimacy.decline_consent(conn, ACTOR, "KISS1", "BEN")["consent_status"] == "declined"
    with pytest.raises(StateError):
        intimacy.decline_consent(conn, ACTOR, "KISS1", "BEN")
    assert consent(conn, "BEN")["consent_status"] == "consented"
    # Withdraw, then re-consent.
    assert intimacy.withdraw_consent(conn, ACTOR, "KISS1", "BEN")["consent_status"] == "withdrawn"
    assert consent(conn, "BEN")["consent_status"] == "consented"


def test_withdrawal_drops_approval(conn: sqlite3.Connection) -> None:
    house(conn)
    approved(conn)
    intimacy.withdraw_consent(conn, ACTOR, "KISS1", "ADA")
    scene_now = intimacy.get_scene(conn, "KISS1")
    assert scene_now["status"] == "choreographed"
    assert scene_now["approved_by"] == ""
    gate = intimacy.readiness(conn, "KISS1", as_of=AS_OF)
    assert gate["ready"] is False
    assert any("ADA consent is withdrawn" in b for b in gate["blockers"])
    # Re-consent and re-approve.
    consent(conn, "ADA")
    assert intimacy.approve_scene(conn, ACTOR, "KISS1", as_of=AS_OF)["status"] == "approved"


def test_expired_consent_blocks_approval(conn: sqlite3.Connection) -> None:
    house(conn)
    choreographed(conn)
    # Consent given 2022-01-10 for 180 days expires 2022-07-09.
    assert intimacy.readiness(conn, "KISS1", as_of="2026-07-09")["ready"] is True
    gate = intimacy.readiness(conn, "KISS1", as_of="2026-07-10")
    assert gate["ready"] is False
    assert any("consent is expired" in b for b in gate["blockers"])
    with pytest.raises(StateError) as exc:
        intimacy.approve_scene(conn, ACTOR, "KISS1", as_of="2026-07-10")
    assert exc.value.code == "intimacy_not_ready"


# --------------------------------------------------------------- boundaries


def boundary(
    conn: sqlite3.Connection,
    code: str = "b1",
    person: str = "ADA",
    category: str = "kissing",
    level: str = "not_allowed",
    declared_on: str = "2026-01-05",
    production: str = "HAMLET",
) -> dict:
    return intimacy.declare_boundary(
        conn,
        ACTOR,
        code=code,
        person_code=person,
        production_code=production,
        category=category,
        level=level,
        declared_on=declared_on,
    )


def test_boundary_latest_declaration_governs(conn: sqlite3.Connection) -> None:
    house(conn)
    boundary(conn, "b1", level="not_allowed", declared_on="2026-01-05")
    boundary(conn, "b2", level="ask_first", declared_on="2026-01-20")
    # An older declaration recorded later does not govern.
    boundary(conn, "b3", level="allowed", declared_on="2026-01-01")
    current = intimacy.current_boundary(conn, "ADA", "HAMLET", "kissing")
    assert current is not None and current["code"] == "B2"
    assert current["level"] == "ask_first"
    # Same-day declarations: the later row wins.
    boundary(conn, "b4", level="allowed", declared_on="2026-01-20")
    current = intimacy.current_boundary(conn, "ADA", "HAMLET", "kissing")
    assert current is not None and current["code"] == "B4"
    assert intimacy.current_boundary(conn, "ADA", "HAMLET", "nudity") is None
    assert intimacy.current_boundary(conn, "ADA", "OTHELLO", "kissing") is None
    rows = intimacy.list_boundaries(conn, person_code="ADA")
    assert [r["code"] for r in rows] == ["B3", "B1", "B2", "B4"]
    assert [r["governing"] for r in rows] == [False, False, False, True]
    current_rows = intimacy.list_boundaries(conn, person_code="ADA", current_only=True)
    assert [r["code"] for r in current_rows] == ["B4"]
    with pytest.raises(ConflictError) as exc:
        boundary(conn, "b1")
    assert exc.value.code == "intimacy_boundary_exists"
    with pytest.raises(ValidationError):
        boundary(conn, "b9", category="hugging")
    with pytest.raises(ValidationError):
        boundary(conn, "b9", level="maybe")


def test_step_refused_across_hard_boundary(conn: sqlite3.Connection) -> None:
    house(conn)
    scene(conn)
    participant(conn)
    participant(conn, "KISS1", "BEN")
    boundary(conn, "b1", person="BEN", category="touch_torso", level="not_allowed")
    with pytest.raises(StateError) as exc:
        step(conn, 1, contact_category="touch_torso")
    assert exc.value.code == "intimacy_boundary_not_allowed"
    assert "BEN" in exc.value.message
    # A boundary for another production does not bite here.
    boundary(conn, "b2", person="ADA", category="kissing", production="OTHELLO")
    assert step(conn, 1)["sequence"] == 1
    # ask_first steps are allowed but flagged in readiness warnings.
    boundary(conn, "b3", person="ADA", category="touch_face", level="ask_first")
    step(conn, 2, contact_category="touch_face")
    gate = intimacy.readiness(conn, "KISS1", as_of=AS_OF)
    assert any("ask_first" in w for w in gate["warnings"])
    assert not any("not_allowed" in b for b in gate["blockers"])


def test_boundary_tightened_after_steps_blocks_approval(conn: sqlite3.Connection) -> None:
    house(conn)
    choreographed(conn)
    assert intimacy.readiness(conn, "KISS1", as_of=AS_OF)["ready"] is True
    boundary(
        conn, "b1", person="ADA", category="kissing", level="not_allowed", declared_on="2026-01-25"
    )
    gate = intimacy.readiness(conn, "KISS1", as_of=AS_OF)
    assert gate["ready"] is False
    assert any("not_allowed boundary on kissing" in b for b in gate["blockers"])
    with pytest.raises(StateError) as exc:
        intimacy.approve_scene(conn, ACTOR, "KISS1", as_of=AS_OF)
    assert exc.value.code == "intimacy_not_ready"
    boundary(
        conn, "b2", person="ADA", category="kissing", level="allowed", declared_on="2026-01-28"
    )
    assert intimacy.readiness(conn, "KISS1", as_of=AS_OF)["ready"] is True


def test_step_rules(conn: sqlite3.Connection) -> None:
    house(conn)
    scene(conn)
    made = step(conn, 1, duration_seconds=90, consent_checkpoint=True)
    assert made["consent_checkpoint"] is True
    with pytest.raises(ConflictError) as exc:
        step(conn, 1)
    assert exc.value.code == "intimacy_step_exists"
    with pytest.raises(ValidationError):
        step(conn, 0)
    with pytest.raises(ValidationError):
        step(conn, 2, duration_seconds=0)
    with pytest.raises(ValidationError):
        step(conn, 2, duration_seconds=3601)
    with pytest.raises(ValidationError):
        step(conn, 2, contact_category="hugging")
    step(conn, 3, duration_seconds=15)
    rows = intimacy.list_steps(conn, "KISS1")
    assert [r["sequence"] for r in rows] == [1, 3]
    assert intimacy.get_scene(conn, "KISS1")["total_seconds"] == 105


def test_checkpoint_required_for_simulated_sex_and_nudity(conn: sqlite3.Connection) -> None:
    house(conn)
    choreographed(conn, "sex1", kind="simulated_sex", title="Bedroom scene")
    gate = intimacy.readiness(conn, "SEX1", as_of=AS_OF)
    assert any("consent-checkpoint" in b for b in gate["blockers"])
    step(conn, 3, "SEX1", contact_category="simulated_sex", consent_checkpoint=True)
    assert intimacy.readiness(conn, "SEX1", as_of=AS_OF)["ready"] is True
    # Nudity also needs riders (next test), so the checkpoint blocker
    # is checked in isolation here.
    choreographed(conn, "nude1", kind="nudity", nudity_level="partial", title="Bathing")
    gate = intimacy.readiness(conn, "NUDE1", as_of=AS_OF)
    assert any("consent-checkpoint" in b for b in gate["blockers"])
    step(conn, 3, "NUDE1", contact_category="nudity", consent_checkpoint=True)
    gate = intimacy.readiness(conn, "NUDE1", as_of=AS_OF)
    assert not any("consent-checkpoint" in b for b in gate["blockers"])


# ------------------------------------------------------------------- riders


def rider(
    conn: sqlite3.Connection, code: str = "r1", person: str = "ADA", version: int = 1
) -> dict:
    return intimacy.add_rider(
        conn,
        ACTOR,
        code=code,
        production_code="HAMLET",
        person_code=person,
        version=version,
        terms="Closed set, robe between takes.",
    )


def test_rider_versions_and_supersede(conn: sqlite3.Connection) -> None:
    house(conn)
    made = rider(conn)
    assert made["status"] == "draft"
    with pytest.raises(ConflictError) as exc:
        rider(conn, "r2", version=1)
    assert exc.value.code == "intimacy_rider_version_exists"
    with pytest.raises(ConflictError) as exc:
        rider(conn, "r1", person="BEN", version=1)
    assert exc.value.code == "intimacy_rider_exists"
    with pytest.raises(ValidationError):
        rider(conn, "r9", version=0)
    signed = intimacy.sign_rider(conn, ACTOR, "R1", signed_on="2026-01-12")
    assert signed["status"] == "signed"
    assert signed["signed_on"] == "2026-01-12"
    with pytest.raises(StateError):
        intimacy.sign_rider(conn, ACTOR, "R1", signed_on="2026-01-13")
    rider(conn, "r2", version=2)
    intimacy.sign_rider(conn, ACTOR, "R2", signed_on="2026-02-01")
    assert intimacy.get_rider(conn, "R1")["status"] == "superseded"
    assert intimacy.get_rider(conn, "R2")["status"] == "signed"
    with pytest.raises(StateError):
        intimacy.sign_rider(conn, ACTOR, "R1", signed_on="2026-02-02")
    # Another person's rider is untouched by the supersede.
    rider(conn, "r3", person="BEN", version=1)
    intimacy.sign_rider(conn, ACTOR, "R3", signed_on="2026-01-12")
    rows = intimacy.list_riders(conn, production_code="HAMLET", status="signed")
    assert [r["code"] for r in rows] == ["R2", "R3"]
    with pytest.raises(NotFoundError) as exc:
        intimacy.get_rider(conn, "NOPE")
    assert exc.value.code == "intimacy_rider_not_found"


def test_signed_rider_required_for_nudity_approval(conn: sqlite3.Connection) -> None:
    house(conn)
    choreographed(conn, "nude1", kind="nudity", nudity_level="full", title="Bathing")
    step(conn, 3, "NUDE1", contact_category="nudity", consent_checkpoint=True)
    gate = intimacy.readiness(conn, "NUDE1", as_of=AS_OF)
    assert gate["ready"] is False
    assert sum("no signed rider" in b for b in gate["blockers"]) == 2
    rider(conn, "r1", person="ADA")
    intimacy.sign_rider(conn, ACTOR, "R1", signed_on="2026-01-12")
    gate = intimacy.readiness(conn, "NUDE1", as_of=AS_OF)
    assert [b for b in gate["blockers"] if "rider" in b] == ["BEN has no signed rider for HAMLET"]
    # A draft rider does not satisfy the gate.
    rider(conn, "r2", person="BEN")
    assert intimacy.readiness(conn, "NUDE1", as_of=AS_OF)["ready"] is False
    intimacy.sign_rider(conn, ACTOR, "R2", signed_on="2026-01-12")
    gate = intimacy.readiness(conn, "NUDE1", as_of=AS_OF)
    assert gate["ready"] is True
    assert gate["participants"][0]["signed_rider_code"] == "R1"
    assert intimacy.approve_scene(conn, ACTOR, "NUDE1", as_of=AS_OF)["status"] == "approved"


# --------------------------------------------------------------- rehearsals


def rehearsal(
    conn: sqlite3.Connection,
    code: str = "rh1",
    scene_code: str = "KISS1",
    starts: str = "2026-02-10T10:00",
    ends: str = "2026-02-10T11:00",
    room: str = "Studio A",
    **kw: object,
) -> dict:
    return intimacy.add_rehearsal(
        conn,
        ACTOR,
        code=code,
        scene_code=scene_code,
        starts_at=starts,
        ends_at=ends,
        room=room,
        **kw,  # type: ignore[arg-type]
    )


def test_rehearsal_needs_assessed_scene_and_sane_window(conn: sqlite3.Connection) -> None:
    house(conn)
    scene(conn)
    with pytest.raises(StateError) as exc:
        rehearsal(conn)
    assert exc.value.code == "intimacy_scene_not_assessed"
    participant(conn)
    intimacy.assess_scene(conn, ACTOR, "KISS1")
    with pytest.raises(ValidationError) as exc:
        rehearsal(conn, ends="2026-02-10T10:00")
    assert exc.value.code == "bad_datetime_range"
    made = rehearsal(conn)
    assert made["status"] == "scheduled"
    assert made["closed"] is True  # inherits the scene default
    assert made["attendee_count"] == 0
    with pytest.raises(ConflictError) as exc:
        rehearsal(conn, starts="2026-02-11T10:00", ends="2026-02-11T11:00")
    assert exc.value.code == "intimacy_rehearsal_exists"
    with pytest.raises(NotFoundError) as exc:
        intimacy.get_rehearsal(conn, "NOPE")
    assert exc.value.code == "intimacy_rehearsal_not_found"


def test_room_and_coordinator_double_booking(conn: sqlite3.Connection) -> None:
    house(conn)
    choreographed(conn)
    rehearsal(conn, "rh1")
    # Same room, overlapping (case-insensitive room match).
    with pytest.raises(ConflictError) as exc:
        rehearsal(conn, "rh2", starts="2026-02-10T10:30", ends="2026-02-10T11:30", room="studio a")
    assert exc.value.code == "intimacy_room_double_booked"
    # Same coordinator, different room, overlapping.
    with pytest.raises(ConflictError) as exc:
        rehearsal(conn, "rh2", starts="2026-02-10T10:30", ends="2026-02-10T11:30", room="Studio B")
    assert exc.value.code == "intimacy_coordinator_double_booked"
    # Back-to-back in the same room is fine.
    rehearsal(conn, "rh2", starts="2026-02-10T11:00", ends="2026-02-10T12:00")
    # A cancelled rehearsal frees its room and coordinator.
    intimacy.cancel_rehearsal(conn, ACTOR, "RH1", reason="cast illness")
    rehearsal(conn, "rh3", starts="2026-02-10T10:00", ends="2026-02-10T11:00")
    rows = intimacy.list_rehearsals(conn, scene_code="KISS1", status="scheduled")
    assert [r["code"] for r in rows] == ["RH3", "RH2"]


def test_closed_rehearsal_attendee_rule(conn: sqlite3.Connection) -> None:
    house(conn)
    choreographed(conn)
    rehearsal(conn, "rh1")
    # Participants, understudy and coordinator may attend as-is.
    for person in ("ADA", "BEN", "SAM", "IVY"):
        intimacy.add_rehearsal_attendee(conn, ACTOR, "RH1", person)
    # An outsider may not, unless explicitly essential.
    with pytest.raises(StateError) as exc:
        intimacy.add_rehearsal_attendee(conn, ACTOR, "RH1", "PAT")
    assert exc.value.code == "intimacy_closed_rehearsal_attendee"
    made = intimacy.add_rehearsal_attendee(conn, ACTOR, "RH1", "PAT", essential=True)
    assert made["attendee_count"] == 5
    with pytest.raises(ConflictError) as exc:
        intimacy.add_rehearsal_attendee(conn, ACTOR, "RH1", "ADA")
    assert exc.value.code == "intimacy_attendee_exists"
    # An open rehearsal takes anyone.
    rehearsal(conn, "rh2", starts="2026-02-10T12:00", ends="2026-02-10T13:00", closed=False)
    assert intimacy.get_rehearsal(conn, "RH2")["closed"] is False
    intimacy.add_rehearsal_attendee(conn, ACTOR, "RH2", "MIA")
    # Attendees cannot join completed/cancelled rehearsals.
    intimacy.complete_rehearsal(conn, ACTOR, "RH1")
    with pytest.raises(StateError):
        intimacy.add_rehearsal_attendee(conn, ACTOR, "RH1", "MIA", essential=True)
    intimacy.cancel_rehearsal(conn, ACTOR, "RH2", reason="room lost")
    with pytest.raises(StateError):
        intimacy.add_rehearsal_attendee(conn, ACTOR, "RH2", "PAT", essential=True)


def test_rehearsal_transitions(conn: sqlite3.Connection) -> None:
    house(conn)
    choreographed(conn)
    rehearsal(conn, "rh1")
    rehearsal(conn, "rh2", starts="2026-02-10T12:00", ends="2026-02-10T13:00")
    assert intimacy.complete_rehearsal(conn, ACTOR, "RH1")["status"] == "completed"
    with pytest.raises(StateError):
        intimacy.complete_rehearsal(conn, ACTOR, "RH1")
    with pytest.raises(StateError):
        intimacy.cancel_rehearsal(conn, ACTOR, "RH1", reason="too late")
    cancelled = intimacy.cancel_rehearsal(conn, ACTOR, "RH2", reason="cast illness")
    assert cancelled["cancel_reason"] == "cast illness"
    with pytest.raises(StateError):
        intimacy.complete_rehearsal(conn, ACTOR, "RH2")
    with pytest.raises(ValidationError):
        rehearsal(conn, "rh3", starts="2026-02-10T14:00", ends="2026-02-10T15:00")
        intimacy.cancel_rehearsal(conn, ACTOR, "RH3", reason="  ")


# ----------------------------------------------------------------- garments


def garment(conn: sqlite3.Connection, code: str = "mod1", **overrides: object) -> dict:
    values: dict[str, object] = {
        "code": code,
        "name": "Modesty pouch",
        "kind": "modesty_garment",
        "quantity": 10,
        "size": "M",
        "unit_cost_cents": 1250,
    }
    values.update(overrides)
    return intimacy.add_garment(conn, ACTOR, **values)  # type: ignore[arg-type]


def loan(
    conn: sqlite3.Connection,
    code: str = "l1",
    person: str = "ADA",
    quantity: int = 3,
    **kw: object,
) -> dict:
    values: dict[str, object] = {
        "code": code,
        "garment_code": "MOD1",
        "person_code": person,
        "quantity": quantity,
        "loaned_at": "2026-02-10T09:00",
    }
    values.update(kw)
    return intimacy.loan_garment(conn, ACTOR, **values)  # type: ignore[arg-type]


def test_garment_stock_arithmetic_and_laundry_cycle(conn: sqlite3.Connection) -> None:
    house(conn)
    made = garment(conn)
    assert made["available_quantity"] == 10
    assert made["stock_value_cents"] == 12_500
    with pytest.raises(ConflictError) as exc:
        garment(conn)
    assert exc.value.code == "intimacy_garment_exists"
    with pytest.raises(ValidationError):
        garment(conn, "x1", kind="hat")
    with pytest.raises(ValidationError):
        garment(conn, "x1", quantity=-1)
    with pytest.raises(ValidationError):
        garment(conn, "x1", unit_cost_cents=-5)
    first = loan(conn, "l1", quantity=3)
    assert first["laundry_status"] == "out"
    assert first["value_cents"] == 3_750
    stock = intimacy.get_garment(conn, "MOD1")
    assert stock["available_quantity"] == 7
    assert stock["out_quantity"] == 3
    assert stock["out_value_cents"] == 3_750
    assert stock["available_value_cents"] == 8_750
    # Over-loan refused, exactly-available allowed.
    with pytest.raises(StateError) as exc:
        loan(conn, "l2", person="BEN", quantity=8)
    assert exc.value.code == "intimacy_garment_unavailable"
    loan(conn, "l2", person="BEN", quantity=7)
    assert intimacy.get_garment(conn, "MOD1")["available_quantity"] == 0
    # Return goes to laundry: still unavailable until laundry is done.
    with pytest.raises(StateError):
        intimacy.laundry_done(conn, ACTOR, "L1")
    with pytest.raises(ValidationError) as exc:
        intimacy.return_garment(conn, ACTOR, "L1", returned_at="2026-02-10T08:00")
    assert exc.value.code == "bad_datetime_range"
    returned = intimacy.return_garment(conn, ACTOR, "L1", returned_at="2026-02-10T18:00")
    assert returned["laundry_status"] == "in_laundry"
    stock = intimacy.get_garment(conn, "MOD1")
    assert stock["available_quantity"] == 0
    assert stock["in_laundry_quantity"] == 3
    assert stock["in_laundry_value_cents"] == 3_750
    with pytest.raises(StateError):
        intimacy.return_garment(conn, ACTOR, "L1", returned_at="2026-02-10T19:00")
    assert intimacy.laundry_done(conn, ACTOR, "L1")["laundry_status"] == "clean"
    stock = intimacy.get_garment(conn, "MOD1")
    assert stock["available_quantity"] == 3
    assert stock["clean_quantity"] == 3
    with pytest.raises(StateError):
        intimacy.laundry_done(conn, ACTOR, "L1")


def test_garment_lost_reduces_stock_permanently(conn: sqlite3.Connection) -> None:
    house(conn)
    garment(conn, quantity=5, unit_cost_cents=2000)
    loan(conn, "l1", quantity=2)
    loan(conn, "l2", person="BEN", quantity=1)
    intimacy.return_garment(conn, ACTOR, "L2", returned_at="2026-02-10T18:00")
    lost = intimacy.mark_garment_lost(conn, ACTOR, "L1")
    assert lost["laundry_status"] == "lost"
    assert lost["value_cents"] == 4_000
    stock = intimacy.get_garment(conn, "MOD1")
    assert stock["quantity"] == 3
    assert stock["lost_quantity"] == 2
    assert stock["lost_value_cents"] == 4_000
    assert stock["stock_value_cents"] == 6_000
    assert stock["available_quantity"] == 2  # 3 - 1 in laundry
    # Lost from laundry also reduces quantity, availability unchanged.
    intimacy.mark_garment_lost(conn, ACTOR, "L2")
    stock = intimacy.get_garment(conn, "MOD1")
    assert stock["quantity"] == 2
    assert stock["available_quantity"] == 2
    assert stock["lost_quantity"] == 3
    with pytest.raises(StateError):
        intimacy.mark_garment_lost(conn, ACTOR, "L1")
    # Retire refused while stock is out, allowed when all home.
    loan(conn, "l3", quantity=1)
    with pytest.raises(StateError) as exc:
        intimacy.retire_garment(conn, ACTOR, "MOD1")
    assert exc.value.code == "intimacy_garment_in_use"
    intimacy.return_garment(conn, ACTOR, "L3", returned_at="2026-02-11T09:00")
    with pytest.raises(StateError):
        intimacy.retire_garment(conn, ACTOR, "MOD1")
    intimacy.laundry_done(conn, ACTOR, "L3")
    assert intimacy.retire_garment(conn, ACTOR, "MOD1")["status"] == "retired"
    with pytest.raises(StateError) as exc:
        loan(conn, "l4", quantity=1)
    assert exc.value.code == "intimacy_garment_retired"
    rows = intimacy.list_garment_loans(conn, garment_code="MOD1", laundry_status="lost")
    assert [r["code"] for r in rows] == ["L1", "L2"]


def test_scene_loan_only_to_consented_participant(conn: sqlite3.Connection) -> None:
    house(conn)
    garment(conn)
    scene(conn)
    participant(conn, "KISS1", "ADA")
    participant(conn, "KISS1", "BEN")
    # Pending consent: refused. Non-participant: refused.
    with pytest.raises(StateError) as exc:
        loan(conn, "l1", scene_code="KISS1")
    assert exc.value.code == "intimacy_loan_not_consented"
    with pytest.raises(NotFoundError) as exc:
        loan(conn, "l1", person="MIA", scene_code="KISS1")
    assert exc.value.code == "intimacy_participant_not_found"
    consent(conn, "ADA")
    made = loan(conn, "l1", scene_code="KISS1")
    assert made["scene_code"] == "KISS1"
    # Consent expired by the loan date (given 2022-01-10, 180 days).
    with pytest.raises(StateError) as exc:
        loan(conn, "l2", scene_code="KISS1", loaned_at="2026-08-01T09:00")
    assert exc.value.code == "intimacy_loan_not_consented"
    # Without a scene, any active person may borrow.
    assert loan(conn, "l3", person="PAT")["scene_code"] is None
    with pytest.raises(ConflictError) as exc:
        loan(conn, "l3", person="PAT")
    assert exc.value.code == "intimacy_loan_exists"
    with pytest.raises(NotFoundError) as exc:
        intimacy.get_garment_loan(conn, "NOPE")
    assert exc.value.code == "intimacy_loan_not_found"


# ----------------------------------------------------------------- check-ins


def checkin(
    conn: sqlite3.Connection,
    code: str = "c1",
    person: str = "ADA",
    status: str = "ok",
    at: str = "2026-03-02T18:00",
    **kw: object,
) -> dict:
    values: dict[str, object] = {
        "code": code,
        "scene_code": "KISS1",
        "person_code": person,
        "kind": "pre_show",
        "status": status,
        "checked_at": at,
    }
    values.update(kw)
    return intimacy.add_checkin(conn, ACTOR, **values)  # type: ignore[arg-type]


def test_checkin_participant_and_performance_rules(conn: sqlite3.Connection) -> None:
    house(conn)
    performance_id = house_performance(conn)
    choreographed(conn)
    with pytest.raises(NotFoundError) as exc:
        checkin(conn, person="MIA")
    assert exc.value.code == "intimacy_participant_not_found"
    with pytest.raises(ValidationError):
        checkin(conn, kind="interval")
    with pytest.raises(ValidationError):
        checkin(conn, status="fine")
    made = checkin(conn, performance_id=performance_id)
    assert made["performance_id"] == performance_id
    with pytest.raises(ConflictError) as exc:
        checkin(conn)
    assert exc.value.code == "intimacy_checkin_exists"
    other = boxoffice.add_performance(
        conn,
        ACTOR,
        production_code="OTHELLO",
        venue_code="GRAND",
        stage_code="MAIN",
        starts_at="2026-03-03T19:30",
    )
    with pytest.raises(StateError) as exc:
        checkin(conn, "c2", performance_id=int(other["id"]))
    assert exc.value.code == "intimacy_performance_mismatch"
    with pytest.raises(NotFoundError):
        checkin(conn, "c2", performance_id=99999)
    rows = intimacy.list_checkins(conn, scene_code="KISS1", status="ok")
    assert [r["code"] for r in rows] == ["C1"]


def house_performance(conn: sqlite3.Connection) -> int:
    row = conn.execute("SELECT id FROM performances ORDER BY id LIMIT 1").fetchone()
    return int(row["id"])


def test_concern_checkin_blocks_until_later_ok(conn: sqlite3.Connection) -> None:
    house(conn)
    choreographed(conn)
    checkin(conn, "c1", status="concern", at="2026-02-01T10:00")
    gate = intimacy.readiness(conn, "KISS1", as_of=AS_OF)
    assert gate["ready"] is False
    assert any("latest check-in is a concern" in b for b in gate["blockers"])
    # An ok for the other participant does not clear ADA's concern.
    checkin(conn, "c2", person="BEN", status="ok", at="2026-02-01T11:00")
    assert intimacy.readiness(conn, "KISS1", as_of=AS_OF)["ready"] is False
    checkin(conn, "c3", status="ok", kind="post_show", at="2026-02-01T12:00")
    assert intimacy.readiness(conn, "KISS1", as_of=AS_OF)["ready"] is True


def test_withdrawn_checkin_withdraws_consent_and_drops_approval(
    conn: sqlite3.Connection,
) -> None:
    house(conn)
    approved(conn)
    checkin(conn, "c1", status="withdrawn", at="2026-03-02T18:30")
    scene_now = intimacy.get_scene(conn, "KISS1")
    assert scene_now["status"] == "choreographed"
    assert scene_now["approved_by"] == ""
    rows = intimacy.list_participants(conn, "KISS1", as_of=AS_OF)
    assert {r["person_code"]: r["consent_status"] for r in rows}["ADA"] == "withdrawn"


# ----------------------------------------------------------------- incidents


def incident(
    conn: sqlite3.Connection,
    code: str = "i1",
    severity: str = "medium",
    reported_by: str = "Mia Director",
    scene_code: str = "KISS1",
) -> dict:
    return intimacy.add_incident(
        conn,
        ACTOR,
        code=code,
        scene_code=scene_code,
        reported_by=reported_by,
        severity=severity,
        description="Boundary crossed in rehearsal",
    )


def test_incident_lifecycle_and_separation_of_duties(conn: sqlite3.Connection) -> None:
    house(conn)
    choreographed(conn)
    made = incident(conn)
    assert made["status"] == "open"
    with pytest.raises(ConflictError) as exc:
        incident(conn)
    assert exc.value.code == "intimacy_incident_exists"
    with pytest.raises(ValidationError):
        incident(conn, "i9", severity="severe")
    # Open incident blocks approval.
    gate = intimacy.readiness(conn, "KISS1", as_of=AS_OF)
    assert gate["ready"] is False
    assert gate["open_incident_count"] == 1
    assert any("incident I1 is open" in b for b in gate["blockers"])
    assert intimacy.review_incident(conn, ACTOR, "I1")["status"] == "under_review"
    with pytest.raises(StateError):
        intimacy.review_incident(conn, ACTOR, "I1")
    # Still blocks while under review.
    assert intimacy.readiness(conn, "KISS1", as_of=AS_OF)["ready"] is False
    # The reporter cannot resolve their own incident, any casing.
    with pytest.raises(StateError) as exc:
        intimacy.resolve_incident(conn, "mia director", "I1", resolution="Sorted")
    assert exc.value.code == "intimacy_incident_self_resolution"
    with pytest.raises(ValidationError):
        intimacy.resolve_incident(conn, ACTOR, "I1", resolution="  ")
    resolved = intimacy.resolve_incident(
        conn, ACTOR, "I1", resolution="Re-choreographed with coordinator"
    )
    assert resolved["status"] == "resolved"
    assert resolved["resolved_by"] == ACTOR
    with pytest.raises(StateError):
        intimacy.resolve_incident(conn, ACTOR, "I1", resolution="Again")
    assert intimacy.readiness(conn, "KISS1", as_of=AS_OF)["ready"] is True
    rows = intimacy.list_incidents(conn, scene_code="KISS1", status="resolved")
    assert [r["code"] for r in rows] == ["I1"]
    with pytest.raises(NotFoundError) as exc:
        intimacy.get_incident(conn, "NOPE")
    assert exc.value.code == "intimacy_incident_not_found"


def test_critical_incident_drops_approval(conn: sqlite3.Connection) -> None:
    house(conn)
    approved(conn)
    incident(conn, "i1", severity="high")
    assert intimacy.get_scene(conn, "KISS1")["status"] == "approved"
    intimacy.resolve_incident(conn, ACTOR, "I1", resolution="Reviewed and closed")
    incident(conn, "i2", severity="critical")
    scene_now = intimacy.get_scene(conn, "KISS1")
    assert scene_now["status"] == "choreographed"
    assert scene_now["approved_by"] == ""


# ------------------------------------------------------------------ reports


def test_readiness_report_shape(conn: sqlite3.Connection) -> None:
    house(conn)
    choreographed(conn)
    gate = intimacy.readiness(conn, "KISS1", as_of=AS_OF)
    assert gate["ready"] is True
    assert gate["blockers"] == []
    assert gate["participant_count"] == 2
    assert gate["steps_count"] == 2
    assert gate["total_seconds"] == 75
    assert gate["open_incident_count"] == 0
    assert any("no completed intimacy rehearsal" in w for w in gate["warnings"])
    states = {p["person_code"]: p for p in gate["participants"]}
    assert states["ADA"]["effective_consent"] == "consented"
    assert states["ADA"]["consent_expires_on"] == "2026-07-09"
    assert states["ADA"]["understudy_code"] == "SAM"
    # Draft scene readiness names the status blocker.
    scene(conn, "d1")
    gate = intimacy.readiness(conn, "D1", as_of=AS_OF)
    assert gate["ready"] is False
    assert any("not choreographed" in b for b in gate["blockers"])
    assert any("no participants" in b for b in gate["blockers"])
    # Consent expiring inside 30 days warns.
    gate = intimacy.readiness(conn, "KISS1", as_of="2026-06-20")
    assert gate["ready"] is True
    assert sum("consent expires" in w for w in gate["warnings"]) == 2


def test_consent_report(conn: sqlite3.Connection) -> None:
    house(conn)
    scene(conn)
    participant(conn, "KISS1", "ADA", consent_valid_days=30)
    participant(conn, "KISS1", "BEN")
    participant(conn, "KISS1", "MIA")
    participant(conn, "KISS1", "SAM")
    consent(conn, "ADA")  # expires 2022-02-09
    consent(conn, "BEN")  # expires 2022-07-09
    intimacy.decline_consent(conn, ACTOR, "KISS1", "MIA")
    consent(conn, "SAM")
    intimacy.withdraw_consent(conn, ACTOR, "KISS1", "SAM")
    report = intimacy.consent_report(conn, as_of="2026-01-20", within_days=30)
    assert report["expiring_count"] == 1
    assert report["expiring"][0]["person_code"] == "ADA"
    assert report["expired_count"] == 0
    assert report["declined_count"] == 1
    assert report["withdrawn_count"] == 1
    assert report["pending_count"] == 0
    assert report["has_blockers"] is True
    later = intimacy.consent_report(conn, as_of="2026-02-10", within_days=30)
    assert later["expired_count"] == 1
    assert later["expired"][0]["person_code"] == "ADA"
    # Retired scenes drop out of the report.
    intimacy.retire_scene(conn, ACTOR, "KISS1")
    empty = intimacy.consent_report(conn, as_of="2026-02-10")
    assert empty["expired_count"] == 0
    assert empty["has_blockers"] is False
    with pytest.raises(ValidationError):
        intimacy.consent_report(conn, as_of=AS_OF, within_days=731)


def test_digest_numbers(conn: sqlite3.Connection) -> None:
    house(conn)
    approved(conn)  # KISS1 approved, ready
    scene(conn, "d1", title="Draft embrace", kind="embrace")
    participant(conn, "D1", "ADA")
    garment(conn, quantity=10, unit_cost_cents=1000)
    loan(conn, "l1", quantity=4)
    loan(conn, "l2", person="BEN", quantity=2)
    intimacy.return_garment(conn, ACTOR, "L2", returned_at="2026-02-10T18:00")
    loan(conn, "l3", person="MIA", quantity=1)
    intimacy.mark_garment_lost(conn, ACTOR, "L3")
    incident(conn, "i1", severity="low", scene_code="D1")
    incident(conn, "i2", severity="critical", scene_code="D1")
    rehearsal(conn, "rh1", starts="2026-02-05T10:00", ends="2026-02-05T11:00")
    rehearsal(conn, "rh2", starts="2026-04-01T10:00", ends="2026-04-01T11:00")
    digest = intimacy.digest(conn, as_of=AS_OF)
    assert digest["scenes_by_status"] == {
        "draft": 1,
        "assessed": 0,
        "choreographed": 0,
        "approved": 1,
        "retired": 0,
    }
    assert digest["ready_count"] == 1
    assert digest["not_ready_count"] == 1
    assert digest["not_ready"][0]["scene_code"] == "D1"
    assert digest["not_ready"][0]["blocker_count"] >= 3
    assert digest["open_incidents_by_severity"] == {
        "low": 1,
        "medium": 0,
        "high": 0,
        "critical": 1,
    }
    assert digest["open_incident_count"] == 2
    assert digest["critical_open_count"] == 1
    assert digest["garments_out_quantity"] == 4
    assert digest["garments_in_laundry_quantity"] == 2
    assert digest["garments_lost_quantity"] == 1
    assert digest["garment_stock_value_cents"] == 9_000  # 9 left after the loss
    assert digest["garments_out_value_cents"] == 4_000
    assert digest["garments_in_laundry_value_cents"] == 2_000
    assert digest["garments_lost_value_cents"] == 1_000
    assert digest["upcoming_rehearsal_count"] == 1  # RH2 is beyond 30 days
    assert digest["pending_consent_count"] == 1
    assert digest["expiring_consent_count"] == 0
    assert digest["has_blockers"] is True


def test_actor_required(conn: sqlite3.Connection) -> None:
    house(conn)
    with pytest.raises(ValidationError) as exc:
        intimacy.add_garment(conn, "", code="x", name="X", kind="robe", quantity=1)
    assert exc.value.code == "actor_required"
    with pytest.raises(ValidationError):
        scene_actor = intimacy.add_scene(
            conn, "  ", code="x", production_code="HAMLET", title="X", kind="kiss"
        )
        assert scene_actor  # pragma: no cover


INTIMACY_TABLES = (
    "intimacy_scenes",
    "intimacy_participants",
    "intimacy_boundaries",
    "intimacy_steps",
    "intimacy_rehearsals",
    "intimacy_rehearsal_attendees",
    "intimacy_riders",
    "intimacy_garments",
    "intimacy_garment_loans",
    "intimacy_checkins",
    "intimacy_incidents",
)


def test_schema_and_export_tables(conn: sqlite3.Connection, tmp_path) -> None:  # type: ignore[no-untyped-def]
    assert SCHEMA_VERSION >= 84
    assert [number for number, _script in MIGRATIONS] == list(range(1, SCHEMA_VERSION + 1))
    for table_name in INTIMACY_TABLES:
        assert table_name in portability.EXPORT_TABLES
        found = conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name = ?",
            (table_name,),
        ).fetchone()
        assert found is not None, table_name
    house(conn)
    approved(conn)
    garment(conn)
    loan(conn, "l1", quantity=2, scene_code="KISS1")
    exported = portability.build_export(conn)
    fresh = connect(tmp_path / "fresh.db")
    try:
        assert current_version(fresh) == SCHEMA_VERSION
        portability.import_document(fresh, ACTOR, exported)
        assert intimacy.get_scene(fresh, "KISS1")["status"] == "approved"
        assert intimacy.get_garment(fresh, "MOD1")["out_quantity"] == 2
        assert intimacy.readiness(fresh, "KISS1", as_of=AS_OF)["ready"] is True
    finally:
        fresh.close()


def test_upgrade_from_schema_83(tmp_path) -> None:  # type: ignore[no-untyped-def]
    from cuelight.db import migrate

    stepped = sqlite3.connect(tmp_path / "stepped.db", isolation_level=None)
    stepped.row_factory = sqlite3.Row
    stepped.execute("PRAGMA foreign_keys = ON")
    try:
        for number, script in MIGRATIONS:
            if number > 83:
                break
            stamp = (
                "INSERT INTO schema_meta (key, value) "
                f"VALUES ('schema_version', '{number}') "
                "ON CONFLICT (key) DO UPDATE SET value = excluded.value;"
            )
            stepped.executescript(f"BEGIN IMMEDIATE;\n{script}\n{stamp}\nCOMMIT;")
        assert current_version(stepped) == 83
        for table_name in INTIMACY_TABLES:
            found = stepped.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table' AND name = ?",
                (table_name,),
            ).fetchone()
            assert found is None, table_name
        assert migrate(stepped) >= 84
        assert current_version(stepped) == SCHEMA_VERSION
        for table_name in INTIMACY_TABLES:
            found = stepped.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table' AND name = ?",
                (table_name,),
            ).fetchone()
            assert found is not None, table_name
    finally:
        stepped.close()


# ----------------------------------------------------------------------- CLI


def test_cli_round_trip(run: Callable[..., int], capsys: pytest.CaptureFixture[str]) -> None:
    assert run("production", "add", "hamlet", "Hamlet") == 0
    for code, name in (
        ("ada", "Ada Actor"),
        ("ben", "Ben Actor"),
        ("ivy", "Ivy Intimacy"),
        ("pat", "Pat Public"),
    ):
        assert run("person", "add", code, name, f"{code}@example.com") == 0
    assert (
        run(
            "intimacy",
            "scene-add",
            "kiss1",
            "hamlet",
            "Battlements kiss",
            "kiss",
            "--coordinator",
            "ivy",
            "--act-scene",
            "1.4",
        )
        == 0
    )
    assert run("intimacy", "participant-add", "kiss1", "ada", "--role", "Hamlet") == 0
    assert run("intimacy", "participant-add", "kiss1", "ben", "--role", "Horatio") == 0
    # Coordinator cannot also participate.
    assert run("intimacy", "participant-add", "kiss1", "ivy") == 1
    assert run("intimacy", "scene-assess", "kiss1") == 0
    assert (
        run(
            "intimacy",
            "boundary-declare",
            "b1",
            "ada",
            "hamlet",
            "touch_torso",
            "not_allowed",
            "2026-01-05",
        )
        == 0
    )
    # Step across the hard boundary is refused.
    assert run("intimacy", "step-add", "kiss1", "1", "Embrace", "touch_torso", "30") == 1
    assert run("intimacy", "step-add", "kiss1", "1", "Approach", "kissing", "30") == 0
    assert run("intimacy", "step-add", "kiss1", "2", "Kiss", "kissing", "45", "--checkpoint") == 0
    assert run("intimacy", "scene-choreograph", "kiss1") == 0
    # Readiness exits 1 while consent is pending.
    assert run("intimacy", "readiness", "kiss1", "--as-of", AS_OF) == 1
    assert run("intimacy", "scene-approve", "kiss1", "--as-of", AS_OF) == 1
    assert run("intimacy", "consent-record", "kiss1", "ada", "2026-01-10") == 0
    assert run("intimacy", "consent-record", "kiss1", "ben", "2026-01-10") == 0
    assert run("intimacy", "readiness", "kiss1", "--as-of", AS_OF) == 0
    assert run("intimacy", "scene-approve", "kiss1", "--as-of", AS_OF) == 0
    # Closed rehearsal: outsider refused, essential outsider admitted.
    assert (
        run(
            "intimacy",
            "rehearsal-add",
            "rh1",
            "kiss1",
            "2026-02-10T10:00",
            "2026-02-10T11:00",
            "Studio A",
        )
        == 0
    )
    assert run("intimacy", "rehearsal-attendee-add", "rh1", "ada") == 0
    assert run("intimacy", "rehearsal-attendee-add", "rh1", "pat") == 1
    assert run("intimacy", "rehearsal-attendee-add", "rh1", "pat", "--essential") == 0
    assert run("intimacy", "rehearsal-complete", "rh1") == 0
    # Rider, garment loan/laundry, check-in, incident.
    assert run("intimacy", "rider-add", "r1", "hamlet", "ada", "1", "Closed set only") == 0
    assert run("intimacy", "rider-sign", "r1", "2026-01-12") == 0
    assert (
        run(
            "intimacy",
            "garment-add",
            "mod1",
            "Modesty pouch",
            "modesty_garment",
            "10",
            "--size",
            "M",
            "--unit-cost",
            "12.50",
        )
        == 0
    )
    assert (
        run(
            "intimacy",
            "garment-loan",
            "l1",
            "mod1",
            "ada",
            "2",
            "2026-02-10T09:00",
            "--scene",
            "kiss1",
        )
        == 0
    )
    assert run("intimacy", "garment-loan", "l2", "mod1", "ada", "99", "2026-02-10T09:05") == 1
    assert run("intimacy", "garment-return", "l1", "2026-02-10T18:00") == 0
    assert run("intimacy", "garment-laundry", "l1") == 0
    assert (
        run("intimacy", "checkin-add", "c1", "kiss1", "ada", "pre_show", "ok", "2026-03-02T18:00")
        == 0
    )
    assert (
        run("intimacy", "incident-add", "i1", "kiss1", "Mia Director", "low", "Cue light late") == 0
    )
    assert run("intimacy", "incident-review", "i1") == 0
    assert run("intimacy", "incident-resolve", "i1", "Fixed the cue", actor="Mia Director") == 1
    assert run("intimacy", "incident-resolve", "i1", "Fixed the cue") == 0
    capsys.readouterr()
    assert run("--json", "intimacy", "scene-show", "kiss1") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["status"] == "approved"
    assert payload["total_seconds"] == 75
    assert run("--json", "intimacy", "readiness", "kiss1", "--as-of", AS_OF) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["ready"] is True
    for argv in (
        ("intimacy", "scenes"),
        ("intimacy", "scene-show", "kiss1"),
        ("intimacy", "participants", "kiss1"),
        ("intimacy", "boundaries", "--person", "ada"),
        ("intimacy", "boundaries", "--current"),
        ("intimacy", "steps", "kiss1"),
        ("intimacy", "rehearsals"),
        ("intimacy", "riders"),
        ("intimacy", "garments"),
        ("intimacy", "garment-loans"),
        ("intimacy", "checkins"),
        ("intimacy", "incidents"),
        ("intimacy", "consent-report", AS_OF),
        ("intimacy", "digest", AS_OF),
    ):
        assert run(*argv) == 0, argv
    assert run("intimacy", "scene-show", "nope") == 1
    assert run("intimacy", "garment-add", "x1", "Robe", "robe", "-1") == 2


def test_cli_withdrawal_and_reports_exit_codes(
    run: Callable[..., int], capsys: pytest.CaptureFixture[str]
) -> None:
    assert run("production", "add", "hamlet", "Hamlet") == 0
    for code, name in (("ada", "Ada Actor"), ("ivy", "Ivy Intimacy")):
        assert run("person", "add", code, name, f"{code}@example.com") == 0
    assert (
        run("intimacy", "scene-add", "kiss1", "hamlet", "Kiss", "kiss", "--coordinator", "ivy") == 0
    )
    assert run("intimacy", "participant-add", "kiss1", "ada") == 0
    assert run("intimacy", "consent-decline", "kiss1", "ada") == 0
    # Declined consent is a report blocker: exit 1.
    assert run("intimacy", "consent-report", AS_OF) == 1
    assert run("intimacy", "digest", AS_OF) == 1
    assert run("intimacy", "consent-record", "kiss1", "ada", "2026-01-10") == 0
    assert run("intimacy", "scene-assess", "kiss1") == 0
    assert run("intimacy", "step-add", "kiss1", "1", "Kiss", "kissing", "30") == 0
    assert run("intimacy", "scene-choreograph", "kiss1") == 0
    assert run("intimacy", "scene-approve", "kiss1", "--as-of", AS_OF) == 0
    assert run("intimacy", "consent-withdraw", "kiss1", "ada") == 0
    capsys.readouterr()
    assert run("--json", "intimacy", "scene-show", "kiss1") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["status"] == "choreographed"
    assert payload["approved_by"] == ""
    assert (
        run(
            "intimacy",
            "rehearsal-add",
            "rh1",
            "kiss1",
            "2026-02-10T10:00",
            "2026-02-10T11:00",
            "Studio A",
        )
        == 0
    )
    assert run("intimacy", "rehearsal-cancel", "rh1", "cast illness") == 0
    assert run("intimacy", "garment-add", "robe1", "Robe", "robe", "2", "--unit-cost", "30") == 0
    assert run("intimacy", "garment-loan", "l1", "robe1", "ada", "1", "2026-02-10T09:00") == 0
    assert run("intimacy", "garment-lost", "l1") == 0
    assert run("intimacy", "scene-coordinator", "kiss1", "ivy") == 1  # no change
    assert run("intimacy", "scene-retire", "kiss1") == 0
    assert run("intimacy", "garment-retire", "robe1") == 0
