"""Lasers: physics, safety gates, lifecycle cascades, hires, digest."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable
from pathlib import Path

import pytest

from cuelight import boxoffice, lasers, people, portability, productions, venues
from cuelight.db import MIGRATIONS, SCHEMA_VERSION, connect, current_version
from cuelight.errors import ConflictError, NotFoundError, StateError, ValidationError
from tests.conftest import ACTOR

LASER_TABLES = (
    "laser_units",
    "laser_operators",
    "laser_shows",
    "laser_cues",
    "laser_zones",
    "laser_measurements",
    "laser_checks",
    "laser_incidents",
    "laser_maintenance",
    "laser_hires",
)


def house(conn: sqlite3.Connection) -> dict[str, int]:
    """Venue, productions, people and performances; returns perf ids.

    Ada is the certified LSO (to 2027), Ben a certified operator
    whose ticket runs out 2022-03-20, Mia manages, Ivy is inactive.
    Hamlet plays 2022-03-02 and 2022-03-03 evenings; Othello is a
    different production for mismatch checks.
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
        ("ada", "Ada Safety"),
        ("ben", "Ben Operator"),
        ("mia", "Mia Manager"),
        ("sam", "Sam Stage"),
        ("ivy", "Ivy Inactive"),
    ):
        people.add_person(conn, ACTOR, code=code, name=name, email=f"{code}@example.com")
    people.set_person_status(conn, ACTOR, "IVY", "inactive")
    lasers.add_operator(
        conn,
        ACTOR,
        code="lso-ada",
        person_code="ADA",
        role="lso",
        certified_on="2026-01-01",
        expires_on="2027-01-01",
    )
    lasers.add_operator(
        conn,
        ACTOR,
        code="op-ben",
        person_code="BEN",
        role="operator",
        certified_on="2025-03-21",
        expires_on="2026-03-20",
    )
    performances = {}
    for label, production, venue, starts in (
        ("evening", "HAMLET", "GRAND", "2026-03-02T19:30"),
        ("next", "HAMLET", "GRAND", "2026-03-03T19:30"),
        ("other", "OTHELLO", "ANNEX", "2026-03-02T20:00"),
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


def unit(conn: sqlite3.Connection, code: str = "beam1", **overrides: object) -> dict:
    values: dict[str, object] = {
        "code": code,
        "name": "Main Beam Projector",
        "laser_class": "4",
        "wavelength_nm": 532,
        "max_power_mw": 3000,
        "purchase_cost_cents": 450_000,
    }
    values.update(overrides)
    return lasers.add_unit(conn, ACTOR, **values)  # type: ignore[arg-type]


def calibrate(
    conn: sqlite3.Connection,
    unit_code: str = "BEAM1",
    code: str = "cal-beam1",
    completed_on: str = "2026-02-01",
    cost_cents: int = 12_500,
) -> dict:
    lasers.add_maintenance(
        conn,
        ACTOR,
        code=code,
        unit_code=unit_code,
        kind="scan_fail_calibration",
        scheduled_on="2026-01-20",
        cost_cents=10_000,
        technician="LaserWorks",
    )
    lasers.start_maintenance(conn, ACTOR, code)
    return lasers.complete_maintenance(
        conn, ACTOR, code, completed_on=completed_on, cost_cents=cost_cents
    )


def fleet(conn: sqlite3.Connection) -> None:
    """A 3 W stage projector and a 5 mW audience scanner, calibrated."""
    unit(conn)
    unit(
        conn,
        "scan1",
        name="Audience Scanner",
        laser_class="3B",
        wavelength_nm=450,
        max_power_mw=5,
        purchase_cost_cents=80_000,
    )
    calibrate(conn)
    calibrate(conn, "SCAN1", "cal-scan1", cost_cents=7_500)


def show(conn: sqlite3.Connection, code: str = "show1", **overrides: object) -> dict:
    values: dict[str, object] = {
        "code": code,
        "production_code": "HAMLET",
        "title": "Ghost Beams",
        "audience_scanning": True,
        "lso_code": "ADA",
    }
    values.update(overrides)
    return lasers.add_show(conn, ACTOR, **values)  # type: ignore[arg-type]


def rigged_show(conn: sqlite3.Connection, code: str = "SHOW1") -> dict:
    """Show with zones, two cues and passing measurements, assessed.

    Cue 1 is 1000 mW into the stage; cue 2 is 3 mW scanned over
    the audience, whose nearest seat is 10.0 m away: computed
    2260 uW/cm2, under the 2500 house limit.
    """
    made = show(conn, code.lower())
    lasers.add_zone(
        conn,
        ACTOR,
        code=f"aud-{code.lower()}",
        show_code=code,
        name="Stalls",
        kind="audience",
        min_distance_m_x10=100,
    )
    lasers.add_zone(
        conn,
        ACTOR,
        code=f"stg-{code.lower()}",
        show_code=code,
        name="Stage",
        kind="stage",
        min_distance_m_x10=50,
    )
    lasers.add_zone(
        conn,
        ACTOR,
        code=f"exc-{code.lower()}",
        show_code=code,
        name="Fly tower",
        kind="exclusion",
        min_distance_m_x10=20,
    )
    lasers.add_cue(
        conn,
        ACTOR,
        show_code=code,
        unit_code="BEAM1",
        sequence=1,
        description="Ghost reveal beam",
        effect="beam",
        power_mw=1000,
        target_zone="stage",
    )
    lasers.add_cue(
        conn,
        ACTOR,
        show_code=code,
        unit_code="SCAN1",
        sequence=2,
        description="Audience fan",
        effect="fan",
        power_mw=3,
        target_zone="audience",
    )
    lasers.add_measurement(
        conn,
        ACTOR,
        code=f"m1-{code.lower()}",
        show_code=code,
        measured_on="2026-02-25",
        measured_by="Ada Safety",
        irradiance_uw_cm2_value=8000,
        cue_sequence=1,
    )
    lasers.add_measurement(
        conn,
        ACTOR,
        code=f"m2-{code.lower()}",
        show_code=code,
        measured_on="2026-02-25",
        measured_by="Ada Safety",
        irradiance_uw_cm2_value=2000,
        cue_sequence=2,
        zone_code=f"AUD-{code}",
    )
    lasers.assess_show(conn, ACTOR, code, as_of="2026-03-01")
    return made


def approved_show(conn: sqlite3.Connection, code: str = "SHOW1") -> dict:
    rigged_show(conn, code)
    return lasers.approve_show(conn, ACTOR, code, as_of="2026-03-01", approver="Mia Manager")


def blocker_codes(report: dict) -> list[str]:
    return [blocker["code"] for blocker in report["blockers"]]


# ------------------------------------------------------------------ physics


def test_physics_arithmetic_exact() -> None:
    # Diameter: 3 mm aperture + 1 mm per metre.
    assert lasers.beam_diameter_mm(0) == 3.0
    assert lasers.beam_diameter_mm(100) == 13.0
    assert lasers.beam_diameter_mm(25) == 5.5
    # Irradiance = power_mw * 1000 / (pi * (diam_mm / 20)^2), half up.
    # 1000 mW at 10 m: 1e6 / (pi * 0.65^2) = 753396.18 -> 753396.
    assert lasers.irradiance_uw_cm2(1000, 100) == 753_396
    # 3 mW at 10 m: 3000 / 1.3273 = 2260.19 -> 2260 (audience-safe).
    assert lasers.irradiance_uw_cm2(3, 100) == 2260
    # 5 mW at 10 m: 3766.98 -> 3767 (over the 2500 audience limit).
    assert lasers.irradiance_uw_cm2(5, 100) == 3767
    # 500 mW at 10 m is exactly half the 1000 mW figure, rounded.
    assert lasers.irradiance_uw_cm2(500, 100) == 376_698
    # At the aperture: 250000 / (pi * 0.15^2) = 3536776.51 -> 3536777.
    assert lasers.irradiance_uw_cm2(250, 0) == 3_536_777
    assert lasers.irradiance_uw_cm2(0, 100) == 0
    # Required distance inverts the model, ceiling to tenths:
    # 1000 mW to 2500 needs 222.68 m -> 2227 tenths, and one tenth
    # closer is still over the limit.
    assert lasers.required_distance_m_x10(1000, 2500) == 2227
    assert lasers.irradiance_uw_cm2(1000, 2227) <= 2500
    assert lasers.irradiance_uw_cm2(1000, 2226) > 2500
    # 3 mW to 2500 needs 9.36 m -> 94 tenths (2484 uW/cm2 there).
    assert lasers.required_distance_m_x10(3, 2500) == 94
    assert lasers.irradiance_uw_cm2(3, 94) == 2484
    assert lasers.irradiance_uw_cm2(3, 93) > 2500
    assert lasers.required_distance_m_x10(0, 2500) == 0
    # NOHD is required distance against the audience limit.
    assert lasers.nohd_m_x10(3000) == 3879
    assert lasers.nohd_m_x10(5) == 130
    assert lasers.LIMIT_AUDIENCE_UW_CM2 == 2500
    assert lasers.LIMIT_PERFORMER_UW_CM2 == 2500
    assert lasers.LIMIT_STAGE_UW_CM2 == 10000
    assert lasers.ZONE_LIMITS_UW_CM2["exclusion"] is None
    with pytest.raises(ValidationError):
        lasers.irradiance_uw_cm2(-1, 100)
    with pytest.raises(ValidationError):
        lasers.required_distance_m_x10(100, 0)
    with pytest.raises(ValidationError):
        lasers.beam_diameter_mm(-5)


# -------------------------------------------------------------------- units


def test_unit_registration_and_validation(conn: sqlite3.Connection) -> None:
    house(conn)
    made = unit(conn)
    assert made["status"] == "active"
    assert made["scan_capable"] is True
    assert made["nohd_m_x10"] == 3879  # 3000 mW against 2500 uW/cm2
    assert made["maintenance_cost_cents"] == 0
    assert made["last_calibration_on"] is None
    assert made["calibration_due_on"] is None
    with pytest.raises(ConflictError) as exc:
        unit(conn)
    assert exc.value.code == "laser_unit_exists"
    with pytest.raises(ValidationError):
        unit(conn, "x1", laser_class="2")
    with pytest.raises(ValidationError):
        unit(conn, "x1", wavelength_nm=379)
    with pytest.raises(ValidationError):
        unit(conn, "x1", wavelength_nm=1401)
    with pytest.raises(ValidationError):
        unit(conn, "x1", max_power_mw=0)
    with pytest.raises(ValidationError):
        unit(conn, "x1", max_power_mw=100_001)
    with pytest.raises(ValidationError):
        unit(conn, "x1", purchase_cost_cents=-1)
    unit(conn, "uv1", name="UV Beam", laser_class="3R", wavelength_nm=380, max_power_mw=5)
    assert [u["code"] for u in lasers.list_units(conn, laser_class="3R")] == ["UV1"]
    assert len(lasers.list_units(conn, status="active")) == 2
    with pytest.raises(NotFoundError) as exc:
        lasers.get_unit(conn, "NOPE")
    assert exc.value.code == "laser_unit_not_found"
    retired = lasers.retire_unit(conn, ACTOR, "UV1")
    assert retired["status"] == "retired"
    with pytest.raises(StateError) as exc:
        lasers.retire_unit(conn, ACTOR, "UV1")
    assert exc.value.code == "no_change"


def test_unit_retire_refused_while_out_or_in_work(conn: sqlite3.Connection) -> None:
    house(conn)
    fleet(conn)
    lasers.add_hire(
        conn,
        ACTOR,
        code="h1",
        unit_code="SCAN1",
        hirer="Rival Theatre",
        starts_on="2026-04-01",
        ends_on="2026-04-03",
    )
    lasers.hire_out(conn, ACTOR, "H1")
    with pytest.raises(StateError) as exc:
        lasers.retire_unit(conn, ACTOR, "SCAN1")
    assert exc.value.code == "laser_unit_on_hire"
    lasers.hire_return(conn, ACTOR, "H1", condition_in="good")
    lasers.add_maintenance(
        conn,
        ACTOR,
        code="fix1",
        unit_code="BEAM1",
        kind="repair",
        scheduled_on="2026-04-01",
    )
    lasers.start_maintenance(conn, ACTOR, "FIX1")
    with pytest.raises(StateError) as exc:
        lasers.retire_unit(conn, ACTOR, "BEAM1")
    assert exc.value.code == "laser_unit_in_maintenance"


# ---------------------------------------------------------------- operators


def test_operator_certification_lifecycle(conn: sqlite3.Connection) -> None:
    house(conn)
    ada = lasers.get_operator(conn, "LSO-ADA")
    assert ada["person_code"] == "ADA"
    assert ada["role"] == "lso"
    assert [o["code"] for o in lasers.list_operators(conn, role="operator")] == ["OP-BEN"]
    assert len(lasers.list_operators(conn, person_code="ADA")) == 1
    with pytest.raises(ConflictError) as exc:
        lasers.add_operator(
            conn,
            ACTOR,
            code="lso-ada2",
            person_code="ADA",
            role="lso",
            certified_on="2026-01-01",
            expires_on="2027-01-01",
        )
    assert exc.value.code == "laser_operator_exists"
    with pytest.raises(ValidationError) as exc:
        lasers.add_operator(
            conn,
            ACTOR,
            code="op-mia",
            person_code="MIA",
            role="operator",
            certified_on="2026-01-01",
            expires_on="2026-01-01",
        )
    assert exc.value.code == "certification_window"
    with pytest.raises(StateError) as exc:
        lasers.add_operator(
            conn,
            ACTOR,
            code="op-ivy",
            person_code="IVY",
            role="operator",
            certified_on="2026-01-01",
            expires_on="2027-01-01",
        )
    assert exc.value.code == "person_inactive"
    # One person may hold both roles, as separate records.
    lasers.add_operator(
        conn,
        ACTOR,
        code="op-ada",
        person_code="ADA",
        role="operator",
        certified_on="2026-01-01",
        expires_on="2027-01-01",
    )
    suspended = lasers.suspend_operator(conn, ACTOR, "OP-BEN")
    assert suspended["status"] == "suspended"
    with pytest.raises(StateError):
        lasers.suspend_operator(conn, ACTOR, "OP-BEN")
    back = lasers.reactivate_operator(conn, ACTOR, "OP-BEN", as_of="2026-03-01")
    assert back["status"] == "active"
    with pytest.raises(StateError) as exc:
        lasers.reactivate_operator(conn, ACTOR, "OP-BEN", as_of="2026-03-01")
    assert exc.value.code == "no_change"
    # Ben's window closed 2022-03-20: reactivating after that marks
    # the record expired instead of reviving it.
    lasers.suspend_operator(conn, ACTOR, "OP-BEN")
    with pytest.raises(StateError) as exc:
        lasers.reactivate_operator(conn, ACTOR, "OP-BEN", as_of="2026-03-21")
    assert exc.value.code == "laser_operator_expired"
    assert lasers.get_operator(conn, "OP-BEN")["status"] == "expired"
    with pytest.raises(StateError) as exc:
        lasers.suspend_operator(conn, ACTOR, "OP-BEN")
    assert exc.value.code == "laser_operator_expired"
    with pytest.raises(NotFoundError):
        lasers.get_operator(conn, "NOPE")


# -------------------------------------------------------------------- shows


def test_show_assessment_prerequisites(conn: sqlite3.Connection) -> None:
    house(conn)
    fleet(conn)
    bare = show(conn, "bare", lso_code=None)
    assert bare["status"] == "draft"
    assert bare["audience_scanning"] is True
    with pytest.raises(StateError) as exc:
        lasers.assess_show(conn, ACTOR, "BARE", as_of="2026-03-01")
    assert exc.value.code == "laser_show_not_assessable"
    assert "no Laser Safety Officer" in exc.value.message
    assert "no cues" in exc.value.message
    assert "no zones" in exc.value.message
    # Ben operates but holds no lso record: he cannot be named LSO.
    with pytest.raises(StateError) as exc:
        lasers.set_show_lso(conn, ACTOR, "BARE", "BEN")
    assert exc.value.code == "lso_uncertified"
    named = lasers.set_show_lso(conn, ACTOR, "BARE", "ADA", as_of="2026-03-01")
    assert named["lso_code"] == "ADA"
    with pytest.raises(StateError) as exc:
        lasers.set_show_lso(conn, ACTOR, "BARE", "ADA")
    assert exc.value.code == "no_change"
    # An LSO whose certification has run out cannot assess.
    lasers.add_operator(
        conn,
        ACTOR,
        code="lso-mia",
        person_code="MIA",
        role="lso",
        certified_on="2025-01-01",
        expires_on="2026-02-01",
    )
    lasers.set_show_lso(conn, ACTOR, "BARE", "MIA")
    lasers.add_cue(
        conn,
        ACTOR,
        show_code="BARE",
        unit_code="BEAM1",
        sequence=1,
        description="Beam",
        effect="beam",
        power_mw=100,
    )
    lasers.add_zone(
        conn,
        ACTOR,
        code="aud-bare",
        show_code="BARE",
        name="Stalls",
        kind="audience",
        min_distance_m_x10=100,
    )
    with pytest.raises(StateError) as exc:
        lasers.assess_show(conn, ACTOR, "BARE", as_of="2026-03-01")
    assert "expired" in exc.value.message
    # Suspended counts for nothing either.
    lasers.set_show_lso(conn, ACTOR, "BARE", "ADA")
    lasers.suspend_operator(conn, ACTOR, "LSO-ADA")
    with pytest.raises(StateError) as exc:
        lasers.assess_show(conn, ACTOR, "BARE", as_of="2026-03-01")
    assert "suspended" in exc.value.message
    lasers.reactivate_operator(conn, ACTOR, "LSO-ADA", as_of="2026-03-01")
    assessed = lasers.assess_show(conn, ACTOR, "BARE", as_of="2026-03-01")
    assert assessed["status"] == "risk_assessed"
    with pytest.raises(StateError) as exc:
        lasers.assess_show(conn, ACTOR, "BARE", as_of="2026-03-01")
    assert exc.value.code == "no_change"


def test_show_on_frozen_production_refused(conn: sqlite3.Connection) -> None:
    house(conn)
    productions.add_production(conn, ACTOR, code="dead", title="Dead Show")
    productions.set_production_status(conn, ACTOR, "DEAD", "approved")
    productions.set_production_status(conn, ACTOR, "DEAD", "cancelled")
    with pytest.raises(StateError) as exc:
        show(conn, "ghost", production_code="DEAD")
    assert exc.value.code == "production_frozen"
    with pytest.raises(ConflictError):
        show(conn, "dup")
        show(conn, "dup")
    with pytest.raises(NotFoundError) as exc:
        lasers.get_show(conn, "NOPE")
    assert exc.value.code == "laser_show_not_found"


def test_approval_gate_and_separation_of_duties(conn: sqlite3.Connection) -> None:
    house(conn)
    fleet(conn)
    rigged_show(conn)
    report = lasers.readiness(conn, "SHOW1", as_of="2026-03-01")
    assert report["ready"] is True
    assert report["blockers"] == []
    assert report["warnings"] == []
    cue2 = report["cues"][1]
    assert cue2["computed_audience_uw_cm2"] == 2260
    assert cue2["latest_measurement_passed"] is True
    assert {u["unit_code"]: u["nohd_m_x10"] for u in report["units"]} == {
        "BEAM1": 3879,
        "SCAN1": 130,
    }
    # The LSO does not sign off her own assessment, by name.
    with pytest.raises(StateError) as exc:
        lasers.approve_show(conn, ACTOR, "SHOW1", as_of="2026-03-01", approver="ada safety")
    assert exc.value.code == "approver_is_lso"
    approved = lasers.approve_show(conn, ACTOR, "SHOW1", as_of="2026-03-01", approver="Mia Manager")
    assert approved["status"] == "approved"
    assert approved["approved_by"] == "Mia Manager"
    assert approved["cue_count"] == 2
    assert approved["zone_count"] == 3
    with pytest.raises(StateError):
        lasers.approve_show(conn, ACTOR, "SHOW1", as_of="2026-03-01")
    # An approved show is frozen against new cues, zones and LSO swaps.
    with pytest.raises(StateError) as exc:
        lasers.add_cue(
            conn,
            ACTOR,
            show_code="SHOW1",
            unit_code="BEAM1",
            sequence=3,
            description="Late beam",
            effect="beam",
            power_mw=100,
        )
    assert exc.value.code == "laser_show_approved"
    with pytest.raises(StateError):
        lasers.add_zone(
            conn,
            ACTOR,
            code="late-zone",
            show_code="SHOW1",
            name="Balcony",
            kind="audience",
            min_distance_m_x10=150,
        )
    retired = lasers.retire_show(conn, ACTOR, "SHOW1")
    assert retired["status"] == "retired"
    assert retired["approved_by"] == ""
    with pytest.raises(StateError):
        lasers.retire_show(conn, ACTOR, "SHOW1")
    assert [s["code"] for s in lasers.list_shows(conn, status="retired")] == ["SHOW1"]


def test_approval_refused_from_draft_and_with_blockers(conn: sqlite3.Connection) -> None:
    house(conn)
    fleet(conn)
    show(conn, "drafty")
    with pytest.raises(StateError) as exc:
        lasers.approve_show(conn, ACTOR, "DRAFTY", as_of="2026-03-01")
    assert exc.value.code == "laser_show_not_assessed"
    # Assessed but unmeasured: the gate names the missing evidence.
    lasers.add_cue(
        conn,
        ACTOR,
        show_code="DRAFTY",
        unit_code="BEAM1",
        sequence=1,
        description="Beam",
        effect="beam",
        power_mw=100,
    )
    lasers.add_zone(
        conn,
        ACTOR,
        code="aud-drafty",
        show_code="DRAFTY",
        name="Stalls",
        kind="audience",
        min_distance_m_x10=100,
    )
    lasers.assess_show(conn, ACTOR, "DRAFTY", as_of="2026-03-01")
    with pytest.raises(StateError) as exc:
        lasers.approve_show(conn, ACTOR, "DRAFTY", as_of="2026-03-01")
    assert exc.value.code == "laser_show_not_ready"
    assert "no measurement" in exc.value.message


# --------------------------------------------------------------------- cues


def test_cue_rules(conn: sqlite3.Connection) -> None:
    house(conn)
    fleet(conn)
    unit(conn, "fixed1", name="Fixed Beam", laser_class="3B", max_power_mw=100, scan_capable=False)
    show(conn, "cueshow", audience_scanning=False)
    with pytest.raises(StateError) as exc:
        lasers.add_cue(
            conn,
            ACTOR,
            show_code="CUESHOW",
            unit_code="SCAN1",
            sequence=1,
            description="Fan",
            effect="fan",
            power_mw=3,
            target_zone="audience",
        )
    assert exc.value.code == "audience_scanning_off"
    with pytest.raises(ValidationError) as exc:
        lasers.add_cue(
            conn,
            ACTOR,
            show_code="CUESHOW",
            unit_code="SCAN1",
            sequence=1,
            description="Fan",
            effect="fan",
            power_mw=6,
        )
    assert exc.value.code == "cue_power_over_max"
    made = lasers.add_cue(
        conn,
        ACTOR,
        show_code="CUESHOW",
        unit_code="BEAM1",
        sequence=1,
        description="Beam",
        effect="beam",
        power_mw=3000,
    )
    assert made["static_beam"] is False
    assert made["house_limit_uw_cm2"] == 10000
    with pytest.raises(ConflictError) as exc:
        lasers.add_cue(
            conn,
            ACTOR,
            show_code="CUESHOW",
            unit_code="BEAM1",
            sequence=1,
            description="Again",
            effect="beam",
            power_mw=100,
        )
    assert exc.value.code == "laser_cue_exists"
    # Static beams into the audience: dwell, or a unit that cannot scan.
    show(conn, "staticshow")
    with pytest.raises(StateError) as exc:
        lasers.add_cue(
            conn,
            ACTOR,
            show_code="STATICSHOW",
            unit_code="SCAN1",
            sequence=1,
            description="Held fan",
            effect="fan",
            power_mw=3,
            dwell_ms=500,
            target_zone="audience",
        )
    assert exc.value.code == "static_audience_beam"
    with pytest.raises(StateError) as exc:
        lasers.add_cue(
            conn,
            ACTOR,
            show_code="STATICSHOW",
            unit_code="FIXED1",
            sequence=1,
            description="Fixed beam",
            effect="beam",
            power_mw=3,
            target_zone="audience",
        )
    assert exc.value.code == "static_audience_beam"
    # The same fixed unit may still cue the stage.
    lasers.add_cue(
        conn,
        ACTOR,
        show_code="STATICSHOW",
        unit_code="FIXED1",
        sequence=1,
        description="Fixed beam",
        effect="beam",
        power_mw=3,
        target_zone="stage",
    )
    assert len(lasers.list_cues(conn, show_code="STATICSHOW")) == 1
    assert len(lasers.list_cues(conn, unit_code="BEAM1")) == 1
    # Maintenance and retired units take no cues.
    lasers.add_maintenance(
        conn,
        ACTOR,
        code="fix-beam",
        unit_code="BEAM1",
        kind="repair",
        scheduled_on="2026-03-05",
    )
    lasers.start_maintenance(conn, ACTOR, "FIX-BEAM")
    with pytest.raises(StateError) as exc:
        lasers.add_cue(
            conn,
            ACTOR,
            show_code="CUESHOW",
            unit_code="BEAM1",
            sequence=2,
            description="Beam",
            effect="beam",
            power_mw=100,
        )
    assert exc.value.code == "laser_unit_not_active"
    lasers.retire_unit(conn, ACTOR, "FIXED1")
    with pytest.raises(StateError):
        lasers.add_cue(
            conn,
            ACTOR,
            show_code="CUESHOW",
            unit_code="FIXED1",
            sequence=2,
            description="Beam",
            effect="beam",
            power_mw=100,
        )


def test_cue_sequence_gap_blocks_approval(conn: sqlite3.Connection) -> None:
    house(conn)
    fleet(conn)
    show(conn, "gappy")
    lasers.add_zone(
        conn,
        ACTOR,
        code="aud-gappy",
        show_code="GAPPY",
        name="Stalls",
        kind="audience",
        min_distance_m_x10=100,
    )
    for sequence in (1, 3):
        lasers.add_cue(
            conn,
            ACTOR,
            show_code="GAPPY",
            unit_code="BEAM1",
            sequence=sequence,
            description=f"Beam {sequence}",
            effect="beam",
            power_mw=100,
        )
        lasers.add_measurement(
            conn,
            ACTOR,
            code=f"mg{sequence}",
            show_code="GAPPY",
            measured_on="2026-02-25",
            measured_by="Ada Safety",
            irradiance_uw_cm2_value=5000,
            cue_sequence=sequence,
        )
    lasers.assess_show(conn, ACTOR, "GAPPY", as_of="2026-03-01")
    report = lasers.readiness(conn, "GAPPY", as_of="2026-03-01")
    assert blocker_codes(report) == ["cue_sequence_gap"]
    with pytest.raises(StateError):
        lasers.approve_show(conn, ACTOR, "GAPPY", as_of="2026-03-01")


# ------------------------------------------------------------- measurements


def test_measurement_limits_and_latest_governs(conn: sqlite3.Connection) -> None:
    house(conn)
    fleet(conn)
    rigged_show(conn)
    # Limit derivation: cue target stage -> 10000, audience zone -> 2500.
    made = lasers.list_measurements(conn, show_code="SHOW1")
    assert [(m["code"], m["limit_uw_cm2"], m["passed"]) for m in made] == [
        ("M1-SHOW1", 10000, True),
        ("M2-SHOW1", 2500, True),
    ]
    # A stricter recorded limit is honoured for pass/fail.
    strict = lasers.add_measurement(
        conn,
        ACTOR,
        code="m-strict",
        show_code="SHOW1",
        measured_on="2026-02-26",
        measured_by="Ada Safety",
        irradiance_uw_cm2_value=2000,
        cue_sequence=2,
        limit_uw_cm2=1500,
        instrument="PM-100",
    )
    assert strict["passed"] is False
    report = lasers.readiness(conn, "SHOW1", as_of="2026-03-01")
    assert "cue_measurement_failing" in blocker_codes(report)
    # A later passing measurement supersedes the failing one.
    lasers.add_measurement(
        conn,
        ACTOR,
        code="m-fixed",
        show_code="SHOW1",
        measured_on="2026-02-27",
        measured_by="Ada Safety",
        irradiance_uw_cm2_value=1200,
        cue_sequence=2,
    )
    assert lasers.readiness(conn, "SHOW1", as_of="2026-03-01")["ready"] is True
    # Passing a loose recorded limit but over the house limit blocks.
    lasers.add_measurement(
        conn,
        ACTOR,
        code="m-loose",
        show_code="SHOW1",
        measured_on="2026-02-28",
        measured_by="Ada Safety",
        irradiance_uw_cm2_value=3000,
        cue_sequence=2,
        limit_uw_cm2=5000,
    )
    report = lasers.readiness(conn, "SHOW1", as_of="2026-03-01")
    assert "cue_measurement_over_house_limit" in blocker_codes(report)
    with pytest.raises(NotFoundError):
        lasers.add_measurement(
            conn,
            ACTOR,
            code="m-x",
            show_code="SHOW1",
            measured_on="2026-02-28",
            measured_by="Ada Safety",
            irradiance_uw_cm2_value=10,
            cue_sequence=9,
        )
    show(conn, "other-show")
    lasers.add_zone(
        conn,
        ACTOR,
        code="aud-other",
        show_code="OTHER-SHOW",
        name="Stalls",
        kind="audience",
        min_distance_m_x10=100,
    )
    with pytest.raises(ValidationError) as exc:
        lasers.add_measurement(
            conn,
            ACTOR,
            code="m-y",
            show_code="SHOW1",
            measured_on="2026-02-28",
            measured_by="Ada Safety",
            irradiance_uw_cm2_value=10,
            zone_code="AUD-OTHER",
        )
    assert exc.value.code == "zone_show_mismatch"


def test_exclusion_zone_measurement(conn: sqlite3.Connection) -> None:
    house(conn)
    fleet(conn)
    rigged_show(conn)
    zero = lasers.add_measurement(
        conn,
        ACTOR,
        code="m-exc0",
        show_code="SHOW1",
        measured_on="2026-02-26",
        measured_by="Ada Safety",
        irradiance_uw_cm2_value=0,
        zone_code="EXC-SHOW1",
    )
    assert zero["passed"] is True
    assert lasers.readiness(conn, "SHOW1", as_of="2026-03-01")["ready"] is True
    found = lasers.add_measurement(
        conn,
        ACTOR,
        code="m-exc1",
        show_code="SHOW1",
        measured_on="2026-02-27",
        measured_by="Ada Safety",
        irradiance_uw_cm2_value=40,
        zone_code="EXC-SHOW1",
    )
    assert found["passed"] is False
    report = lasers.readiness(conn, "SHOW1", as_of="2026-03-01")
    assert "exclusion_zone_measured" in blocker_codes(report)


def test_failing_measurement_drops_approval(conn: sqlite3.Connection) -> None:
    house(conn)
    fleet(conn)
    approved_show(conn)
    made = lasers.add_measurement(
        conn,
        ACTOR,
        code="m-bad",
        show_code="SHOW1",
        measured_on="2026-03-02",
        measured_by="Ada Safety",
        irradiance_uw_cm2_value=9000,
        cue_sequence=2,
    )
    assert made["passed"] is False
    assert made["dropped_approval"] is True
    assert made["show_status"] == "risk_assessed"
    assert lasers.get_show(conn, "SHOW1")["approved_by"] == ""
    # Fix the evidence and the show can be approved again.
    lasers.add_measurement(
        conn,
        ACTOR,
        code="m-good",
        show_code="SHOW1",
        measured_on="2026-03-03",
        measured_by="Ada Safety",
        irradiance_uw_cm2_value=1800,
        cue_sequence=2,
    )
    again = lasers.approve_show(conn, ACTOR, "SHOW1", as_of="2026-03-03", approver="Mia Manager")
    assert again["status"] == "approved"


# ------------------------------------------------------------------- checks


def pass_checks(conn: sqlite3.Connection, performance_id: int, prefix: str = "chk") -> None:
    for kind in lasers.CHECK_KINDS:
        lasers.add_check(
            conn,
            ACTOR,
            code=f"{prefix}-{kind}",
            show_code="SHOW1",
            kind=kind,
            result="pass",
            checked_at="2026-03-02T18:00",
            checked_by="Ben Operator",
            performance_id=performance_id,
        )


def test_performance_readiness_checks(conn: sqlite3.Connection) -> None:
    perfs = house(conn)
    fleet(conn)
    approved_show(conn)
    report = lasers.performance_readiness(conn, "SHOW1", perfs["evening"])
    assert report["ready"] is False
    assert blocker_codes(report) == ["check_missing"] * 5
    pass_checks(conn, perfs["evening"])
    report = lasers.performance_readiness(conn, "SHOW1", perfs["evening"])
    assert report["ready"] is True
    assert [c["result"] for c in report["checks"]] == ["pass"] * 5
    # Checks for another production's curtain prove nothing.
    with pytest.raises(ValidationError) as exc:
        lasers.add_check(
            conn,
            ACTOR,
            code="chk-wrong",
            show_code="SHOW1",
            kind="pre_show",
            result="pass",
            checked_at="2026-03-02T18:00",
            checked_by="Ben Operator",
            performance_id=perfs["other"],
        )
    assert exc.value.code == "performance_show_mismatch"
    with pytest.raises(ValidationError):
        lasers.performance_readiness(conn, "SHOW1", perfs["other"])
    assert len(lasers.list_checks(conn, performance_id=perfs["evening"])) == 5
    assert len(lasers.list_checks(conn, kind="e_stop_test", result="pass")) == 1


def test_failing_check_drops_approval_and_latest_governs(
    conn: sqlite3.Connection,
) -> None:
    perfs = house(conn)
    fleet(conn)
    approved_show(conn)
    pass_checks(conn, perfs["evening"])
    failed = lasers.add_check(
        conn,
        ACTOR,
        code="chk-scanfail2",
        show_code="SHOW1",
        kind="scan_fail_test",
        result="fail",
        checked_at="2026-03-02T18:30",
        checked_by="Ben Operator",
        performance_id=perfs["evening"],
    )
    assert failed["dropped_approval"] is True
    assert lasers.get_show(conn, "SHOW1")["status"] == "risk_assessed"
    report = lasers.performance_readiness(conn, "SHOW1", perfs["evening"])
    assert "show_not_approved" in blocker_codes(report)
    assert "check_failing" in blocker_codes(report)
    # Retest passes, show re-approved: the latest check governs.
    lasers.add_check(
        conn,
        ACTOR,
        code="chk-scanfail3",
        show_code="SHOW1",
        kind="scan_fail_test",
        result="pass",
        checked_at="2026-03-02T18:45",
        checked_by="Ben Operator",
        performance_id=perfs["evening"],
    )
    lasers.approve_show(conn, ACTOR, "SHOW1", as_of="2026-03-02", approver="Mia Manager")
    assert lasers.performance_readiness(conn, "SHOW1", perfs["evening"])["ready"] is True


# ---------------------------------------------------------------- incidents


def test_incident_lifecycle_and_blocking(conn: sqlite3.Connection) -> None:
    house(conn)
    fleet(conn)
    rigged_show(conn)
    with pytest.raises(ValidationError) as exc:
        lasers.add_incident(
            conn,
            ACTOR,
            code="inc-x",
            reported_by="Ben Operator",
            severity="low",
            description="Something happened somewhere",
        )
    assert exc.value.code == "incident_unattached"
    made = lasers.add_incident(
        conn,
        ACTOR,
        code="inc-1",
        reported_by="Ben Operator",
        severity="high",
        description="Beam clipped the proscenium",
        show_code="SHOW1",
    )
    assert made["status"] == "open"
    assert made["dropped_shows"] == []
    report = lasers.readiness(conn, "SHOW1", as_of="2026-03-01")
    assert blocker_codes(report) == ["open_incidents"]
    with pytest.raises(StateError):
        lasers.approve_show(conn, ACTOR, "SHOW1", as_of="2026-03-01")
    reviewed = lasers.review_incident(conn, ACTOR, "INC-1")
    assert reviewed["status"] == "under_review"
    with pytest.raises(StateError):
        lasers.review_incident(conn, ACTOR, "INC-1")
    # The reporter does not resolve their own incident.
    with pytest.raises(StateError) as exc:
        lasers.resolve_incident(
            conn,
            ACTOR,
            "INC-1",
            resolution="Masking refitted",
            resolved_by="ben operator",
        )
    assert exc.value.code == "resolver_is_reporter"
    resolved = lasers.resolve_incident(
        conn,
        ACTOR,
        "INC-1",
        resolution="Masking refitted and re-measured",
        resolved_by="Ada Safety",
    )
    assert resolved["status"] == "resolved"
    with pytest.raises(StateError):
        lasers.resolve_incident(conn, ACTOR, "INC-1", resolution="Again")
    assert lasers.readiness(conn, "SHOW1", as_of="2026-03-01")["ready"] is True
    assert len(lasers.list_incidents(conn, status="resolved")) == 1
    assert len(lasers.list_incidents(conn, show_code="SHOW1", severity="high")) == 1


def test_critical_incident_drops_approval(conn: sqlite3.Connection) -> None:
    house(conn)
    fleet(conn)
    approved_show(conn)
    # Unit-linked: every approved show cueing that unit drops.
    made = lasers.add_incident(
        conn,
        ACTOR,
        code="inc-crit",
        reported_by="Ben Operator",
        severity="critical",
        description="Scan mirror stalled at full power",
        unit_code="SCAN1",
    )
    assert made["dropped_shows"] == ["SHOW1"]
    assert lasers.get_show(conn, "SHOW1")["status"] == "risk_assessed"
    # A non-critical incident does not drop, but still blocks.
    lasers.resolve_incident(
        conn, ACTOR, "INC-CRIT", resolution="Mirror replaced", resolved_by="Ada Safety"
    )
    lasers.approve_show(conn, ACTOR, "SHOW1", as_of="2026-03-02", approver="Mia Manager")
    lasers.add_incident(
        conn,
        ACTOR,
        code="inc-low",
        reported_by="Ben Operator",
        severity="low",
        description="Label peeling",
        unit_code="SCAN1",
    )
    assert lasers.get_show(conn, "SHOW1")["status"] == "approved"
    report = lasers.readiness(conn, "SHOW1", as_of="2026-03-02")
    assert blocker_codes(report) == ["open_incidents"]


# -------------------------------------------------------------- maintenance


def test_maintenance_unit_down_and_release(conn: sqlite3.Connection) -> None:
    house(conn)
    unit(conn)
    job = lasers.add_maintenance(
        conn,
        ACTOR,
        code="fix1",
        unit_code="BEAM1",
        kind="repair",
        scheduled_on="2026-03-05",
        cost_cents=50_000,
        technician="LaserWorks",
    )
    assert job["status"] == "scheduled"
    # Estimates are not spend.
    assert lasers.get_unit(conn, "BEAM1")["maintenance_cost_cents"] == 0
    started = lasers.start_maintenance(conn, ACTOR, "FIX1")
    assert started["unit_status"] == "maintenance"
    assert lasers.get_unit(conn, "BEAM1")["status"] == "maintenance"
    with pytest.raises(StateError):
        lasers.start_maintenance(conn, ACTOR, "FIX1")
    with pytest.raises(ValidationError) as exc:
        lasers.complete_maintenance(conn, ACTOR, "FIX1", completed_on="2026-03-04")
    assert exc.value.code == "maintenance_completed_early"
    done = lasers.complete_maintenance(
        conn, ACTOR, "FIX1", completed_on="2026-03-06", cost_cents=47_250
    )
    assert done["status"] == "done"
    assert done["unit_status"] == "active"
    view = lasers.get_unit(conn, "BEAM1")
    assert view["maintenance_cost_cents"] == 47_250
    assert view["maintenance_by_kind_cents"]["repair"] == 47_250
    with pytest.raises(StateError):
        lasers.complete_maintenance(conn, ACTOR, "FIX1", completed_on="2026-03-07")
    with pytest.raises(StateError):
        lasers.cancel_maintenance(conn, ACTOR, "FIX1")


def test_maintenance_overlap_and_cancel_release(conn: sqlite3.Connection) -> None:
    house(conn)
    unit(conn)
    for code, kind in (("job-a", "repair"), ("job-b", "alignment")):
        lasers.add_maintenance(
            conn,
            ACTOR,
            code=code,
            unit_code="BEAM1",
            kind=kind,
            scheduled_on="2026-03-05",
        )
        lasers.start_maintenance(conn, ACTOR, code)
    # Finishing one of two running jobs keeps the unit down.
    lasers.complete_maintenance(conn, ACTOR, "JOB-A", completed_on="2026-03-06")
    assert lasers.get_unit(conn, "BEAM1")["status"] == "maintenance"
    # Cancelling the last running job releases it.
    lasers.cancel_maintenance(conn, ACTOR, "JOB-B")
    assert lasers.get_unit(conn, "BEAM1")["status"] == "active"
    # Bench work does not take the unit down.
    lasers.add_maintenance(
        conn,
        ACTOR,
        code="clean1",
        unit_code="BEAM1",
        kind="optics_clean",
        scheduled_on="2026-03-07",
    )
    started = lasers.start_maintenance(conn, ACTOR, "CLEAN1")
    assert started["unit_status"] == "active"
    lasers.complete_maintenance(conn, ACTOR, "CLEAN1", completed_on="2026-03-07")
    assert len(lasers.list_maintenance(conn, unit_code="BEAM1", status="done")) == 2
    lasers.retire_unit(conn, ACTOR, "BEAM1")
    with pytest.raises(StateError) as exc:
        lasers.add_maintenance(
            conn,
            ACTOR,
            code="late",
            unit_code="BEAM1",
            kind="inspection",
            scheduled_on="2026-04-01",
        )
    assert exc.value.code == "laser_unit_retired"


def test_calibration_overdue_blocks_and_reports(conn: sqlite3.Connection) -> None:
    house(conn)
    unit(conn)
    unit(conn, "scan1", name="Scanner", laser_class="3B", max_power_mw=5)
    # Beam calibrated 2025-09-01: due 2022-02-28, overdue by March.
    lasers.add_maintenance(
        conn,
        ACTOR,
        code="cal-old",
        unit_code="BEAM1",
        kind="scan_fail_calibration",
        scheduled_on="2025-08-25",
    )
    lasers.start_maintenance(conn, ACTOR, "CAL-OLD")
    lasers.complete_maintenance(conn, ACTOR, "CAL-OLD", completed_on="2025-09-01")
    report = lasers.calibration_report(conn, as_of="2026-03-01")
    assert report["overdue_count"] == 2
    by_unit = {row["unit_code"]: row for row in report["overdue"]}
    assert by_unit["BEAM1"]["due_on"] == "2026-02-28"
    assert by_unit["BEAM1"]["days_overdue"] == 1
    assert by_unit["SCAN1"]["due_on"] is None
    assert by_unit["SCAN1"]["days_overdue"] is None
    # Overdue calibration on a cued unit blocks approval.
    show(conn, "calshow")
    lasers.add_zone(
        conn,
        ACTOR,
        code="aud-cal",
        show_code="CALSHOW",
        name="Stalls",
        kind="audience",
        min_distance_m_x10=100,
    )
    lasers.add_cue(
        conn,
        ACTOR,
        show_code="CALSHOW",
        unit_code="BEAM1",
        sequence=1,
        description="Beam",
        effect="beam",
        power_mw=100,
    )
    lasers.add_measurement(
        conn,
        ACTOR,
        code="m-cal",
        show_code="CALSHOW",
        measured_on="2026-02-25",
        measured_by="Ada Safety",
        irradiance_uw_cm2_value=5000,
        cue_sequence=1,
    )
    lasers.assess_show(conn, ACTOR, "CALSHOW", as_of="2026-03-01")
    gate = lasers.readiness(conn, "CALSHOW", as_of="2026-03-01")
    assert blocker_codes(gate) == ["calibration_overdue"]
    # Recalibrate: due 2022-08-28, gate clears; report due-soon works.
    calibrate(conn, "BEAM1", "cal-new", completed_on="2026-03-01")
    assert lasers.readiness(conn, "CALSHOW", as_of="2026-03-01")["ready"] is True
    soon = lasers.calibration_report(conn, as_of="2026-08-15", within_days=30)
    assert [row["unit_code"] for row in soon["due_soon"]] == ["BEAM1"]
    assert soon["due_soon"][0]["days_until_due"] == 13
    lasers.retire_unit(conn, ACTOR, "SCAN1")
    after = lasers.calibration_report(conn, as_of="2026-03-01")
    assert [row["unit_code"] for row in after["overdue"]] == []


# -------------------------------------------------------------------- hires


def test_hire_overlap_and_lifecycle(conn: sqlite3.Connection) -> None:
    house(conn)
    fleet(conn)
    made = lasers.add_hire(
        conn,
        ACTOR,
        code="h1",
        unit_code="BEAM1",
        hirer="Rival Theatre",
        starts_on="2026-04-10",
        ends_on="2026-04-12",
        fee_cents=90_000,
        deposit_cents=200_000,
    )
    assert made["status"] == "booked"
    # Sharing a boundary day is an overlap.
    with pytest.raises(ConflictError) as exc:
        lasers.add_hire(
            conn,
            ACTOR,
            code="h2",
            unit_code="BEAM1",
            hirer="Other",
            starts_on="2026-04-12",
            ends_on="2026-04-14",
        )
    assert exc.value.code == "laser_hire_overlap"
    lasers.add_hire(
        conn,
        ACTOR,
        code="h2",
        unit_code="BEAM1",
        hirer="Other",
        starts_on="2026-04-13",
        ends_on="2026-04-14",
        fee_cents=10_000,
    )
    with pytest.raises(ValidationError):
        lasers.add_hire(
            conn,
            ACTOR,
            code="h3",
            unit_code="SCAN1",
            hirer="Other",
            starts_on="2026-04-14",
            ends_on="2026-04-13",
        )
    with pytest.raises(StateError):
        lasers.hire_return(conn, ACTOR, "H1", condition_in="good")
    out = lasers.hire_out(conn, ACTOR, "H1")
    assert out["status"] == "out"
    with pytest.raises(StateError):
        lasers.hire_cancel(conn, ACTOR, "H1")
    back = lasers.hire_return(conn, ACTOR, "H1", condition_in="worn")
    assert back["status"] == "returned"
    assert back["incident_code"] is None
    assert lasers.get_unit(conn, "BEAM1")["status"] == "active"
    cancelled = lasers.hire_cancel(conn, ACTOR, "H2")
    assert cancelled["status"] == "cancelled"
    # A cancelled window frees the unit for the same dates.
    lasers.add_hire(
        conn,
        ACTOR,
        code="h4",
        unit_code="BEAM1",
        hirer="Other",
        starts_on="2026-04-13",
        ends_on="2026-04-14",
    )
    assert len(lasers.list_hires(conn, unit_code="BEAM1")) == 3
    assert len(lasers.list_hires(conn, status="booked")) == 1


def test_hire_refusals_and_damaged_return(conn: sqlite3.Connection) -> None:
    house(conn)
    fleet(conn)
    lasers.add_maintenance(
        conn,
        ACTOR,
        code="fix-scan",
        unit_code="SCAN1",
        kind="repair",
        scheduled_on="2026-03-05",
    )
    lasers.start_maintenance(conn, ACTOR, "FIX-SCAN")
    with pytest.raises(StateError) as exc:
        lasers.add_hire(
            conn,
            ACTOR,
            code="h1",
            unit_code="SCAN1",
            hirer="Rival",
            starts_on="2026-04-01",
            ends_on="2026-04-02",
        )
    assert exc.value.code == "laser_unit_not_active"
    lasers.complete_maintenance(conn, ACTOR, "FIX-SCAN", completed_on="2026-03-06")
    lasers.add_hire(
        conn,
        ACTOR,
        code="h1",
        unit_code="SCAN1",
        hirer="Rival Theatre",
        starts_on="2026-04-01",
        ends_on="2026-04-02",
        fee_cents=15_000,
        deposit_cents=50_000,
    )
    lasers.hire_out(conn, ACTOR, "H1")
    back = lasers.hire_return(conn, ACTOR, "H1", condition_in="damaged")
    assert back["incident_code"] == "INC-H1"
    assert back["unit_status"] == "maintenance"
    incident = lasers.list_incidents(conn, unit_code="SCAN1")[0]
    assert incident["severity"] == "medium"
    assert incident["reported_by"] == ACTOR
    assert incident["status"] == "open"
    # The actor who reported it cannot resolve it; Ada can.
    with pytest.raises(StateError):
        lasers.resolve_incident(conn, ACTOR, "INC-H1", resolution="Fixed")
    lasers.resolve_incident(
        conn,
        ACTOR,
        "INC-H1",
        resolution="Scanner head replaced",
        resolved_by="Ada Safety",
    )
    # A booked unit that goes into maintenance cannot go out.
    lasers.add_hire(
        conn,
        ACTOR,
        code="h2",
        unit_code="BEAM1",
        hirer="Rival",
        starts_on="2026-05-01",
        ends_on="2026-05-02",
    )
    lasers.add_maintenance(
        conn,
        ACTOR,
        code="fix-beam",
        unit_code="BEAM1",
        kind="alignment",
        scheduled_on="2026-04-20",
    )
    lasers.start_maintenance(conn, ACTOR, "FIX-BEAM")
    with pytest.raises(StateError) as exc:
        lasers.hire_out(conn, ACTOR, "H2")
    assert exc.value.code == "laser_unit_not_active"


# ------------------------------------------------------- readiness warnings


def test_readiness_warnings(conn: sqlite3.Connection) -> None:
    house(conn)
    fleet(conn)
    # LSO ticket and beam calibration both run out inside 30 days
    # of 2022-03-01 in this variant: rebuild the pieces by hand.
    lasers.add_operator(
        conn,
        ACTOR,
        code="lso-mia",
        person_code="MIA",
        role="lso",
        certified_on="2025-03-25",
        expires_on="2026-03-25",
    )
    show(conn, "warnshow", lso_code="MIA")
    lasers.add_zone(
        conn,
        ACTOR,
        code="aud-warn",
        show_code="WARNSHOW",
        name="Stalls",
        kind="audience",
        min_distance_m_x10=100,
    )
    # 2600 mW is over 80% of the 3000 mW unit maximum.
    lasers.add_cue(
        conn,
        ACTOR,
        show_code="WARNSHOW",
        unit_code="BEAM1",
        sequence=1,
        description="Big beam",
        effect="beam",
        power_mw=2600,
    )
    # 9500 is within 10% of the 10000 stage limit.
    lasers.add_measurement(
        conn,
        ACTOR,
        code="m-warn",
        show_code="WARNSHOW",
        measured_on="2026-02-25",
        measured_by="Mia Manager",
        irradiance_uw_cm2_value=9500,
        cue_sequence=1,
    )
    lasers.assess_show(conn, ACTOR, "WARNSHOW", as_of="2026-03-01")
    report = lasers.readiness(conn, "WARNSHOW", as_of="2026-03-01")
    assert report["ready"] is True  # warnings never block
    codes = [warning["code"] for warning in report["warnings"]]
    assert "cue_near_unit_max" in codes
    assert "measurement_near_limit" in codes
    assert "lso_certification_expiring" in codes


def test_readiness_computed_and_zone_blockers(conn: sqlite3.Connection) -> None:
    house(conn)
    fleet(conn)
    # 5 mW over the audience at 10 m computes 3767 > 2500: blocked
    # even though the recorded measurement claims a pass.
    show(conn, "hotshow")
    lasers.add_zone(
        conn,
        ACTOR,
        code="aud-hot",
        show_code="HOTSHOW",
        name="Stalls",
        kind="audience",
        min_distance_m_x10=100,
    )
    lasers.add_cue(
        conn,
        ACTOR,
        show_code="HOTSHOW",
        unit_code="SCAN1",
        sequence=1,
        description="Hot fan",
        effect="fan",
        power_mw=5,
        target_zone="audience",
    )
    lasers.add_measurement(
        conn,
        ACTOR,
        code="m-hot",
        show_code="HOTSHOW",
        measured_on="2026-02-25",
        measured_by="Ada Safety",
        irradiance_uw_cm2_value=2000,
        cue_sequence=1,
    )
    lasers.assess_show(conn, ACTOR, "HOTSHOW", as_of="2026-03-01")
    report = lasers.readiness(conn, "HOTSHOW", as_of="2026-03-01")
    assert blocker_codes(report) == ["computed_over_audience_limit"]
    assert report["cues"][0]["computed_audience_uw_cm2"] == 3767
    # An audience cue with no audience zone cannot be judged.
    show(conn, "nozone")
    lasers.add_zone(
        conn,
        ACTOR,
        code="stg-nozone",
        show_code="NOZONE",
        name="Stage",
        kind="stage",
        min_distance_m_x10=50,
    )
    lasers.add_cue(
        conn,
        ACTOR,
        show_code="NOZONE",
        unit_code="SCAN1",
        sequence=1,
        description="Fan",
        effect="fan",
        power_mw=3,
        target_zone="audience",
    )
    lasers.add_measurement(
        conn,
        ACTOR,
        code="m-nozone",
        show_code="NOZONE",
        measured_on="2026-02-25",
        measured_by="Ada Safety",
        irradiance_uw_cm2_value=2000,
        cue_sequence=1,
    )
    lasers.assess_show(conn, ACTOR, "NOZONE", as_of="2026-03-01")
    report = lasers.readiness(conn, "NOZONE", as_of="2026-03-01")
    assert blocker_codes(report) == ["no_audience_zone"]
    # A draft show reports itself unassessed alongside other gaps.
    show(conn, "drafty2", lso_code=None)
    report = lasers.readiness(conn, "DRAFTY2", as_of="2026-03-01")
    assert "show_not_assessed" in blocker_codes(report)
    assert "no_lso" in blocker_codes(report)
    assert "no_cues" in blocker_codes(report)


def test_readiness_unit_on_hire_blocks(conn: sqlite3.Connection) -> None:
    house(conn)
    fleet(conn)
    approved_show(conn)
    lasers.add_hire(
        conn,
        ACTOR,
        code="h-out",
        unit_code="BEAM1",
        hirer="Rival Theatre",
        starts_on="2026-03-01",
        ends_on="2026-03-05",
    )
    lasers.hire_out(conn, ACTOR, "H-OUT")
    report = lasers.readiness(conn, "SHOW1", as_of="2026-03-02")
    assert blocker_codes(report) == ["cue_unit_on_hire"]
    # The day after it comes home the gate clears again.
    lasers.hire_return(conn, ACTOR, "H-OUT", condition_in="good")
    assert lasers.readiness(conn, "SHOW1", as_of="2026-03-02")["ready"] is True


# ------------------------------------------------------------------- digest


def test_digest_numbers(conn: sqlite3.Connection) -> None:
    house(conn)
    fleet(conn)
    approved_show(conn)
    show(conn, "drafty")
    unit(conn, "old1", name="Old Projector", max_power_mw=100, purchase_cost_cents=10_000)
    lasers.retire_unit(conn, ACTOR, "OLD1")
    lasers.add_incident(
        conn,
        ACTOR,
        code="inc-crit",
        reported_by="Ben Operator",
        severity="critical",
        description="E-stop failed to cut output",
        unit_code="OLD1",
    )
    lasers.add_incident(
        conn,
        ACTOR,
        code="inc-low",
        reported_by="Ben Operator",
        severity="low",
        description="Label peeling",
        unit_code="BEAM1",
    )
    lasers.add_hire(
        conn,
        ACTOR,
        code="h-late",
        unit_code="SCAN1",
        hirer="Rival Theatre",
        starts_on="2026-02-20",
        ends_on="2026-02-25",
        fee_cents=15_000,
        deposit_cents=50_000,
    )
    lasers.hire_out(conn, ACTOR, "H-LATE")
    lasers.add_hire(
        conn,
        ACTOR,
        code="h-booked",
        unit_code="BEAM1",
        hirer="Other",
        starts_on="2026-04-01",
        ends_on="2026-04-02",
        fee_cents=90_000,
        deposit_cents=200_000,
    )
    data = lasers.digest(conn, as_of="2026-03-01")
    assert data["unit_counts"] == {"active": 2, "maintenance": 0, "retired": 1}
    assert data["fleet_value_cents"] == 530_000  # retired unit excluded
    assert data["show_counts"]["approved"] == 1
    assert data["show_counts"]["draft"] == 1
    # Completed calibrations only: 12500 + 7500.
    assert data["maintenance_spend_cents"] == 20_000
    assert data["maintenance_by_kind_cents"]["scan_fail_calibration"] == 20_000
    assert data["open_incidents_by_severity"]["critical"] == 1
    assert data["open_incidents_by_severity"]["low"] == 1
    # Ben's operator ticket expires 2022-03-20, inside 30 days.
    assert [row["code"] for row in data["expiring_certifications"]] == ["OP-BEN"]
    assert data["expiring_certifications"][0]["days_until_expiry"] == 19
    assert data["expired_certification_count"] == 0
    assert data["overdue_calibration_count"] == 0
    assert data["hires_out_count"] == 1
    assert data["overdue_hire_count"] == 1
    assert data["overdue_hires"][0]["days_overdue"] == 4
    assert data["live_hire_fee_cents"] == 105_000
    assert data["live_hire_deposit_cents"] == 250_000
    # Draft show not ready; approved show blocked by the open low
    # incident on its beam unit.
    assert data["shows_not_ready_count"] == 2
    assert data["approved_blocked_count"] == 1
    # Attention: 1 critical + 0 calibration + 1 overdue hire + 1
    # approved-but-blocked.
    assert data["attention_count"] == 3


def test_digest_quiet_house(conn: sqlite3.Connection) -> None:
    house(conn)
    fleet(conn)
    approved_show(conn)
    data = lasers.digest(conn, as_of="2026-03-01")
    assert data["attention_count"] == 0
    assert data["shows_not_ready_count"] == 0
    assert data["open_incident_count"] == 0
    # After Ben's ticket and both calibrations run out, attention
    # counts the two overdue calibrations and the blocked approval.
    later = lasers.digest(conn, as_of="2026-09-01")
    assert later["expired_certification_count"] == 1
    assert later["overdue_calibration_count"] == 2
    assert later["approved_blocked_count"] == 1
    assert later["attention_count"] == 3


# ------------------------------------------------------- migration / export


def test_migration_from_schema_85(tmp_path: Path) -> None:
    path = tmp_path / "old.db"
    raw = sqlite3.connect(path, isolation_level=None)
    for number, script in MIGRATIONS:
        if number > 85:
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
        assert current_version(conn) == SCHEMA_VERSION >= 86
        tables = {
            row["name"]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            ).fetchall()
        }
        assert set(LASER_TABLES) <= tables
        assert conn.execute("SELECT code FROM venues").fetchone()["code"] == "GRAND"
    finally:
        conn.close()


