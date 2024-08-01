"""Safety: risk scoring, approval gates, actions, inspections, report."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable

import pytest

from cuelight import safety, venues
from cuelight.errors import ConflictError, NotFoundError, StateError, ValidationError
from tests.conftest import ACTOR
from tests.test_show import add_person, make_house


def make_assessment(conn: sqlite3.Connection, code: str = "RA-HAMLET") -> dict:
    return safety.add_assessment(
        conn,
        ACTOR,
        code=code,
        title="Hamlet at the Grand",
        production_code="HAMLET",
        venue_code="GRAND",
        assessor_name="Sam Stage",
        review_due_on="2027-01-15",
    )


def test_risk_bands() -> None:
    assert safety.risk_band(1) == "low"
    assert safety.risk_band(4) == "low"
    assert safety.risk_band(5) == "medium"
    assert safety.risk_band(9) == "medium"
    assert safety.risk_band(10) == "high"
    assert safety.risk_band(16) == "high"
    assert safety.risk_band(17) == "extreme"
    assert safety.risk_band(25) == "extreme"
    with pytest.raises(ValidationError):
        safety.risk_band(0)
    with pytest.raises(ValidationError):
        safety.risk_band(26)


def test_assessment_scope_and_uniqueness(conn: sqlite3.Connection) -> None:
    make_house(conn)
    with pytest.raises(ValidationError):  # neither production nor venue
        safety.add_assessment(conn, ACTOR, code="RA-X", title="Unscoped")
    venue_only = safety.add_assessment(
        conn, ACTOR, code="RA-GRAND", title="House", venue_code="GRAND"
    )
    assert venue_only["production_code"] is None
    assert venue_only["status"] == "draft"
    assert venue_only["worst_residual_band"] is None
    with pytest.raises(ConflictError):
        safety.add_assessment(conn, ACTOR, code="ra-grand", title="Again", venue_code="GRAND")
    with pytest.raises(NotFoundError):
        safety.add_assessment(conn, ACTOR, code="RA-Y", title="Nope", production_code="NOPE")
    with pytest.raises(ValidationError):
        safety.add_assessment(
            conn,
            ACTOR,
            code="RA-Z",
            title="Bad date",
            venue_code="GRAND",
            review_due_on="15/01/2027",
        )
    listed = safety.list_assessments(conn, venue_code="GRAND", status="draft")
    assert [row["code"] for row in listed] == ["RA-GRAND"]
    assert safety.list_assessments(conn, production_code="HAMLET") == []
    with pytest.raises(ValidationError):
        safety.list_assessments(conn, status="bogus")
    with pytest.raises(NotFoundError):
        safety.get_assessment(conn, 999)


def test_hazard_scoring_and_residual_rules(conn: sqlite3.Connection) -> None:
    make_house(conn)
    add_person(conn, "RIG", "technician")
    assessment = make_assessment(conn)
    hazard = safety.add_hazard(
        conn,
        ACTOR,
        assessment_id=int(assessment["id"]),
        category="rigging",
        description="Flown flat over the stalls",
        likelihood=4,
        severity=5,
        who_at_risk="audience",
        controls="Secondary safeties, daily check",
        residual_likelihood=1,
        residual_severity=5,
        owner_code="RIG",
    )
    assert hazard["inherent_score"] == 20
    assert hazard["inherent_band"] == "extreme"
    assert hazard["residual_score"] == 5
    assert hazard["residual_band"] == "medium"
    assert hazard["owner_code"] == "RIG"
    unassessed = safety.add_hazard(
        conn,
        ACTOR,
        assessment_id=int(assessment["id"]),
        category="fire",
        description="Candles in act 2",
        likelihood=2,
        severity=4,
    )
    assert unassessed["residual_assessed"] is False
    assert unassessed["residual_score"] == 8  # inherent until reassessed
    with pytest.raises(ValidationError):  # residual above inherent axis
        safety.add_hazard(
            conn,
            ACTOR,
            assessment_id=int(assessment["id"]),
            category="fire",
            description="x",
            likelihood=2,
            severity=4,
            residual_likelihood=3,
            residual_severity=4,
        )
    with pytest.raises(ValidationError):  # half a residual
        safety.add_hazard(
            conn,
            ACTOR,
            assessment_id=int(assessment["id"]),
            category="fire",
            description="x",
            likelihood=2,
            severity=4,
            residual_likelihood=1,
        )
    with pytest.raises(ValidationError):  # off the matrix
        safety.add_hazard(
            conn,
            ACTOR,
            assessment_id=int(assessment["id"]),
            category="fire",
            description="x",
            likelihood=6,
            severity=4,
        )
    with pytest.raises(ValidationError):
        safety.add_hazard(
            conn,
            ACTOR,
            assessment_id=int(assessment["id"]),
            category="aliens",
            description="x",
            likelihood=2,
            severity=4,
        )
    reassessed = safety.reassess_hazard(
        conn,
        ACTOR,
        int(unassessed["id"]),
        residual_likelihood=1,
        residual_severity=4,
        controls="LED candles",
    )
    assert reassessed["residual_band"] == "low"
    assert reassessed["controls"] == "LED candles"
    with pytest.raises(ValidationError):
        safety.reassess_hazard(
            conn, ACTOR, int(unassessed["id"]), residual_likelihood=1, residual_severity=5
        )
    assert len(safety.list_hazards(conn, band="medium")) == 1
    assert len(safety.list_hazards(conn, category="fire")) == 1
    assert len(safety.list_hazards(conn, status="open")) == 2
    view = safety.get_assessment(conn, int(assessment["id"]))
    assert view["hazard_count"] == 2
    assert view["open_hazard_count"] == 2
    assert view["worst_residual_band"] == "medium"
    with pytest.raises(NotFoundError):
        safety.get_hazard(conn, 999)


def test_approval_gates(conn: sqlite3.Connection) -> None:
    make_house(conn)
    assessment = make_assessment(conn)
    aid = int(assessment["id"])
    with pytest.raises(StateError):  # draft cannot jump to approved
        safety.set_assessment_status(conn, ACTOR, aid, "approved")
    safety.set_assessment_status(conn, ACTOR, aid, "in_review")
    with pytest.raises(ConflictError):  # no hazards yet
        safety.set_assessment_status(conn, ACTOR, aid, "approved")
    extreme = safety.add_hazard(
        conn,
        ACTOR,
        assessment_id=aid,
        category="pyrotechnics",
        description="Flash pots near drapes",
        likelihood=5,
        severity=5,
        controls="Exclusion zone",
    )
    with pytest.raises(ConflictError):  # open extreme residual (unassessed)
        safety.set_assessment_status(conn, ACTOR, aid, "approved")
    safety.reassess_hazard(
        conn, ACTOR, int(extreme["id"]), residual_likelihood=4, residual_severity=5
    )
    with pytest.raises(ConflictError):  # still extreme at 20
        safety.set_assessment_status(conn, ACTOR, aid, "approved")
    # Accepting the extreme hazard with a note clears the block.
    with pytest.raises(ValidationError):
        safety.set_hazard_status(conn, ACTOR, int(extreme["id"]), "accepted")
    safety.set_hazard_status(
        conn,
        ACTOR,
        int(extreme["id"]),
        "accepted",
        note="Production manager accepts; licensed operator only",
    )
    high = safety.add_hazard(
        conn,
        ACTOR,
        assessment_id=aid,
        category="working_at_height",
        description="Focusing from the bridge",
        likelihood=3,
        severity=4,
    )
    with pytest.raises(ConflictError):  # high residual, no controls
        safety.set_assessment_status(conn, ACTOR, aid, "approved")
    safety.reassess_hazard(
        conn,
        ACTOR,
        int(high["id"]),
        residual_likelihood=2,
        residual_severity=4,
        controls="Harness and rescue plan",
    )
    approved = safety.set_assessment_status(
        conn, ACTOR, aid, "approved", note="Signed off", on="2026-09-20"
    )
    assert approved["approved_on"] == "2026-09-20"
    assert approved["approved_by"] == ACTOR
    with pytest.raises(StateError):  # frozen for new hazards
        safety.add_hazard(
            conn,
            ACTOR,
            assessment_id=aid,
            category="crowd",
            description="Late",
            likelihood=1,
            severity=1,
        )
    with pytest.raises(StateError):  # and for reassessment
        safety.reassess_hazard(
            conn, ACTOR, int(high["id"]), residual_likelihood=1, residual_severity=4
        )
    with pytest.raises(StateError):  # review not due yet
        safety.set_assessment_status(conn, ACTOR, aid, "expired", on="2026-12-01")
    expired = safety.set_assessment_status(conn, ACTOR, aid, "expired", on="2027-01-15")
    assert expired["status"] == "expired"
    with pytest.raises(StateError):  # terminal
        safety.set_assessment_status(conn, ACTOR, aid, "draft")


def test_rejection_and_supersede(conn: sqlite3.Connection) -> None:
    make_house(conn)
    assessment = make_assessment(conn)
    aid = int(assessment["id"])
    safety.add_hazard(
        conn,
        ACTOR,
        assessment_id=aid,
        category="crowd",
        description="Stage door queue",
        likelihood=2,
        severity=2,
        controls="Barriers",
        residual_likelihood=1,
        residual_severity=2,
    )
    safety.set_assessment_status(conn, ACTOR, aid, "in_review")
    with pytest.raises(ValidationError):  # rejection needs a reason
        safety.set_assessment_status(conn, ACTOR, aid, "rejected")
    rejected = safety.set_assessment_status(
        conn, ACTOR, aid, "rejected", note="Needs the fire officer's input"
    )
    assert rejected["decision_note"] == "Needs the fire officer's input"
    with pytest.raises(StateError):  # rejected must go back to draft first
        safety.set_assessment_status(conn, ACTOR, aid, "in_review")
    safety.set_assessment_status(conn, ACTOR, aid, "draft")
    safety.set_assessment_status(conn, ACTOR, aid, "in_review")
    safety.set_assessment_status(conn, ACTOR, aid, "approved", on="2026-09-20")
    superseded = safety.set_assessment_status(conn, ACTOR, aid, "superseded")
    assert superseded["status"] == "superseded"


def test_hazard_lifecycle(conn: sqlite3.Connection) -> None:
    make_house(conn)
    assessment = make_assessment(conn)
    aid = int(assessment["id"])
    hazard = safety.add_hazard(
        conn,
        ACTOR,
        assessment_id=aid,
        category="electrical",
        description="Trailing cable across the wing",
        likelihood=3,
        severity=3,
    )
    hid = int(hazard["id"])
    with pytest.raises(StateError):  # mitigated needs residual scores
        safety.set_hazard_status(conn, ACTOR, hid, "mitigated")
    safety.reassess_hazard(conn, ACTOR, hid, residual_likelihood=1, residual_severity=3)
    with pytest.raises(StateError):  # and controls
        safety.set_hazard_status(conn, ACTOR, hid, "mitigated")
    safety.reassess_hazard(
        conn,
        ACTOR,
        hid,
        residual_likelihood=1,
        residual_severity=3,
        controls="Cable ramp and tape",
    )
    assert safety.set_hazard_status(conn, ACTOR, hid, "mitigated")["status"] == "mitigated"
    assert safety.set_hazard_status(conn, ACTOR, hid, "closed")["status"] == "closed"
    with pytest.raises(StateError):
        safety.set_hazard_status(conn, ACTOR, hid, "mitigated")
    assert safety.set_hazard_status(conn, ACTOR, hid, "open")["status"] == "open"
    severe = safety.add_hazard(
        conn,
        ACTOR,
        assessment_id=aid,
        category="rigging",
        description="Unrated shackles",
        likelihood=4,
        severity=4,
        controls="Quarantined",
        residual_likelihood=3,
        residual_severity=4,
    )
    with pytest.raises(StateError):  # high residual cannot close from open
        safety.set_hazard_status(conn, ACTOR, int(severe["id"]), "closed")
    with pytest.raises(ValidationError):
        safety.set_hazard_status(conn, ACTOR, hid, "bogus")


def test_corrective_actions(conn: sqlite3.Connection) -> None:
    make_house(conn)
    add_person(conn, "RIG", "technician")
    assessment = make_assessment(conn)
    hazard = safety.add_hazard(
        conn,
        ACTOR,
        assessment_id=int(assessment["id"]),
        category="rigging",
        description="Worn hemp lines",
        likelihood=3,
        severity=5,
        controls="Inspection regime",
        residual_likelihood=2,
        residual_severity=5,
    )
    hid = int(hazard["id"])
    action = safety.add_action(
        conn,
        ACTOR,
        hazard_id=hid,
        description="Replace lines 1-4",
        due_on="2026-09-25",
        assignee_code="RIG",
        priority="high",
    )
    action_id = int(action["id"])
    assert action["assignee_code"] == "RIG"
    overdue = safety.get_action(conn, action_id, as_of="2026-09-30")
    assert overdue["overdue"] is True
    assert overdue["effective_status"] == "overdue"
    assert overdue["days_overdue"] == 5
    assert safety.get_action(conn, action_id, as_of="2026-09-25")["overdue"] is False
    assert len(safety.list_actions(conn, as_of="2026-09-30", overdue_only=True)) == 1
    with pytest.raises(ValidationError):
        safety.list_actions(conn, overdue_only=True)
    assert len(safety.list_actions(conn, assignee_code="RIG")) == 1
    assert len(safety.list_actions(conn, hazard_id=hid, status="open")) == 1
    with pytest.raises(StateError):  # verify before done
        safety.verify_action(conn, "Other Person", action_id)
    assert safety.start_action(conn, ACTOR, action_id)["status"] == "in_progress"
    with pytest.raises(StateError):
        safety.start_action(conn, ACTOR, action_id)
    with pytest.raises(ValidationError):  # completion needs a note
        safety.complete_action(conn, ACTOR, action_id, note="  ")
    done = safety.complete_action(
        conn, ACTOR, action_id, note="New lines fitted and tested", on="2026-09-28"
    )
    assert done["completed_by"] == ACTOR
    with pytest.raises(ConflictError):  # no self-verification
        safety.verify_action(conn, ACTOR, action_id, on="2026-09-29")
    with pytest.raises(ValidationError):  # nor backdated verification
        safety.verify_action(conn, "Safety Officer", action_id, on="2026-09-27")
    verified = safety.verify_action(conn, "Safety Officer", action_id, on="2026-09-29")
    assert verified["status"] == "verified"
    assert verified["verified_by"] == "Safety Officer"
    spare = safety.add_action(
        conn, ACTOR, hazard_id=hid, description="Label the lines", due_on="2026-10-05"
    )
    cancelled = safety.cancel_action(conn, ACTOR, int(spare["id"]), note="Covered by the refit")
    assert cancelled["status"] == "cancelled"
    with pytest.raises(StateError):
        safety.complete_action(conn, ACTOR, int(spare["id"]), note="done")
    with pytest.raises(ValidationError):
        safety.add_action(
            conn,
            ACTOR,
            hazard_id=hid,
            description="x",
            due_on="2026-10-05",
            priority="whenever",
        )
    safety.set_hazard_status(conn, ACTOR, hid, "mitigated")
    safety.set_hazard_status(conn, ACTOR, hid, "closed")
    with pytest.raises(StateError):  # closed hazard takes no new actions
        safety.add_action(conn, ACTOR, hazard_id=hid, description="x", due_on="2026-10-05")
    with pytest.raises(NotFoundError):
        safety.get_action(conn, 999)


def test_inspections(conn: sqlite3.Connection) -> None:
    make_house(conn)
    inspection = safety.add_inspection(
        conn,
        ACTOR,
        venue_code="GRAND",
        kind="fire_alarm",
        performed_on="2026-09-01",
        next_due_on="2027-09-01",
        result="pass",
        inspector_name="City Fire",
    )
    assert inspection["venue_code"] == "GRAND"
    stage_level = safety.add_inspection(
        conn,
        ACTOR,
        venue_code="GRAND",
        stage_code="MAIN",
        kind="rigging",
        performed_on="2026-09-02",
        next_due_on="2026-12-02",
        result="pass_with_actions",
        note="Two shackles to replace",
    )
    assert stage_level["stage_code"] == "MAIN"
    with pytest.raises(ValidationError):  # next due must follow performed
        safety.add_inspection(
            conn,
            ACTOR,
            venue_code="GRAND",
            kind="electrical",
            performed_on="2026-09-01",
            next_due_on="2026-09-01",
            result="pass",
        )
    with pytest.raises(ValidationError):  # a fail must say why
        safety.add_inspection(
            conn,
            ACTOR,
            venue_code="GRAND",
            kind="seating",
            performed_on="2026-09-01",
            next_due_on="2027-09-01",
            result="fail",
        )
    with pytest.raises(NotFoundError):  # stage of another venue
        venues.add_venue(conn, ACTOR, code="ANNEX", name="Annex")
        safety.add_inspection(
            conn,
            ACTOR,
            venue_code="ANNEX",
            stage_code="MAIN",
            kind="rigging",
            performed_on="2026-09-01",
            next_due_on="2027-09-01",
            result="pass",
        )
    assert len(safety.list_inspections(conn, venue_code="GRAND")) == 2
    assert len(safety.list_inspections(conn, kind="rigging")) == 1
    assert len(safety.list_inspections(conn, result="pass")) == 1
    with pytest.raises(NotFoundError):
        safety.get_inspection(conn, 999)


def test_compliance_report(conn: sqlite3.Connection) -> None:
    make_house(conn)
    venues.add_venue(conn, ACTOR, code="ANNEX", name="Annex Studio")
    assessment = make_assessment(conn)
    aid = int(assessment["id"])
    hazard = safety.add_hazard(
        conn,
        ACTOR,
        assessment_id=aid,
        category="crowd",
        description="Foyer pinch point",
        likelihood=3,
        severity=3,
        controls="Stewards at doors",
        residual_likelihood=2,
        residual_severity=3,
    )
    safety.add_hazard(
        conn,
        ACTOR,
        assessment_id=aid,
        category="fire",
        description="Stored scenery in the dock",
        likelihood=2,
        severity=5,
        controls="Clearance lines",
        residual_likelihood=1,
        residual_severity=5,
    )
    safety.add_action(
        conn,
        ACTOR,
        hazard_id=int(hazard["id"]),
        description="Widen the rope line",
        due_on="2026-09-10",
        priority="critical",
    )
    safety.add_action(
        conn,
        ACTOR,
        hazard_id=int(hazard["id"]),
        description="Brief stewards",
        due_on="2026-12-01",
    )
    safety.set_assessment_status(conn, ACTOR, aid, "in_review")
    safety.set_assessment_status(conn, ACTOR, aid, "approved", on="2026-08-01")
    # Fire alarm at the Grand is in force but due soon; the Annex has
    # only an expired pass, and an old Grand rigging check is superseded
    # by a newer one, so it must not show as overdue.
    safety.add_inspection(
        conn,
        ACTOR,
        venue_code="GRAND",
        kind="rigging",
        performed_on="2025-09-01",
        next_due_on="2026-03-01",
        result="pass",
    )
    safety.add_inspection(
        conn,
        ACTOR,
        venue_code="GRAND",
        kind="rigging",
        performed_on="2026-09-01",
        next_due_on="2027-03-01",
        result="pass",
    )
    safety.add_inspection(
        conn,
        ACTOR,
        venue_code="GRAND",
        kind="fire_alarm",
        performed_on="2025-10-01",
        next_due_on="2026-10-01",
        result="pass",
    )
    safety.add_inspection(
        conn,
        ACTOR,
        venue_code="ANNEX",
        kind="electrical",
        performed_on="2025-01-01",
        next_due_on="2026-01-01",
        result="pass",
    )
    report = safety.compliance_report(conn, as_of="2026-09-20", due_within_days=30)
    assert report["assessments_by_status"]["approved"] == 1
    assert report["open_hazards_by_band"] == {
        "low": 0,
        "medium": 2,
        "high": 0,
        "extreme": 0,
    }
    assert [a["description"] for a in report["overdue_actions"]] == ["Widen the rope line"]
    assert report["overdue_actions"][0]["days_overdue"] == 10
    assert [i["kind"] for i in report["inspections_overdue"]] == ["electrical"]
    assert [i["kind"] for i in report["inspections_due_soon"]] == ["fire_alarm"]
    assert report["inspections_due_soon"][0]["days_until_due"] == 11
    assert report["assessments_review_overdue"] == []
    assert [v["venue_code"] for v in report["venues_without_current_pass"]] == ["ANNEX"]
    later = safety.compliance_report(conn, as_of="2027-02-01")
    assert [a["code"] for a in later["assessments_review_overdue"]] == ["RA-HAMLET"]
    # The Grand's rigging pass runs to 2027-03-01, so it is still covered.
    assert [v["venue_code"] for v in later["venues_without_current_pass"]] == ["ANNEX"]
    much_later = safety.compliance_report(conn, as_of="2027-04-01")
    assert {v["venue_code"] for v in much_later["venues_without_current_pass"]} == {
        "GRAND",
        "ANNEX",
    }
    with pytest.raises(ValidationError):
        safety.compliance_report(conn, as_of="2026-09-20", due_within_days=-1)


def test_safety_cli(run: Callable[..., int], capsys: pytest.CaptureFixture[str]) -> None:
    assert run("venue", "add", "GRAND", "Grand Theatre") == 0
    assert run("production", "add", "HAMLET", "Hamlet") == 0
    assert (
        run(
            "safety",
            "assessment-add",
            "RA-1",
            "Hamlet risk assessment",
            "--production",
            "HAMLET",
            "--venue",
            "GRAND",
            "--review-due",
            "2027-01-15",
        )
        == 0
    )
    assert (
        run(
            "safety",
            "hazard-add",
            "1",
            "rigging",
            "Flown flat",
            "4",
            "5",
            "--controls",
            "Safeties",
            "--residual-likelihood",
            "1",
            "--residual-severity",
            "5",
        )
        == 0
    )
    assert run("safety", "assessment-status", "1", "in_review") == 0
    assert run("safety", "assessment-status", "1", "approved", "--on", "2026-09-20") == 0
    assert run("safety", "assessment-list", "--status", "approved") == 0
    assert run("safety", "assessment-show", "1") == 0
    assert run("safety", "hazard-list", "--band", "medium") == 0
    assert run("safety", "action-add", "1", "Check safeties weekly", "2026-09-25") == 0
    assert run("safety", "action-list", "--as-of", "2026-09-30", "--overdue") == 0
    assert run("safety", "action-start", "1") == 0
    assert run("safety", "action-complete", "1", "--note", "Done", "--on", "2026-09-28") == 0
    assert run("safety", "action-verify", "1", "--on", "2026-09-29") == 1  # same actor
    assert run("safety", "action-verify", "1", "--on", "2026-09-29", actor="Safety Officer") == 0
    assert (
        run(
            "safety",
            "inspection-add",
            "GRAND",
            "fire_alarm",
            "2026-09-01",
            "2027-09-01",
            "pass",
            "--inspector",
            "City Fire",
        )
        == 0
    )
    assert run("safety", "inspection-list", "--venue", "GRAND") == 0
    assert run("safety", "report", "2026-09-20") == 0
    out = capsys.readouterr().out
    assert "Safety compliance as of 2026-09-20" in out
    assert run("safety", "hazard-status", "1", "mitigated") == 0
    assert run("safety", "hazard-reassess", "1", "1", "4") == 1  # approved: frozen
    assert run("safety", "action-add", "1", "Another", "2026-10-01", "--priority", "low") == 0
    assert run("safety", "action-cancel", "2", "--note", "Not needed") == 0
    assert run("safety", "assessment-add", "RA-2", "Unscoped") == 2
