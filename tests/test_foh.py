"""Front of house: shifts, double-booking, coverage, overtime payroll."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable

import pytest

from cuelight import boxoffice, foh, rehearsals, show
from cuelight.errors import ConflictError, StateError, ValidationError
from tests.conftest import ACTOR
from tests.test_show import add_performance, add_person, make_house, sign_contract

# Curtain 19:30, doors 18:45 (45 minutes before), runtime window to 21:50.
DOORS = "2026-10-01T18:45"


def usher_shift(conn: sqlite3.Connection, performance_id: int, needed: int = 2) -> dict:
    return foh.add_shift(
        conn,
        ACTOR,
        performance_id=performance_id,
        role="usher",
        starts_at="2026-10-01T18:15",
        ends_at="2026-10-01T21:15",
        needed_count=needed,
        hourly_rate_cents=2_000,
    )


def test_shift_window_rules(conn: sqlite3.Connection) -> None:
    make_house(conn)
    performance_id = add_performance(conn)
    shift = usher_shift(conn, performance_id)
    assert shift["planned_minutes"] == 180
    assert shift["status"] == "planned"
    with pytest.raises(ValidationError):  # usher starting after doors
        foh.add_shift(
            conn,
            ACTOR,
            performance_id=performance_id,
            role="usher",
            starts_at="2026-10-01T19:00",
            ends_at="2026-10-01T21:15",
        )
    with pytest.raises(ValidationError):  # house manager leaving before curtain
        foh.add_shift(
            conn,
            ACTOR,
            performance_id=performance_id,
            role="house_manager",
            starts_at="2026-10-01T18:00",
            ends_at="2026-10-01T19:00",
        )
    with pytest.raises(ValidationError):  # entirely another day
        foh.add_shift(
            conn,
            ACTOR,
            performance_id=performance_id,
            role="bar",
            starts_at="2026-10-03T18:00",
            ends_at="2026-10-03T21:00",
        )
    with pytest.raises(ValidationError):  # end before start
        foh.add_shift(
            conn,
            ACTOR,
            performance_id=performance_id,
            role="bar",
            starts_at="2026-10-01T21:00",
            ends_at="2026-10-01T18:00",
        )
    with pytest.raises(ValidationError):  # two house managers needed
        foh.add_shift(
            conn,
            ACTOR,
            performance_id=performance_id,
            role="house_manager",
            starts_at="2026-10-01T18:00",
            ends_at="2026-10-01T22:00",
            needed_count=2,
        )
    manager = foh.add_shift(
        conn,
        ACTOR,
        performance_id=performance_id,
        role="house_manager",
        starts_at="2026-10-01T18:00",
        ends_at="2026-10-01T22:00",
        hourly_rate_cents=3_000,
    )
    assert manager["needed_count"] == 1
    with pytest.raises(ConflictError):  # second live house-manager shift
        foh.add_shift(
            conn,
            ACTOR,
            performance_id=performance_id,
            role="house_manager",
            starts_at="2026-10-01T18:00",
            ends_at="2026-10-01T22:00",
        )
    # Bar staff may start after doors; only house-facing roles may not.
    bar = foh.add_shift(
        conn,
        ACTOR,
        performance_id=performance_id,
        role="bar",
        starts_at="2026-10-01T19:00",
        ends_at="2026-10-01T22:30",
        needed_count=1,
    )
    assert bar["role"] == "bar"
    assert len(foh.list_shifts(conn, performance_id=performance_id)) == 3
    assert len(foh.list_shifts(conn, role="usher")) == 1


def test_assignment_capacity_and_lifecycle(conn: sqlite3.Connection) -> None:
    make_house(conn)
    performance_id = add_performance(conn)
    shift = usher_shift(conn, performance_id, needed=1)
    for code in ("uma", "vic", "wes"):
        add_person(conn, code, "front_of_house")
    first = foh.assign(conn, ACTOR, shift_id=int(shift["id"]), person_code="UMA")
    assert first["status"] == "assigned"
    with pytest.raises(ConflictError):  # already on the shift
        foh.assign(conn, ACTOR, shift_id=int(shift["id"]), person_code="UMA")
    with pytest.raises(ConflictError):  # shift full at needed_count
        foh.assign(conn, ACTOR, shift_id=int(shift["id"]), person_code="VIC")
    confirmed = foh.confirm(conn, ACTOR, int(first["id"]))
    assert confirmed["status"] == "confirmed"
    assert foh.get_shift(conn, int(shift["id"]))["status"] == "filled"
    with pytest.raises(StateError):  # cannot confirm twice
        foh.confirm(conn, ACTOR, int(first["id"]))
    declined = foh.decline(conn, ACTOR, int(first["id"]))
    assert declined["status"] == "declined"
    assert foh.get_shift(conn, int(shift["id"]))["status"] == "planned"
    # The freed slot can be taken, and a declined person can be revived.
    second = foh.assign(conn, ACTOR, shift_id=int(shift["id"]), person_code="VIC")
    foh.confirm(conn, ACTOR, int(second["id"]))
    no_show = foh.no_show(conn, ACTOR, int(second["id"]))
    assert no_show["pay_cents"] == 0
    revived = foh.assign(conn, ACTOR, shift_id=int(shift["id"]), person_code="UMA")
    assert revived["id"] == first["id"]
    assert revived["status"] == "assigned"
    assert len(foh.list_assignments(conn, shift_id=int(shift["id"]))) == 2
    assert len(foh.list_assignments(conn, person_code="UMA")) == 1


def test_double_booking_across_shifts_calls_and_rehearsals(
    conn: sqlite3.Connection,
) -> None:
    make_house(conn)
    performance_id = add_performance(conn)
    other_id = add_performance(conn, "2026-10-02T19:30")
    shift = usher_shift(conn, performance_id)
    add_person(conn, "uma", "front_of_house")
    foh.assign(conn, ACTOR, shift_id=int(shift["id"]), person_code="UMA")
    overlapping = foh.add_shift(
        conn,
        ACTOR,
        performance_id=performance_id,
        role="cloakroom",
        starts_at="2026-10-01T20:00",
        ends_at="2026-10-01T22:00",
    )
    with pytest.raises(ConflictError):  # overlapping FOH shift
        foh.assign(conn, ACTOR, shift_id=int(overlapping["id"]), person_code="UMA")
    # A performance call the same evening also blocks FOH work.
    add_person(conn, "vic", "technician")
    show.add_call(conn, ACTOR, performance_id=performance_id, person_code="VIC", call_kind="crew")
    with pytest.raises(ConflictError):
        foh.assign(conn, ACTOR, shift_id=int(shift["id"]), person_code="VIC")
    # ...and so does a rehearsal call.
    add_person(conn, "wes", "technician")
    sign_contract(conn, "WES", "crew")
    rehearsals.add_room(conn, ACTOR, venue_code="GRAND", code="studio", name="Studio")
    rehearsal = rehearsals.add_rehearsal(
        conn,
        ACTOR,
        production_code="HAMLET",
        venue_code="GRAND",
        room_code="STUDIO",
        starts_at="2026-10-01T17:00",
        ends_at="2026-10-01T19:00",
    )
    rehearsals.call_person(conn, ACTOR, int(rehearsal["id"]), "WES")
    with pytest.raises(ConflictError):
        foh.assign(conn, ACTOR, shift_id=int(shift["id"]), person_code="WES")
    # The next night is free.
    tomorrow = foh.add_shift(
        conn,
        ACTOR,
        performance_id=other_id,
        role="usher",
        starts_at="2026-10-02T18:15",
        ends_at="2026-10-02T21:15",
    )
    assert (
        foh.assign(conn, ACTOR, shift_id=int(tomorrow["id"]), person_code="UMA")["status"]
        == "assigned"
    )


def test_pay_overtime_and_rounding() -> None:
    # $20/hr, 3 planned hours, 4 worked: 3h straight + 1h at 1.5x.
    pay = foh.pay_for_minutes(2_000, 180, 240)
    assert pay == {"straight_minutes": 180, "overtime_minutes": 60, "pay_cents": 9_000}
    # Shorter than planned: straight time only.
    assert foh.pay_for_minutes(2_000, 180, 90)["pay_cents"] == 3_000
    # $15.50/hr, one overtime minute: 1550 + 38.75 rounds half up.
    assert foh.pay_for_minutes(1_550, 60, 61)["pay_cents"] == 1_589
    assert foh.pay_for_minutes(2_000, 180, 0)["pay_cents"] == 0


def test_complete_payroll_and_close(conn: sqlite3.Connection) -> None:
    make_house(conn)
    performance_id = add_performance(conn)
    shift = usher_shift(conn, performance_id)
    add_person(conn, "uma", "front_of_house")
    add_person(conn, "vic", "front_of_house")
    uma = foh.assign(conn, ACTOR, shift_id=int(shift["id"]), person_code="UMA")
    vic = foh.assign(conn, ACTOR, shift_id=int(shift["id"]), person_code="VIC")
    with pytest.raises(StateError):  # not confirmed yet
        foh.complete(conn, ACTOR, int(uma["id"]))
    foh.confirm(conn, ACTOR, int(uma["id"]))
    foh.confirm(conn, ACTOR, int(vic["id"]))
    with pytest.raises(StateError):  # unsettled assignments block closing
        foh.close_shift(conn, ACTOR, int(shift["id"]))
    done = foh.complete(conn, ACTOR, int(uma["id"]), worked_minutes=240)
    assert done["pay_cents"] == 9_000
    assert done["overtime_minutes"] == 60
    default = foh.complete(conn, ACTOR, int(vic["id"]))  # planned window assumed
    assert default["hours_worked_minutes"] == 180
    assert default["pay_cents"] == 6_000
    closed = foh.close_shift(conn, ACTOR, int(shift["id"]))
    assert closed["status"] == "closed"
    with pytest.raises(StateError):
        foh.assign(conn, ACTOR, shift_id=int(shift["id"]), person_code="UMA")
    report = foh.payroll(conn, starts_on="2026-10-01", ends_on="2026-10-31")
    assert report["shifts_total"] == 2
    assert report["worked_minutes_total"] == 420
    assert report["pay_total_cents"] == 15_000
    only_uma = foh.payroll(conn, starts_on="2026-10-01", ends_on="2026-10-01", person_code="UMA")
    assert only_uma["pay_total_cents"] == 9_000
    empty = foh.payroll(conn, starts_on="2026-11-01", ends_on="2026-11-30")
    assert empty["pay_total_cents"] == 0
    with pytest.raises(ValidationError):
        foh.payroll(conn, starts_on="2026-11-30", ends_on="2026-11-01")


def test_coverage_and_understaffed(conn: sqlite3.Connection) -> None:
    make_house(conn)
    performance_id = add_performance(conn)
    later_id = add_performance(conn, "2026-10-02T19:30")
    shift = usher_shift(conn, performance_id, needed=3)
    add_person(conn, "uma", "front_of_house")
    assignment = foh.assign(conn, ACTOR, shift_id=int(shift["id"]), person_code="UMA")
    foh.confirm(conn, ACTOR, int(assignment["id"]))
    report = foh.coverage(conn, performance_id)
    assert report["needed_total"] == 3
    assert report["confirmed_total"] == 1
    assert report["shortfall_total"] == 2
    assert report["house_manager_confirmed"] is False
    assert "no house-manager shift planned" in report["warnings"]
    manager = foh.add_shift(
        conn,
        ACTOR,
        performance_id=performance_id,
        role="house_manager",
        starts_at="2026-10-01T18:00",
        ends_at="2026-10-01T22:00",
    )
    report = foh.coverage(conn, performance_id)
    assert "house manager not confirmed" in report["warnings"]
    add_person(conn, "vic", "front_of_house")
    manager_assignment = foh.assign(conn, ACTOR, shift_id=int(manager["id"]), person_code="VIC")
    foh.confirm(conn, ACTOR, int(manager_assignment["id"]))
    report = foh.coverage(conn, performance_id)
    assert report["house_manager_confirmed"] is True
    assert report["warnings"] == []
    # Both performances are short (one on ushers, one entirely unstaffed).
    short = foh.understaffed(conn, as_of="2026-10-01T00:00")
    assert [row["performance_id"] for row in short] == [performance_id, later_id]
    # After the first curtain only the later one is upcoming.
    short = foh.understaffed(conn, as_of="2026-10-02T00:00")
    assert [row["performance_id"] for row in short] == [later_id]
    boxoffice.set_performance_status(conn, ACTOR, later_id, "cancelled")
    assert foh.understaffed(conn, as_of="2026-10-02T00:00") == []


def test_cancel_shift_declines_assignments(conn: sqlite3.Connection) -> None:
    make_house(conn)
    performance_id = add_performance(conn)
    shift = usher_shift(conn, performance_id)
    add_person(conn, "uma", "front_of_house")
    assignment = foh.assign(conn, ACTOR, shift_id=int(shift["id"]), person_code="UMA")
    cancelled = foh.cancel_shift(conn, ACTOR, int(shift["id"]))
    assert cancelled["status"] == "cancelled"
    rows = foh.list_assignments(conn, shift_id=int(shift["id"]))
    assert rows[0]["id"] == assignment["id"]
    assert rows[0]["status"] == "declined"
    with pytest.raises(StateError):
        foh.cancel_shift(conn, ACTOR, int(shift["id"]))
    # A cancelled house-manager shift frees the role for a new one.
    manager = foh.add_shift(
        conn,
        ACTOR,
        performance_id=performance_id,
        role="house_manager",
        starts_at="2026-10-01T18:00",
        ends_at="2026-10-01T22:00",
    )
    foh.cancel_shift(conn, ACTOR, int(manager["id"]))
    replacement = foh.add_shift(
        conn,
        ACTOR,
        performance_id=performance_id,
        role="house_manager",
        starts_at="2026-10-01T18:00",
        ends_at="2026-10-01T22:00",
    )
    assert replacement["status"] == "planned"


def test_foh_cli_round_trip(run: Callable[..., int], capsys: pytest.CaptureFixture) -> None:
    assert run("venue", "add", "GRAND", "Grand Theatre") == 0
    assert run("stage", "add", "GRAND", "MAIN", "Main House") == 0
    assert run("section", "add", "GRAND", "MAIN", "STALLS", "Stalls") == 0
    assert run("seat", "add-row", "GRAND", "MAIN", "STALLS", "A", "10") == 0
    assert run("production", "add", "HAMLET", "Hamlet", "--runtime-minutes", "120") == 0
    assert run("production", "status", "HAMLET", "approved") == 0
    assert run("performance", "add", "HAMLET", "GRAND", "MAIN", "2026-10-01T19:30") == 0
    assert run("person", "add", "UMA", "Uma", "uma@example.com") == 0
    assert (
        run(
            "foh",
            "shift-add",
            "1",
            "usher",
            "2026-10-01T18:15",
            "2026-10-01T21:15",
            "--needed",
            "2",
            "--rate",
            "20",
        )
        == 0
    )
    assert run("foh", "shift-list", "--performance", "1") == 0
    assert run("foh", "shift-show", "1") == 0
    assert run("foh", "assign", "1", "UMA") == 0
    assert run("foh", "coverage", "1") == 0
    assert run("foh", "understaffed", "2026-10-01T00:00") == 0
    assert run("foh", "confirm", "1") == 0
    assert run("foh", "complete", "1", "--worked-minutes", "240") == 0
    assert run("foh", "assignments", "--person", "UMA") == 0
    assert run("foh", "payroll", "2026-10-01", "2026-10-31") == 0
    out = capsys.readouterr().out
    assert "$90.00" in out
    assert run("foh", "assign", "1", "UMA", actor=None) == 2