def test_portability_tables(conn: sqlite3.Connection) -> None:
    assert set(LASER_TABLES) <= set(portability.EXPORT_TABLES)


# ----------------------------------------------------------------------- CLI


def test_cli_round_trip(run: Callable[..., int], capsys: pytest.CaptureFixture[str]) -> None:
    assert run("venue", "add", "grand", "Grand Theatre") == 0
    assert run("stage", "add", "GRAND", "main", "Main Stage") == 0
    assert run("production", "add", "hamlet", "Hamlet", "--runtime-minutes", "120") == 0
    assert run("production", "status", "HAMLET", "approved") == 0
    for code, name in (("ada", "Ada Safety"), ("ben", "Ben Operator")):
        assert run("person", "add", code, name, f"{code}@example.com") == 0
    assert run("performance", "add", "HAMLET", "GRAND", "MAIN", "2026-03-02T19:30") == 0
    assert run("lasers", "operator-add", "lso-ada", "ada", "lso", "2026-01-01", "2027-01-01") == 0
    assert (
        run(
            "lasers",
            "unit-add",
            "beam1",
            "Main Beam",
            "4",
            "532",
            "3000",
            "--purchase-cost",
            "4500.00",
        )
        == 0
    )
    assert (
        run(
            "lasers",
            "unit-add",
            "scan1",
            "Scanner",
            "3B",
            "450",
            "5",
            "--purchase-cost",
            "800.00",
        )
        == 0
    )
    for unit_code in ("beam1", "scan1"):
        assert (
            run(
                "lasers",
                "maintenance-add",
                f"cal-{unit_code}",
                unit_code,
                "scan_fail_calibration",
                "2026-01-20",
                "--cost",
                "100.00",
            )
            == 0
        )
        assert run("lasers", "maintenance-start", f"cal-{unit_code}") == 0
        assert (
            run(
                "lasers",
                "maintenance-complete",
                f"cal-{unit_code}",
                "2026-02-01",
                "--cost",
                "125.00",
            )
            == 0
        )
    assert (
        run(
            "lasers",
            "show-add",
            "show1",
            "hamlet",
            "Ghost Beams",
            "--audience-scanning",
            "--lso",
            "ada",
        )
        == 0
    )
    assert run("lasers", "zone-add", "aud1", "show1", "Stalls", "audience", "100") == 0
    assert run("lasers", "zone-add", "stg1", "show1", "Stage", "stage", "50") == 0
    assert run("lasers", "cue-add", "show1", "beam1", "1", "Ghost reveal", "beam", "1000") == 0
    assert (
        run(
            "lasers",
            "cue-add",
            "show1",
            "scan1",
            "2",
            "Audience fan",
            "fan",
            "3",
            "--target-zone",
            "audience",
        )
        == 0
    )
    # Unmeasured: readiness and approval answer 1.
    assert run("lasers", "show-assess", "show1", "2026-03-01") == 0
    assert run("lasers", "readiness", "show1", "2026-03-01") == 1
    assert run("lasers", "show-approve", "show1", "2026-03-01") == 1
    assert (
        run(
            "lasers",
            "measurement-add",
            "m1",
            "show1",
            "2026-02-25",
            "Ada Safety",
            "8000",
            "--cue-sequence",
            "1",
        )
        == 0
    )
    assert (
        run(
            "lasers",
            "measurement-add",
            "m2",
            "show1",
            "2026-02-25",
            "Ada Safety",
            "2000",
            "--cue-sequence",
            "2",
            "--zone",
            "aud1",
        )
        == 0
    )
    assert run("lasers", "readiness", "show1", "2026-03-01") == 0
    # The actor is Sam Stage, not the LSO: approval goes through.
    assert run("lasers", "show-approve", "show1", "2026-03-01") == 0
    assert run("lasers", "performance-readiness", "show1", "1") == 1  # no checks yet
    for kind in lasers.CHECK_KINDS:
        assert (
            run(
                "lasers",
                "check-add",
                f"chk-{kind}",
                "show1",
                kind,
                "pass",
                "2026-03-02T18:00",
                "Ben Operator",
                "--performance",
                "1",
            )
            == 0
        )
    assert run("lasers", "performance-readiness", "show1", "1") == 0
    assert run("lasers", "calibration-report", "2026-03-01") == 0
    assert run("lasers", "calibration-report", "2026-09-01") == 1
    assert run("lasers", "digest", "2026-03-01") == 0
    assert run("lasers", "digest", "2026-09-01") == 1
    capsys.readouterr()
    assert run("--json", "lasers", "show-show", "show1") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["status"] == "approved"
    assert payload["cue_count"] == 2
    assert payload["cues"][1]["power_mw"] == 3
    assert run("--json", "lasers", "unit-show", "beam1") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["nohd_m_x10"] == 3879
    assert payload["purchase_cost_cents"] == 450_000
    assert payload["maintenance_cost_cents"] == 12_500
    for argv in (
        ("lasers", "units"),
        ("lasers", "operators"),
        ("lasers", "shows"),
        ("lasers", "cues", "--show", "show1"),
        ("lasers", "zones", "--show", "show1"),
        ("lasers", "measurements", "--show", "show1"),
        ("lasers", "checks", "--show", "show1"),
        ("lasers", "incidents"),
        ("lasers", "maintenance"),
        ("lasers", "hires"),
    ):
        assert run(*argv) == 0, argv
    assert run("lasers", "unit-show", "nope") == 1
    assert run("lasers", "unit-add", "x", "X", "4", "100", "10") == 2


