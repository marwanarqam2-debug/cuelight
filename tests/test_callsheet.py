"""Call sheets and working rules: turnaround, meals, overtime, acks."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable

import pytest

from cuelight import callsheet, people, portability, productions
from cuelight.db import MIGRATIONS, SCHEMA_VERSION, connect, current_version
from cuelight.errors import ConflictError, NotFoundError, StateError, ValidationError
from tests.conftest import ACTOR

# 2022-03-02 is a Monday; the test week runs Mon 2 Mar to Sun 8 Mar.


def house(conn: sqlite3.Connection) -> None:
    productions.add_production(conn, ACTOR, code="hamlet", title="Hamlet")
    productions.add_production(conn, ACTOR, code="othello", title="Othello")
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
        code="ben",
        name="Ben Crew",
        email="ben@example.com",
        disciplines=("stage_manager",),
    )
    callsheet.add_rule(conn, ACTOR, code="house", name="House agreement")


def term(conn: sqlite3.Connection, code: str = "t1", **overrides: object) -> dict:
    values: dict[str, object] = {
        "code": code,
        "person_code": "ADA",
        "rule_code": "HOUSE",
        "hourly_rate_cents": 2000,
        "starts_on": "2026-03-01",
        "ends_on": "2026-03-31",
    }
    values.update(overrides)
    return callsheet.add_term(conn, ACTOR, **values)  # type: ignore[arg-type]


def sheet(conn: sqlite3.Connection, code: str = "s1", **overrides: object) -> dict:
    values: dict[str, object] = {
        "code": code,
        "production_code": "HAMLET",
        "sheet_date": "2026-03-02",
    }
    values.update(overrides)
    return callsheet.add_sheet(conn, ACTOR, **values)  # type: ignore[arg-type]


def call(conn: sqlite3.Connection, code: str = "c1", **overrides: object) -> dict:
    values: dict[str, object] = {
        "code": code,
        "sheet_code": "S1",
        "person_code": "ADA",
        "kind": "rehearsal",
        "starts_at": "2026-03-02T10:00",
        "ends_at": "2026-03-02T14:00",
    }
    values.update(overrides)
    return callsheet.add_call(conn, ACTOR, **values)  # type: ignore[arg-type]


# --------------------------------------------------------------------- rules


def test_rule_defaults_and_duplicate(conn: sqlite3.Connection) -> None:
    house(conn)
    rule = callsheet.get_rule(conn, "house")
    assert rule["turnaround_minutes"] == 660
    assert rule["meal_after_minutes"] == 300
    assert rule["meal_break_minutes"] == 30
    assert rule["meal_penalty_cents"] == 2500
    assert rule["overtime_multiplier_bp"] == 15000
    assert rule["active_terms"] == 0
    with pytest.raises(ConflictError) as exc:
        callsheet.add_rule(conn, ACTOR, code="HOUSE", name="Again")
    assert exc.value.code == "rule_exists"
    with pytest.raises(NotFoundError) as exc:
        callsheet.get_rule(conn, "NOPE")
    assert exc.value.code == "working_rule_not_found"
    assert [r["code"] for r in callsheet.list_rules(conn, status="active")] == ["HOUSE"]
    with pytest.raises(ValidationError):
        callsheet.list_rules(conn, status="bogus")


@pytest.mark.parametrize(
    "overrides",
    [
        {"turnaround_minutes": -1},
        {"turnaround_minutes": 2881},
        {"meal_after_minutes": 30},
        {"meal_break_minutes": 2},
        {"meal_penalty_cents": -5},
        {"daily_contracted_minutes": 30},
        {"weekly_contracted_minutes": 400},  # under one contracted day
        {"overtime_multiplier_bp": 9000},  # under straight time
        {"overtime_multiplier_bp": 41000},
    ],
)
def test_rule_numbers_bounded(conn: sqlite3.Connection, overrides: dict) -> None:
    with pytest.raises(ValidationError):
        callsheet.add_rule(conn, ACTOR, code="x", name="X", **overrides)


def test_rule_amend_and_retire(conn: sqlite3.Connection) -> None:
    house(conn)
    term(conn)
    amended = callsheet.amend_rule(conn, ACTOR, "HOUSE", turnaround_minutes=720)
    assert amended["turnaround_minutes"] == 720
    assert amended["active_terms"] == 1
    with pytest.raises(ValidationError) as exc:
        callsheet.amend_rule(conn, ACTOR, "HOUSE")
    assert exc.value.code == "no_change"
    with pytest.raises(StateError) as exc:
        callsheet.retire_rule(conn, ACTOR, "HOUSE")
    assert exc.value.code == "rule_in_use"
    callsheet.end_term(conn, ACTOR, "T1")
    retired = callsheet.retire_rule(conn, ACTOR, "HOUSE")
    assert retired["status"] == "retired"
    with pytest.raises(StateError):
        callsheet.retire_rule(conn, ACTOR, "HOUSE")
    with pytest.raises(StateError) as exc:
        callsheet.amend_rule(conn, ACTOR, "HOUSE", turnaround_minutes=600)
    assert exc.value.code == "rule_retired"
    with pytest.raises(StateError) as exc:
        term(conn, "t2")
    assert exc.value.code == "rule_retired"


# --------------------------------------------------------------------- terms


def test_term_overlap_scopes(conn: sqlite3.Connection) -> None:
    house(conn)
    made = term(conn)
    assert made["person_code"] == "ADA"
    assert made["production_code"] is None
    with pytest.raises(ConflictError) as exc:
        term(conn, "t2", starts_on="2026-03-15", ends_on="2026-04-15")
    assert exc.value.code == "call_term_overlap"
    # A production-specific term may overlap the house-wide one.
    specific = term(conn, "t3", production_code="HAMLET", hourly_rate_cents=3000)
    assert specific["production_code"] == "HAMLET"
    with pytest.raises(ConflictError):
        term(conn, "t4", production_code="HAMLET")
    # Another production is a different scope again.
    term(conn, "t5", production_code="OTHELLO")
    # Non-overlapping window of the same scope is fine.
    term(conn, "t6", starts_on="2026-04-01", ends_on="2026-04-30")
    assert len(callsheet.list_terms(conn, person_code="ADA")) == 4
    assert len(callsheet.list_terms(conn, production_code="HAMLET")) == 1
    with pytest.raises(ConflictError) as exc:
        term(conn, "t1", person_code="BEN")
    assert exc.value.code == "call_term_exists"
    ended = callsheet.end_term(conn, ACTOR, "T1")
    assert ended["status"] == "ended"
    with pytest.raises(StateError):
        callsheet.end_term(conn, ACTOR, "T1")
    assert len(callsheet.list_terms(conn, status="active")) == 3


def test_term_validation(conn: sqlite3.Connection) -> None:
    house(conn)
    with pytest.raises(ValidationError) as exc:
        term(conn, ends_on="2026-02-01")
    assert exc.value.code == "bad_term_dates"
    with pytest.raises(ValidationError):
        term(conn, hourly_rate_cents=-1)
    with pytest.raises(NotFoundError):
        term(conn, person_code="NOPE")
    people.set_person_status(conn, ACTOR, "BEN", "inactive")
    with pytest.raises(StateError) as exc:
        term(conn, person_code="BEN")
    assert exc.value.code == "person_inactive"
    with pytest.raises(NotFoundError) as exc:
        callsheet.get_term(conn, "NOPE")
    assert exc.value.code == "call_term_not_found"


# -------------------------------------------------------------------- sheets


def test_sheet_one_live_per_production_day(conn: sqlite3.Connection) -> None:
    house(conn)
    made = sheet(conn, title="Tech day")
    assert made["status"] == "draft"
    assert made["revision"] == 1
    assert made["live_calls"] == 0
    with pytest.raises(ConflictError) as exc:
        sheet(conn, "s2")
    assert exc.value.code == "call_sheet_day_exists"
    # Another production the same day is a different sheet.
    sheet(conn, "s3", production_code="OTHELLO")
    with pytest.raises(ConflictError) as exc:
        sheet(conn, "s1", sheet_date="2026-03-03")
    assert exc.value.code == "call_sheet_exists"
    callsheet.cancel_sheet(conn, ACTOR, "S1", reason="day moved")
    # A cancelled sheet frees the day.
    sheet(conn, "s4")
    with pytest.raises(StateError):
        callsheet.cancel_sheet(conn, ACTOR, "S1", reason="again")
    with pytest.raises(ValidationError):
        callsheet.cancel_sheet(conn, ACTOR, "S4", reason="  ")
    assert [s["code"] for s in callsheet.list_sheets(conn, status="draft")] == ["S3", "S4"]
    assert len(callsheet.list_sheets(conn, from_on="2026-03-02", to_on="2026-03-02")) == 3
    with pytest.raises(NotFoundError) as exc:
        callsheet.get_sheet(conn, "NOPE")
    assert exc.value.code == "call_sheet_not_found"


def test_calls_overlap_and_validation(conn: sqlite3.Connection) -> None:
    house(conn)
    sheet(conn)
    made = call(conn)
    assert made["minutes"] == 240
    assert made["worked_minutes"] == 240
    with pytest.raises(ConflictError) as exc:
        call(conn, "c2", starts_at="2026-03-02T13:00", ends_at="2026-03-02T15:00")
    assert exc.value.code == "call_overlap"
    # Back-to-back is not an overlap; another person may overlap freely.
    call(conn, "c3", starts_at="2026-03-02T14:00", ends_at="2026-03-02T15:00")
    call(conn, "c4", person_code="BEN", starts_at="2026-03-02T11:00", ends_at="2026-03-02T12:00")
    with pytest.raises(ConflictError) as exc:
        call(conn, "c1", starts_at="2026-03-02T16:00", ends_at="2026-03-02T17:00")
    assert exc.value.code == "call_exists"
    with pytest.raises(ValidationError) as exc:
        call(conn, "c5", starts_at="2026-03-02T18:00", ends_at="2026-03-02T18:00")
    assert exc.value.code == "bad_call_times"
    with pytest.raises(ValidationError) as exc:
        call(conn, "c5", starts_at="2026-03-02T00:00", ends_at="2026-03-02T21:00")
    assert exc.value.code == "call_too_long"
    with pytest.raises(ValidationError) as exc:
        call(conn, "c5", starts_at="2026-03-03T10:00", ends_at="2026-03-03T11:00")
    assert exc.value.code == "call_off_sheet_date"
    with pytest.raises(ValidationError):
        call(conn, "c5", kind="party")
    assert [c["code"] for c in callsheet.list_calls(conn, person_code="ADA")] == ["C1", "C3"]
    assert len(callsheet.list_calls(conn, sheet_code="S1", kind="rehearsal")) == 3
    with pytest.raises(NotFoundError) as exc:
        callsheet.get_call(conn, "NOPE")
    assert exc.value.code == "call_not_found"


def test_call_past_midnight_and_inactive_person(conn: sqlite3.Connection) -> None:
    house(conn)
    sheet(conn)
    made = call(conn, starts_at="2026-03-02T19:00", ends_at="2026-03-03T00:30")
    assert made["minutes"] == 330
    people.set_person_status(conn, ACTOR, "BEN", "inactive")
    with pytest.raises(StateError) as exc:
        call(
            conn, "c2", person_code="BEN", starts_at="2026-03-02T10:00", ends_at="2026-03-02T11:00"
        )
    assert exc.value.code == "person_inactive"


# --------------------------------------------------------------- turnaround


def test_turnaround_refused_then_waived(conn: sqlite3.Connection) -> None:
    house(conn)
    sheet(conn)
    call(conn, starts_at="2026-03-02T14:00", ends_at="2026-03-02T23:00")
    sheet(conn, "s2", sheet_date="2026-03-03")
    # 23:00 -> 08:00 is nine hours' rest, under the eleven required.
    with pytest.raises(ConflictError) as exc:
        call(conn, "c2", sheet_code="S2", starts_at="2026-03-03T08:00", ends_at="2026-03-03T12:00")
    assert exc.value.code == "turnaround_breach"
    waived = call(
        conn,
        "c2",
        sheet_code="S2",
        starts_at="2026-03-03T08:00",
        ends_at="2026-03-03T12:00",
        turnaround_waiver_reason="press call, agreed",
    )
    assert waived["turnaround_waiver_reason"] == "press call, agreed"
    report = callsheet.turnaround_report(conn, from_on="2026-03-01", to_on="2026-03-31")
    assert report["breach_count"] == 1
    assert report["waived_count"] == 1
    assert report["unwaived_count"] == 0
    breach = report["breaches"][0]
    assert breach["rest_minutes"] == 540
    assert breach["required_minutes"] == 660
    assert breach["shortfall_minutes"] == 120
    assert breach["person_code"] == "ADA"
    # Exactly eleven hours is enough.
    sheet(conn, "s3", sheet_date="2026-03-04")
    call(conn, "c3", sheet_code="S2", starts_at="2026-03-03T14:00", ends_at="2026-03-03T23:00")
    call(conn, "c4", sheet_code="S3", starts_at="2026-03-04T10:00", ends_at="2026-03-04T12:00")


def test_turnaround_same_day_split_is_not_a_breach(conn: sqlite3.Connection) -> None:
    house(conn)
    sheet(conn)
    call(conn, kind="performance", starts_at="2026-03-02T13:00", ends_at="2026-03-02T16:00")
    call(conn, "c2", kind="performance", starts_at="2026-03-02T19:00", ends_at="2026-03-02T22:00")
    report = callsheet.turnaround_report(conn, from_on="2026-03-01", to_on="2026-03-31")
    assert report["breach_count"] == 0


def test_turnaround_tightened_rule_flags_unwaived(conn: sqlite3.Connection) -> None:
    house(conn)
    sheet(conn)
    call(conn, starts_at="2026-03-02T14:00", ends_at="2026-03-02T22:00")
    sheet(conn, "s2", sheet_date="2026-03-03")
    call(conn, "c2", sheet_code="S2", starts_at="2026-03-03T10:00", ends_at="2026-03-03T12:00")
    # Twelve hours' rest passes at 660 and fails at 780.
    callsheet.amend_rule(conn, ACTOR, "HOUSE", turnaround_minutes=780)
    term(conn)
    report = callsheet.turnaround_report(conn, from_on="2026-03-03", to_on="2026-03-03")
    assert report["unwaived_count"] == 1
    assert report["breaches"][0]["rest_minutes"] == 720
    with pytest.raises(ValidationError):
        callsheet.turnaround_report(conn, from_on="2026-03-04", to_on="2026-03-03")


def test_turnaround_uses_person_terms(conn: sqlite3.Connection) -> None:
    house(conn)
    callsheet.add_rule(conn, ACTOR, code="relaxed", name="Relaxed", turnaround_minutes=480)
    term(conn, rule_code="RELAXED")
    sheet(conn)
    call(conn, starts_at="2026-03-02T14:00", ends_at="2026-03-02T23:00")
    sheet(conn, "s2", sheet_date="2026-03-03")
    # Nine hours passes under Ada's eight-hour rule.
    call(conn, "c2", sheet_code="S2", starts_at="2026-03-03T08:00", ends_at="2026-03-03T10:00")


# ------------------------------------------------------------ issue and ack


def test_issue_ack_amend_reissue(conn: sqlite3.Connection) -> None:
    house(conn)
    sheet(conn)
    with pytest.raises(StateError) as exc:
        callsheet.issue_sheet(conn, ACTOR, "S1", at="2026-03-01T09:00")
    assert exc.value.code == "sheet_empty"
    call(conn)
    call(conn, "c2", person_code="BEN", starts_at="2026-03-02T11:00", ends_at="2026-03-02T12:00")
    with pytest.raises(StateError) as exc:
        callsheet.acknowledge(conn, ACTOR, "S1", "ADA", at="2026-03-01T10:00")
    assert exc.value.code == "sheet_not_issued"
    issued = callsheet.issue_sheet(conn, ACTOR, "S1", at="2026-03-01T09:00")
    assert issued["status"] == "issued"
    assert issued["pending_acknowledgements"] == 2
    assert issued["people_called"] == 2
    with pytest.raises(StateError):
        callsheet.issue_sheet(conn, ACTOR, "S1", at="2026-03-01T10:00")
    # Calls cannot change on an issued sheet.
    with pytest.raises(StateError) as exc:
        call(conn, "c3", starts_at="2026-03-02T16:00", ends_at="2026-03-02T17:00")
    assert exc.value.code == "sheet_not_draft"
    with pytest.raises(StateError) as exc:
        callsheet.set_call_status(conn, ACTOR, "C1", "cancelled", reason="cut")
    assert exc.value.code == "sheet_issued"
    acked = callsheet.acknowledge(conn, ACTOR, "S1", "ADA", at="2026-03-01T11:00")
    assert acked["pending_acknowledgements"] == 1
    with pytest.raises(StateError) as exc:
        callsheet.acknowledge(conn, ACTOR, "S1", "ADA", at="2026-03-01T12:00")
    assert exc.value.code == "already_acknowledged"
    people.add_person(conn, ACTOR, code="cat", name="Cat", email="cat@example.com")
    with pytest.raises(StateError) as exc:
        callsheet.acknowledge(conn, ACTOR, "S1", "CAT", at="2026-03-01T12:00")
    assert exc.value.code == "not_called_on_sheet"
    # Amend: back to draft at revision 2, acks reset on re-issue.
    amended = callsheet.amend_sheet(conn, ACTOR, "S1")
    assert amended["status"] == "draft"
    assert amended["revision"] == 2
    assert amended["acknowledgements"] == []
    callsheet.set_call_status(conn, ACTOR, "C2", "cancelled", reason="Ben released")
    reissued = callsheet.issue_sheet(conn, ACTOR, "S1", at="2026-03-01T15:00")
    assert reissued["pending_acknowledgements"] == 1
    assert reissued["acknowledgements"][0]["person_code"] == "ADA"
    # Revision 1 acknowledgements remain on record.
    rows = conn.execute(
        "SELECT COUNT(*) AS n FROM call_acknowledgements WHERE revision = 1"
    ).fetchone()
    assert rows["n"] == 2
    with pytest.raises(StateError):
        callsheet.issue_sheet(conn, ACTOR, "S1", at="2026-03-01T16:00")


def test_issue_rechecks_turnaround(conn: sqlite3.Connection) -> None:
    house(conn)
    sheet(conn)
    call(conn, starts_at="2026-03-02T14:00", ends_at="2026-03-02T22:00")
    sheet(conn, "s2", sheet_date="2026-03-03")
    call(conn, "c2", sheet_code="S2", starts_at="2026-03-03T10:00", ends_at="2026-03-03T12:00")
    term(conn)
    callsheet.amend_rule(conn, ACTOR, "HOUSE", turnaround_minutes=780)
    with pytest.raises(ConflictError) as exc:
        callsheet.issue_sheet(conn, ACTOR, "S2", at="2026-03-01T09:00")
    assert exc.value.code == "turnaround_breach"


def test_call_status_transitions(conn: sqlite3.Connection) -> None:
    house(conn)
    sheet(conn)
    call(conn)
    call(conn, "c2", starts_at="2026-03-02T15:00", ends_at="2026-03-02T16:00")
    call(conn, "c3", starts_at="2026-03-02T17:00", ends_at="2026-03-02T18:00")
    assert callsheet.set_call_status(conn, ACTOR, "C1", "completed")["status"] == "completed"
    assert callsheet.set_call_status(conn, ACTOR, "C2", "no_show")["status"] == "no_show"
    with pytest.raises(ValidationError) as exc:
        callsheet.set_call_status(conn, ACTOR, "C3", "cancelled")
    assert exc.value.code == "reason_required"
    cancelled = callsheet.set_call_status(conn, ACTOR, "C3", "cancelled", reason="scene cut")
    assert cancelled["cancel_reason"] == "scene cut"
    with pytest.raises(StateError) as exc:
        callsheet.set_call_status(conn, ACTOR, "C1", "no_show")
    assert exc.value.code == "bad_call_transition"
    with pytest.raises(ValidationError):
        callsheet.set_call_status(conn, ACTOR, "C1", "scheduled")


# --------------------------------------------------------------------- meals


def test_meal_penalty_arithmetic() -> None:
    def one(start: str, end: str, break_at: str | None = None, minutes: int = 0) -> dict:
        return {
            "starts_at": start,
            "ends_at": end,
            "meal_break_starts_at": break_at,
            "meal_break_minutes": minutes,
        }

    rules = {"meal_after_minutes": 300, "meal_break_minutes": 30, "meal_penalty_cents": 2500}
    # Exactly five hours: no penalty.
    result = callsheet.meal_penalty_for_day([one("2026-03-02T10:00", "2026-03-02T15:00")], **rules)
    assert result["meal_penalty_cents"] == 0
    # Six hours straight: one hour excess = two half-hour intervals.
    result = callsheet.meal_penalty_for_day([one("2026-03-02T10:00", "2026-03-02T16:00")], **rules)
    assert result["penalty_intervals"] == 2
    assert result["meal_penalty_cents"] == 5000
    # One minute over: a single started interval.
    result = callsheet.meal_penalty_for_day([one("2026-03-02T10:00", "2026-03-02T15:01")], **rules)
    assert result["penalty_intervals"] == 1
    # A qualifying thirty-minute break resets the clock.
    result = callsheet.meal_penalty_for_day(
        [one("2026-03-02T10:00", "2026-03-02T19:30", "2026-03-02T15:00", 30)], **rules
    )
    assert result["stretches_minutes"] == [300, 240]
    assert result["meal_penalty_cents"] == 0
    # A short break does not reset it: 10:00-19:15 runs through.
    result = callsheet.meal_penalty_for_day(
        [one("2026-03-02T10:00", "2026-03-02T19:15", "2026-03-02T15:00", 15)], **rules
    )
    assert result["stretches_minutes"] == [555]
    assert result["penalty_intervals"] == 9  # 255 excess -> 9 started half hours
    # A qualifying gap between calls resets; a short gap does not.
    result = callsheet.meal_penalty_for_day(
        [one("2026-03-02T10:00", "2026-03-02T14:00"), one("2026-03-02T14:30", "2026-03-02T18:00")],
        **rules,
    )
    assert result["meal_penalty_cents"] == 0
    result = callsheet.meal_penalty_for_day(
        [one("2026-03-02T10:00", "2026-03-02T14:00"), one("2026-03-02T14:10", "2026-03-02T18:00")],
        **rules,
    )
    assert result["stretches_minutes"] == [480]
    assert result["penalty_intervals"] == 6


def test_record_meal_break(conn: sqlite3.Connection) -> None:
    house(conn)
    sheet(conn)
    call(conn, starts_at="2026-03-02T10:00", ends_at="2026-03-02T19:30")
    with pytest.raises(ValidationError) as exc:
        callsheet.record_meal_break(
            conn, ACTOR, "C1", break_starts_at="2026-03-02T09:00", break_minutes=30
        )
    assert exc.value.code == "bad_meal_break"
    with pytest.raises(ValidationError):
        callsheet.record_meal_break(
            conn, ACTOR, "C1", break_starts_at="2026-03-02T19:15", break_minutes=30
        )
    with pytest.raises(ValidationError):
        callsheet.record_meal_break(
            conn, ACTOR, "C1", break_starts_at="2026-03-02T15:00", break_minutes=0
        )
    updated = callsheet.record_meal_break(
        conn, ACTOR, "C1", break_starts_at="2026-03-02T15:00", break_minutes=30
    )
    assert updated["worked_minutes"] == 540
    callsheet.set_call_status(conn, ACTOR, "C1", "cancelled", reason="cut")
    with pytest.raises(StateError) as exc:
        callsheet.record_meal_break(
            conn, ACTOR, "C1", break_starts_at="2026-03-02T15:00", break_minutes=30
        )
    assert exc.value.code == "call_not_live"


# ------------------------------------------------------------------ overtime


def test_pay_cents_exact() -> None:
    assert callsheet.pay_cents(2000, 60) == 2000
    assert callsheet.pay_cents(2000, 90, 15000) == 4500
    assert callsheet.pay_cents(2000, 1) == 33  # 33.33 rounds down
    assert callsheet.pay_cents(1999, 30) == 1000  # 999.5 rounds half up
    assert callsheet.pay_cents(2000, 0, 15000) == 0


def build_week(conn: sqlite3.Connection) -> None:
    """Ada: five 10-hour days with meal breaks; Ben: one short day."""
    house(conn)
    term(conn)
    for index in range(5):
        day = f"2026-03-0{2 + index}"
        sheet(conn, f"s{index + 1}", sheet_date=day)
        call(
            conn,
            f"c{index + 1}",
            sheet_code=f"S{index + 1}",
            starts_at=f"{day}T09:00",
            ends_at=f"{day}T19:30",
        )
        callsheet.record_meal_break(
            conn, ACTOR, f"C{index + 1}", break_starts_at=f"{day}T14:00", break_minutes=30
        )
    call(
        conn,
        "c9",
        sheet_code="S1",
        person_code="BEN",
        starts_at="2026-03-02T10:00",
        ends_at="2026-03-02T12:00",
    )


def test_weekly_summary_overtime_not_double_counted(conn: sqlite3.Connection) -> None:
    build_week(conn)
    # Each day: 630 call minutes - 30 break = 600 worked, 120 daily OT.
    # Week: 3000 worked; weekly excess 600; daily OT sum 600; OT = 600.
    summary = callsheet.weekly_summary(conn, week_start="2026-03-04")  # Wednesday
    assert summary["week_start"] == "2026-03-02"
    assert summary["week_end"] == "2026-03-08"
    ada = next(p for p in summary["people"] if p["person_code"] == "ADA")
    assert ada["worked_minutes"] == 3000
    assert ada["daily_overtime_minutes"] == 600
    assert ada["weekly_excess_minutes"] == 600
    assert ada["overtime_minutes"] == 600
    assert ada["straight_minutes"] == 2400
    assert ada["straight_cents"] == 2400 * 2000 // 60
    assert ada["overtime_cents"] == 600 * 2000 * 15000 // (60 * 10000)
    assert ada["meal_penalty_cents"] == 0
    assert ada["total_cents"] == ada["straight_cents"] + ada["overtime_cents"]
    assert ada["days_worked"] == 5
    ben = next(p for p in summary["people"] if p["person_code"] == "BEN")
    assert ben["has_terms"] is False
    assert ben["worked_minutes"] == 120
    assert ben["total_cents"] is None
    assert summary["people_without_terms"] == 1
    only = callsheet.weekly_summary(conn, week_start="2026-03-02", person_code="ADA")
    assert [p["person_code"] for p in only["people"]] == ["ADA"]


def test_weekly_excess_can_exceed_daily(conn: sqlite3.Connection) -> None:
    house(conn)
    term(conn)
    # Six 8-hour days: no daily OT, but 48h against a 40h week.
    for index in range(6):
        day = f"2026-03-0{2 + index}"
        sheet(conn, f"s{index + 1}", sheet_date=day)
        call(
            conn,
            f"c{index + 1}",
            sheet_code=f"S{index + 1}",
            starts_at=f"{day}T10:00",
            ends_at=f"{day}T18:30",
        )
        callsheet.record_meal_break(
            conn, ACTOR, f"C{index + 1}", break_starts_at=f"{day}T14:00", break_minutes=30
        )
    summary = callsheet.weekly_summary(conn, week_start="2026-03-02")
    ada = summary["people"][0]
    assert ada["worked_minutes"] == 2880
    assert ada["daily_overtime_minutes"] == 0
    assert ada["weekly_excess_minutes"] == 480
    assert ada["overtime_minutes"] == 480
    assert ada["straight_cents"] == 2400 * 2000 // 60
    assert ada["overtime_cents"] == 480 * 2000 * 15000 // (60 * 10000)


def test_weekly_meal_penalties_included(conn: sqlite3.Connection) -> None:
    house(conn)
    term(conn)
    sheet(conn)
    # Seven hours straight through: 2h excess = 4 intervals = $100.
    call(conn, starts_at="2026-03-02T10:00", ends_at="2026-03-02T17:00")
    summary = callsheet.weekly_summary(conn, week_start="2026-03-02")
    ada = summary["people"][0]
    assert ada["meal_penalty_cents"] == 10000
    assert ada["worked_minutes"] == 420
    assert ada["overtime_minutes"] == 0
    assert ada["total_cents"] == 420 * 2000 // 60 + 10000


# ------------------------------------------------------------------- reports


def test_day_report_and_digest(conn: sqlite3.Connection) -> None:
    house(conn)
    term(conn)
    sheet(conn)
    call(conn, starts_at="2026-03-02T10:00", ends_at="2026-03-02T17:00")
    call(conn, "c2", person_code="BEN", starts_at="2026-03-02T10:00", ends_at="2026-03-02T12:00")
    callsheet.issue_sheet(conn, ACTOR, "S1", at="2026-03-01T09:00")
    callsheet.acknowledge(conn, ACTOR, "S1", "ADA", at="2026-03-01T10:00")
    report = callsheet.day_report(conn, on="2026-03-02")
    assert report["people_called"] == 2
    assert report["unacknowledged"] == 1
    assert report["total_meal_penalty_cents"] == 10000
    ada = next(p for p in report["people"] if p["person_code"] == "ADA")
    assert ada["acknowledgement"] == "acknowledged"
    assert ada["contracted"] is False
    assert ada["longest_stretch_minutes"] == 420
    assert report["uncontracted"] == 2
    only = callsheet.day_report(conn, on="2026-03-02", production_code="OTHELLO")
    assert only["people_called"] == 0
    digest = callsheet.digest(conn, at="2026-03-01T12:00")
    assert digest["pending_acknowledgements"] == 1
    assert digest["unacknowledged_sheets"][0]["code"] == "S1"
    assert digest["draft_sheets_next_7_days"] == 0


def test_day_report_contract_cover(conn: sqlite3.Connection) -> None:
    house(conn)
    people.add_contract(
        conn,
        ACTOR,
        person_code="ADA",
        production_code="HAMLET",
        engagement="cast",
        starts_on="2026-03-01",
        ends_on="2026-03-31",
        weekly_fee_cents=100000,
    )
    contracts = people.list_contracts(conn, person_code="ADA")
    people.set_contract_status(conn, ACTOR, contracts[0]["id"], "offered")
    people.set_contract_status(conn, ACTOR, contracts[0]["id"], "signed")
    sheet(conn)
    call(conn)
    report = callsheet.day_report(conn, on="2026-03-02")
    assert report["people"][0]["contracted"] is True
    assert report["uncontracted"] == 0


def test_actor_required(conn: sqlite3.Connection) -> None:
    with pytest.raises(ValidationError) as exc:
        callsheet.add_rule(conn, "", code="x", name="X")
    assert exc.value.code == "actor_required"


def test_schema_and_export_tables(conn: sqlite3.Connection, tmp_path) -> None:  # type: ignore[no-untyped-def]
    assert SCHEMA_VERSION >= 82
    assert [number for number, _script in MIGRATIONS] == list(range(1, SCHEMA_VERSION + 1))
    for table_name in (
        "working_rules",
        "call_terms",
        "call_sheets",
        "production_calls",
        "call_acknowledgements",
    ):
        assert table_name in portability.EXPORT_TABLES
    house(conn)
    term(conn)
    sheet(conn)
    call(conn)
    callsheet.issue_sheet(conn, ACTOR, "S1", at="2026-03-01T09:00")
    exported = portability.build_export(conn)
    fresh = connect(tmp_path / "fresh.db")
    try:
        assert current_version(fresh) == SCHEMA_VERSION
        portability.import_document(fresh, ACTOR, exported)
        assert callsheet.get_sheet(fresh, "S1")["pending_acknowledgements"] == 1
    finally:
        fresh.close()


# ----------------------------------------------------------------------- CLI


def test_cli_round_trip(run: Callable[..., int], capsys: pytest.CaptureFixture[str]) -> None:
    assert run("production", "add", "hamlet", "Hamlet") == 0
    assert run("person", "add", "ada", "Ada Actor", "ada@example.com") == 0
    assert run("callsheet", "rule-add", "house", "House agreement") == 0
    assert (
        run(
            "callsheet",
            "term-add",
            "t1",
            "ada",
            "house",
            "20.00",
            "2026-03-01",
            "2026-03-31",
        )
        == 0
    )
    assert run("callsheet", "sheet-add", "s1", "hamlet", "2026-03-02") == 0
    assert (
        run(
            "callsheet",
            "call-add",
            "c1",
            "s1",
            "ada",
            "rehearsal",
            "2026-03-02T10:00",
            "2026-03-02T17:00",
        )
        == 0
    )
    assert run("callsheet", "sheet-issue", "s1", "2026-03-01T09:00") == 0
    assert run("callsheet", "ack", "s1", "ada", "2026-03-01T10:00") == 0
    capsys.readouterr()
    assert run("--json", "callsheet", "weekly-report", "2026-03-02") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["people"][0]["meal_penalty_cents"] == 10000
    assert run("callsheet", "day-report", "2026-03-02") == 0
    assert run("callsheet", "turnaround-report", "2026-03-01", "2026-03-31") == 0
    assert run("callsheet", "digest", "2026-03-01T12:00") == 0
    assert run("callsheet", "rules") == 0
    assert run("callsheet", "rule-show", "house") == 0
    assert run("callsheet", "terms") == 0
    assert run("callsheet", "term-show", "t1") == 0
    assert run("callsheet", "sheets") == 0
    assert run("callsheet", "sheet-show", "s1") == 0
    assert run("callsheet", "calls") == 0
    assert run("callsheet", "call-show", "c1") == 0
    # Refusals carry the documented exit codes.
    assert (
        run(
            "callsheet",
            "call-add",
            "c2",
            "s1",
            "ada",
            "tech",
            "2026-03-02T18:00",
            "2026-03-02T19:00",
        )
        == 1
    )
    assert run("callsheet", "rule-add", "bad", "Bad", "--overtime-bp", "9000") == 2
    assert run("callsheet", "rule-show", "nope") == 1
    assert run("callsheet", "sheet-amend", "s1") == 0
    assert run("callsheet", "call-meal-break", "c1", "2026-03-02T14:00", "30") == 0
    assert run("callsheet", "sheet-issue", "s1", "2026-03-01T15:00") == 0
    assert run("callsheet", "call-complete", "c1") == 0
    assert run("callsheet", "term-end", "t1") == 0
    assert run("callsheet", "rule-amend", "house", "--turnaround-minutes", "720") == 0
    assert run("callsheet", "rule-retire", "house") == 0
    assert run("callsheet", "sheet-cancel", "s1", "day moved") == 0


def test_cli_no_show_and_call_cancel(
    run: Callable[..., int], capsys: pytest.CaptureFixture[str]
) -> None:
    assert run("production", "add", "hamlet", "Hamlet") == 0
    assert run("person", "add", "ada", "Ada Actor", "ada@example.com") == 0
    assert run("callsheet", "sheet-add", "s1", "hamlet", "2026-03-02") == 0
    assert (
        run(
            "callsheet",
            "call-add",
            "c1",
            "s1",
            "ada",
            "fitting",
            "2026-03-02T10:00",
            "2026-03-02T11:00",
        )
        == 0
    )
    assert (
        run(
            "callsheet",
            "call-add",
            "c2",
            "s1",
            "ada",
            "travel",
            "2026-03-02T12:00",
            "2026-03-02T13:00",
            "--turnaround-waiver",
            "n/a",
        )
        == 0
    )
    assert run("callsheet", "call-no-show", "c1") == 0
    assert run("callsheet", "call-cancel", "c2", "train cancelled") == 0
    capsys.readouterr()
