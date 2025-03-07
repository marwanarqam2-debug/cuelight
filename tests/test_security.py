"""Security: licensed door staff, incidents, bans, appeals, follow-ups."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable
from datetime import date
from pathlib import Path

import pytest

from cuelight import boxoffice, portability, security, venues
from cuelight.db import MIGRATIONS, SCHEMA_VERSION, current_version
from cuelight.errors import ConflictError, NotFoundError, StateError, ValidationError
from tests.conftest import ACTOR
from tests.test_boxoffice import make_house

BANNER = "Marta Manager"
DECIDER = "Devon Director"


@pytest.fixture
def house(conn: sqlite3.Connection) -> sqlite3.Connection:
    make_house(conn)
    return conn


def staff_member(
    conn: sqlite3.Connection,
    code: str = "ds1",
    kind: str = "door_supervisor",
    *,
    expires: str = "2027-06-30",
    number: str | None = None,
) -> dict:
    return security.add_staff(
        conn,
        ACTOR,
        code=code,
        name=f"Staff {code.upper()}",
        licence_kind=kind,
        licence_number=number or f"LIC-{code.upper()}",
        licence_expires_on=expires,
        agency="SafeHands",
    )


def door_shift(conn: sqlite3.Connection, code: str = "shift1", **overrides: object) -> dict:
    values: dict[str, object] = {
        "code": code,
        "performance_id": 1,
        "starts_at": "2026-10-01T18:30",
        "ends_at": "2026-10-01T23:00",
        "requirements": {"door_supervisor": 1, "security_guard": 2, "event_steward": 1},
    }
    values.update(overrides)
    return security.create_shift(conn, ACTOR, **values)  # type: ignore[arg-type]


def incident(conn: sqlite3.Connection, code: str = "inc1", **overrides: object) -> dict:
    values: dict[str, object] = {
        "code": code,
        "venue_code": "GRAND",
        "occurred_at": "2026-10-01T20:15",
        "kind": "disorder",
        "outcome": "ejected",
        "description": "Shouting match in the stalls, refused to sit.",
        "severity": "high",
        "patron_name": "Rudy Rowdy",
        "performance_id": 1,
    }
    values.update(overrides)
    return security.add_incident(conn, ACTOR, **values)  # type: ignore[arg-type]


def ban(conn: sqlite3.Connection, code: str = "ban1", **overrides: object) -> dict:
    values: dict[str, object] = {
        "code": code,
        "venue_code": "GRAND",
        "patron_name": "Rudy Rowdy",
        "reason": "Ejected for disorder; threatened an usher.",
        "starts_on": "2026-10-02",
        "expires_on": "2027-04-01",
    }
    values.update(overrides)
    return security.create_ban(conn, BANNER, **values)  # type: ignore[arg-type]


# -------------------------------------------------------------------- staff


def test_staff_registration_and_licence_rules(house: sqlite3.Connection) -> None:
    member = staff_member(house)
    assert member["covers"] == ["door_supervisor", "security_guard", "event_steward"]
    guard = staff_member(house, "sg1", "security_guard")
    assert guard["covers"] == ["security_guard", "event_steward"]
    cctv = staff_member(house, "cctv1", "cctv_operator", expires="2026-10-01")
    assert cctv["covers"] == ["cctv_operator"]
    live = security.get_staff(house, "CCTV1", as_of="2026-10-01")
    assert live["licence_live"] is True
    assert live["licence_days_left"] == 0
    dead = security.get_staff(house, "CCTV1", as_of="2026-10-02")
    assert dead["licence_live"] is False
    assert security.licence_live_on(cctv, date(2026, 10, 1)) is True
    with pytest.raises(ConflictError, match="already exists"):
        staff_member(house, number="LIC-OTHER")
    with pytest.raises(ConflictError, match="already registered"):
        staff_member(house, "ds2", number="LIC-DS1")
    with pytest.raises(ValidationError):
        staff_member(house, "x1", "bouncer")
    assert [item["code"] for item in security.list_staff(house, licence_kind="security_guard")] == [
        "SG1"
    ]
    assert security.list_staff(house)[0]["code"] == "CCTV1"  # soonest expiry first
    with pytest.raises(NotFoundError):
        security.get_staff(house, "NOPE")


def test_staff_status_and_renewal(house: sqlite3.Connection) -> None:
    staff_member(house, expires="2026-12-31")
    with pytest.raises(ValidationError, match="reason"):
        security.set_staff_status(house, ACTOR, "DS1", "suspended")
    suspended = security.set_staff_status(
        house, ACTOR, "DS1", "suspended", reason="Under investigation"
    )
    assert suspended["status"] == "suspended"
    with pytest.raises(StateError, match="already suspended"):
        security.set_staff_status(house, ACTOR, "DS1", "suspended", reason="Again")
    security.set_staff_status(house, ACTOR, "DS1", "active")
    with pytest.raises(ValidationError, match="extend"):
        security.renew_licence(house, ACTOR, "DS1", licence_expires_on="2026-12-31")
    renewed = security.renew_licence(
        house, ACTOR, "DS1", licence_expires_on="2028-12-31", licence_number="LIC-NEW"
    )
    assert renewed["licence_expires_on"] == "2028-12-31"
    assert renewed["licence_number"] == "LIC-NEW"
    staff_member(house, "sg1", "security_guard")
    with pytest.raises(ConflictError, match="belongs to DS1"):
        security.renew_licence(
            house,
            ACTOR,
            "SG1",
            licence_expires_on="2028-01-01",
            licence_number="LIC-NEW",
        )
    security.set_staff_status(house, ACTOR, "DS1", "left", reason="Moved away")
    with pytest.raises(StateError, match="has left"):
        security.set_staff_status(house, ACTOR, "DS1", "active")


# ------------------------------------------------------------------- shifts


def test_shift_creation_rules(house: sqlite3.Connection) -> None:
    shift = door_shift(house)
    assert shift["venue_code"] == "GRAND"
    assert shift["production_code"] == "HAMLET"
    assert shift["shortfall"] == 4
    assert shift["fully_staffed"] is False
    assert shift["staffing"]["security_guard"] == {
        "required": 2,
        "assigned": 0,
        "shortfall": 2,
    }
    with pytest.raises(ConflictError, match="already exists"):
        door_shift(house)
    with pytest.raises(ValidationError, match="curtain"):
        door_shift(house, "s2", starts_at="2026-10-01T20:00", ends_at="2026-10-01T23:00")
    with pytest.raises(ValidationError, match="performance date"):
        door_shift(house, "s2", starts_at="2026-10-02T18:30", ends_at="2026-10-02T23:00")
    with pytest.raises(ValidationError, match="after starts_at"):
        door_shift(house, "s2", ends_at="2026-10-01T18:30")
    with pytest.raises(ValidationError, match="at least one"):
        door_shift(house, "s2", requirements={})
    with pytest.raises(NotFoundError, match="performance"):
        door_shift(house, "s2", performance_id=999)


def test_rostering_licence_and_capacity_rules(house: sqlite3.Connection) -> None:
    door_shift(house)
    staff_member(house)  # door supervisor
    staff_member(house, "sg1", "security_guard")
    staff_member(house, "sg2", "security_guard")
    staff_member(house, "sg3", "security_guard")
    staff_member(house, "cctv1", "cctv_operator")
    staff_member(house, "old1", "security_guard", expires="2026-09-30")
    staff_member(house, "sus1", "event_steward")
    security.set_staff_status(house, ACTOR, "SUS1", "suspended", reason="Review")

    shift = security.assign_staff(house, ACTOR, "SHIFT1", "DS1")
    assert shift["staffing"]["door_supervisor"]["assigned"] == 1
    with pytest.raises(ConflictError, match="already rostered"):
        security.assign_staff(house, ACTOR, "SHIFT1", "DS1")
    security.assign_staff(house, ACTOR, "SHIFT1", "SG1")
    security.assign_staff(house, ACTOR, "SHIFT1", "SG2")
    # Guard posts are full; a third guard cannot squeeze in.
    with pytest.raises(ConflictError, match="already has its 2"):
        security.assign_staff(house, ACTOR, "SHIFT1", "SG3")
    # ...but a guard may fill the steward post.
    shift = security.assign_staff(house, ACTOR, "SHIFT1", "SG3", role_kind="event_steward")
    assert shift["fully_staffed"] is True
    # CCTV has no post on this shift and covers nothing else.
    with pytest.raises(ConflictError, match="requires no cctv_operator"):
        security.assign_staff(house, ACTOR, "SHIFT1", "CCTV1")
    with pytest.raises(ConflictError, match="does not cover"):
        security.assign_staff(house, ACTOR, "SHIFT1", "CCTV1", role_kind="event_steward")
    # Expired licence and suspended staff cannot be rostered.
    security.unassign_staff(house, ACTOR, "SHIFT1", "SG2")
    with pytest.raises(ConflictError, match="licence expires"):
        security.assign_staff(house, ACTOR, "SHIFT1", "OLD1")
    security.unassign_staff(house, ACTOR, "SHIFT1", "SG3")
    with pytest.raises(StateError, match="suspended"):
        security.assign_staff(house, ACTOR, "SHIFT1", "SUS1")
    with pytest.raises(ConflictError, match="not rostered"):
        security.unassign_staff(house, ACTOR, "SHIFT1", "CCTV1")


def test_shift_overlap_and_rest_rules(house: sqlite3.Connection) -> None:
    second = boxoffice.add_performance(
        house,
        ACTOR,
        production_code="HAMLET",
        venue_code="GRAND",
        stage_code="MAIN",
        starts_at="2026-10-02T14:30",
        kind="matinee",
    )
    door_shift(house)
    door_shift(
        house,
        "shift2",
        performance_id=int(second["id"]),
        starts_at="2026-10-02T13:30",
        ends_at="2026-10-02T17:30",
        requirements={"door_supervisor": 1},
    )
    staff_member(house)
    staff_member(house, "ds2")
    security.assign_staff(house, ACTOR, "SHIFT1", "DS1")
    # Shift 1 ends 23:00, shift 2 starts 13:30 next day: 14.5h rest, fine.
    security.assign_staff(house, ACTOR, "SHIFT2", "DS1")
    # An overlapping second shift the same night clashes outright.
    door_shift(
        house,
        "shift3",
        starts_at="2026-10-01T19:00",
        ends_at="2026-10-01T22:00",
        requirements={"door_supervisor": 1},
    )
    with pytest.raises(ConflictError, match="already works"):
        security.assign_staff(house, ACTOR, "SHIFT3", "DS1")
    security.assign_staff(house, ACTOR, "SHIFT3", "DS2")
    # DS2 finishing 22:00 cannot take a 04:00 start: under eight hours.
    early = boxoffice.add_performance(
        house,
        ACTOR,
        production_code="HAMLET",
        venue_code="GRAND",
        stage_code="MAIN",
        starts_at="2026-10-02T05:00",
    )
    door_shift(
        house,
        "shift4",
        performance_id=int(early["id"]),
        starts_at="2026-10-02T04:00",
        ends_at="2026-10-02T08:00",
        requirements={"door_supervisor": 1},
    )
    with pytest.raises(ConflictError, match="rest"):
        security.assign_staff(house, ACTOR, "SHIFT4", "DS2")


def test_shift_lifecycle(house: sqlite3.Connection) -> None:
    door_shift(house, requirements={"door_supervisor": 1})
    staff_member(house)
    with pytest.raises(StateError, match="short"):
        security.set_shift_status(house, ACTOR, "SHIFT1", "confirmed")
    security.assign_staff(house, ACTOR, "SHIFT1", "DS1")
    confirmed = security.set_shift_status(house, ACTOR, "SHIFT1", "confirmed")
    assert confirmed["status"] == "confirmed"
    # Withdrawing from a confirmed shift drops it back to planned.
    dropped = security.unassign_staff(house, ACTOR, "SHIFT1", "DS1")
    assert dropped["status"] == "planned"
    security.assign_staff(house, ACTOR, "SHIFT1", "DS1")
    security.set_shift_status(house, ACTOR, "SHIFT1", "confirmed")
    with pytest.raises(StateError, match="runs until"):
        security.set_shift_status(house, ACTOR, "SHIFT1", "completed", at="2026-10-01T22:00")
    with pytest.raises(ValidationError, match="needs the time"):
        security.set_shift_status(house, ACTOR, "SHIFT1", "completed")
    completed = security.set_shift_status(
        house, ACTOR, "SHIFT1", "completed", at="2026-10-01T23:05"
    )
    assert completed["status"] == "completed"
    attended = security.mark_attendance(house, ACTOR, "SHIFT1", "DS1", attended=True)
    assert attended["assignments"][0]["status"] == "attended"
    with pytest.raises(ConflictError, match="no open roster"):
        security.mark_attendance(house, ACTOR, "SHIFT1", "DS1", attended=False)
    with pytest.raises(StateError, match="is completed"):
        security.assign_staff(house, ACTOR, "SHIFT1", "DS1")
    door_shift(house, "shift2", requirements={"door_supervisor": 1})
    with pytest.raises(ValidationError, match="reason"):
        security.set_shift_status(house, ACTOR, "SHIFT2", "cancelled")
    cancelled = security.set_shift_status(
        house, ACTOR, "SHIFT2", "cancelled", reason="Performance pulled"
    )
    assert cancelled["status"] == "cancelled"
    assert [s["code"] for s in security.list_shifts(house, status="completed")] == ["SHIFT1"]
    assert len(security.list_shifts(house, venue_code="GRAND")) == 2
    with pytest.raises(NotFoundError):
        security.get_shift(house, "NOPE")


# ---------------------------------------------------------------- incidents


def test_incident_rules(house: sqlite3.Connection) -> None:
    staff_member(house)
    recorded = incident(house, reported_by_code="DS1")
    assert recorded["status"] == "open"
    assert recorded["reported_by_code"] == "DS1"
    assert recorded["production_code"] == "HAMLET"
    with pytest.raises(ConflictError, match="already exists"):
        incident(house)
    with pytest.raises(ValidationError, match="names the patron"):
        incident(house, "inc2", patron_name="")
    with pytest.raises(ValidationError, match="its reason"):
        incident(house, "inc2", outcome="no_action", patron_name="")
    calm = incident(
        house,
        "inc2",
        kind="filming",
        outcome="no_action",
        severity="low",
        patron_name="",
        outcome_reason="Phone put away on first ask.",
        occurred_at="2026-10-01T20:40",
    )
    assert calm["outcome"] == "no_action"
    venues.add_venue(house, ACTOR, code="studio", name="Studio")
    with pytest.raises(ValidationError, match="different venue"):
        incident(house, "inc3", venue_code="STUDIO")
    with pytest.raises(ValidationError, match="on its date"):
        incident(house, "inc3", occurred_at="2026-10-02T20:15")
    assert [i["code"] for i in security.list_incidents(house, kind="filming")] == ["INC2"]
    assert len(security.list_incidents(house, severity="high")) == 1
    assert len(security.list_incidents(house, performance_id=1)) == 2
    with pytest.raises(NotFoundError):
        security.get_incident(house, "NOPE")


def test_followups_gate_incident_closure(house: sqlite3.Connection) -> None:
    incident(house)
    followup = security.add_followup(
        house,
        ACTOR,
        code="fu1",
        incident_code="INC1",
        action="Send CCTV clip to the licensing officer",
        owner_name="Marta Manager",
        due_on="2026-10-05",
    )
    assert followup["status"] == "open"
    security.add_followup(
        house,
        ACTOR,
        code="fu2",
        incident_code="INC1",
        action="Brief ushers on the stalls row",
        owner_name="Devon Director",
        due_on="2026-10-03",
    )
    with pytest.raises(StateError, match="open follow-up"):
        security.close_incident(house, ACTOR, "INC1", on="2026-10-06")
    with pytest.raises(ValidationError, match="before the incident"):
        security.add_followup(
            house,
            ACTOR,
            code="fu3",
            incident_code="INC1",
            action="Too early",
            owner_name="Marta Manager",
            due_on="2026-09-30",
        )
    done = security.settle_followup(
        house, ACTOR, "FU1", "done", on="2026-10-04", note="Clip sent, ref CCTV-9"
    )
    assert done["status"] == "done"
    with pytest.raises(StateError, match="is done"):
        security.settle_followup(house, ACTOR, "FU1", "done", on="2026-10-04", note="Again")
    security.settle_followup(
        house, ACTOR, "FU2", "cancelled", on="2026-10-04", note="Covered in briefing"
    )
    closed = security.close_incident(house, ACTOR, "INC1", on="2026-10-06")
    assert closed["status"] == "closed"
    assert [f["code"] for f in closed["followups"]] == ["FU2", "FU1"]
    with pytest.raises(StateError, match="is closed"):
        security.add_followup(
            house,
            ACTOR,
            code="fu3",
            incident_code="INC1",
            action="Late",
            owner_name="Marta Manager",
            due_on="2026-10-10",
        )
    overdue_view = security.get_followup(house, "FU1", as_of="2026-10-20")
    assert overdue_view["overdue"] is False  # settled, however late the look
    assert len(security.list_followups(house, incident_code="INC1")) == 2


# --------------------------------------------------------------------- bans


def test_ban_from_ejection_and_check(house: sqlite3.Connection) -> None:
    incident(house)
    created = ban(house, incident_code="INC1")
    assert created["banned_by"] == BANNER
    assert created["indefinite"] is False
    assert created["incident_code"] == "INC1"
    before = security.check_ban(
        house, venue_code="GRAND", patron_name="Rudy Rowdy", on="2026-10-01"
    )
    assert before["banned"] is False
    during = security.check_ban(
        house, venue_code="GRAND", patron_name="  rudy   ROWDY ", on="2026-12-25"
    )
    assert during["banned"] is True
    assert during["bans"][0]["code"] == "BAN1"
    assert during["bans"][0]["expires_on"] == "2027-04-01"
    assert "threatened" in during["bans"][0]["reason"]
    last_day = security.check_ban(
        house, venue_code="GRAND", patron_name="Rudy Rowdy", on="2027-04-01"
    )
    assert last_day["banned"] is True
    after = security.check_ban(house, venue_code="GRAND", patron_name="Rudy Rowdy", on="2027-04-02")
    assert after["banned"] is False
    venues.add_venue(house, ACTOR, code="studio", name="Studio")
    elsewhere = security.check_ban(
        house, venue_code="STUDIO", patron_name="Rudy Rowdy", on="2026-12-25"
    )
    assert elsewhere["banned"] is False
    assert security.ban_in_force(created, date(2026, 12, 25)) is True


def test_ban_rules(house: sqlite3.Connection) -> None:
    incident(house)
    incident(
        house,
        "inc2",
        kind="filming",
        outcome="warned",
        patron_name="Fay Filmer",
        occurred_at="2026-10-01T21:00",
    )
    with pytest.raises(StateError, match="only an ejection"):
        ban(house, patron_name="Fay Filmer", incident_code="INC2")
    with pytest.raises(ValidationError, match="not Someone Else"):
        ban(house, patron_name="Someone Else", incident_code="INC1")
    with pytest.raises(ValidationError, match="review date"):
        ban(house, expires_on=None)
    indefinite = ban(
        house,
        "ban9",
        patron_name="Ivy Indefinite",
        expires_on=None,
        review_on="2027-10-02",
    )
    assert indefinite["indefinite"] is True
    check = security.check_ban(
        house, venue_code="GRAND", patron_name="Ivy Indefinite", on="2030-01-01"
    )
    assert check["banned"] is True
    assert check["bans"][0]["review_on"] == "2027-10-02"
    ban(house, incident_code="INC1")
    with pytest.raises(ConflictError, match="already holds ban"):
        ban(house, "ban2", starts_on="2027-01-01", expires_on="2027-12-31")
    # A ban starting after the first expires is fine.
    later = ban(house, "ban2", starts_on="2027-04-02", expires_on="2027-10-01")
    assert later["code"] == "BAN2"
    with pytest.raises(ValidationError, match="must not precede"):
        ban(
            house,
            "ban3",
            patron_name="New Patron",
            starts_on="2027-01-01",
            expires_on="2026-12-31",
        )
    lifted = security.lift_ban(
        house, ACTOR, "BAN2", on="2027-05-01", reason="Restorative meeting held"
    )
    assert lifted["status"] == "lifted"
    with pytest.raises(StateError, match="is lifted"):
        security.lift_ban(house, ACTOR, "BAN2", on="2027-05-02", reason="Again")
    assert len(security.list_bans(house, patron_name="rudy rowdy")) == 2
    assert len(security.list_bans(house, status="active", as_of="2026-12-01")) == 2
    view = security.get_ban(house, "BAN1", as_of="2027-05-01")
    assert view["expired"] is True
    assert view["in_force"] is False
    with pytest.raises(NotFoundError):
        security.get_ban(house, "NOPE")


def test_appeal_decided_by_someone_else(house: sqlite3.Connection) -> None:
    incident(house)
    ban(house, incident_code="INC1")
    appeal = security.add_appeal(
        house,
        ACTOR,
        code="ap1",
        ban_code="BAN1",
        appealed_on="2026-11-01",
        grounds="Apologised in writing; first offence in ten years.",
    )
    assert appeal["status"] == "pending"
    assert appeal["banned_by"] == BANNER
    with pytest.raises(ConflictError, match="pending appeal"):
        security.add_appeal(
            house,
            ACTOR,
            code="ap2",
            ban_code="BAN1",
            appealed_on="2026-11-02",
            grounds="Again",
        )
    # The banner cannot decide their own ban's appeal.
    with pytest.raises(ConflictError, match="cannot decide"):
        security.decide_appeal(house, BANNER, "AP1", "lifted", on="2026-11-10", reason="Forgiven")
    with pytest.raises(ValidationError, match="new expiry"):
        security.decide_appeal(house, DECIDER, "AP1", "reduced", on="2026-11-10", reason="Shorter")
    with pytest.raises(ValidationError, match="must end before"):
        security.decide_appeal(
            house,
            DECIDER,
            "AP1",
            "reduced",
            on="2026-11-10",
            reason="Shorter",
            new_expires_on="2027-04-01",
        )
    decided = security.decide_appeal(
        house,
        DECIDER,
        "AP1",
        "reduced",
        on="2026-11-10",
        reason="Apology accepted; ban halved",
        new_expires_on="2027-01-01",
    )
    assert decided["status"] == "reduced"
    assert decided["decided_by"] == DECIDER
    assert security.get_ban(house, "BAN1")["expires_on"] == "2027-01-01"
    with pytest.raises(StateError, match="no appeal is open"):
        security.decide_appeal(house, DECIDER, "AP1", "upheld", on="2026-11-11", reason="Again")
    check = security.check_ban(house, venue_code="GRAND", patron_name="Rudy Rowdy", on="2027-02-01")
    assert check["banned"] is False


def test_appeal_upheld_and_lifted(house: sqlite3.Connection) -> None:
    ban(house)
    security.add_appeal(
        house,
        ACTOR,
        code="ap1",
        ban_code="BAN1",
        appealed_on="2026-11-01",
        grounds="Mistaken identity",
    )
    upheld = security.decide_appeal(
        house,
        DECIDER,
        "AP1",
        "upheld",
        on="2026-11-05",
        reason="CCTV confirms identity",
    )
    assert upheld["status"] == "upheld"
    assert security.get_ban(house, "BAN1")["status"] == "active"
    security.add_appeal(
        house,
        ACTOR,
        code="ap2",
        ban_code="BAN1",
        appealed_on="2027-01-15",
        grounds="Completed anger-management course",
    )
    lifted = security.decide_appeal(
        house,
        DECIDER,
        "AP2",
        "lifted",
        on="2027-01-20",
        reason="Course certificate seen",
    )
    assert lifted["status"] == "lifted"
    view = security.get_ban(house, "BAN1")
    assert view["status"] == "lifted"
    assert view["lifted_on"] == "2027-01-20"
    assert [a["code"] for a in view["appeals"]] == ["AP1", "AP2"]
    with pytest.raises(StateError, match="is lifted"):
        security.add_appeal(
            house,
            ACTOR,
            code="ap3",
            ban_code="BAN1",
            appealed_on="2027-01-21",
            grounds="Moot",
        )
    assert len(security.list_appeals(house, ban_code="BAN1")) == 2
    with pytest.raises(NotFoundError):
        security.get_appeal(house, "NOPE")


def test_appeal_against_expired_ban_refused(house: sqlite3.Connection) -> None:
    ban(house, starts_on="2026-10-02", expires_on="2026-12-31")
    with pytest.raises(ConflictError, match="nothing to appeal"):
        security.add_appeal(
            house,
            ACTOR,
            code="ap1",
            ban_code="BAN1",
            appealed_on="2027-01-05",
            grounds="Too late",
        )
    with pytest.raises(ValidationError, match="predate"):
        security.add_appeal(
            house,
            ACTOR,
            code="ap1",
            ban_code="BAN1",
            appealed_on="2026-10-01",
            grounds="Too early",
        )


# ------------------------------------------------------------------ reports


def test_reports(house: sqlite3.Connection) -> None:
    incident(house)
    incident(
        house,
        "inc2",
        kind="filming",
        outcome="warned",
        severity="low",
        patron_name="Fay Filmer",
        occurred_at="2026-10-01T21:00",
    )
    incident(
        house,
        "inc3",
        kind="medical_assist",
        outcome="no_action",
        severity="critical",
        patron_name="",
        outcome_reason="Paramedics took over; no fault.",
        occurred_at="2026-10-01T21:30",
    )
    report = security.incident_report(house, from_on="2026-10-01", to_on="2026-10-31")
    assert report["incidents"] == 3
    assert report["by_kind"] == {"disorder": 1, "filming": 1, "medical_assist": 1}
    assert report["by_severity"]["critical"] == 1
    assert report["by_venue"] == {"GRAND": 3}
    assert report["serious"] == 2
    assert report["ejections"] == 1
    assert report["open"] == 3
    with pytest.raises(ValidationError, match="must not precede"):
        security.incident_report(house, from_on="2026-10-02", to_on="2026-10-01")

    ban(house, incident_code="INC1", expires_on="2026-11-15")
    ban(
        house,
        "ban9",
        patron_name="Ivy Indefinite",
        expires_on=None,
        review_on="2026-10-20",
    )
    expiring = security.expiring_bans_report(house, as_of="2026-10-10", within_days=60)
    assert expiring["in_force"] == 2
    assert expiring["expiring_count"] == 1
    assert expiring["expiring"][0]["code"] == "BAN1"
    assert expiring["expiring"][0]["days_left"] == 36
    assert expiring["reviews_due_count"] == 1
    assert expiring["reviews_due"][0]["review_overdue"] is False
    later = security.expiring_bans_report(house, as_of="2026-11-01", within_days=7)
    assert later["reviews_due"][0]["review_overdue"] is True

    door_shift(house)
    staff_member(house)
    security.assign_staff(house, ACTOR, "SHIFT1", "DS1")
    unfilled = security.unfilled_shifts_report(house, from_on="2026-10-01")
    assert unfilled["upcoming_shifts"] == 1
    assert unfilled["unfilled_count"] == 1
    assert unfilled["shortfall_by_kind"] == {"security_guard": 2, "event_steward": 1}
    assert unfilled["total_shortfall"] == 3
    past = security.unfilled_shifts_report(house, from_on="2026-10-02")
    assert past["upcoming_shifts"] == 0

    security.add_followup(
        house,
        ACTOR,
        code="fu1",
        incident_code="INC1",
        action="Send CCTV clip",
        owner_name="Marta Manager",
        due_on="2026-10-05",
    )
    security.add_followup(
        house,
        ACTOR,
        code="fu2",
        incident_code="INC3",
        action="Thank the paramedic crew",
        owner_name="Marta Manager",
        due_on="2026-10-20",
    )
    overdue = security.overdue_followups_report(house, as_of="2026-10-10")
    assert overdue["overdue_count"] == 1
    assert overdue["overdue"][0]["code"] == "FU1"
    assert overdue["overdue"][0]["days_overdue"] == 5
    assert overdue["by_owner"] == {"Marta Manager": 1}
    assert overdue["oldest_due_on"] == "2026-10-05"


def test_digest(house: sqlite3.Connection) -> None:
    staff_member(house, expires="2026-09-01")  # already expired by October
    staff_member(house, "sg1", "security_guard", expires="2026-10-25")
    door_shift(house, requirements={"door_supervisor": 1})
    incident(house)
    ban(house, incident_code="INC1")
    security.add_appeal(
        house,
        ACTOR,
        code="ap1",
        ban_code="BAN1",
        appealed_on="2026-10-05",
        grounds="First offence",
    )
    security.add_followup(
        house,
        ACTOR,
        code="fu1",
        incident_code="INC1",
        action="Send CCTV clip",
        owner_name="Marta Manager",
        due_on="2026-10-05",
    )
    digest = security.digest(house, as_of="2026-10-10")
    assert digest["active_staff"] == 2
    assert digest["expired_licence_count"] == 1
    assert len(digest["expiring_licences"]) == 1
    # The 1 October shift is past by the 10th, so it is not upcoming.
    assert digest["unfilled_shifts"] == 0
    assert security.digest(house, as_of="2026-10-01")["unfilled_shifts"] == 1
    assert digest["bans_in_force"] == 1
    assert digest["open_incidents"] == 1
    assert digest["pending_appeals"] == 1
    assert digest["overdue_followups"] == 1
    # expired licence + overdue follow-up + pending appeal
    assert digest["attention_count"] == 3
    calm = security.digest(house, as_of="2026-09-01")
    assert calm["expired_licence_count"] == 0


def test_schema_and_export(house: sqlite3.Connection, tmp_path: Path) -> None:
    assert SCHEMA_VERSION >= 74
    assert 74 in [number for number, _script in MIGRATIONS]
    assert current_version(house) == SCHEMA_VERSION
    for table in (
        "security_staff",
        "door_shifts",
        "door_shift_requirements",
        "door_shift_assignments",
        "patron_incidents",
        "patron_bans",
        "ban_appeals",
        "incident_followups",
    ):
        assert table in portability.EXPORT_TABLES
    staff_member(house)
    incident(house)
    ban(house, incident_code="INC1")
    target = tmp_path / "export.json"
    portability.export_to_file(house, ACTOR, target)
    payload = json.loads(target.read_text())
    assert payload["tables"]["security_staff"][0]["code"] == "DS1"
    assert payload["tables"]["patron_bans"][0]["patron_key"] == "rudy rowdy"


# --------------------------------------------------------------------- CLI


def test_cli_round_trip(run: Callable[..., int], capsys: pytest.CaptureFixture[str]) -> None:
    assert run("venue", "add", "grand", "Grand Theatre") == 0
    capsys.readouterr()
    assert run("stage", "add", "GRAND", "main", "Main House") == 0
    capsys.readouterr()
    assert run("production", "add", "hamlet", "Hamlet", "--runtime-minutes", "120") == 0
    capsys.readouterr()
    assert run("production", "status", "HAMLET", "approved") == 0
    capsys.readouterr()
    assert run("performance", "add", "HAMLET", "GRAND", "MAIN", "2026-10-01T19:30") == 0
    capsys.readouterr()
    assert (
        run(
            "security",
            "staff-add",
            "ds1",
            "Dana Door",
            "door_supervisor",
            "LIC-1",
            "2027-06-30",
            "--agency",
            "SafeHands",
        )
        == 0
    )
    assert "licensed to 2027-06-30" in capsys.readouterr().out
    assert run("security", "staff", "--as-of", "2026-10-01") == 0
    assert "Dana Door" in capsys.readouterr().out
    assert run("security", "staff-show", "DS1", "--as-of", "2026-10-01") == 0
    assert "Covers posts" in capsys.readouterr().out
    assert run("security", "staff-renew", "DS1", "2028-06-30") == 0
    capsys.readouterr()
    assert (
        run(
            "security",
            "shift-add",
            "shift1",
            "1",
            "2026-10-01T18:30",
            "2026-10-01T23:00",
            "--door-supervisors",
            "1",
            "--security-guards",
            "1",
        )
        == 0
    )
    assert "2 post(s) to fill" in capsys.readouterr().out
    assert run("security", "unfilled", "2026-10-01") == 1
    assert "unfilled" in capsys.readouterr().out
    assert run("security", "shift-assign", "SHIFT1", "DS1") == 0
    assert "1 post(s) still short" in capsys.readouterr().out
    assert run("security", "shifts", "--venue", "GRAND") == 0
    capsys.readouterr()
    assert run("security", "shift-show", "SHIFT1") == 0
    assert "Dana Door" in capsys.readouterr().out
    assert run("security", "shift-confirm", "SHIFT1") == 1
    capsys.readouterr()
    assert run("security", "shift-unassign", "SHIFT1", "DS1") == 0
    capsys.readouterr()
    assert (
        run(
            "security",
            "shift-assign",
            "SHIFT1",
            "DS1",
            "--role",
            "security_guard",
        )
        == 0
    )
    capsys.readouterr()
    assert run("security", "shift-cancel", "SHIFT1", "Cover rethought") == 0
    capsys.readouterr()
    assert (
        run(
            "security",
            "shift-add",
            "shift2",
            "1",
            "2026-10-01T18:30",
            "2026-10-01T23:00",
            "--door-supervisors",
            "1",
        )
        == 0
    )
    capsys.readouterr()
    assert run("security", "shift-assign", "SHIFT2", "DS1") == 0
    capsys.readouterr()
    assert run("security", "shift-confirm", "SHIFT2") == 0
    assert "confirmed fully staffed" in capsys.readouterr().out
    assert run("security", "shift-complete", "SHIFT2", "2026-10-01T23:05") == 0
    capsys.readouterr()
    assert run("security", "shift-attendance", "SHIFT2", "DS1", "attended") == 0
    assert "marked attended" in capsys.readouterr().out
    assert (
        run(
            "security",
            "incident-add",
            "inc1",
            "GRAND",
            "2026-10-01T20:15",
            "disorder",
            "ejected",
            "Shouting in the stalls",
            "--severity",
            "high",
            "--patron",
            "Rudy Rowdy",
            "--reported-by",
            "DS1",
        )
        == 0
    )
    assert "ejected" in capsys.readouterr().out
    assert run("security", "incidents", "--kind", "disorder") == 0
    capsys.readouterr()
    assert run("security", "incident-show", "INC1") == 0
    assert "Description:" in capsys.readouterr().out
    assert (
        run(
            "security",
            "followup-add",
            "fu1",
            "INC1",
            "2026-10-05",
            "Marta Manager",
            "Send CCTV clip",
        )
        == 0
    )
    capsys.readouterr()
    assert run("security", "followups", "--status", "open") == 0
    capsys.readouterr()
    # Overdue follow-ups are a negative answer (exit 1).
    assert run("security", "overdue", "2026-10-10") == 1
    assert "1 overdue" in capsys.readouterr().out
    assert run("security", "incident-close", "INC1", "2026-10-06") == 1
    capsys.readouterr()
    assert run("security", "followup-done", "FU1", "2026-10-04", "Clip sent") == 0
    capsys.readouterr()
    assert run("security", "incident-close", "INC1", "2026-10-06") == 0
    capsys.readouterr()
    assert (
        run(
            "security",
            "ban-add",
            "ban1",
            "GRAND",
            "Rudy Rowdy",
            "2026-10-02",
            "Ejected for disorder",
            "--expires-on",
            "2027-04-01",
            "--incident",
            "INC1",
        )
        == 0
    )
    assert "barred from GRAND" in capsys.readouterr().out
    # Banned is a negative answer (exit 1) with the reason.
    assert run("security", "ban-check", "GRAND", "rudy rowdy", "2026-12-01") == 1
    assert "IS BANNED" in capsys.readouterr().out
    assert run("security", "ban-check", "GRAND", "Rudy Rowdy", "2027-05-01") == 0
    assert "not banned" in capsys.readouterr().out
    assert run("security", "bans", "--as-of", "2026-12-01") == 0
    capsys.readouterr()
    assert run("security", "ban-show", "BAN1") == 0
    assert "Reason:" in capsys.readouterr().out
    assert (
        run(
            "security",
            "appeal-add",
            "ap1",
            "BAN1",
            "2026-11-01",
            "Apologised in writing",
        )
        == 0
    )
    capsys.readouterr()
    assert run("security", "appeals", "--status", "pending") == 0
    capsys.readouterr()
    # The actor who banned (Sam Stage via the fixture) cannot decide.
    assert (
        run(
            "security",
            "appeal-decide",
            "AP1",
            "lifted",
            "2026-11-10",
            "Forgiven",
        )
        == 1
    )
    capsys.readouterr()
    assert (
        run(
            "security",
            "appeal-decide",
            "AP1",
            "reduced",
            "2026-11-10",
            "Apology accepted",
            "--new-expires-on",
            "2027-01-01",
            actor=DECIDER,
        )
        == 0
    )
    assert "reduced" in capsys.readouterr().out
    assert run("--json", "security", "ban-show", "BAN1") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["expires_on"] == "2027-01-01"
    assert run("security", "incidents-report", "2026-10-01", "2026-10-31") == 0
    assert "1 ejection(s)" in capsys.readouterr().out
    assert run("security", "expiring-bans", "2026-12-15") == 0
    capsys.readouterr()
    assert run("security", "unfilled", "2026-10-01") == 0
    capsys.readouterr()
    assert run("security", "digest", "2026-12-15") == 0
    capsys.readouterr()
    assert run("security", "ban-lift", "BAN1", "2026-12-20", "Served enough") == 0
    capsys.readouterr()
    assert run("security", "staff-status", "DS1", "suspended", "--reason", "Review") == 0
    capsys.readouterr()
    # Shift against a missing performance is a negative answer.
    assert (
        run(
            "security",
            "shift-add",
            "shift9",
            "99",
            "2026-10-01T18:30",
            "2026-10-01T23:00",
            "--door-supervisors",
            "1",
        )
        == 1
    )
    capsys.readouterr()
    assert run("security", "shift-show", "NOPE") == 1
    capsys.readouterr()
    # Mutations without an actor are unusable input (exit 2).
    assert (
        run(
            "security",
            "staff-add",
            "ds2",
            "Pat",
            "security_guard",
            "LIC-2",
            "2027-01-01",
            actor=None,
        )
        == 2
    )
    capsys.readouterr()