def test_cli_incident_hire_and_cancel_paths(
    run: Callable[..., int], capsys: pytest.CaptureFixture[str]
) -> None:
    assert run("venue", "add", "grand", "Grand Theatre") == 0
    assert run("stage", "add", "GRAND", "main", "Main Stage") == 0
    assert run("production", "add", "hamlet", "Hamlet") == 0
    assert run("production", "status", "HAMLET", "approved") == 0
    assert run("person", "add", "ada", "Ada Safety", "ada@example.com") == 0
    assert run("lasers", "unit-add", "beam1", "Main Beam", "4", "532", "3000") == 0
    assert (
        run(
            "lasers",
            "hire-add",
            "h1",
            "beam1",
            "Rival Theatre",
            "2026-04-01",
            "2026-04-02",
            "--fee",
            "900.00",
            "--deposit",
            "2000.00",
        )
        == 0
    )
    assert run("lasers", "hire-out", "h1") == 0
    assert run("lasers", "hire-return", "h1", "damaged") == 0
    capsys.readouterr()
    assert run("--json", "lasers", "incidents") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload[0]["code"] == "INC-H1"
    assert payload[0]["severity"] == "medium"
    assert run("lasers", "incident-review", "inc-h1") == 0
    # Sam Stage reported it (the actor); Ada resolves.
    assert run("lasers", "incident-resolve", "inc-h1", "Head replaced") == 1
    assert (
        run(
            "lasers",
            "incident-resolve",
            "inc-h1",
            "Head replaced",
            "--resolved-by",
            "Ada Safety",
        )
        == 0
    )
    assert run("lasers", "maintenance-add", "fix1", "beam1", "repair", "2026-04-05") == 0
    assert run("lasers", "maintenance-cancel", "fix1") == 0
    assert run("lasers", "operator-add", "lso-ada", "ada", "lso", "2026-01-01", "2027-01-01") == 0
    assert run("lasers", "operator-suspend", "lso-ada") == 0
    assert run("lasers", "operator-reactivate", "lso-ada", "2026-03-01") == 0
    assert run("lasers", "show-add", "show1", "hamlet", "Ghost Beams") == 0
    assert run("lasers", "show-lso", "show1", "ada", "--as-of", "2026-03-01") == 0
    assert run("lasers", "show-retire", "show1") == 0
    assert run("lasers", "unit-retire", "beam1") == 0
    capsys.readouterr()
    assert run("--json", "lasers", "units") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload[0]["status"] == "retired"
