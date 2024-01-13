"""Volunteers: onboarding, training, shifts, expenses, recognition."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from pathlib import Path

import pytest

from cuelight import volunteers
from cuelight.db import MIGRATIONS, SCHEMA_VERSION, connect, current_version
from cuelight.errors import ConflictError, NotFoundError, StateError, ValidationError
from tests.conftest import ACTOR
from tests.test_show import add_performance, make_house

OTHER = "Priya Front"


@pytest.fixture
def house(conn: sqlite3.Connection) -> sqlite3.Connection:
    make_house(conn)
    volunteers.create_course(
        conn, ACTOR, code="safe1", title="Safeguarding basics", kind="safeguarding"
    )
    volunteers.create_course(conn, ACTOR, code="fire1", title="Fire safety", kind="fire_safety")
    volunteers.create_course(
        conn,
        ACTOR,
        code="aid1",
        title="First aid",
        kind="first_aid",
        validity_months=36,
    )
    return conn


def apply(conn: sqlite3.Connection, code: str = "vol1", **overrides: object) -> dict:
    values: dict[str, object] = {
        "code": code,
        "full_name": f"Volunteer {code}",
        "email": f"{code}@example.org",
        "applied_on": "2026-01-05",
        "date_of_birth": "1990-04-02",
        "emergency_name": "Kin Person",
        "emergency_phone": "0100 555",
        "roles": ("usher",),
        "skills": ("languages",),
    }
    values.update(overrides)
    return volunteers.apply_volunteer(conn, ACTOR, **values)  # type: ignore[arg-type]


def onboard(conn: sqlite3.Connection, code: str = "vol1") -> dict:
    """Walk a fresh applicant all the way to active."""
    code = code.upper()
    volunteers.interview_volunteer(conn, ACTOR, code, on="2026-01-07", interviewer="House Manager")
    for name, received in (("Ref One", "2026-01-09"), ("Ref Two", "2026-01-10")):
        reference = volunteers.add_reference(
            conn, ACTOR, code, name=name, requested_on="2026-01-05"
        )
        volunteers.decide_reference(
            conn, ACTOR, int(reference["id"]), outcome="received", on=received
        )
    volunteers.record_check(
        conn,
        ACTOR,
        code,
        kind="dbs_enhanced",
        status="clear",
        on="2026-01-10",
        reference=f"DBS-{code}",
        expires_on="2027-01-09",
    )
    volunteers.mark_checked(conn, ACTOR, code, on="2026-01-11")
    volunteers.record_training(conn, ACTOR, code, "SAFE1", completed_on="2026-01-12")
    volunteers.record_training(conn, ACTOR, code, "FIRE1", completed_on="2026-01-12")
    volunteers.mark_trained(conn, ACTOR, code, on="2026-01-13")
    return volunteers.activate_volunteer(conn, ACTOR, code, on="2026-01-14")


def active(conn: sqlite3.Connection, code: str = "vol1", **overrides: object) -> dict:
    apply(conn, code, **overrides)
    return onboard(conn, code)


def opportunity(
    conn: sqlite3.Connection,
    code: str = "shift1",
    *,
    starts_at: str = "2026-02-07T18:00",
    ends_at: str = "2026-02-07T22:00",
    role: str = "usher",
    capacity: int = 2,
    open_it: bool = True,
    **role_overrides: object,
) -> dict:
    made = volunteers.create_opportunity(
        conn,
        ACTOR,
        code=code,
        title=f"Shift {code}",
        starts_at=starts_at,
        ends_at=ends_at,
        kind="event",
        venue_code="GRAND",
    )
    volunteers.add_opportunity_role(
        conn,
        ACTOR,
        str(made["code"]),
        role=role,
        capacity=capacity,
        **role_overrides,  # type: ignore[arg-type]
    )
    if open_it:
        volunteers.open_opportunity(conn, ACTOR, str(made["code"]), on="2026-01-20")
    return volunteers.get_opportunity(conn, str(made["code"]))


def signed_up(
    conn: sqlite3.Connection,
    code: str = "VOL1",
    opp: str = "SHIFT1",
    role: str = "usher",
    on: str = "2026-02-01",
    **kwargs: object,
) -> dict:
    return volunteers.sign_up(conn, ACTOR, code, opp, role, on=on, **kwargs)  # type: ignore[arg-type]


def test_apply_validation_and_duplicates(house: sqlite3.Connection) -> None:
    volunteer = apply(house)
    assert volunteer["status"] == "applied"
    assert volunteer["roles"] == ["usher"]
    assert volunteer["skills"] == ["languages"]
    assert volunteer["max_hours_per_week"] == 16
    assert volunteer["min_rest_hours"] == 11
    with pytest.raises(ConflictError):  # same code
        apply(house)
    with pytest.raises(ConflictError):  # same email, different code
        apply(house, "vol2", email="VOL1@example.org")
    with pytest.raises(ValidationError):  # unknown role
        apply(house, "vol3", roles=("bouncer",))
    with pytest.raises(ValidationError):  # under fourteen
        apply(house, "vol4", date_of_birth="2015-01-01")
    with pytest.raises(ValidationError):  # bad email
        apply(house, "vol5", email="not-an-email")
    with pytest.raises(ValidationError):  # weekly cap out of range
        apply(house, "vol6", max_hours_per_week=41)
    with pytest.raises(NotFoundError):
        volunteers.get_volunteer(house, "NOPE")
    assert [v["code"] for v in volunteers.list_volunteers(house, role="usher")] == ["VOL1"]
    assert volunteers.list_volunteers(house, skill="sewing") == []


def test_onboarding_gates_in_order(house: sqlite3.Connection) -> None:
    apply(house)
    with pytest.raises(StateError):  # cannot skip the interview
        volunteers.mark_checked(house, ACTOR, "VOL1", on="2026-01-06")
    volunteers.interview_volunteer(
        house, ACTOR, "VOL1", on="2026-01-07", interviewer="House Manager"
    )
    with pytest.raises(StateError):  # no check yet
        volunteers.mark_checked(house, ACTOR, "VOL1", on="2026-01-08")
    with pytest.raises(ValidationError):  # clear check needs a reference
        volunteers.record_check(
            house,
            ACTOR,
            "VOL1",
            kind="dbs_enhanced",
            status="clear",
            on="2026-01-10",
            expires_on="2027-01-09",
        )
    with pytest.raises(ValidationError):  # clear check needs an expiry
        volunteers.record_check(
            house,
            ACTOR,
            "VOL1",
            kind="dbs_enhanced",
            status="clear",
            on="2026-01-10",
            reference="DBS-1",
        )
    volunteers.record_check(
        house,
        ACTOR,
        "VOL1",
        kind="dbs_enhanced",
        status="clear",
        on="2026-01-10",
        reference="DBS-1",
        expires_on="2027-01-09",
    )
    with pytest.raises(StateError):  # references still outstanding
        volunteers.mark_checked(house, ACTOR, "VOL1", on="2026-01-11")
    reference = volunteers.add_reference(
        house, ACTOR, "VOL1", name="Ref One", requested_on="2026-01-05"
    )
    with pytest.raises(ConflictError):  # same referee twice
        volunteers.add_reference(house, ACTOR, "VOL1", name="ref one", requested_on="2026-01-06")
    volunteers.decide_reference(
        house, ACTOR, int(reference["id"]), outcome="received", on="2026-01-09"
    )
    with pytest.raises(StateError):  # already decided
        volunteers.decide_reference(
            house, ACTOR, int(reference["id"]), outcome="declined", on="2026-01-10"
        )
    second = volunteers.add_reference(
        house, ACTOR, "VOL1", name="Ref Two", requested_on="2026-01-05"
    )
    volunteers.decide_reference(
        house, ACTOR, int(second["id"]), outcome="received", on="2026-01-10"
    )
    checked = volunteers.mark_checked(house, ACTOR, "VOL1", on="2026-01-11")
    assert checked["status"] == "checked"
    assert checked["references_received"] == 2
    with pytest.raises(StateError):  # core training outstanding
        volunteers.mark_trained(house, ACTOR, "VOL1", on="2026-01-12")
    volunteers.record_training(house, ACTOR, "VOL1", "SAFE1", completed_on="2026-01-12")
    with pytest.raises(StateError):  # fire safety still missing
        volunteers.mark_trained(house, ACTOR, "VOL1", on="2026-01-12")
    volunteers.record_training(house, ACTOR, "VOL1", "FIRE1", completed_on="2026-01-12")
    volunteers.mark_trained(house, ACTOR, "VOL1", on="2026-01-13")
    live = volunteers.activate_volunteer(house, ACTOR, "VOL1", on="2026-01-14")
    assert live["status"] == "active"


def test_activation_needs_emergency_contact_and_role(
    house: sqlite3.Connection,
) -> None:
    apply(house, "vol1", emergency_name="", emergency_phone="", roles=())
    # Reuse the pipeline but stop before activation.
    volunteers.interview_volunteer(
        house, ACTOR, "VOL1", on="2026-01-07", interviewer="House Manager"
    )
    for name in ("Ref One", "Ref Two"):
        reference = volunteers.add_reference(
            house, ACTOR, "VOL1", name=name, requested_on="2026-01-05"
        )
        volunteers.decide_reference(
            house, ACTOR, int(reference["id"]), outcome="received", on="2026-01-09"
        )
    volunteers.record_check(
        house,
        ACTOR,
        "VOL1",
        kind="dbs_basic",
        status="clear",
        on="2026-01-10",
        reference="DBS-9",
        expires_on="2027-01-09",
    )
    volunteers.mark_checked(house, ACTOR, "VOL1", on="2026-01-11")
    volunteers.record_training(house, ACTOR, "VOL1", "SAFE1", completed_on="2026-01-12")
    volunteers.record_training(house, ACTOR, "VOL1", "FIRE1", completed_on="2026-01-12")
    volunteers.mark_trained(house, ACTOR, "VOL1", on="2026-01-13")
    with pytest.raises(StateError):  # no emergency contact
        volunteers.activate_volunteer(house, ACTOR, "VOL1", on="2026-01-14")
    volunteers.update_volunteer(house, ACTOR, "VOL1", emergency_name="Kin", emergency_phone="0100")
    with pytest.raises(StateError):  # still no role
        volunteers.activate_volunteer(house, ACTOR, "VOL1", on="2026-01-14")
    volunteers.add_role(house, ACTOR, "VOL1", "cloakroom")
    assert (
        volunteers.activate_volunteer(house, ACTOR, "VOL1", on="2026-01-14")["status"] == "active"
    )


def test_training_expiry_arithmetic(house: sqlite3.Connection) -> None:
    apply(house)
    done = volunteers.record_training(house, ACTOR, "VOL1", "SAFE1", completed_on="2026-01-31")
    # Twelve months from 31 Jan, less a day.
    assert done["expires_on"] == "2027-01-30"
    with pytest.raises(ConflictError):  # same course, same day
        volunteers.record_training(house, ACTOR, "VOL1", "SAFE1", completed_on="2026-01-31")
    volunteers.create_course(
        house, ACTOR, code="ind1", title="Induction", kind="other", validity_months=0
    )
    never = volunteers.record_training(house, ACTOR, "VOL1", "IND1", completed_on="2026-02-01")
    assert never["expires_on"] is None
    failed = volunteers.record_training(
        house,
        ACTOR,
        "VOL1",
        "AID1",
        completed_on="2026-02-02",
        outcome="failed",
        score_percent=40,
    )
    assert failed["outcome"] == "failed"
    assert [
        c["course_code"] for c in volunteers.list_training(house, "VOL1", kind="first_aid")
    ] == ["AID1"]
    volunteers.retire_course(house, ACTOR, "IND1")
    with pytest.raises(StateError):  # retired courses take no completions
        volunteers.record_training(house, ACTOR, "VOL1", "IND1", completed_on="2026-02-03")
    with pytest.raises(ConflictError):
        volunteers.create_course(house, ACTOR, code="safe1", title="Again", kind="other")


def test_suspend_reinstate_leave_rejoin_reject(house: sqlite3.Connection) -> None:
    active(house)
    opportunity(house)
    signup = signed_up(house)
    suspended = volunteers.suspend_volunteer(
        house, ACTOR, "VOL1", on="2026-02-02", note="Under review"
    )
    assert suspended["status"] == "suspended"
    assert suspended["suspended_from"] == "active"
    # The future sign-up went with the suspension.
    assert volunteers.list_signups(house, volunteer_code="VOL1")[0]["status"] == "cancelled"
    assert signup["status"] == "signed_up"  # the snapshot from before
    back = volunteers.reinstate_volunteer(house, ACTOR, "VOL1", on="2026-02-03")
    assert back["status"] == "active"
    volunteers.leave_volunteer(house, ACTOR, "VOL1", on="2026-02-04", note="Moved away")
    with pytest.raises(StateError):  # closed record
        volunteers.update_volunteer(house, ACTOR, "VOL1", phone="1")
    rejoined = volunteers.rejoin_volunteer(house, ACTOR, "VOL1", on="2026-03-01")
    assert rejoined["status"] == "applied"
    assert rejoined["applied_on"] == "2026-03-01"
    rejected = volunteers.reject_volunteer(
        house, ACTOR, "VOL1", on="2026-03-02", note="No capacity this season"
    )
    assert rejected["status"] == "rejected"
    with pytest.raises(StateError):
        volunteers.leave_volunteer(house, ACTOR, "VOL1", on="2026-03-03")


def test_barred_check_suspends_and_blocks_reinstatement(
    house: sqlite3.Connection,
) -> None:
    active(house)
    opportunity(house)
    signed_up(house)
    barred = volunteers.record_check(
        house, ACTOR, "VOL1", kind="dbs_enhanced", status="barred", on="2026-02-02"
    )
    assert barred["status"] == "suspended"
    assert volunteers.list_signups(house, volunteer_code="VOL1")[0]["status"] == "cancelled"
    with pytest.raises(StateError):
        volunteers.reinstate_volunteer(house, ACTOR, "VOL1", on="2026-02-03")


def test_opportunity_performance_link_and_lifecycle(
    house: sqlite3.Connection,
) -> None:
    performance_id = add_performance(house)  # Hamlet, 2022-10-01T19:30
    with pytest.raises(ValidationError):  # performance kind needs a performance
        volunteers.create_opportunity(
            house,
            ACTOR,
            code="orphan",
            title="Orphan",
            starts_at="2026-10-01T18:00",
            ends_at="2026-10-01T22:00",
        )
    with pytest.raises(ValidationError):  # shift far from curtain
        volunteers.create_opportunity(
            house,
            ACTOR,
            code="far",
            title="Far",
            starts_at="2026-10-03T18:00",
            ends_at="2026-10-03T22:00",
            performance_id=performance_id,
        )
    with pytest.raises(NotFoundError):
        volunteers.create_opportunity(
            house,
            ACTOR,
            code="ghost",
            title="Ghost",
            starts_at="2026-10-01T18:00",
            ends_at="2026-10-01T22:00",
            performance_id=9999,
        )
    made = volunteers.create_opportunity(
        house,
        ACTOR,
        code="hamlet-ushers",
        title="Hamlet ushers",
        starts_at="2026-10-01T18:00",
        ends_at="2026-10-01T22:30",
        performance_id=performance_id,
    )
    assert made["venue_code"] == "GRAND"  # inherited from the performance
    assert made["production_code"] == "HAMLET"
    assert made["signup_deadline_at"] == "2026-10-01T16:00"  # two hours before
    with pytest.raises(StateError):  # no roles yet
        volunteers.open_opportunity(house, ACTOR, "HAMLET-USHERS", on="2026-09-01")
    volunteers.add_opportunity_role(house, ACTOR, "HAMLET-USHERS", role="usher", capacity=4)
    with pytest.raises(ConflictError):  # same role twice
        volunteers.add_opportunity_role(house, ACTOR, "HAMLET-USHERS", role="usher")
    opened = volunteers.open_opportunity(house, ACTOR, "HAMLET-USHERS", on="2026-09-01")
    assert opened["capacity"] == 4
    with pytest.raises(ValidationError):  # closing needs a note
        volunteers.close_opportunity(house, ACTOR, "HAMLET-USHERS", on="2026-09-02", note="")
    volunteers.close_opportunity(house, ACTOR, "HAMLET-USHERS", on="2026-09-02", note="Roster full")
    with pytest.raises(StateError):  # cannot complete before it ends
        volunteers.complete_opportunity(house, ACTOR, "HAMLET-USHERS", on="2026-09-03")
    done = volunteers.complete_opportunity(house, ACTOR, "HAMLET-USHERS", on="2026-10-02")
    assert done["status"] == "completed"


def test_signup_gates(house: sqlite3.Connection) -> None:
    active(house)
    apply(house, "vol2")  # still only applied
    opportunity(house)
    with pytest.raises(StateError):  # not active
        signed_up(house, "VOL2")
    answer = volunteers.check_eligibility(house, "VOL2", "SHIFT1", "usher", on="2026-02-01")
    assert answer["eligible"] is False
    assert answer["reasons"][0]["code"] == "volunteer_not_active"
    assert (
        volunteers.check_eligibility(house, "VOL1", "SHIFT1", "usher", on="2026-02-01")["eligible"]
        is True
    )
    signup = signed_up(house)
    assert signup["status"] == "signed_up"
    with pytest.raises(ConflictError):  # second place on the same opportunity
        volunteers.add_opportunity_role(house, ACTOR, "SHIFT1", role="cloakroom")
        volunteers.add_role(house, ACTOR, "VOL1", "cloakroom")
        signed_up(house, role="cloakroom")
    with pytest.raises(StateError):  # role not held
        opportunity(
            house, "shift2", starts_at="2026-02-14T18:00", ends_at="2026-02-14T22:00", role="driver"
        )
        signed_up(house, opp="SHIFT2", role="driver")


def test_signup_training_skill_age_and_check_gates(
    house: sqlite3.Connection,
) -> None:
    active(house)
    opportunity(
        house,
        "aid-shift",
        role="access_host",
        required_training_kind="first_aid",
        required_skill="sign_language",
        min_age=18,
    )
    volunteers.add_role(house, ACTOR, "VOL1", "access_host")
    answer = volunteers.check_eligibility(
        house, "VOL1", "AID-SHIFT", "access_host", on="2026-02-01"
    )
    codes = [r["code"] for r in answer["reasons"]]
    assert codes == ["skill_missing", "training_not_current"]
    volunteers.add_skill(house, ACTOR, "VOL1", "sign_language")
    volunteers.record_training(house, ACTOR, "VOL1", "AID1", completed_on="2026-01-20")
    assert (
        volunteers.check_eligibility(house, "VOL1", "AID-SHIFT", "access_host", on="2026-02-01")[
            "eligible"
        ]
        is True
    )
    # A check expiring before the shift blocks a checked role.
    opportunity(house, "late-shift", starts_at="2027-02-07T18:00", ends_at="2027-02-07T22:00")
    answer = volunteers.check_eligibility(house, "VOL1", "LATE-SHIFT", "usher", on="2026-12-01")
    assert [r["code"] for r in answer["reasons"]] == ["check_not_current"]
    # The same shift without the check gate is fine.
    opportunity(
        house,
        "open-shift",
        starts_at="2027-02-14T18:00",
        ends_at="2027-02-14T22:00",
        requires_check=False,
    )
    assert (
        volunteers.check_eligibility(house, "VOL1", "OPEN-SHIFT", "usher", on="2026-12-01")[
            "eligible"
        ]
        is True
    )
    # Age gate: seventeen on the shift date cannot take an 18+ role.
    active(house, "young1", date_of_birth="2008-06-01")
    opportunity(
        house, "bar-shift", starts_at="2026-02-21T18:00", ends_at="2026-02-21T22:00", min_age=18
    )
    answer = volunteers.check_eligibility(house, "YOUNG1", "BAR-SHIFT", "usher", on="2026-02-01")
    assert [r["code"] for r in answer["reasons"]] == ["under_age"]


def test_overlap_rest_and_weekly_cap(house: sqlite3.Connection) -> None:
    active(house, max_hours_per_week=8)
    opportunity(house)  # Sat 2022-02-07 18:00-22:00, four hours
    signed_up(house)
    opportunity(house, "overlap", starts_at="2026-02-07T21:00", ends_at="2026-02-07T23:00")
    with pytest.raises(StateError) as caught:
        signed_up(house, opp="OVERLAP")
    assert caught.value.code == "shift_overlap"
    # Sunday 08:00 is ten hours after Saturday 22:00: rest breach.
    opportunity(house, "early", starts_at="2026-02-08T08:00", ends_at="2026-02-08T12:00")
    with pytest.raises(StateError) as caught:
        signed_up(house, opp="EARLY")
    assert caught.value.code == "rest_breach"
    # Sunday 09:00 gives exactly eleven hours; but the week (Mon 2 Feb
    # to Sun 8 Feb) would hold eight hours, which is the cap, so it fits.
    opportunity(house, "sunday", starts_at="2026-02-08T09:00", ends_at="2026-02-08T13:00")
    assert signed_up(house, opp="SUNDAY")["status"] == "signed_up"
    # A third shift that week breaks the eight-hour cap.
    opportunity(house, "friday", starts_at="2026-02-06T09:00", ends_at="2026-02-06T11:00")
    with pytest.raises(StateError) as caught:
        signed_up(house, opp="FRIDAY", on="2026-02-01")
    assert caught.value.code == "weekly_cap_exceeded"
    # Next ISO week is a fresh allowance.
    opportunity(house, "next-week", starts_at="2026-02-14T18:00", ends_at="2026-02-14T22:00")
    assert signed_up(house, opp="NEXT-WEEK")["status"] == "signed_up"


def test_capacity_waitlist_and_promotion_skips_ineligible(
    house: sqlite3.Connection,
) -> None:
    active(house, "vol1")
    active(house, "vol2")
    active(house, "vol3")
    opportunity(house, capacity=1)
    first = signed_up(house, "VOL1")
    with pytest.raises(ConflictError):  # full, no waitlist asked for
        signed_up(house, "VOL2")
    waiting = signed_up(house, "VOL2", waitlist=True)
    assert waiting["status"] == "waitlisted"
    third = signed_up(house, "VOL3", waitlist=True)
    # VOL2's check lapses while waiting, so promotion must skip them.
    volunteers.record_check(
        house, ACTOR, "VOL2", kind="dbs_enhanced", status="expired", on="2026-02-03"
    )
    volunteers.cancel_signup(house, ACTOR, int(first["id"]), on="2026-02-04")
    rows = {
        r["volunteer_code"]: r["status"]
        for r in volunteers.list_signups(house, opportunity_code="SHIFT1")
    }
    assert rows == {"VOL1": "cancelled", "VOL2": "waitlisted", "VOL3": "signed_up"}
    assert third["status"] == "waitlisted"  # snapshot; the row moved on
    # Growing capacity promotes the next eligible volunteer once fixed.
    volunteers.record_check(
        house,
        ACTOR,
        "VOL2",
        kind="dbs_enhanced",
        status="clear",
        on="2026-02-04",
        reference="DBS-NEW",
        expires_on="2027-02-03",
    )
    role = volunteers.set_role_capacity(
        house, ACTOR, "SHIFT1", "usher", capacity=2, on="2026-02-04"
    )
    assert role["signed_up"] == 2
    assert role["waitlisted"] == 0
    with pytest.raises(ConflictError):  # never below confirmed sign-ups
        volunteers.set_role_capacity(house, ACTOR, "SHIFT1", "usher", capacity=1, on="2026-02-04")


def test_deadline_and_closed_opportunity(house: sqlite3.Connection) -> None:
    active(house)
    opportunity(house)
    with pytest.raises(StateError) as caught:  # deadline was 16:00 on the day
        signed_up(house, on="2026-02-08")
    assert caught.value.code in ("signup_deadline_passed", "shift_in_past")
    volunteers.close_opportunity(house, ACTOR, "SHIFT1", on="2026-02-02", note="Roster settled")
    answer = volunteers.check_eligibility(house, "VOL1", "SHIFT1", "usher", on="2026-02-02")
    assert answer["reasons"][0]["code"] == "opportunity_not_open"


def test_attendance_credits_late_and_caps(house: sqlite3.Connection) -> None:
    active(house)
    opportunity(house)  # 18:00-22:00
    signup = signed_up(house)
    with pytest.raises(ValidationError):  # before the shift
        volunteers.record_attendance(
            house, ACTOR, int(signup["id"]), outcome="attended", on="2026-02-06"
        )
    done = volunteers.record_attendance(
        house,
        ACTOR,
        int(signup["id"]),
        outcome="attended",
        on="2026-02-07",
        checked_in_at="2026-02-07T18:20",
        checked_out_at="2026-02-07T23:30",
    )
    # Twenty minutes late reclassifies; credit caps an hour past 22:00,
    # so 18:20 to 23:00 is 280 minutes.
    assert done["attendance"] == "late"
    assert done["credited_minutes"] == 280
    with pytest.raises(StateError):  # already recorded
        volunteers.record_attendance(
            house, ACTOR, int(signup["id"]), outcome="attended", on="2026-02-08"
        )
    volunteer = volunteers.get_volunteer(house, "VOL1")
    assert volunteer["credited_minutes"] == 280


def test_no_show_strikes_auto_suspend(house: sqlite3.Connection) -> None:
    active(house)
    opportunity(house)
    opportunity(house, "shift2", starts_at="2026-02-14T18:00", ends_at="2026-02-14T22:00")
    opportunity(house, "shift3", starts_at="2026-02-21T18:00", ends_at="2026-02-21T22:00")
    first = signed_up(house)
    second = signed_up(house, opp="SHIFT2")
    third = signed_up(house, opp="SHIFT3")
    one = volunteers.record_attendance(
        house, ACTOR, int(first["id"]), outcome="no_show", on="2026-02-07"
    )
    assert one["strikes"] == 2
    assert one["auto_suspended"] is False  # two is below the limit of three
    two = volunteers.record_attendance(
        house, ACTOR, int(second["id"]), outcome="no_show", on="2026-02-14"
    )
    assert two["auto_suspended"] is True  # four live strikes
    assert volunteers.get_volunteer(house, "VOL1")["status"] == "suspended"
    rows = {
        r["opportunity_code"]: r["status"]
        for r in volunteers.list_signups(house, volunteer_code="VOL1")
    }
    assert rows["SHIFT3"] == "cancelled"  # future shift cancelled
    assert third["status"] == "signed_up"  # snapshot from before
    report = volunteers.reliability_report(house, on="2026-02-15")
    mine = next(r for r in report if r["volunteer_code"] == "VOL1")
    assert mine["no_shows"] == 2
    assert mine["live_strikes"] == 4
    assert mine["attendance_bp"] == 0
    # Voiding on appeal clears the live strikes but not the suspension.
    volunteers.void_strike(house, ACTOR, int(first["id"]), note="Bus strike, evidenced")
    volunteers.void_strike(house, ACTOR, int(second["id"]), note="Hospital, evidenced")
    report = volunteers.reliability_report(house, on="2026-02-16")
    mine = next(r for r in report if r["volunteer_code"] == "VOL1")
    assert mine["live_strikes"] == 0
    assert volunteers.get_volunteer(house, "VOL1")["status"] == "suspended"
    volunteers.reinstate_volunteer(house, ACTOR, "VOL1", on="2026-02-17")
    assert volunteers.get_volunteer(house, "VOL1")["status"] == "active"


def test_late_cancel_strike_and_excused(house: sqlite3.Connection) -> None:
    active(house)
    opportunity(house)
    signup = signed_up(house)
    cancelled = volunteers.cancel_signup(
        house,
        ACTOR,
        int(signup["id"]),
        on="2026-02-07",
        at="2026-02-07T10:00",
        reason="Ill",
    )
    assert cancelled["strikes"] == 1  # inside twenty-four hours
    opportunity(house, "shift2", starts_at="2026-02-14T18:00", ends_at="2026-02-14T22:00")
    second = signed_up(house, opp="SHIFT2")
    early = volunteers.cancel_signup(
        house,
        ACTOR,
        int(second["id"]),
        on="2026-02-10",
        at="2026-02-10T10:00",
        reason="Family event",
    )
    assert early["strikes"] == 0
    opportunity(house, "shift3", starts_at="2026-02-21T18:00", ends_at="2026-02-21T22:00")
    third = signed_up(house, opp="SHIFT3")
    with pytest.raises(ValidationError):  # excused needs a note
        volunteers.record_attendance(
            house, ACTOR, int(third["id"]), outcome="excused", on="2026-02-21"
        )
    excused = volunteers.record_attendance(
        house,
        ACTOR,
        int(third["id"]),
        outcome="excused",
        on="2026-02-21",
        note="Agreed swap fell through",
    )
    assert excused["strikes"] == 0
    assert excused["credited_minutes"] == 0


def test_expenses_caps_receipts_and_separation(house: sqlite3.Connection) -> None:
    active(house)
    opportunity(house)  # travel cap $15, meal cap $10 by default
    signup = signed_up(house)
    with pytest.raises(StateError):  # not attended yet
        volunteers.submit_claim(
            house,
            ACTOR,
            int(signup["id"]),
            code="exp1",
            kind="travel",
            amount_cents=500,
            submitted_on="2026-02-07",
        )
    volunteers.record_attendance(
        house, ACTOR, int(signup["id"]), outcome="attended", on="2026-02-07"
    )
    claim = volunteers.submit_claim(
        house,
        ACTOR,
        int(signup["id"]),
        code="exp1",
        kind="travel",
        amount_cents=1_200,
        submitted_on="2026-02-08",
        description="Bus fare",
    )
    assert claim["status"] == "submitted"
    with pytest.raises(ConflictError):  # 1200 + 400 breaks the 1500 cap
        volunteers.submit_claim(
            house,
            ACTOR,
            int(signup["id"]),
            code="exp2",
            kind="travel",
            amount_cents=400,
            submitted_on="2026-02-08",
        )
    meal = volunteers.submit_claim(
        house,
        ACTOR,
        int(signup["id"]),
        code="exp3",
        kind="meals",
        amount_cents=1_000,
        submitted_on="2026-02-08",
    )
    assert meal["amount_cents"] == 1_000
    with pytest.raises(ConflictError):  # 'other' has no cap allowance
        volunteers.submit_claim(
            house,
            ACTOR,
            int(signup["id"]),
            code="exp4",
            kind="other",
            amount_cents=100,
            submitted_on="2026-02-08",
        )
    with pytest.raises(StateError):  # submitter cannot approve
        volunteers.decide_claim(house, ACTOR, "EXP1", approve=True, on="2026-02-09")
    approved = volunteers.decide_claim(house, OTHER, "EXP1", approve=True, on="2026-02-09")
    assert approved["decided_by"] == OTHER
    with pytest.raises(StateError):  # already decided
        volunteers.decide_claim(
            house, OTHER, "EXP1", approve=False, on="2026-02-10", note="Changed mind"
        )
    paid = volunteers.pay_claim(house, ACTOR, "EXP1", paid_on="2026-02-12", reference="BACS-1")
    assert paid["status"] == "paid"
    rejected = volunteers.decide_claim(
        house, OTHER, "EXP3", approve=False, on="2026-02-09", note="No receipt"
    )
    assert rejected["status"] == "rejected"
    # A rejected claim frees its cap room again.
    again = volunteers.submit_claim(
        house,
        ACTOR,
        int(signup["id"]),
        code="exp5",
        kind="meals",
        amount_cents=900,
        submitted_on="2026-02-10",
        receipt_reference="R-9",
    )
    assert again["status"] == "submitted"
    with pytest.raises(StateError):  # thirty-one days on is too late
        volunteers.submit_claim(
            house,
            ACTOR,
            int(signup["id"]),
            code="exp6",
            kind="travel",
            amount_cents=100,
            submitted_on="2026-03-10",
        )


def test_expense_receipt_threshold(house: sqlite3.Connection) -> None:
    active(house)
    made = volunteers.create_opportunity(
        house,
        ACTOR,
        code="tour1",
        title="Tour day",
        starts_at="2026-02-07T09:00",
        ends_at="2026-02-07T17:00",
        kind="tour",
        venue_code="GRAND",
        travel_cap_cents=5_000,
    )
    volunteers.add_opportunity_role(house, ACTOR, "TOUR1", role="usher")
    volunteers.open_opportunity(house, ACTOR, "TOUR1", on="2026-01-20")
    assert made["travel_cap_cents"] == 5_000
    signup = signed_up(house, opp="TOUR1")
    volunteers.record_attendance(
        house, ACTOR, int(signup["id"]), outcome="attended", on="2026-02-07"
    )
    with pytest.raises(ValidationError):  # over $25 needs a receipt
        volunteers.submit_claim(
            house,
            ACTOR,
            int(signup["id"]),
            code="big1",
            kind="travel",
            amount_cents=2_501,
            submitted_on="2026-02-08",
        )
    ok = volunteers.submit_claim(
        house,
        ACTOR,
        int(signup["id"]),
        code="big1",
        kind="travel",
        amount_cents=2_500,
        submitted_on="2026-02-08",
    )
    assert ok["amount_cents"] == 2_500  # exactly $25 needs none


def test_milestones_awarded_once(house: sqlite3.Connection) -> None:
    active(house)
    # One ten-hour shift earns the Debut badge exactly.
    opportunity(house, starts_at="2026-02-07T08:00", ends_at="2026-02-07T18:00")
    signup = signed_up(house)
    done = volunteers.record_attendance(
        house, ACTOR, int(signup["id"]), outcome="attended", on="2026-02-07"
    )
    assert done["credited_minutes"] == 600
    assert done["badges_awarded"] == ["Debut"]
    assert volunteers.get_volunteer(house, "VOL1")["badges"] == ["Debut"]
    badges = volunteers.list_milestones(house, "VOL1")
    assert [(b["threshold_hours"], b["badge"]) for b in badges] == [(10, "Debut")]
    # Another ten hours does not re-award Debut, nor reach 25 yet.
    opportunity(house, "shift2", starts_at="2026-02-14T08:00", ends_at="2026-02-14T18:00")
    second = signed_up(house, opp="SHIFT2")
    done = volunteers.record_attendance(
        house, ACTOR, int(second["id"]), outcome="attended", on="2026-02-14"
    )
    assert done["badges_awarded"] == []
    assert len(volunteers.list_milestones(house)) == 1


def test_reports_coverage_expiry_hours(house: sqlite3.Connection) -> None:
    active(house, "vol1")
    active(house, "vol2")
    performance_id = add_performance(house)
    volunteers.create_opportunity(
        house,
        ACTOR,
        code="hamlet-ushers",
        title="Hamlet ushers",
        starts_at="2026-10-01T18:00",
        ends_at="2026-10-01T22:30",
        performance_id=performance_id,
    )
    volunteers.add_opportunity_role(house, ACTOR, "HAMLET-USHERS", role="usher", capacity=4)
    volunteers.open_opportunity(house, ACTOR, "HAMLET-USHERS", on="2026-09-01")
    volunteers.sign_up(house, ACTOR, "VOL1", "HAMLET-USHERS", "usher", on="2026-09-02")
    volunteers.sign_up(house, ACTOR, "VOL2", "HAMLET-USHERS", "usher", on="2026-09-02")
    coverage = volunteers.coverage_report(house, performance_id=performance_id)
    assert len(coverage) == 1
    assert coverage[0]["capacity"] == 4
    assert coverage[0]["signed_up"] == 2
    assert coverage[0]["shortfall"] == 2
    assert coverage[0]["coverage_bp"] == 5_000
    assert coverage[0]["production_code"] == "HAMLET"
    # Expiry horizon: checks expire 2027-01-09, core training 2027-01-11.
    horizon = volunteers.expiry_report(house, on="2026-12-15", within_days=30)
    items = {(row["volunteer_code"], row["item"]) for row in horizon}
    assert ("VOL1", "check:dbs_enhanced") in items
    assert ("VOL1", "training:safeguarding") in items
    check_row = next(r for r in horizon if r["item"].startswith("check:"))
    assert check_row["days_left"] == 25
    assert check_row["overdue"] is False
    overdue = volunteers.expiry_report(house, on="2027-01-10", within_days=0)
    assert any(r["overdue"] for r in overdue)
    # Hours: attend a February shift, then summarise February.
    opportunity(house)
    signup = signed_up(house)
    volunteers.record_attendance(
        house, ACTOR, int(signup["id"]), outcome="attended", on="2026-02-07"
    )
    volunteers.submit_claim(
        house,
        ACTOR,
        int(signup["id"]),
        code="exp1",
        kind="travel",
        amount_cents=1_200,
        submitted_on="2026-02-08",
    )
    volunteers.decide_claim(house, OTHER, "EXP1", approve=True, on="2026-02-09")
    volunteers.pay_claim(house, ACTOR, "EXP1", paid_on="2026-02-12")
    hours = volunteers.hours_report(house, starts_on="2026-02-01", ends_on="2026-02-28")
    mine = next(r for r in hours if r["volunteer_code"] == "VOL1")
    assert mine["shifts"] == 1
    assert mine["credited_minutes"] == 240
    assert mine["credited_hours"] == 4
    assert mine["expenses_paid_cents"] == 1_200
    with pytest.raises(ValidationError):
        volunteers.hours_report(house, starts_on="2026-03-01", ends_on="2026-02-01")


def test_opportunity_cancel_clears_signups_strike_free(
    house: sqlite3.Connection,
) -> None:
    active(house)
    opportunity(house)
    signup = signed_up(house)
    cancelled = volunteers.cancel_opportunity(
        house, ACTOR, "SHIFT1", on="2026-02-06", note="Performance cancelled"
    )
    assert cancelled["status"] == "cancelled"
    row = volunteers.list_signups(house, opportunity_code="SHIFT1")[0]
    assert row["status"] == "cancelled"
    assert row["strikes"] == 0
    with pytest.raises(StateError):  # attendance on a cancelled sign-up
        volunteers.record_attendance(
            house, ACTOR, int(signup["id"]), outcome="attended", on="2026-02-07"
        )


def test_role_removal_blocked_by_future_signup(house: sqlite3.Connection) -> None:
    active(house)
    opportunity(house)
    signup = signed_up(house)
    with pytest.raises(ConflictError):
        volunteers.remove_role(house, ACTOR, "VOL1", "usher")
    volunteers.cancel_signup(house, ACTOR, int(signup["id"]), on="2026-02-02")
    volunteers.remove_role(house, ACTOR, "VOL1", "usher")
    assert volunteers.get_volunteer(house, "VOL1")["roles"] == []
    with pytest.raises(NotFoundError):
        volunteers.remove_role(house, ACTOR, "VOL1", "usher")


def test_cli_volunteer_flow(run: Callable[..., int]) -> None:
    assert run("venue", "add", "grand", "Grand Theatre") == 0
    assert run("volunteer", "course-create", "safe1", "Safeguarding", "safeguarding") == 0
    assert run("volunteer", "course-create", "fire1", "Fire safety", "fire_safety") == 0
    assert (
        run(
            "volunteer",
            "apply",
            "vol1",
            "Vol One",
            "vol1@example.org",
            "2026-01-05",
            "--date-of-birth",
            "1990-04-02",
            "--emergency-name",
            "Kin",
            "--emergency-phone",
            "0100",
            "--roles",
            "usher",
            "--skills",
            "languages",
        )
        == 0
    )
    assert (
        run("volunteer", "interview", "VOL1", "2026-01-07", "--interviewer", "House Manager") == 0
    )
    assert run("volunteer", "reference-add", "VOL1", "Ref One", "2026-01-05") == 0
    assert run("volunteer", "reference-add", "VOL1", "Ref Two", "2026-01-05") == 0
    assert run("volunteer", "reference-decide", "1", "received", "2026-01-09") == 0
    assert run("volunteer", "reference-decide", "2", "received", "2026-01-10") == 0
    assert run("volunteer", "reference-list", "VOL1") == 0
    assert (
        run(
            "volunteer",
            "check-record",
            "VOL1",
            "dbs_enhanced",
            "clear",
            "2026-01-10",
            "--reference",
            "DBS-1",
            "--expires-on",
            "2027-01-09",
        )
        == 0
    )
    assert run("volunteer", "checked", "VOL1", "2026-01-11") == 0
    assert run("volunteer", "training-record", "VOL1", "SAFE1", "2026-01-12") == 0
    assert run("volunteer", "training-record", "VOL1", "FIRE1", "2026-01-12") == 0
    assert run("volunteer", "training-list", "VOL1") == 0
    assert run("volunteer", "trained", "VOL1", "2026-01-13") == 0
    assert run("volunteer", "activate", "VOL1", "2026-01-14") == 0
    assert run("volunteer", "list", "--status", "active") == 0
    assert run("volunteer", "show", "VOL1") == 0
    assert (
        run(
            "volunteer",
            "opportunity-create",
            "shift1",
            "Saturday ushers",
            "2026-02-07T18:00",
            "2026-02-07T22:00",
            "--kind",
            "event",
            "--venue",
            "GRAND",
        )
        == 0
    )
    assert run("volunteer", "opportunity-role-add", "SHIFT1", "usher", "--capacity", "2") == 0
    assert run("volunteer", "opportunity-open", "SHIFT1", "2026-01-20") == 0
    assert run("volunteer", "opportunity-list", "--status", "open") == 0
    assert run("volunteer", "opportunity-show", "SHIFT1") == 0
    assert run("volunteer", "eligibility", "VOL1", "SHIFT1", "usher", "2026-02-01") == 0
    assert run("volunteer", "signup", "VOL1", "SHIFT1", "usher", "2026-02-01") == 0
    assert run("volunteer", "signup-list", "--opportunity", "SHIFT1") == 0
    assert run("volunteer", "attendance", "1", "attended", "2026-02-07") == 0
    assert run("volunteer", "claim-submit", "1", "exp1", "travel", "12.00", "2026-02-08") == 0
    # The submitter cannot approve their own claim.
    assert run("volunteer", "claim-approve", "EXP1", "2026-02-09") == 1
    assert run("volunteer", "claim-approve", "EXP1", "2026-02-09", actor=OTHER) == 0
    assert run("volunteer", "claim-pay", "EXP1", "2026-02-12", "--reference", "BACS-1") == 0
    assert run("volunteer", "claim-list", "--volunteer", "VOL1") == 0
    assert run("volunteer", "coverage", "--venue", "GRAND") == 0
    assert run("volunteer", "expiry", "2026-12-15", "--within-days", "30") == 0
    assert run("volunteer", "hours", "2026-02-01", "2026-02-28") == 0
    assert run("volunteer", "reliability", "2026-02-15") == 0
    assert run("volunteer", "milestones", "--volunteer", "VOL1") == 0
    assert run("volunteer", "course-list") == 0
    # Mutations still demand an actor.
    assert run("volunteer", "suspend", "VOL1", "2026-02-20", "--note", "Review", actor=None) == 2


def test_migration_from_schema_53(tmp_path: Path) -> None:
    path = tmp_path / "old.db"
    raw = sqlite3.connect(path, isolation_level=None)
    for number, script in MIGRATIONS:
        if number > 53:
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
        assert current_version(conn) == SCHEMA_VERSION >= 54
        tables = {
            row["name"]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            ).fetchall()
        }
        assert {
            "volunteers",
            "volunteer_roles",
            "volunteer_skills",
            "volunteer_references",
            "volunteer_training_courses",
            "volunteer_training_completions",
            "volunteer_opportunities",
            "volunteer_opportunity_roles",
            "volunteer_signups",
            "volunteer_expense_claims",
            "volunteer_milestones",
        } <= tables
        assert conn.execute("SELECT code FROM venues").fetchone()["code"] == "GRAND"
    finally:
        conn.close()
