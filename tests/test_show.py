"""Stage management: show reports, incidents, call sheets, reliability."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable

import pytest

from cuelight import boxoffice, people, productions, show, venues
from cuelight.errors import ConflictError, NotFoundError, StateError, ValidationError
from tests.conftest import ACTOR

CURTAIN = "2026-10-01T19:30"


def make_house(conn: sqlite3.Connection) -> None:
    venues.add_venue(conn, ACTOR, code="grand", name="Grand Theatre")
    venues.add_stage(conn, ACTOR, venue_code="GRAND", code="main", name="Main House")
    venues.add_section(
        conn, ACTOR, venue_code="GRAND", stage_code="MAIN", code="stalls", name="Stalls"
    )
    venues.add_seat_row(
        conn,
        ACTOR,
        venue_code="GRAND",
        stage_code="MAIN",
        section_code="STALLS",
        row_label="A",
        seats=10,
    )
    productions.add_production(
        conn, ACTOR, code="hamlet", title="Hamlet", runtime_minutes=120, intervals=1
    )
    productions.set_production_status(conn, ACTOR, "HAMLET", "approved")
    boxoffice.add_ticket_class(
        conn,
        ACTOR,
        production_code="HAMLET",
        code="standard",
        name="Standard",
        price_cents=5_000,
    )


def add_performance(conn: sqlite3.Connection, starts_at: str = CURTAIN) -> int:
    performance = boxoffice.add_performance(
        conn,
        ACTOR,
        production_code="HAMLET",
        venue_code="GRAND",
        stage_code="MAIN",
        starts_at=starts_at,
    )
    return int(performance["id"])


def perform(conn: sqlite3.Connection, performance_id: int) -> None:
    boxoffice.set_performance_status(conn, ACTOR, performance_id, "on_sale")
    boxoffice.set_performance_status(
        conn, ACTOR, performance_id, "performed", now="2026-10-02T00:00"
    )


def add_person(conn: sqlite3.Connection, code: str, discipline: str = "actor") -> None:
    people.add_person(
        conn,
        ACTOR,
        code=code,
        name=code.title(),
        email=f"{code.lower()}@example.com",
        disciplines=(discipline,),
    )


def sign_contract(
    conn: sqlite3.Connection,
    code: str,
    engagement: str,
    *,
    starts_on: str = "2026-09-01",
    ends_on: str = "2026-12-31",
) -> None:
    contract = people.add_contract(
        conn,
        ACTOR,
        person_code=code,
        production_code="HAMLET",
        engagement=engagement,
        starts_on=starts_on,
        ends_on=ends_on,
        weekly_fee_cents=50_000,
    )
    people.set_contract_status(conn, ACTOR, int(contract["id"]), "offered")
    people.set_contract_status(conn, ACTOR, int(contract["id"]), "signed")


def cast_company(conn: sqlite3.Connection) -> None:
    productions.add_role(conn, ACTOR, "HAMLET", code="hamlet", name="Hamlet")
    add_person(conn, "alice")
    sign_contract(conn, "ALICE", "cast")
    casting = people.offer_casting(
        conn, ACTOR, production_code="HAMLET", role_code="HAMLET", person_code="ALICE"
    )
    people.set_casting_status(conn, ACTOR, int(casting["id"]), "confirmed")
    add_person(conn, "bob", "technician")
    sign_contract(conn, "BOB", "crew")
    add_person(conn, "cara", "musician")
    sign_contract(conn, "CARA", "musician")
    add_person(conn, "dan", "front_of_house")
    sign_contract(conn, "DAN", "front_of_house")
    # A signed contract outside the performance date is not called.
    add_person(conn, "erin", "technician")
    sign_contract(conn, "ERIN", "crew", starts_on="2026-11-01", ends_on="2026-12-31")


def full_report(conn: sqlite3.Connection, performance_id: int) -> dict:
    return show.add_report(
        conn,
        ACTOR,
        performance_id=performance_id,
        house_open_at="2026-10-01T18:45",
        curtain_up_at="2026-10-01T19:35",
        interval_start_at="2026-10-01T20:35",
        interval_end_at="2026-10-01T20:55",
        curtain_down_at="2026-10-01T21:55",
        audience_count=9,
        latecomers=2,
        walkouts=1,
        summary="Strong house",
    )


def test_report_requires_performed_and_computes_runtime(conn: sqlite3.Connection) -> None:
    make_house(conn)
    performance_id = add_performance(conn)
    with pytest.raises(StateError):
        full_report(conn, performance_id)
    perform(conn, performance_id)
    add_person(conn, "sm", "stage_manager")
    report = show.add_report(
        conn,
        ACTOR,
        performance_id=performance_id,
        filed_by_code="SM",
        house_open_at="2026-10-01T18:45",
        curtain_up_at="2026-10-01T19:35",
        interval_start_at="2026-10-01T20:35",
        interval_end_at="2026-10-01T20:55",
        curtain_down_at="2026-10-01T21:55",
        audience_count=9,
        latecomers=2,
        walkouts=1,
        summary="Strong house",
    )
    assert report["status"] == "draft"
    assert report["filed_by_code"] == "SM"
    assert report["interval_minutes"] == 20
    assert report["gross_minutes"] == 140
    assert report["actual_runtime_minutes"] == 120
    assert report["expected_minutes"] == 140  # 120 runtime + one 20m interval
    assert report["variance_minutes"] == 0
    assert report["curtain_delay_minutes"] == 5
    assert report["house_open_to_curtain_minutes"] == 50
    assert report["occupancy_bp"] == 9000
    with pytest.raises(ConflictError):
        full_report(conn, performance_id)
    assert show.get_report(conn, performance_id)["id"] == report["id"]
    assert len(show.list_reports(conn, production_code="HAMLET", status="draft")) == 1
    with pytest.raises(NotFoundError):
        show.get_report(conn, 999)


def test_report_validation_and_update(conn: sqlite3.Connection) -> None:
    make_house(conn)
    performance_id = add_performance(conn)
    perform(conn, performance_id)
    with pytest.raises(ValidationError):  # interval half-recorded
        show.add_report(
            conn, ACTOR, performance_id=performance_id, interval_start_at="2026-10-01T20:35"
        )
    with pytest.raises(ValidationError):  # curtain down before up
        show.add_report(
            conn,
            ACTOR,
            performance_id=performance_id,
            curtain_up_at="2026-10-01T21:00",
            curtain_down_at="2026-10-01T19:00",
        )
    with pytest.raises(ConflictError):  # over the 10-seat capacity
        show.add_report(conn, ACTOR, performance_id=performance_id, audience_count=11)
    with pytest.raises(ValidationError):  # walkouts exceed audience
        show.add_report(conn, ACTOR, performance_id=performance_id, audience_count=3, walkouts=4)
    report = show.add_report(conn, ACTOR, performance_id=performance_id, audience_count=5)
    assert report["actual_runtime_minutes"] is None
    updated = show.update_report(
        conn,
        ACTOR,
        performance_id,
        curtain_up_at="2026-10-01T19:30",
        curtain_down_at="2026-10-01T21:40",
        audience_count=8,
        summary="Updated",
    )
    assert updated["audience_count"] == 8
    assert updated["gross_minutes"] == 130
    assert updated["variance_minutes"] == -10
    with pytest.raises(ValidationError):  # merged timings out of order
        show.update_report(conn, ACTOR, performance_id, curtain_up_at="2026-10-01T22:00")


def test_filing_locks_and_critical_incident_blocks(conn: sqlite3.Connection) -> None:
    make_house(conn)
    performance_id = add_performance(conn)
    perform(conn, performance_id)
    show.add_report(conn, ACTOR, performance_id=performance_id, audience_count=5)
    with pytest.raises(StateError):  # no curtain times yet
        show.file_report(conn, ACTOR, performance_id, filed_at="2026-10-01T22:30")
    show.update_report(
        conn,
        ACTOR,
        performance_id,
        curtain_up_at="2026-10-01T19:30",
        curtain_down_at="2026-10-01T21:50",
    )
    minor = show.add_incident(
        conn,
        ACTOR,
        performance_id=performance_id,
        occurred_at="2026-10-01T20:00",
        category="technical",
        severity="minor",
        description="Mic crackle",
    )
    assert minor["follow_up_required"] is False
    critical = show.add_incident(
        conn,
        ACTOR,
        performance_id=performance_id,
        occurred_at="2026-10-01T20:40",
        category="safety",
        severity="critical",
        description="Fly bar slipped",
    )
    assert critical["follow_up_required"] is True  # forced for critical
    with pytest.raises(StateError):  # open critical blocks filing
        show.file_report(conn, ACTOR, performance_id, filed_at="2026-10-01T22:30")
    with pytest.raises(ValidationError):  # resolution before occurrence
        show.resolve_incident(conn, ACTOR, int(critical["id"]), resolved_at="2026-10-01T20:00")
    resolved = show.resolve_incident(
        conn,
        ACTOR,
        int(critical["id"]),
        resolved_at="2026-10-01T21:10",
        action_taken="Bar re-rigged and inspected",
    )
    assert resolved["status"] == "resolved"
    assert resolved["resolution_minutes"] == 30
    with pytest.raises(StateError):
        show.resolve_incident(conn, ACTOR, int(critical["id"]), resolved_at="2026-10-01T22:00")
    filed = show.file_report(conn, ACTOR, performance_id, filed_at="2026-10-01T22:30")
    assert filed["status"] == "filed"
    assert filed["open_incident_count"] == 1  # the minor one may stay open
    with pytest.raises(StateError):  # locked
        show.update_report(conn, ACTOR, performance_id, audience_count=6)
    with pytest.raises(StateError):  # no new incidents after filing
        show.add_incident(
            conn,
            ACTOR,
            performance_id=performance_id,
            occurred_at="2026-10-01T21:00",
            category="audience",
            severity="minor",
            description="Late note",
        )
    with pytest.raises(StateError):  # already filed
        show.file_report(conn, ACTOR, performance_id, filed_at="2026-10-01T23:00")
    # ...but resolving the remaining follow-up is still allowed.
    show.resolve_incident(conn, ACTOR, int(minor["id"]), resolved_at="2026-10-02T09:00")
    assert show.get_report(conn, performance_id)["open_incident_count"] == 0
    incidents = show.list_incidents(conn, performance_id=performance_id, status="resolved")
    assert len(incidents) == 2
    assert len(show.list_incidents(conn, severity="critical")) == 1
    with pytest.raises(ValidationError):
        show.list_incidents(conn, severity="huge")


def test_call_generation_offsets_and_dedupe(conn: sqlite3.Connection) -> None:
    make_house(conn)
    cast_company(conn)
    performance_id = add_performance(conn)
    result = show.generate_calls(conn, ACTOR, performance_id)
    # Alice (cast via casting + contract, deduped), Bob crew, Cara musician,
    # Dan foh; Erin is out of contract span.
    assert result["created"] == 4
    by_person = {c["person_code"]: c for c in result["calls"]}
    assert by_person["ALICE"]["call_kind"] == "cast"
    assert by_person["ALICE"]["call_at"] == "2026-10-01T18:00"  # curtain - 90
    assert by_person["BOB"]["call_at"] == "2026-10-01T17:30"  # crew - 120
    assert by_person["CARA"]["call_at"] == "2026-10-01T18:15"  # musician - 75
    assert by_person["DAN"]["call_at"] == "2026-10-01T18:30"  # foh - 60
    again = show.generate_calls(conn, ACTOR, performance_id, offsets={"cast": 60})
    assert again["created"] == 0
    assert again["existing"] == 4
    with pytest.raises(ValidationError):
        show.generate_calls(conn, ACTOR, performance_id, offsets={"cast": -5})
    with pytest.raises(ConflictError):
        show.add_call(
            conn, ACTOR, performance_id=performance_id, person_code="ALICE", call_kind="cast"
        )
    add_person(conn, "fred", "technician")
    extra = show.add_call(
        conn,
        ACTOR,
        performance_id=performance_id,
        person_code="FRED",
        call_kind="crew",
        offset_minutes=45,
        note="Dep",
    )
    assert extra["call_at"] == "2026-10-01T18:45"
    assert len(show.list_calls(conn, performance_id)) == 5


def test_call_signin_late_absent_excused_and_summary(conn: sqlite3.Connection) -> None:
    make_house(conn)
    cast_company(conn)
    performance_id = add_performance(conn)
    show.generate_calls(conn, ACTOR, performance_id)
    calls = {c["person_code"]: c for c in show.list_calls(conn, performance_id)}
    alice = show.sign_in(conn, ACTOR, int(calls["ALICE"]["id"]), at="2026-10-01T18:10")
    assert alice["status"] == "signed_in"  # inside the 15-minute grace
    assert alice["late_minutes"] == 10
    bob = show.sign_in(conn, ACTOR, int(calls["BOB"]["id"]), at="2026-10-01T18:05")
    assert bob["status"] == "late"  # 35 minutes after a 17:30 call
    assert bob["late_minutes"] == 35
    with pytest.raises(StateError):  # double sign-in
        show.sign_in(conn, ACTOR, int(calls["BOB"]["id"]), at="2026-10-01T18:06")
    with pytest.raises(StateError):  # absurdly early
        show.sign_in(conn, ACTOR, int(calls["CARA"]["id"]), at="2026-10-01T08:00")
    with pytest.raises(StateError):  # absence before curtain
        show.mark_absent(conn, ACTOR, int(calls["CARA"]["id"]), now="2026-10-01T19:00")
    cara = show.mark_absent(conn, ACTOR, int(calls["CARA"]["id"]), now="2026-10-01T19:45")
    assert cara["status"] == "absent"
    dan = show.excuse_call(conn, ACTOR, int(calls["DAN"]["id"]))
    assert dan["status"] == "excused"
    with pytest.raises(StateError):
        show.excuse_call(conn, ACTOR, int(calls["DAN"]["id"]))
    with pytest.raises(ValidationError):  # sign-out before sign-in time
        show.sign_out(conn, ACTOR, int(calls["ALICE"]["id"]), at="2026-10-01T18:05")
    out = show.sign_out(conn, ACTOR, int(calls["ALICE"]["id"]), at="2026-10-01T22:10")
    assert out["worked_minutes"] == 240
    with pytest.raises(StateError):  # second sign-out
        show.sign_out(conn, ACTOR, int(calls["ALICE"]["id"]), at="2026-10-01T22:20")
    with pytest.raises(StateError):  # absent call cannot sign out
        show.sign_out(conn, ACTOR, int(calls["CARA"]["id"]), at="2026-10-01T22:20")
    summary = show.call_summary(conn, performance_id)
    assert summary["total_calls"] == 4
    assert summary["present"] == 2
    assert summary["late"] == 1
    assert summary["late_minutes_total"] == 35
    assert summary["absent"] == 1
    assert summary["excused"] == 1
    assert summary["by_kind"]["crew"]["late"] == 1


def test_person_reliability(conn: sqlite3.Connection) -> None:
    make_house(conn)
    cast_company(conn)
    first = add_performance(conn)
    second = add_performance(conn, "2026-10-02T19:30")
    for performance_id in (first, second):
        show.generate_calls(conn, ACTOR, performance_id)
    bob_calls = [c for c in show.list_calls(conn, first) if c["person_code"] == "BOB"] + [
        c for c in show.list_calls(conn, second) if c["person_code"] == "BOB"
    ]
    show.sign_in(conn, ACTOR, int(bob_calls[0]["id"]), at="2026-10-01T18:00")  # 30 late
    show.mark_absent(conn, ACTOR, int(bob_calls[1]["id"]), now="2026-10-02T20:00")
    history = show.person_reliability(conn, "BOB")
    assert history["total_calls"] == 2
    assert history["present"] == 1
    assert history["late_rate_bp"] == 10_000
    assert history["absence_rate_bp"] == 5_000
    assert history["average_late_minutes"] == 30
    empty = show.person_reliability(conn, "ERIN")
    assert empty["total_calls"] == 0
    assert empty["late_rate_bp"] == 0
    with pytest.raises(NotFoundError):
        show.person_reliability(conn, "NOPE")


def test_calls_closed_for_cancelled_performance(conn: sqlite3.Connection) -> None:
    make_house(conn)
    cast_company(conn)
    performance_id = add_performance(conn)
    boxoffice.set_performance_status(conn, ACTOR, performance_id, "cancelled")
    with pytest.raises(StateError):
        show.generate_calls(conn, ACTOR, performance_id)
    with pytest.raises(StateError):
        show.add_call(
            conn, ACTOR, performance_id=performance_id, person_code="ALICE", call_kind="cast"
        )


def test_show_cli_round_trip(run: Callable[..., int], capsys: pytest.CaptureFixture) -> None:
    assert run("venue", "add", "GRAND", "Grand Theatre") == 0
    assert run("stage", "add", "GRAND", "MAIN", "Main House") == 0
    assert run("section", "add", "GRAND", "MAIN", "STALLS", "Stalls") == 0
    assert run("seat", "add-row", "GRAND", "MAIN", "STALLS", "A", "10") == 0
    assert (
        run(
            "production",
            "add",
            "HAMLET",
            "Hamlet",
            "--runtime-minutes",
            "120",
            "--intervals",
            "1",
        )
        == 0
    )
    assert run("production", "status", "HAMLET", "approved") == 0
    assert run("ticketclass", "add", "HAMLET", "STANDARD", "Standard", "50") == 0
    assert run("performance", "add", "HAMLET", "GRAND", "MAIN", CURTAIN) == 0
    assert run("person", "add", "ALICE", "Alice", "alice@example.com") == 0
    assert run("show", "call-generate", "1") == 0
    assert run("show", "call-add", "1", "ALICE", "cast") == 0
    assert run("show", "call-list", "1") == 0
    assert run("show", "call-signin", "1", "2026-10-01T18:20") == 0
    assert run("show", "call-summary", "1") == 0
    assert run("show", "call-history", "ALICE") == 0
    assert run("performance", "status", "1", "on_sale") == 0
    assert run("performance", "status", "1", "performed", "--now", "2026-10-02T00:00") == 0
    assert (
        run(
            "show",
            "report-add",
            "1",
            "--curtain-up",
            "2026-10-01T19:30",
            "--curtain-down",
            "2026-10-01T21:50",
            "--audience",
            "8",
        )
        == 0
    )
    assert (
        run(
            "show",
            "incident-add",
            "1",
            "2026-10-01T20:00",
            "technical",
            "minor",
            "Mic crackle",
        )
        == 0
    )
    assert run("show", "incident-list", "--performance", "1") == 0
    assert run("show", "incident-resolve", "1", "2026-10-01T20:30") == 0
    assert run("show", "report-file", "1", "--at", "2026-10-01T22:30") == 0
    assert run("show", "report-show", "1") == 0
    assert run("show", "report-list") == 0
    out = capsys.readouterr().out
    assert "HAMLET" in out
    # Mutations need an actor.
    assert run("show", "call-excuse", "1", actor=None) == 2
