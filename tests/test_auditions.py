"""Auditions: slot capacity/conflicts, panel scoring, decisions, funnel."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable

import pytest

from cuelight import auditions, people, productions
from cuelight.errors import ConflictError, NotFoundError, StateError, ValidationError
from tests.conftest import ACTOR
from tests.test_show import make_house


def make_session(conn: sqlite3.Connection, **overrides: object) -> dict:
    kwargs: dict = {
        "code": "HAM-CALL",
        "production_code": "HAMLET",
        "starts_at": "2026-08-10T09:00",
        "ends_at": "2026-08-10T17:00",
        "role_code": "HAMLET",
    }
    kwargs.update(overrides)
    return auditions.add_session(conn, ACTOR, **kwargs)


def open_session(conn: sqlite3.Connection, **overrides: object) -> dict:
    session = make_session(conn, **overrides)
    return auditions.set_session_status(conn, ACTOR, str(session["code"]), "open")


def add_slot(
    conn: sqlite3.Connection,
    session: str = "HAM-CALL",
    starts: str = "2026-08-10T09:00",
    ends: str = "2026-08-10T09:30",
    **kwargs: object,
) -> dict:
    return auditions.add_slot(conn, ACTOR, session, starts_at=starts, ends_at=ends, **kwargs)  # type: ignore[arg-type]


def apply_person(conn: sqlite3.Connection, name: str, **kwargs: object) -> dict:
    return auditions.apply(
        conn,
        ACTOR,
        production_code="HAMLET",
        applicant_name=name,
        email=f"{name.lower()}@example.com",
        role_code="HAMLET",
        **kwargs,  # type: ignore[arg-type]
    )


@pytest.fixture
def house(conn: sqlite3.Connection) -> sqlite3.Connection:
    make_house(conn)
    productions.add_role(conn, ACTOR, "HAMLET", code="hamlet", name="Hamlet")
    productions.add_role(conn, ACTOR, "HAMLET", code="ophelia", name="Ophelia")
    return conn


def test_session_lifecycle_and_slots(house: sqlite3.Connection) -> None:
    conn = house
    session = make_session(conn)
    assert session["status"] == "draft"
    with pytest.raises(ConflictError):
        make_session(conn)
    with pytest.raises(StateError):  # draft cannot complete
        auditions.set_session_status(conn, ACTOR, "HAM-CALL", "completed")
    with pytest.raises(ValidationError):  # slot outside window
        add_slot(conn, starts="2026-08-10T08:00", ends="2026-08-10T08:30")
    slot = add_slot(conn, room="Studio 1", capacity=2)
    assert slot["places_free"] == 2
    with pytest.raises(ConflictError):  # same room overlap
        add_slot(conn, starts="2026-08-10T09:15", ends="2026-08-10T09:45", room="Studio 1")
    other_room = add_slot(conn, starts="2026-08-10T09:15", ends="2026-08-10T09:45", room="Studio 2")
    assert other_room["room"] == "Studio 2"
    auditions.set_session_status(conn, ACTOR, "HAM-CALL", "open")
    assert auditions.get_session(conn, "ham-call")["capacity"] == 3
    assert len(auditions.list_sessions(conn, production_code="HAMLET", status="open")) == 1
    with pytest.raises(NotFoundError):
        auditions.get_session(conn, "NOPE")
    with pytest.raises(ValidationError):
        auditions.list_sessions(conn, status="bogus")


def test_application_dedup_and_person_link(house: sqlite3.Connection) -> None:
    conn = house
    people.add_person(
        conn,
        ACTOR,
        code="alice",
        name="Alice A",
        email="alice@example.com",
        disciplines=("actor",),
    )
    linked = auditions.apply(
        conn, ACTOR, production_code="HAMLET", role_code="HAMLET", person_code="ALICE"
    )
    assert linked["applicant_name"] == "Alice A"
    assert linked["person_code"] == "ALICE"
    with pytest.raises(ConflictError):  # same email, same role, live
        apply_person(conn, "Alice")
    other_role = auditions.apply(
        conn,
        ACTOR,
        production_code="HAMLET",
        applicant_name="Alice A",
        email="alice@example.com",
        role_code="OPHELIA",
    )
    assert other_role["role_code"] == "OPHELIA"
    auditions.withdraw(conn, ACTOR, int(linked["id"]))
    again = apply_person(conn, "Alice")  # withdrawn frees the email
    assert again["status"] == "applied"
    assert len(auditions.list_applications(conn, production_code="HAMLET")) == 3
    with pytest.raises(ValidationError):
        auditions.list_applications(conn, role_code="HAMLET")


def test_booking_capacity_and_conflicts(house: sqlite3.Connection) -> None:
    conn = house
    open_session(conn)
    slot = add_slot(conn, capacity=1)
    later = add_slot(conn, starts="2026-08-10T10:00", ends="2026-08-10T10:30")
    ada = apply_person(conn, "Ada")
    ben = apply_person(conn, "Ben")
    booking = auditions.book(conn, ACTOR, int(ada["id"]), int(slot["id"]))
    assert booking["application_status"] == "booked"
    with pytest.raises(ConflictError):  # slot full
        auditions.book(conn, ACTOR, int(ben["id"]), int(slot["id"]))
    with pytest.raises(ConflictError):  # one place per session
        auditions.book(conn, ACTOR, int(ada["id"]), int(later["id"]))
    # Overlapping slot in another session clashes in time.
    open_session(conn, code="HAM-CALL-2", starts_at="2026-08-10T09:00", ends_at="2026-08-10T12:00")
    clash_slot = add_slot(
        conn, session="HAM-CALL-2", starts="2026-08-10T09:15", ends="2026-08-10T09:45"
    )
    with pytest.raises(ConflictError):
        auditions.book(conn, ACTOR, int(ada["id"]), int(clash_slot["id"]))
    # Cancelling frees both seat and applicant.
    auditions.cancel_booking(conn, ACTOR, int(booking["id"]))
    assert auditions.get_application(conn, int(ada["id"]))["status"] == "applied"
    auditions.book(conn, ACTOR, int(ben["id"]), int(slot["id"]))
    with pytest.raises(StateError):  # already cancelled
        auditions.cancel_booking(conn, ACTOR, int(booking["id"]))


def test_booking_state_rules(house: sqlite3.Connection) -> None:
    conn = house
    make_session(conn)  # stays draft
    slot = add_slot(conn)
    ada = apply_person(conn, "Ada")
    with pytest.raises(StateError):  # session not open
        auditions.book(conn, ACTOR, int(ada["id"]), int(slot["id"]))
    auditions.set_session_status(conn, ACTOR, "HAM-CALL", "open")
    auditions.set_slot_status(conn, ACTOR, int(slot["id"]), "closed")
    with pytest.raises(StateError):  # slot closed
        auditions.book(conn, ACTOR, int(ada["id"]), int(slot["id"]))
    auditions.set_slot_status(conn, ACTOR, int(slot["id"]), "open")
    # Callback session refuses uninvited applicants.
    open_session(
        conn,
        code="HAM-CB",
        kind="callback",
        starts_at="2026-08-12T09:00",
        ends_at="2026-08-12T12:00",
    )
    cb_slot = add_slot(conn, session="HAM-CB", starts="2026-08-12T09:00", ends="2026-08-12T09:30")
    with pytest.raises(StateError):
        auditions.book(conn, ACTOR, int(ada["id"]), int(cb_slot["id"]))
    # Role-scoped session refuses another role's applicant.
    open_session(
        conn,
        code="OPH-CALL",
        role_code="OPHELIA",
        starts_at="2026-08-11T09:00",
        ends_at="2026-08-11T12:00",
    )
    oph_slot = add_slot(
        conn, session="OPH-CALL", starts="2026-08-11T09:00", ends="2026-08-11T09:30"
    )
    with pytest.raises(ConflictError):
        auditions.book(conn, ACTOR, int(ada["id"]), int(oph_slot["id"]))


def seen_applicant(conn: sqlite3.Connection, name: str, slot: dict) -> dict:
    applicant = apply_person(conn, name)
    booking = auditions.book(conn, ACTOR, int(applicant["id"]), int(slot["id"]))
    auditions.mark_attendance(conn, ACTOR, int(booking["id"]), "checked_in")
    return auditions.get_application(conn, int(applicant["id"]))


def test_attendance_scores_and_ranking(house: sqlite3.Connection) -> None:
    conn = house
    open_session(conn)
    slot = add_slot(conn, capacity=3)
    ada = seen_applicant(conn, "Ada", slot)
    ben = seen_applicant(conn, "Ben", slot)
    cara = apply_person(conn, "Cara")
    cara_booking = auditions.book(conn, ACTOR, int(cara["id"]), int(slot["id"]))
    auditions.mark_attendance(conn, ACTOR, int(cara_booking["id"]), "no_show")
    assert auditions.get_application(conn, int(cara["id"]))["status"] == "applied"
    with pytest.raises(StateError):  # no-show cannot be scored
        auditions.add_score(
            conn,
            ACTOR,
            int(cara["id"]),
            session_code="HAM-CALL",
            panellist="Director",
            criterion="acting",
            score=8,
        )
    for panellist, acting, presence in (("Director", 9, 8), ("Casting", 8, 8)):
        auditions.add_score(
            conn,
            ACTOR,
            int(ada["id"]),
            session_code="HAM-CALL",
            panellist=panellist,
            criterion="acting",
            score=acting,
        )
        auditions.add_score(
            conn,
            ACTOR,
            int(ada["id"]),
            session_code="HAM-CALL",
            panellist=panellist,
            criterion="presence",
            score=presence,
        )
    auditions.add_score(
        conn,
        ACTOR,
        int(ben["id"]),
        session_code="HAM-CALL",
        panellist="Director",
        criterion="acting",
        score=6.5,
    )
    # Re-scoring replaces the mark instead of duplicating it.
    auditions.add_score(
        conn,
        ACTOR,
        int(ben["id"]),
        session_code="HAM-CALL",
        panellist="Director",
        criterion="acting",
        score=7,
    )
    assert len(auditions.list_scores(conn, int(ben["id"]))) == 1
    with pytest.raises(ValidationError):
        auditions.add_score(
            conn,
            ACTOR,
            int(ada["id"]),
            session_code="HAM-CALL",
            panellist="Director",
            criterion="acting",
            score=8.3,
        )
    ranking = auditions.ranking(conn, "HAMLET", role_code="HAMLET")
    assert [r["applicant_name"] for r in ranking] == ["Ada", "Ben", "Cara"]
    assert ranking[0]["average_score"] == 8.25
    assert ranking[0]["criteria"] == {"acting": 8.5, "presence": 8.0}
    assert ranking[0]["panellists"] == 2
    assert ranking[2]["average_score"] is None


def test_callback_and_decisions(house: sqlite3.Connection) -> None:
    conn = house
    open_session(conn)
    slot = add_slot(conn, capacity=2)
    ada = seen_applicant(conn, "Ada", slot)
    ben = seen_applicant(conn, "Ben", slot)
    with pytest.raises(StateError):  # unseen cannot be decided
        cara = apply_person(conn, "Cara")
        auditions.decide(conn, ACTOR, int(cara["id"]), "rejected")
    auditions.invite_callback(conn, ACTOR, int(ada["id"]))
    open_session(
        conn,
        code="HAM-CB",
        kind="callback",
        starts_at="2026-08-12T09:00",
        ends_at="2026-08-12T12:00",
    )
    cb_slot = add_slot(conn, session="HAM-CB", starts="2026-08-12T09:00", ends="2026-08-12T09:30")
    booking = auditions.book(conn, ACTOR, int(ada["id"]), int(cb_slot["id"]))
    auditions.mark_attendance(conn, ACTOR, int(booking["id"]), "checked_in")
    ada = auditions.get_application(conn, int(ada["id"]))
    assert (ada["stage"], ada["status"]) == ("callback", "seen")
    auditions.add_score(
        conn,
        ACTOR,
        int(ada["id"]),
        session_code="HAM-CB",
        panellist="Director",
        criterion="suitability",
        score=9.5,
    )
    offered = auditions.decide(conn, ACTOR, int(ada["id"]), "offered", note="First choice")
    assert offered["status"] == "offered"
    waitlisted = auditions.decide(conn, ACTOR, int(ben["id"]), "waitlisted")
    assert waitlisted["status"] == "waitlisted"
    # A waitlisted applicant can still be offered, then is terminal.
    auditions.decide(conn, ACTOR, int(ben["id"]), "offered")
    with pytest.raises(StateError):
        auditions.decide(conn, ACTOR, int(ben["id"]), "rejected")
    with pytest.raises(StateError):  # offered cannot be called back
        auditions.invite_callback(conn, ACTOR, int(ben["id"]))


def test_session_cancel_releases_bookings(house: sqlite3.Connection) -> None:
    conn = house
    open_session(conn)
    slot = add_slot(conn, capacity=2)
    ada = apply_person(conn, "Ada")
    auditions.book(conn, ACTOR, int(ada["id"]), int(slot["id"]))
    auditions.set_session_status(conn, ACTOR, "HAM-CALL", "cancelled")
    assert auditions.get_application(conn, int(ada["id"]))["status"] == "applied"
    bookings = auditions.list_bookings(conn, session_code="HAM-CALL")
    assert bookings[0]["status"] == "cancelled"
    with pytest.raises(StateError):  # cancelled session takes no slots
        add_slot(conn, starts="2026-08-10T11:00", ends="2026-08-10T11:30")


def test_fill_and_funnel_reports(house: sqlite3.Connection) -> None:
    conn = house
    open_session(conn)
    slot = add_slot(conn, capacity=4)
    ada = seen_applicant(conn, "Ada", slot)
    seen_applicant(conn, "Ben", slot)
    cara = apply_person(conn, "Cara")
    booking = auditions.book(conn, ACTOR, int(cara["id"]), int(slot["id"]))
    auditions.mark_attendance(conn, ACTOR, int(booking["id"]), "no_show")
    apply_person(conn, "Dan")
    auditions.invite_callback(conn, ACTOR, int(ada["id"]))
    fill = auditions.fill_report(conn, "HAMLET")
    assert fill["capacity"] == 4
    assert fill["places_taken"] == 2
    assert fill["checked_in"] == 2
    assert fill["no_shows"] == 1
    assert fill["fill_percent"] == 50.0
    funnel = auditions.funnel_report(conn, "HAMLET")
    counts = {stage["stage"]: stage["count"] for stage in funnel["funnel"]}
    assert counts == {
        "applications": 4,
        "booked": 3,
        "seen": 2,
        "callback": 1,
        "offered": 0,
    }
    assert funnel["by_status"]["callback"] == 1
    auditions.decide(conn, ACTOR, int(ada["id"]), "offered")
    assert auditions.funnel_report(conn, "HAMLET")["offer_rate_percent"] == 25.0


def test_audition_cli(run: Callable[..., int], capsys: pytest.CaptureFixture[str]) -> None:
    assert run("venue", "add", "GRAND", "Grand Theatre") == 0
    assert run("production", "add", "HAMLET", "Hamlet") == 0
    assert run("role", "add", "HAMLET", "HAMLET", "Hamlet") == 0
    assert (
        run(
            "audition",
            "session-add",
            "HAM-CALL",
            "HAMLET",
            "2026-08-10T09:00",
            "2026-08-10T17:00",
            "--role",
            "HAMLET",
        )
        == 0
    )
    assert run("audition", "session-status", "HAM-CALL", "open") == 0
    assert (
        run(
            "audition",
            "slot-add",
            "HAM-CALL",
            "2026-08-10T09:00",
            "2026-08-10T09:30",
            "--capacity",
            "2",
            "--room",
            "Studio 1",
        )
        == 0
    )
    assert (
        run(
            "audition",
            "apply",
            "HAMLET",
            "--name",
            "Ada",
            "--email",
            "ada@example.com",
            "--role",
            "HAMLET",
        )
        == 0
    )
    assert run("audition", "book", "1", "1") == 0
    assert run("audition", "attendance", "1", "checked_in") == 0
    assert run("audition", "score", "1", "HAM-CALL", "Director", "acting", "9") == 0
    assert run("audition", "ranking", "HAMLET", "--role", "HAMLET") == 0
    assert run("audition", "callback", "1") == 0
    assert run("audition", "decide", "1", "offered") == 0
    assert run("audition", "report", "funnel", "HAMLET") == 0
    assert run("audition", "report", "fill", "HAMLET") == 0
    assert run("audition", "session-list", "--production", "HAMLET") == 0
    assert run("audition", "slot-list", "HAM-CALL") == 0
    assert run("audition", "booking-list", "--session", "HAM-CALL") == 0
    assert run("audition", "scores", "1") == 0
    assert run("audition", "application-list", "--production", "HAMLET") == 0
    out = capsys.readouterr().out
    assert "Ada" in out
    # Mutations need an actor.
    assert run("audition", "withdraw", "1", actor=None) == 2
