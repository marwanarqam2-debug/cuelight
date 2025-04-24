"""Child licensing: licences, chaperones, caps, ratio, sign-in/out."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable
from datetime import date, time

import pytest

from cuelight import childlicence, portability, productions
from cuelight.db import MIGRATIONS, SCHEMA_VERSION, current_version
from cuelight.errors import ConflictError, NotFoundError, StateError, ValidationError
from tests.conftest import ACTOR


@pytest.fixture
def house(conn: sqlite3.Connection) -> sqlite3.Connection:
    productions.add_production(
        conn, ACTOR, code="panto", title="Panto", runtime_minutes=90, intervals=1
    )
    productions.add_production(
        conn, ACTOR, code="hamlet", title="Hamlet", runtime_minutes=120, intervals=1
    )
    return conn


def child(conn: sqlite3.Connection, code: str = "kid1", **overrides: object) -> dict:
    values: dict[str, object] = {
        "code": code,
        "name": f"Child {code.upper()}",
        "date_of_birth": "2016-03-01",  # 10 in September 2022
        "registered_on": "2026-08-15",
        "guardian_name": "Pat Parent",
    }
    values.update(overrides)
    return childlicence.add_child(conn, ACTOR, **values)  # type: ignore[arg-type]


def licence(conn: sqlite3.Connection, code: str = "lic1", **overrides: object) -> dict:
    values: dict[str, object] = {
        "code": code,
        "child_code": "KID1",
        "authority": "Borough Council",
        "licence_number": "CL-2026-001",
        "valid_from_on": "2026-09-01",
        "valid_to_on": "2026-12-31",
        "max_minutes_per_day": 240,
        "max_days_per_week": 3,
    }
    values.update(overrides)
    return childlicence.add_licence(conn, ACTOR, **values)  # type: ignore[arg-type]


def chaperone(conn: sqlite3.Connection, code: str = "chap1", **overrides: object) -> dict:
    values: dict[str, object] = {
        "code": code,
        "name": f"Chaperone {code.upper()}",
        "licence_number": "CH-2026-001",
        "valid_from_on": "2026-01-01",
        "valid_to_on": "2026-12-31",
    }
    values.update(overrides)
    return childlicence.add_chaperone(conn, ACTOR, **values)  # type: ignore[arg-type]


def stocked(conn: sqlite3.Connection) -> None:
    child(conn)
    licence(conn)
    chaperone(conn)


def assign(conn: sqlite3.Connection, code: str = "as1", **overrides: object) -> dict:
    values: dict[str, object] = {
        "code": code,
        "child_code": "KID1",
        "licence_code": "LIC1",
        "chaperone_code": "CHAP1",
        "production_code": "PANTO",
        "kind": "performance",
        "starts_at": "2026-09-07T18:00",  # Monday
        "ends_at": "2026-09-07T21:00",
    }
    values.update(overrides)
    return childlicence.add_assignment(conn, ACTOR, **values)  # type: ignore[arg-type]


# ------------------------------------------------------------------- helpers


def test_age_bands_and_week_bounds() -> None:
    assert childlicence.age_on(date(2016, 3, 1), date(2026, 2, 28)) == 9
    assert childlicence.age_on(date(2016, 3, 1), date(2026, 3, 1)) == 10
    assert childlicence.latest_finish(7) == time(20, 0)
    assert childlicence.latest_finish(8) == time(21, 0)
    assert childlicence.latest_finish(12) == time(22, 0)
    assert childlicence.latest_finish(17) == time(23, 0)
    with pytest.raises(ValidationError):
        childlicence.latest_finish(18)
    monday, sunday = childlicence.week_bounds(date(2026, 9, 9))
    assert monday == date(2026, 9, 7)
    assert sunday == date(2026, 9, 13)


# ------------------------------------------------------------------ children


def test_child_registration(house: sqlite3.Connection) -> None:
    made = child(house)
    assert made["code"] == "KID1"
    assert made["age"] == 10
    assert made["latest_finish"] == "21:00"
    assert made["active_licences"] == 0
    assert [row["code"] for row in childlicence.list_children(house)] == ["KID1"]
    shown = childlicence.get_child(house, "KID1", as_of="2026-09-07")
    assert shown["age"] == 10
    inactive = childlicence.set_child_status(house, ACTOR, "KID1", "inactive")
    assert inactive["status"] == "inactive"
    with pytest.raises(StateError):
        childlicence.set_child_status(house, ACTOR, "KID1", "inactive")


def test_child_refusals(house: sqlite3.Connection) -> None:
    child(house)
    with pytest.raises(ConflictError) as exc:
        child(house)
    assert exc.value.code == "child_exists"
    with pytest.raises(ValidationError) as exc:
        child(house, "kid2", date_of_birth="2008-01-01")
    assert exc.value.code == "not_a_child"
    with pytest.raises(ValidationError):
        child(house, "kid2", date_of_birth="2027-01-01")
    with pytest.raises(NotFoundError) as exc:
        childlicence.get_child(house, "NOPE")
    assert exc.value.code == "child_not_found"


# ------------------------------------------------------------------ licences


def test_licence_registration_and_overlap(house: sqlite3.Connection) -> None:
    child(house)
    made = licence(house, conditions="No Sunday working")
    assert made["child_code"] == "KID1"
    assert made["max_minutes_per_day"] == 240
    assert made["assignments"] == 0
    assert childlicence.get_child(house, "KID1")["active_licences"] == 1
    with pytest.raises(ConflictError) as exc:
        licence(house, "lic2", valid_from_on="2026-12-01", valid_to_on="2027-03-31")
    assert exc.value.code == "licence_overlap"
    # A licence starting after the first ends is fine.
    later = licence(house, "lic2", valid_from_on="2027-01-01", valid_to_on="2027-06-30")
    assert later["status"] == "active"
    assert len(childlicence.list_licences(house, child_code="KID1")) == 2
    assert len(childlicence.list_licences(house, status="active")) == 2


def test_licence_refusals(house: sqlite3.Connection) -> None:
    child(house)
    licence(house)
    with pytest.raises(ConflictError) as exc:
        licence(house)
    assert exc.value.code == "licence_exists"
    with pytest.raises(NotFoundError):
        licence(house, "lic9", child_code="NOPE")
    with pytest.raises(ValidationError) as exc:
        licence(house, "lic9", valid_from_on="2027-02-01", valid_to_on="2027-01-01")
    assert exc.value.code == "bad_licence_dates"
    with pytest.raises(ValidationError):
        licence(house, "lic9", max_minutes_per_day=10)
    with pytest.raises(ValidationError):
        licence(house, "lic9", max_days_per_week=8)
    # Born 2016-03-01: the eighteenth birthday is 2034-03-01.
    with pytest.raises(ValidationError) as exc:
        licence(house, "lic9", valid_from_on="2034-01-01", valid_to_on="2034-06-30")
    assert exc.value.code == "licence_past_eighteen"
    with pytest.raises(NotFoundError):
        childlicence.get_licence(house, "NOPE")


def test_licence_status_transitions(house: sqlite3.Connection) -> None:
    child(house)
    licence(house)
    suspended = childlicence.set_licence_status(house, ACTOR, "LIC1", "suspended")
    assert suspended["status"] == "suspended"
    # While suspended, an overlapping active licence may be recorded...
    licence(house, "lic2", valid_from_on="2026-10-01", valid_to_on="2026-10-31")
    # ...which then blocks reactivating the first.
    with pytest.raises(ConflictError) as exc:
        childlicence.set_licence_status(house, ACTOR, "LIC1", "active")
    assert exc.value.code == "licence_overlap"
    childlicence.set_licence_status(house, ACTOR, "LIC2", "revoked")
    assert childlicence.set_licence_status(house, ACTOR, "LIC1", "active")["status"] == "active"
    childlicence.set_licence_status(house, ACTOR, "LIC1", "revoked")
    with pytest.raises(StateError) as exc:
        childlicence.set_licence_status(house, ACTOR, "LIC1", "active")
    assert exc.value.code == "bad_licence_transition"


# ---------------------------------------------------------------- chaperones


def test_chaperone_registration(house: sqlite3.Connection) -> None:
    made = chaperone(house)
    assert made["max_children"] == 12
    assert made["assignments"] == 0
    small = chaperone(house, "chap2", max_children=2)
    assert small["max_children"] == 2
    assert len(childlicence.list_chaperones(house, status="active")) == 2
    with pytest.raises(ConflictError):
        chaperone(house)
    with pytest.raises(ValidationError):
        chaperone(house, "chap3", max_children=13)
    with pytest.raises(ValidationError):
        chaperone(house, "chap3", max_children=0)
    with pytest.raises(ValidationError):
        chaperone(house, "chap3", valid_from_on="2027-01-01", valid_to_on="2026-01-01")
    with pytest.raises(NotFoundError):
        childlicence.get_chaperone(house, "NOPE")
    suspended = childlicence.set_chaperone_status(house, ACTOR, "CHAP1", "suspended")
    assert suspended["status"] == "suspended"
    assert childlicence.set_chaperone_status(house, ACTOR, "CHAP1", "retired")["status"] == (
        "retired"
    )
    with pytest.raises(StateError):
        childlicence.set_chaperone_status(house, ACTOR, "CHAP1", "active")


# --------------------------------------------------------------- assignments


def test_assignment_happy_path(house: sqlite3.Connection) -> None:
    stocked(house)
    made = assign(house)
    assert made["status"] == "scheduled"
    assert made["scheduled_minutes"] == 180
    assert made["actual_minutes"] is None
    assert made["age"] == 10
    assert made["latest_finish"] == "21:00"
    assert childlicence.get_licence(house, "LIC1")["assignments"] == 1
    view = childlicence.get_chaperone(house, "CHAP1")
    assert view["assignments"] == 1
    assert view["children"] == 1
    assert [row["code"] for row in childlicence.list_assignments(house)] == ["AS1"]
    assert childlicence.list_assignments(house, kind="rehearsal") == []


def test_assignment_validity_and_finish_rules(house: sqlite3.Connection) -> None:
    stocked(house)
    # Before the licence window.
    with pytest.raises(StateError) as exc:
        assign(house, starts_at="2026-08-31T18:00", ends_at="2026-08-31T20:00")
    assert exc.value.code == "outside_licence_validity"
    # After the licence window.
    with pytest.raises(StateError) as exc:
        assign(house, starts_at="2027-01-04T18:00", ends_at="2027-01-04T20:00")
    assert exc.value.code == "outside_licence_validity"
    # Age 10: latest finish 21:00.
    with pytest.raises(StateError) as exc:
        assign(house, starts_at="2026-09-07T18:30", ends_at="2026-09-07T21:30")
    assert exc.value.code == "past_latest_finish"
    # Suspended licence.
    childlicence.set_licence_status(house, ACTOR, "LIC1", "suspended")
    with pytest.raises(StateError) as exc:
        assign(house)
    assert exc.value.code == "licence_not_active"
    childlicence.set_licence_status(house, ACTOR, "LIC1", "active")
    # Suspended chaperone.
    childlicence.set_chaperone_status(house, ACTOR, "CHAP1", "suspended")
    with pytest.raises(StateError) as exc:
        assign(house)
    assert exc.value.code == "chaperone_not_active"
    childlicence.set_chaperone_status(house, ACTOR, "CHAP1", "active")
    # Chaperone licence does not cover the date.
    chaperone(house, "chap2", valid_from_on="2026-01-01", valid_to_on="2026-06-30")
    with pytest.raises(StateError) as exc:
        assign(house, chaperone_code="CHAP2")
    assert exc.value.code == "outside_chaperone_validity"
    # Another child's licence.
    child(house, "kid2")
    with pytest.raises(ConflictError) as exc:
        assign(house, child_code="KID2")
    assert exc.value.code == "licence_child_mismatch"


def test_assignment_time_refusals(house: sqlite3.Connection) -> None:
    stocked(house)
    with pytest.raises(ValidationError):
        assign(house, starts_at="2026-09-07T21:00", ends_at="2026-09-07T18:00")
    with pytest.raises(ValidationError):
        assign(house, starts_at="2026-09-07T18:00", ends_at="2026-09-08T01:00")
    with pytest.raises(ValidationError):
        assign(house, kind="publicity")
    assign(house)
    with pytest.raises(ConflictError) as exc:
        assign(house)
    assert exc.value.code == "assignment_exists"
    with pytest.raises(ConflictError) as exc:
        assign(house, "as2", starts_at="2026-09-07T19:00", ends_at="2026-09-07T20:00")
    assert exc.value.code == "assignment_overlap"
    with pytest.raises(NotFoundError):
        childlicence.get_assignment(house, "NOPE")
    productions.set_production_status(house, ACTOR, "HAMLET", "cancelled")
    with pytest.raises(StateError) as exc:
        assign(
            house,
            "as3",
            production_code="HAMLET",
            starts_at="2026-09-08T18:00",
            ends_at="2026-09-08T20:00",
        )
    assert exc.value.code == "production_cancelled"
    childlicence.set_child_status(house, ACTOR, "KID1", "inactive")
    with pytest.raises(StateError) as exc:
        assign(house, "as4", starts_at="2026-09-09T18:00", ends_at="2026-09-09T20:00")
    assert exc.value.code == "child_inactive"


def test_daily_hours_cap(house: sqlite3.Connection) -> None:
    stocked(house)
    assign(house)  # 180 of 240 minutes on Monday
    with pytest.raises(StateError) as exc:
        assign(
            house,
            "as2",
            kind="rehearsal",
            starts_at="2026-09-07T15:00",
            ends_at="2026-09-07T16:30",
        )
    assert exc.value.code == "daily_hours_cap"
    # Exactly to the cap is allowed.
    made = assign(
        house, "as2", kind="rehearsal", starts_at="2026-09-07T15:00", ends_at="2026-09-07T16:00"
    )
    assert made["scheduled_minutes"] == 60
    # Cancelling frees the minutes again.
    childlicence.cancel_assignment(house, ACTOR, "AS1", reason="Cast change")
    made = assign(
        house, "as3", kind="rehearsal", starts_at="2026-09-07T16:30", ends_at="2026-09-07T19:30"
    )
    assert made["scheduled_minutes"] == 180


def test_weekly_days_cap(house: sqlite3.Connection) -> None:
    stocked(house)
    assign(house)  # Mon
    assign(house, "as2", starts_at="2026-09-08T18:00", ends_at="2026-09-08T20:00")
    assign(house, "as3", starts_at="2026-09-09T18:00", ends_at="2026-09-09T20:00")
    # A fourth day that week breaks the 3-day cap...
    with pytest.raises(StateError) as exc:
        assign(house, "as4", starts_at="2026-09-10T18:00", ends_at="2026-09-10T20:00")
    assert exc.value.code == "weekly_days_cap"
    # ...but another call on an already-worked day is fine.
    made = assign(
        house, "as4", kind="rehearsal", starts_at="2026-09-09T15:00", ends_at="2026-09-09T16:00"
    )
    assert made["status"] == "scheduled"
    # Next week is a fresh allowance.
    made = assign(house, "as5", starts_at="2026-09-14T18:00", ends_at="2026-09-14T20:00")
    assert made["status"] == "scheduled"


def test_rest_day_rule(house: sqlite3.Connection) -> None:
    child(house)
    licence(house, max_days_per_week=7, max_minutes_per_day=480)
    chaperone(house)
    # Wednesday 2022-09-02 through Monday 2022-09-07: six days in a row,
    # split across two licence weeks so only the rest rule can bite.
    for index, day in enumerate(
        ["2026-09-02", "2026-09-03", "2026-09-04", "2026-09-05", "2026-09-06", "2026-09-07"]
    ):
        assign(
            house,
            f"as{index}",
            starts_at=f"{day}T18:00",
            ends_at=f"{day}T20:00",
        )
    with pytest.raises(StateError) as exc:
        assign(house, "as9", starts_at="2026-09-08T18:00", ends_at="2026-09-08T20:00")
    assert exc.value.code == "rest_day_rule"
    # A rest day on Tuesday makes Wednesday legal again.
    made = assign(house, "as9", starts_at="2026-09-09T18:00", ends_at="2026-09-09T20:00")
    assert made["status"] == "scheduled"


def test_chaperone_ratio(house: sqlite3.Connection) -> None:
    chaperone(house, max_children=2)
    for code in ("kid1", "kid2", "kid3"):
        child(house, code)
        licence(house, f"lic{code[-1]}", child_code=code.upper())
    assign(house, "as1")
    assign(house, "as2", child_code="KID2", licence_code="LIC2")
    with pytest.raises(StateError) as exc:
        assign(house, "as3", child_code="KID3", licence_code="LIC3")
    assert exc.value.code == "chaperone_ratio_full"
    # A non-overlapping call with the same chaperone is fine.
    made = assign(
        house,
        "as3",
        child_code="KID3",
        licence_code="LIC3",
        kind="rehearsal",
        starts_at="2026-09-07T15:30",
        ends_at="2026-09-07T16:30",
    )
    assert made["status"] == "scheduled"
    # Cancelling one overlapping assignment frees a ratio place.
    childlicence.cancel_assignment(house, ACTOR, "AS2")
    made = assign(house, "as4", child_code="KID3", licence_code="LIC3")
    assert made["status"] == "scheduled"


# --------------------------------------------------------------- sign-in/out


def test_sign_in_out_actual_minutes(house: sqlite3.Connection) -> None:
    stocked(house)
    assign(house)
    with pytest.raises(StateError) as exc:
        childlicence.sign_out(house, ACTOR, "AS1", at="2026-09-07T21:00")
    assert exc.value.code == "not_signed_in"
    with pytest.raises(ValidationError) as exc:
        childlicence.sign_in(house, ACTOR, "AS1", at="2026-09-07T16:00")
    assert exc.value.code == "bad_sign_in_time"
    signed = childlicence.sign_in(house, ACTOR, "AS1", at="2026-09-07T17:30")
    assert signed["signed_in_at"] == "2026-09-07T17:30"
    with pytest.raises(StateError) as exc:
        childlicence.sign_in(house, ACTOR, "AS1", at="2026-09-07T17:45")
    assert exc.value.code == "already_signed_in"
    with pytest.raises(StateError):
        childlicence.cancel_assignment(house, ACTOR, "AS1")
    with pytest.raises(ValidationError):
        childlicence.sign_out(house, ACTOR, "AS1", at="2026-09-07T17:15")
    done = childlicence.sign_out(house, ACTOR, "AS1", at="2026-09-07T21:15")
    assert done["status"] == "completed"
    assert done["actual_minutes"] == 225
    assert done["scheduled_minutes"] == 180
    with pytest.raises(StateError):
        childlicence.sign_in(house, ACTOR, "AS1", at="2026-09-07T18:00")


def test_no_show_and_cancel(house: sqlite3.Connection) -> None:
    stocked(house)
    assign(house)
    with pytest.raises(ValidationError) as exc:
        childlicence.mark_no_show(house, ACTOR, "AS1", at="2026-09-07T20:00")
    assert exc.value.code == "bad_no_show_time"
    made = childlicence.mark_no_show(house, ACTOR, "AS1", at="2026-09-07T21:30")
    assert made["status"] == "no_show"
    with pytest.raises(StateError):
        childlicence.cancel_assignment(house, ACTOR, "AS1")
    # A no-show frees the day for a replacement call at the same time.
    replacement = assign(house, "as2")
    assert replacement["status"] == "scheduled"
    cancelled = childlicence.cancel_assignment(house, ACTOR, "AS2", reason="Ill")
    assert cancelled["status"] == "cancelled"
    assert cancelled["cancel_reason"] == "Ill"


# ------------------------------------------------------------------ reports


def test_expiry_report(house: sqlite3.Connection) -> None:
    stocked(house)
    licence(
        house,
        "lic2",
        child_code="KID1",
        valid_from_on="2027-01-01",
        valid_to_on="2027-01-20",
    )
    chaperone(house, "chap2", valid_from_on="2026-01-01", valid_to_on="2026-09-20")
    report = childlicence.expiry_report(house, as_of="2026-09-07", within_days=30)
    assert report["licence_count"] == 0
    assert report["chaperone_count"] == 1
    assert report["chaperones"][0]["days_left"] == 13
    assert report["expired_count"] == 0
    later = childlicence.expiry_report(house, as_of="2026-12-15", within_days=30)
    assert later["licence_count"] == 1  # LIC1 ends 2022-12-31
    assert later["expired_count"] == 1  # CHAP2 already expired
    with pytest.raises(ValidationError):
        childlicence.expiry_report(house, as_of="2026-12-15", within_days=999)


def test_hours_report_near_cap(house: sqlite3.Connection) -> None:
    stocked(house)
    # Weekly allowance: 240 x 3 = 720 minutes. Book 180 x 3 = 540 (75%).
    assign(house)
    assign(house, "as2", starts_at="2026-09-08T18:00", ends_at="2026-09-08T21:00")
    assign(house, "as3", starts_at="2026-09-09T18:00", ends_at="2026-09-09T21:00")
    report = childlicence.hours_report(house, week_from_on="2026-09-07")
    assert report["child_count"] == 1
    row = report["children"][0]
    assert row["days_worked"] == 3
    assert row["scheduled_minutes"] == 540
    assert row["weekly_allowance_minutes"] == 720
    assert row["near_cap"] is False
    # One more hour on a worked day takes the child to 600/720 = 83%.
    assign(house, "as4", kind="rehearsal", starts_at="2026-09-09T16:30", ends_at="2026-09-09T17:30")
    childlicence.sign_in(house, ACTOR, "AS1", at="2026-09-07T17:45")
    childlicence.sign_out(house, ACTOR, "AS1", at="2026-09-07T21:00")
    report = childlicence.hours_report(house, week_from_on="2026-09-07")
    row = report["children"][0]
    assert row["scheduled_minutes"] == 600
    assert row["actual_minutes"] == 195
    assert row["near_cap"] is True
    assert report["near_cap_children"] == 1
    with pytest.raises(ValidationError) as exc:
        childlicence.hours_report(house, week_from_on="2026-09-08")
    assert exc.value.code == "bad_week_start"


def test_digest_attention(house: sqlite3.Connection) -> None:
    stocked(house)
    assign(house)  # Monday 2022-09-07, never signed in
    fresh = childlicence.digest(house, as_of="2026-09-07")
    assert fresh["active_children"] == 1
    assert fresh["unsigned_finished_calls"] == 0
    assert fresh["attention_count"] == 0
    stale = childlicence.digest(house, as_of="2026-09-09")
    assert stale["unsigned_finished_calls"] == 1
    assert stale["attention_count"] == 1
    childlicence.mark_no_show(house, ACTOR, "AS1", at="2026-09-09T10:00")
    expiring = childlicence.digest(house, as_of="2026-12-10")
    assert expiring["expiring_licences"] == 1
    assert expiring["expiring_chaperone_licences"] == 1
    assert expiring["attention_count"] == 2


def test_schema_and_export_tables(house: sqlite3.Connection) -> None:
    assert SCHEMA_VERSION >= 79
    assert 79 in [number for number, _script in MIGRATIONS]
    assert current_version(house) == SCHEMA_VERSION
    for table in (
        "child_performers",
        "child_licences",
        "child_chaperones",
        "child_assignments",
    ):
        assert table in portability.EXPORT_TABLES


# ---------------------------------------------------------------------- CLI


def test_cli_flow(run: Callable[..., int], capsys: pytest.CaptureFixture[str]) -> None:
    assert run("production", "add", "panto", "Panto") == 0
    capsys.readouterr()
    assert (
        run(
            "childlicence",
            "child-add",
            "kid1",
            "Kim Kid",
            "2016-03-01",
            "2026-08-15",
            "--guardian-name",
            "Pat Parent",
        )
        == 0
    )
    assert "age 10, latest finish 21:00" in capsys.readouterr().out
    assert run("childlicence", "children", "--as-of", "2026-09-07") == 0
    assert "KID1" in capsys.readouterr().out
    assert run("childlicence", "child-show", "KID1", "--as-of", "2026-09-07") == 0
    capsys.readouterr()
    assert (
        run(
            "childlicence",
            "licence-add",
            "lic1",
            "KID1",
            "Borough Council",
            "CL-2026-001",
            "2026-09-01",
            "2026-12-31",
            "240",
            "3",
        )
        == 0
    )
    assert "240 minutes/day, 3 day(s)/week" in capsys.readouterr().out
    assert run("childlicence", "licences", "--child", "KID1") == 0
    capsys.readouterr()
    assert run("childlicence", "licence-show", "LIC1") == 0
    capsys.readouterr()
    assert (
        run(
            "childlicence",
            "chaperone-add",
            "chap1",
            "Chas Chaperone",
            "CH-2026-001",
            "2026-01-01",
            "2026-12-31",
        )
        == 0
    )
    assert "ratio capacity 1:12" in capsys.readouterr().out
    assert run("childlicence", "chaperones") == 0
    capsys.readouterr()
    assert run("childlicence", "chaperone-show", "CHAP1") == 0
    capsys.readouterr()
    assert (
        run(
            "childlicence",
            "assign",
            "as1",
            "KID1",
            "LIC1",
            "CHAP1",
            "PANTO",
            "performance",
            "2026-09-07T18:00",
            "2026-09-07T21:00",
        )
        == 0
    )
    assert "(180 minutes)" in capsys.readouterr().out
    # Past the age-band latest finish is a negative answer (exit 1).
    assert (
        run(
            "childlicence",
            "assign",
            "as2",
            "KID1",
            "LIC1",
            "CHAP1",
            "PANTO",
            "performance",
            "2026-09-08T18:30",
            "2026-09-08T21:30",
        )
        == 1
    )
    capsys.readouterr()
    assert run("childlicence", "assignments", "--child", "KID1") == 0
    assert "AS1" in capsys.readouterr().out
    assert run("childlicence", "assignment-show", "AS1") == 0
    assert "latest finish 21:00" in capsys.readouterr().out
    assert run("childlicence", "sign-in", "AS1", "2026-09-07T17:30") == 0
    assert "signed in at 2022-09-07T17:30" in capsys.readouterr().out
    assert run("childlicence", "sign-out", "AS1", "2026-09-07T21:15") == 0
    assert "225 actual minutes" in capsys.readouterr().out
    assert (
        run(
            "childlicence",
            "assign",
            "as3",
            "KID1",
            "LIC1",
            "CHAP1",
            "PANTO",
            "rehearsal",
            "2026-09-08T16:00",
            "2026-09-08T18:00",
        )
        == 0
    )
    capsys.readouterr()
    assert run("childlicence", "assignment-cancel", "AS3", "--reason", "Ill") == 0
    assert "cancelled" in capsys.readouterr().out
    assert (
        run(
            "childlicence",
            "assign",
            "as4",
            "KID1",
            "LIC1",
            "CHAP1",
            "PANTO",
            "performance",
            "2026-09-09T18:00",
            "2026-09-09T20:00",
        )
        == 0
    )
    capsys.readouterr()
    assert run("childlicence", "no-show", "AS4", "2026-09-09T20:30") == 0
    assert "marked no-show" in capsys.readouterr().out
    assert run("childlicence", "hours-report", "2026-09-07") == 0
    assert "180 scheduled minute(s), 225 actual" in capsys.readouterr().out
    assert run("childlicence", "expiry-report", "2026-12-10") == 0
    assert "1 child licence(s) and 1 chaperone licence(s)" in capsys.readouterr().out
    assert run("childlicence", "digest", "2026-09-10") == 0
    capsys.readouterr()
    assert run("childlicence", "digest", "2026-12-10") == 1
    assert "needing attention" in capsys.readouterr().out
    assert run("childlicence", "licence-status", "LIC1", "suspended") == 0
    capsys.readouterr()
    assert run("childlicence", "licence-status", "LIC1", "active") == 0
    capsys.readouterr()
    assert run("childlicence", "chaperone-status", "CHAP1", "suspended") == 0
    capsys.readouterr()
    assert run("childlicence", "child-status", "KID1", "inactive") == 0
    capsys.readouterr()
    assert run("--json", "childlicence", "assignment-show", "AS1") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["status"] == "completed"
    assert payload["actual_minutes"] == 225
    assert run("childlicence", "assignment-show", "NOPE") == 1
    capsys.readouterr()
    assert (
        run(
            "childlicence",
            "child-add",
            "kid9",
            "No Actor",
            "2016-03-01",
            "2026-08-15",
            actor=None,
        )
        == 2
    )
    capsys.readouterr()
