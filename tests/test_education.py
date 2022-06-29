"""Education: programmes, session conflicts, enrolments, fees, reports."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable

import pytest

from cuelight import education, people, rehearsals, show
from cuelight.errors import ConflictError, NotFoundError, StateError, ValidationError
from tests.conftest import ACTOR
from tests.test_show import add_performance, add_person, make_house


def make_programme(
    conn: sqlite3.Connection,
    code: str = "WS-HAMLET",
    capacity: int = 20,
    fee_cents: int = 1_500,
) -> dict:
    return education.add_programme(
        conn,
        ACTOR,
        code=code,
        title="Hamlet in the classroom",
        kind="workshop",
        capacity=capacity,
        production_code="HAMLET",
        age_min=11,
        age_max=16,
        fee_cents=fee_cents,
    )


def open_programme(conn: sqlite3.Connection, **kwargs: object) -> dict:
    programme = make_programme(conn, **kwargs)  # type: ignore[arg-type]
    return education.set_programme_status(conn, ACTOR, str(programme["code"]), "open")


def test_programme_rules(conn: sqlite3.Connection) -> None:
    make_house(conn)
    programme = make_programme(conn)
    assert programme["status"] == "draft"
    assert programme["fill_percent"] == 0.0
    with pytest.raises(ConflictError):
        make_programme(conn)
    with pytest.raises(ValidationError):  # age range inverted
        education.add_programme(
            conn,
            ACTOR,
            code="WS-X",
            title="x",
            kind="talk",
            capacity=10,
            age_min=16,
            age_max=11,
        )
    with pytest.raises(ValidationError):
        education.add_programme(conn, ACTOR, code="WS-Y", title="x", kind="lecture", capacity=10)
    with pytest.raises(ValidationError):
        education.add_programme(conn, ACTOR, code="WS-Z", title="x", kind="talk", capacity=0)
    with pytest.raises(StateError):  # draft cannot complete
        education.set_programme_status(conn, ACTOR, "WS-HAMLET", "completed")
    with pytest.raises(StateError):  # nor take enrolments
        education.enrol(conn, ACTOR, programme_code="WS-HAMLET", participant_name="A")
    education.set_programme_status(conn, ACTOR, "WS-HAMLET", "open")
    education.set_programme_status(conn, ACTOR, "WS-HAMLET", "closed")
    reopened = education.set_programme_status(conn, ACTOR, "WS-HAMLET", "open")
    assert reopened["status"] == "open"
    assert len(education.list_programmes(conn, kind="workshop", status="open")) == 1
    assert len(education.list_programmes(conn, production_code="HAMLET")) == 1
    with pytest.raises(NotFoundError):
        education.get_programme(conn, "NOPE")


def test_session_conflicts(conn: sqlite3.Connection) -> None:
    make_house(conn)
    add_person(conn, "FAC", "director")
    add_person(conn, "OTH", "director")
    rehearsals.add_room(conn, ACTOR, venue_code="GRAND", code="studio", name="Studio", capacity=25)
    rehearsals.add_room(
        conn, ACTOR, venue_code="GRAND", code="small", name="Small Room", capacity=10
    )
    open_programme(conn)
    session = education.add_session(
        conn,
        ACTOR,
        programme_code="WS-HAMLET",
        facilitator_code="FAC",
        starts_at="2026-09-15T10:00",
        ends_at="2026-09-15T12:00",
        venue_code="GRAND",
        room_code="STUDIO",
    )
    assert session["space"] == "GRAND/STUDIO"
    assert session["minutes"] == 120
    with pytest.raises(ConflictError):  # room too small for the programme
        education.add_session(
            conn,
            ACTOR,
            programme_code="WS-HAMLET",
            facilitator_code="OTH",
            starts_at="2026-09-16T10:00",
            ends_at="2026-09-16T12:00",
            venue_code="GRAND",
            room_code="SMALL",
        )
    with pytest.raises(ConflictError):  # facilitator double-booked
        education.add_session(
            conn,
            ACTOR,
            programme_code="WS-HAMLET",
            facilitator_code="FAC",
            starts_at="2026-09-15T11:00",
            ends_at="2026-09-15T13:00",
            venue_name="School hall",
        )
    with pytest.raises(ConflictError):  # room double-booked by a session
        education.add_session(
            conn,
            ACTOR,
            programme_code="WS-HAMLET",
            facilitator_code="OTH",
            starts_at="2026-09-15T11:30",
            ends_at="2026-09-15T13:00",
            venue_code="GRAND",
            room_code="STUDIO",
        )
    # A rehearsal in the room blocks it too.
    rehearsals.add_rehearsal(
        conn,
        ACTOR,
        production_code="HAMLET",
        starts_at="2026-09-17T10:00",
        ends_at="2026-09-17T13:00",
        venue_code="GRAND",
        room_code="STUDIO",
    )
    with pytest.raises(ConflictError):
        education.add_session(
            conn,
            ACTOR,
            programme_code="WS-HAMLET",
            facilitator_code="OTH",
            starts_at="2026-09-17T12:00",
            ends_at="2026-09-17T14:00",
            venue_code="GRAND",
            room_code="STUDIO",
        )
    # Unavailability blocks the facilitator.
    people.add_unavailability(
        conn,
        ACTOR,
        person_code="FAC",
        starts_on="2026-09-20",
        ends_on="2026-09-21",
        reason="touring",
    )
    with pytest.raises(ConflictError):
        education.add_session(
            conn,
            ACTOR,
            programme_code="WS-HAMLET",
            facilitator_code="FAC",
            starts_at="2026-09-20T10:00",
            ends_at="2026-09-20T12:00",
            venue_name="School hall",
        )
    # A performance call blocks the facilitator that evening.
    performance_id = add_performance(conn, "2026-09-22T19:30")
    show.add_call(
        conn,
        ACTOR,
        performance_id=performance_id,
        person_code="FAC",
        call_kind="cast",
    )
    with pytest.raises(ConflictError):
        education.add_session(
            conn,
            ACTOR,
            programme_code="WS-HAMLET",
            facilitator_code="FAC",
            starts_at="2026-09-22T17:30",
            ends_at="2026-09-22T18:30",
            venue_name="Foyer",
        )
    with pytest.raises(ValidationError):  # no space at all
        education.add_session(
            conn,
            ACTOR,
            programme_code="WS-HAMLET",
            facilitator_code="OTH",
            starts_at="2026-09-23T10:00",
            ends_at="2026-09-23T12:00",
        )
    with pytest.raises(ValidationError):  # backwards in time
        education.add_session(
            conn,
            ACTOR,
            programme_code="WS-HAMLET",
            facilitator_code="OTH",
            starts_at="2026-09-23T12:00",
            ends_at="2026-09-23T10:00",
            venue_name="Foyer",
        )
    offsite = education.add_session(
        conn,
        ACTOR,
        programme_code="WS-HAMLET",
        facilitator_code="OTH",
        starts_at="2026-09-23T10:00",
        ends_at="2026-09-23T12:00",
        venue_name="Riverside School hall",
    )
    assert offsite["space"] == "Riverside School hall"
    assert len(education.list_sessions(conn, programme_code="WS-HAMLET")) == 2
    assert len(education.list_sessions(conn, facilitator_code="FAC")) == 1
    with pytest.raises(StateError):  # cannot complete before it ends
        education.set_session_status(
            conn, ACTOR, int(session["id"]), "completed", now="2026-09-15T11:00"
        )
    completed = education.set_session_status(
        conn, ACTOR, int(session["id"]), "completed", now="2026-09-15T12:00"
    )
    assert completed["status"] == "completed"
    with pytest.raises(StateError):
        education.set_session_status(conn, ACTOR, int(session["id"]), "cancelled")
    with pytest.raises(NotFoundError):
        education.get_session(conn, 999)


def test_enrolment_capacity_waitlist_and_fees(conn: sqlite3.Connection) -> None:
    make_house(conn)
    open_programme(conn, capacity=10, fee_cents=1_500)
    school = education.enrol(
        conn,
        ACTOR,
        programme_code="WS-HAMLET",
        participant_name="Riverside School",
        seats=8,
        email="office@riverside.example",
        concession_bp=2_500,
    )
    assert school["status"] == "enrolled"
    # 8 x $15.00 = $120.00 less 25% = $90.00.
    assert school["amount_due_cents"] == 9_000
    assert education.fee_due(999, 3, 3_333) == 2_997 - 999
    pair = education.enrol(
        conn, ACTOR, programme_code="WS-HAMLET", participant_name="Pair", seats=2
    )
    assert pair["status"] == "enrolled"
    waiting = education.enrol(
        conn, ACTOR, programme_code="WS-HAMLET", participant_name="Waiting", seats=3
    )
    assert waiting["status"] == "waitlisted"
    with pytest.raises(ConflictError):  # same email twice
        education.enrol(
            conn,
            ACTOR,
            programme_code="WS-HAMLET",
            participant_name="Again",
            email="office@riverside.example",
        )
    programme = education.get_programme(conn, "WS-HAMLET")
    assert programme["seats_taken"] == 10
    assert programme["fill_percent"] == 100.0
    assert programme["waitlisted_seats"] == 3
    # Cancelling the pair frees 2, not enough for the waiting 3.
    cancelled = education.cancel_enrolment(conn, ACTOR, int(pair["id"]))
    assert cancelled["promoted_enrolment_ids"] == []
    solo = education.enrol(
        conn, ACTOR, programme_code="WS-HAMLET", participant_name="Solo", seats=2
    )
    assert solo["status"] == "enrolled"  # jumps the too-large waitlist party
    cancelled = education.cancel_enrolment(conn, ACTOR, int(school["id"]))
    assert cancelled["promoted_enrolment_ids"] == [int(waiting["id"])]
    assert education.get_enrolment(conn, int(waiting["id"]))["status"] == "enrolled"
    with pytest.raises(StateError):
        education.cancel_enrolment(conn, ACTOR, int(school["id"]))
    assert len(education.list_enrolments(conn, programme_code="WS-HAMLET")) == 4
    assert len(education.list_enrolments(conn, status="enrolled")) == 2


def test_payments_waiver_and_attendance(conn: sqlite3.Connection) -> None:
    make_house(conn)
    add_person(conn, "FAC", "director")
    open_programme(conn, capacity=10, fee_cents=2_000)
    education.add_session(
        conn,
        ACTOR,
        programme_code="WS-HAMLET",
        facilitator_code="FAC",
        starts_at="2026-09-15T10:00",
        ends_at="2026-09-15T12:00",
        venue_name="Studio",
    )
    enrolment = education.enrol(
        conn, ACTOR, programme_code="WS-HAMLET", participant_name="Nadia", seats=2
    )
    eid = int(enrolment["id"])
    assert enrolment["amount_due_cents"] == 4_000
    assert enrolment["payment_status"] == "unpaid"
    with pytest.raises(ConflictError):  # overpayment refused
        education.record_payment(conn, ACTOR, eid, amount_cents=4_001, paid_on="2026-09-01")
    part = education.record_payment(
        conn, ACTOR, eid, amount_cents=1_500, paid_on="2026-09-01", method="transfer"
    )
    assert part["payment_status"] == "part_paid"
    assert part["balance_cents"] == 2_500
    paid = education.record_payment(conn, ACTOR, eid, amount_cents=2_500, paid_on="2026-09-10")
    assert paid["payment_status"] == "paid"
    assert paid["balance_cents"] == 0
    with pytest.raises(StateError):  # attendance before the session starts
        education.mark_attendance(conn, ACTOR, eid, attended=True, now="2026-09-15T09:59")
    attended = education.mark_attendance(conn, ACTOR, eid, attended=True, now="2026-09-15T10:05")
    assert attended["status"] == "attended"
    other = education.enrol(
        conn, ACTOR, programme_code="WS-HAMLET", participant_name="Omar", seats=1
    )
    oid = int(other["id"])
    with pytest.raises(ValidationError):  # waiver needs a reason
        education.waive_fee(conn, ACTOR, oid, reason=" ")
    education.record_payment(conn, ACTOR, oid, amount_cents=500, paid_on="2026-09-01")
    waived = education.waive_fee(
        conn, ACTOR, oid, reason="Bursary place, head of learning approved"
    )
    assert waived["payment_status"] == "waived"
    assert waived["amount_due_cents"] == 500  # balance zeroed, paid stays paid
    assert waived["balance_cents"] == 0
    with pytest.raises(StateError):
        education.record_payment(conn, ACTOR, oid, amount_cents=100, paid_on="2026-09-02")
    no_show = education.mark_attendance(conn, ACTOR, oid, attended=False, now="2026-09-15T12:30")
    assert no_show["status"] == "no_show"
    waiting = education.enrol(
        conn, ACTOR, programme_code="WS-HAMLET", participant_name="Big Group", seats=9
    )
    assert waiting["status"] == "waitlisted"
    with pytest.raises(StateError):  # waitlisted cannot pay
        education.record_payment(
            conn, ACTOR, int(waiting["id"]), amount_cents=100, paid_on="2026-09-01"
        )
    with pytest.raises(NotFoundError):
        education.get_enrolment(conn, 999)


def test_programme_completion_and_cancellation_cascade(
    conn: sqlite3.Connection,
) -> None:
    make_house(conn)
    add_person(conn, "FAC", "director")
    open_programme(conn)
    session = education.add_session(
        conn,
        ACTOR,
        programme_code="WS-HAMLET",
        facilitator_code="FAC",
        starts_at="2026-09-15T10:00",
        ends_at="2026-09-15T12:00",
        venue_name="Studio",
    )
    enrolment = education.enrol(conn, ACTOR, programme_code="WS-HAMLET", participant_name="Nadia")
    education.record_payment(
        conn, ACTOR, int(enrolment["id"]), amount_cents=1_500, paid_on="2026-09-01"
    )
    with pytest.raises(StateError):  # session still scheduled
        education.set_programme_status(conn, ACTOR, "WS-HAMLET", "completed")
    cancelled = education.set_programme_status(conn, ACTOR, "WS-HAMLET", "cancelled")
    assert cancelled["status"] == "cancelled"
    assert education.get_session(conn, int(session["id"]))["status"] == "cancelled"
    assert education.get_enrolment(conn, int(enrolment["id"]))["status"] == "cancelled"
    report = education.programme_report(conn, "WS-HAMLET")
    assert report["refunds_due_cents"] == 1_500
    assert report["revenue_collected_cents"] == 0
    with pytest.raises(StateError):  # terminal
        education.set_programme_status(conn, ACTOR, "WS-HAMLET", "open")
    with pytest.raises(StateError):  # no sessions on a cancelled programme
        education.add_session(
            conn,
            ACTOR,
            programme_code="WS-HAMLET",
            facilitator_code="FAC",
            starts_at="2026-09-16T10:00",
            ends_at="2026-09-16T12:00",
            venue_name="Studio",
        )


def test_reports(conn: sqlite3.Connection) -> None:
    make_house(conn)
    add_person(conn, "FAC", "director")
    add_person(conn, "OTH", "director")
    open_programme(conn, capacity=10, fee_cents=1_000)
    education.add_programme(
        conn, ACTOR, code="TALK-1", title="Directing talk", kind="talk", capacity=50
    )
    education.set_programme_status(conn, ACTOR, "TALK-1", "open")
    for code, facilitator, day in (
        ("WS-HAMLET", "FAC", "2026-09-15"),
        ("WS-HAMLET", "FAC", "2026-09-16"),
        ("TALK-1", "OTH", "2026-09-15"),
    ):
        education.add_session(
            conn,
            ACTOR,
            programme_code=code,
            facilitator_code=facilitator,
            starts_at=f"{day}T10:00",
            ends_at=f"{day}T11:30",
            venue_name="Studio",
        )
    first = education.enrol(conn, ACTOR, programme_code="WS-HAMLET", participant_name="A", seats=6)
    education.enrol(conn, ACTOR, programme_code="WS-HAMLET", participant_name="B", seats=4)
    education.enrol(conn, ACTOR, programme_code="WS-HAMLET", participant_name="C", seats=2)
    education.record_payment(
        conn, ACTOR, int(first["id"]), amount_cents=6_000, paid_on="2026-09-01"
    )
    report = education.programme_report(conn, "WS-HAMLET")
    assert report["fill_percent"] == 100.0
    assert report["waitlisted_seats"] == 2
    assert report["revenue_collected_cents"] == 6_000
    assert report["outstanding_cents"] == 4_000
    assert report["sessions_total"] == 2
    assert report["enrolments_by_status"]["waitlisted"] == 1
    load = education.facilitator_load(conn)
    assert load[0]["facilitator_code"] == "FAC"
    assert load[0]["sessions"] == 2
    assert load[0]["minutes"] == 180
    assert load[1]["facilitator_code"] == "OTH"
    september = education.facilitator_load(conn, starts_on="2026-09-16", ends_on="2026-09-30")
    assert [row["facilitator_code"] for row in september] == ["FAC"]
    assert education.facilitator_load(conn, starts_on="2027-01-01") == []


def test_education_cli(run: Callable[..., int], capsys: pytest.CaptureFixture[str]) -> None:
    assert run("venue", "add", "GRAND", "Grand Theatre") == 0
    assert run("production", "add", "HAMLET", "Hamlet") == 0
    assert (
        run(
            "person",
            "add",
            "FAC",
            "Facilitator",
            "fac@example.com",
            "--discipline",
            "director",
        )
        == 0
    )
    assert (
        run(
            "education",
            "programme-add",
            "WS-1",
            "Hamlet workshop",
            "workshop",
            "10",
            "--production",
            "HAMLET",
            "--age-min",
            "11",
            "--age-max",
            "16",
            "--fee",
            "15",
        )
        == 0
    )
    assert run("education", "programme-list") == 0
    assert run("education", "programme-show", "WS-1") == 0
    assert run("education", "enrol", "WS-1", "Early") == 1  # still draft
    assert run("education", "programme-status", "WS-1", "open") == 0
    assert (
        run(
            "education",
            "session-add",
            "WS-1",
            "FAC",
            "2026-09-15T10:00",
            "2026-09-15T12:00",
            "--venue-name",
            "Studio",
        )
        == 0
    )
    assert run("education", "session-list", "--programme", "WS-1") == 0
    assert (
        run(
            "education",
            "enrol",
            "WS-1",
            "Riverside School",
            "--seats",
            "8",
            "--concession",
            "25",
            "--email",
            "office@riverside.example",
        )
        == 0
    )
    assert run("education", "enrol", "WS-1", "Waiting", "--seats", "4") == 0
    assert run("education", "enrolments", "--programme", "WS-1") == 0
    assert run("education", "pay", "1", "90", "2026-09-01") == 0
    assert run("education", "pay", "1", "1", "2026-09-02") == 1  # settled
    assert run("education", "enrolment-cancel", "1") == 0  # promotes Waiting
    out = capsys.readouterr().out
    assert "Promoted from the waitlist: #2" in out
    assert "Refund due: $90.00" in out
    assert run("education", "waive", "2", "--reason", "Bursary") == 0
    assert run("education", "attend", "2", "--now", "2026-09-15T10:05") == 0
    assert run("education", "enrol", "WS-1", "Ghost") == 0
    assert run("education", "no-show", "3", "--now", "2026-09-15T12:30") == 0
    assert run("education", "report", "WS-1") == 0
    assert run("education", "facilitators") == 0
    assert run("education", "session-complete", "1", "--now", "2026-09-15T12:00") == 0
    assert run("education", "programme-status", "WS-1", "completed") == 0
    assert (
        run(
            "education",
            "session-add",
            "WS-1",
            "FAC",
            "2026-09-16T10:00",
            "2026-09-16T12:00",
            "--venue-name",
            "Studio",
        )
        == 1
    )
