"""Rehearsal rooms, scheduling conflicts, calls and attendance."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable

import pytest

from cuelight import people, productions, rehearsals, venues
from cuelight.errors import ConflictError, NotFoundError, StateError, ValidationError
from tests.conftest import ACTOR


def make_house(conn: sqlite3.Connection) -> None:
    venues.add_venue(conn, ACTOR, code="grand", name="Grand Theatre")
    venues.add_stage(conn, ACTOR, venue_code="GRAND", code="main", name="Main House")
    rehearsals.add_room(
        conn,
        ACTOR,
        venue_code="GRAND",
        code="studio",
        name="Studio A",
        capacity=2,
        has_piano=True,
        has_mirrors=True,
    )
    rehearsals.add_room(conn, ACTOR, venue_code="GRAND", code="bare", name="Bare Room")
    productions.add_production(conn, ACTOR, code="hamlet", title="Hamlet")
    productions.add_production(conn, ACTOR, code="cabaret", title="Cabaret")
    for code in ("HAMLET", "CABARET"):
        productions.set_production_status(conn, ACTOR, code, "approved")
    productions.add_act(conn, ACTOR, "HAMLET", 1, "Elsinore")
    productions.add_scene(conn, ACTOR, "HAMLET", 1, 1, title="Battlements")
    for code, name in (("ada", "Ada"), ("ben", "Ben"), ("cy", "Cy")):
        people.add_person(
            conn,
            ACTOR,
            code=code,
            name=name,
            email=f"{code}@example.com",
            disciplines=("actor",),
        )
        for production in ("HAMLET", "CABARET"):
            contract = people.add_contract(
                conn,
                ACTOR,
                person_code=code.upper(),
                production_code=production,
                engagement="cast",
                starts_on="2026-09-01",
                ends_on="2026-11-30",
                weekly_fee_cents=90_000,
            )
            people.set_contract_status(conn, ACTOR, int(contract["id"]), "offered")
            people.set_contract_status(conn, ACTOR, int(contract["id"]), "signed")


def schedule(
    conn: sqlite3.Connection,
    production: str = "HAMLET",
    starts: str = "2026-09-07T10:00",
    ends: str = "2026-09-07T13:00",
    **kwargs: object,
) -> dict[str, object]:
    defaults: dict[str, object] = {"venue_code": "GRAND", "room_code": "STUDIO"}
    defaults.update(kwargs)
    return rehearsals.add_rehearsal(
        conn,
        ACTOR,
        production_code=production,
        starts_at=starts,
        ends_at=ends,
        **defaults,  # type: ignore[arg-type]
    )


def test_room_rules(conn: sqlite3.Connection) -> None:
    make_house(conn)
    with pytest.raises(ConflictError):
        rehearsals.add_room(conn, ACTOR, venue_code="GRAND", code="STUDIO", name="Copy")
    with pytest.raises(NotFoundError):
        rehearsals.get_room(conn, "GRAND", "NOPE")
    rooms = rehearsals.list_rooms(conn, "GRAND")
    assert [r["code"] for r in rooms] == ["BARE", "STUDIO"]
    rehearsals.set_room_status(conn, ACTOR, "GRAND", "BARE", "maintenance")
    with pytest.raises(StateError):  # no change
        rehearsals.set_room_status(conn, ACTOR, "GRAND", "BARE", "maintenance")
    with pytest.raises(StateError):  # dance needs mirrors
        schedule(conn, room_code="BARE", kind="dance")
    # room with a live session cannot leave active
    schedule(conn)
    with pytest.raises(StateError):
        rehearsals.set_room_status(conn, ACTOR, "GRAND", "STUDIO", "retired")


def test_space_double_booking_and_back_to_back(conn: sqlite3.Connection) -> None:
    make_house(conn)
    first = schedule(conn)
    assert first["duration_minutes"] == 180
    assert first["space"] == "STUDIO"
    with pytest.raises(ConflictError):  # overlapping, other production
        schedule(conn, production="CABARET", starts="2026-09-07T12:00", ends="2026-09-07T15:00")
    # back-to-back is fine
    schedule(conn, starts="2026-09-07T13:00", ends="2026-09-07T16:00")
    # stage space clashes only with itself
    schedule(conn, room_code=None, stage_code="MAIN")
    with pytest.raises(ConflictError):
        schedule(
            conn,
            room_code=None,
            stage_code="MAIN",
            starts="2026-09-07T11:00",
            ends="2026-09-07T12:00",
        )
    # cancelling frees the space
    rehearsals.set_rehearsal_status(conn, ACTOR, int(first["id"]), "cancelled")
    schedule(conn, production="CABARET", starts="2026-09-07T10:30", ends="2026-09-07T12:30")


def test_rehearsal_validation(conn: sqlite3.Connection) -> None:
    make_house(conn)
    with pytest.raises(ValidationError):  # too short
        schedule(conn, ends="2026-09-07T10:10")
    with pytest.raises(ValidationError):  # both spaces
        schedule(conn, stage_code="MAIN")
    with pytest.raises(ValidationError):  # no space
        schedule(conn, room_code=None)
    with pytest.raises(NotFoundError):  # scene does not exist
        schedule(conn, act_number=1, scene_number=9)
    with pytest.raises(ValidationError):  # scene without act
        schedule(conn, scene_number=1)
    focused = schedule(conn, act_number=1, scene_number=1, kind="table_read")
    assert focused["act_number"] == 1
    productions.add_production(conn, ACTOR, code="idea", title="Just an Idea")
    with pytest.raises(StateError):  # still proposed
        schedule(conn, production="IDEA", starts="2026-09-08T10:00", ends="2026-09-08T12:00")


def test_calls_engagement_conflicts_and_capacity(conn: sqlite3.Connection) -> None:
    make_house(conn)
    session = schedule(conn)
    sid = int(session["id"])
    call = rehearsals.call_person(conn, ACTOR, sid, "ADA", call_minutes_before=60)
    assert call["call_at"] == "2026-09-07T09:00"
    with pytest.raises(ConflictError):  # already called
        rehearsals.call_person(conn, ACTOR, sid, "ADA")
    rehearsals.call_person(conn, ACTOR, sid, "BEN")
    with pytest.raises(ConflictError):  # room capacity 2
        rehearsals.call_person(conn, ACTOR, sid, "CY")
    # Ada cannot be in two places: overlapping Cabaret session on stage
    other = schedule(
        conn,
        production="CABARET",
        room_code=None,
        stage_code="MAIN",
        starts="2026-09-07T12:00",
        ends="2026-09-07T15:00",
    )
    with pytest.raises(ConflictError):
        rehearsals.call_person(conn, ACTOR, int(other["id"]), "ADA")
    # declined call frees the person
    rehearsals.mark_attendance(conn, ACTOR, sid, "ADA", "declined")
    rehearsals.call_person(conn, ACTOR, int(other["id"]), "ADA")
    # unavailability blocks a call
    people.add_unavailability(
        conn,
        ACTOR,
        person_code="BEN",
        starts_on="2026-09-09",
        ends_on="2026-09-10",
        reason="filming",
    )
    later = schedule(conn, starts="2026-09-09T10:00", ends="2026-09-09T12:00")
    with pytest.raises(ConflictError):
        rehearsals.call_person(conn, ACTOR, int(later["id"]), "BEN")
    # a person with no engagement on the production is refused
    people.add_person(conn, ACTOR, code="dee", name="Dee", email="dee@example.com")
    with pytest.raises(StateError):
        rehearsals.call_person(conn, ACTOR, int(later["id"]), "DEE")


def test_attendance_and_report(conn: sqlite3.Connection) -> None:
    make_house(conn)
    session = schedule(conn)
    sid = int(session["id"])
    rehearsals.call_person(conn, ACTOR, sid, "ADA")
    rehearsals.call_person(conn, ACTOR, sid, "BEN")
    with pytest.raises(StateError):  # attendance before confirmation
        rehearsals.mark_attendance(conn, ACTOR, sid, "ADA", "present")
    rehearsals.mark_attendance(conn, ACTOR, sid, "ADA", "confirmed")
    rehearsals.set_rehearsal_status(conn, ACTOR, sid, "confirmed")
    present = rehearsals.mark_attendance(conn, ACTOR, sid, "ADA", "present")
    assert present["arrived_at"] == "2026-09-07T09:30"
    with pytest.raises(ValidationError):  # late needs an arrival time
        rehearsals.mark_attendance(conn, ACTOR, sid, "BEN", "late")
    with pytest.raises(ValidationError):  # not actually late
        rehearsals.mark_attendance(conn, ACTOR, sid, "BEN", "late", arrived_at="2026-09-07T09:45")
    late = rehearsals.mark_attendance(
        conn, ACTOR, sid, "BEN", "late", arrived_at="2026-09-07T10:20"
    )
    assert late["attendance"] == "late"
    sheet = rehearsals.call_sheet(conn, sid)
    assert sheet["counts"]["present"] == 1
    assert sheet["late_minutes_total"] == 20
    rehearsals.set_rehearsal_status(conn, ACTOR, sid, "completed")
    with pytest.raises(StateError):  # terminal
        rehearsals.set_rehearsal_status(conn, ACTOR, sid, "cancelled")
    report = rehearsals.attendance_report(conn, "HAMLET")
    by_code = {p["person_code"]: p for p in report["people"]}
    assert by_code["ADA"]["attendance_bp"] == 10_000
    assert by_code["BEN"]["late_minutes"] == 20
    with pytest.raises(NotFoundError):
        rehearsals.mark_attendance(conn, ACTOR, sid, "CY", "absent")


def test_reschedule_rechecks_people_and_space(conn: sqlite3.Connection) -> None:
    make_house(conn)
    session = schedule(conn)
    sid = int(session["id"])
    rehearsals.call_person(conn, ACTOR, sid, "ADA", call_minutes_before=45)
    other = schedule(
        conn,
        production="CABARET",
        room_code=None,
        stage_code="MAIN",
        starts="2026-09-08T10:00",
        ends="2026-09-08T13:00",
    )
    rehearsals.call_person(conn, ACTOR, int(other["id"]), "ADA")
    with pytest.raises(ConflictError):  # Ada busy then
        rehearsals.reschedule_rehearsal(
            conn, ACTOR, sid, starts_at="2026-09-08T11:00", ends_at="2026-09-08T14:00"
        )
    moved = rehearsals.reschedule_rehearsal(
        conn, ACTOR, sid, starts_at="2026-09-09T10:00", ends_at="2026-09-09T13:00"
    )
    assert moved["starts_at"] == "2026-09-09T10:00"
    calls = rehearsals.list_calls(conn, sid)
    assert calls[0]["call_at"] == "2026-09-09T09:15"  # offset preserved
    with pytest.raises(StateError):  # no change
        rehearsals.reschedule_rehearsal(
            conn, ACTOR, sid, starts_at="2026-09-09T10:00", ends_at="2026-09-09T13:00"
        )


def test_agenda_and_listing(conn: sqlite3.Connection) -> None:
    make_house(conn)
    first = schedule(conn)
    second = schedule(conn, starts="2026-09-08T10:00", ends="2026-09-08T12:00")
    rehearsals.call_person(conn, ACTOR, int(first["id"]), "ADA")
    rehearsals.call_person(conn, ACTOR, int(second["id"]), "ADA")
    rehearsals.call_person(conn, ACTOR, int(second["id"]), "BEN")
    agenda = rehearsals.agenda(conn, person_code="ADA")
    assert len(agenda) == 2
    assert agenda[0]["call_at"] == "2026-09-07T09:30"
    window = rehearsals.agenda(
        conn, person_code="ADA", from_at="2026-09-08T00:00", to_at="2026-09-09T00:00"
    )
    assert len(window) == 1
    production_agenda = rehearsals.agenda(conn, production_code="HAMLET")
    assert len(production_agenda) == 3
    with pytest.raises(ValidationError):
        rehearsals.agenda(conn)
    listing = rehearsals.list_rehearsals(conn, production_code="HAMLET", status="scheduled")
    assert len(listing) == 2
    assert listing[0]["called"] == 1
    # cancelled sessions leave the agenda
    rehearsals.set_rehearsal_status(conn, ACTOR, int(second["id"]), "cancelled")
    assert len(rehearsals.agenda(conn, person_code="ADA")) == 1


def test_complete_requires_calls(conn: sqlite3.Connection) -> None:
    make_house(conn)
    session = schedule(conn)
    sid = int(session["id"])
    rehearsals.set_rehearsal_status(conn, ACTOR, sid, "confirmed")
    with pytest.raises(StateError):
        rehearsals.set_rehearsal_status(conn, ACTOR, sid, "completed")
    with pytest.raises(NotFoundError):
        rehearsals.get_rehearsal(conn, 9999)


def test_rehearsal_cli(run: Callable[..., int], capsys: pytest.CaptureFixture[str]) -> None:
    assert run("venue", "add", "GRAND", "Grand") == 0
    assert (
        run(
            "room", "add", "GRAND", "STUDIO", "Studio A", "--capacity", "10", "--piano", "--mirrors"
        )
        == 0
    )
    assert run("room", "list", "GRAND") == 0
    assert run("production", "add", "HAMLET", "Hamlet") == 0
    assert run("production", "status", "HAMLET", "approved") == 0
    assert run("person", "add", "ADA", "Ada", "ada@example.com") == 0
    assert (
        run(
            "contract",
            "add",
            "ADA",
            "HAMLET",
            "cast",
            "2026-09-01",
            "2026-11-30",
            "--weekly-fee",
            "900",
        )
        == 0
    )
    assert run("contract", "status", "1", "offered") == 0
    assert run("contract", "status", "1", "signed") == 0
    assert (
        run(
            "rehearsal",
            "add",
            "HAMLET",
            "2026-09-07T10:00",
            "2026-09-07T13:00",
            "--venue",
            "GRAND",
            "--room",
            "STUDIO",
            "--kind",
            "table_read",
        )
        == 0
    )
    assert run("rehearsal", "call", "1", "ADA") == 0
    assert run("rehearsal", "show", "1") == 0
    assert run("rehearsal", "status", "1", "confirmed") == 0
    assert run("rehearsal", "attendance", "1", "ADA", "present") == 0
    assert run("rehearsal", "agenda", "--person", "ADA") == 0
    assert run("rehearsal", "report", "HAMLET") == 0
    assert run("rehearsal", "list", "--production", "HAMLET") == 0
    assert run("rehearsal", "reschedule", "1", "2026-09-08T10:00", "2026-09-08T13:00") == 0
    out = capsys.readouterr().out
    assert "ADA" in out
    # anonymous mutation is refused with exit 2
    assert run("room", "add", "GRAND", "X", "X Room", actor=None) == 2
