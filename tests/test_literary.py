"""Literary: writers, submissions, commissions, drafts, readings, options."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable
from pathlib import Path

import pytest

from cuelight import literary, people, productions
from cuelight.db import MIGRATIONS, SCHEMA_VERSION, connect, current_version
from cuelight.errors import ConflictError, NotFoundError, StateError, ValidationError
from tests.conftest import ACTOR


@pytest.fixture
def house(conn: sqlite3.Connection) -> sqlite3.Connection:
    people.add_person(
        conn,
        ACTOR,
        code="ada",
        name="Ada Writer",
        email="ada@example.com",
        disciplines=("writer",),
        agent_name="Agent One",
        agent_email="agent@example.com",
    )
    people.add_person(
        conn,
        ACTOR,
        code="ben",
        name="Ben Writer",
        email="ben@example.com",
        disciplines=("writer", "actor"),
    )
    people.add_person(
        conn,
        ACTOR,
        code="cy",
        name="Cy Actor",
        email="cy@example.com",
        disciplines=("actor",),
    )
    productions.add_production(conn, ACTOR, code="glass", title="The Glass Hour")
    literary.add_writer(conn, ACTOR, "ADA", pen_name="A. Writer")
    literary.add_writer(conn, ACTOR, "BEN")
    return conn


def shortlisted(conn: sqlite3.Connection, title: str = "The Glass Hour") -> dict:
    submission = literary.add_submission(
        conn,
        ACTOR,
        "ADA",
        title=title,
        received_on="2026-01-01",
        genre="drama",
        page_count=92,
        cast_size=5,
        turnaround_target_days=60,
    )
    literary.start_reading(conn, ACTOR, submission["id"], started_on="2026-01-05")
    literary.add_reader_report(
        conn,
        ACTOR,
        submission["id"],
        reader="Reader One",
        score=8,
        recommendation="shortlist",
        summary="Strong second act.",
        reported_on="2026-01-20",
    )
    literary.add_reader_report(
        conn,
        ACTOR,
        submission["id"],
        reader="Reader Two",
        score=7,
        recommendation="consider",
        summary="Cast is large but playable.",
        reported_on="2026-01-25",
    )
    return literary.shortlist_submission(conn, ACTOR, submission["id"], decided_on="2026-01-31")


def commission(conn: sqlite3.Connection, **overrides: object) -> dict:
    values: dict[str, object] = {
        "code": "COM1",
        "writer_code": "ADA",
        "working_title": "The Glass Hour",
        "editor": "Ed Editor",
        "fee_cents": 1_000_001,
        "contract_signed_on": "2026-02-01",
        "signing_bp": 2000,
        "first_draft_bp": 3000,
        "second_draft_bp": 3000,
        "final_bp": 2000,
        "first_draft_due_on": "2026-05-01",
        "second_draft_due_on": "2026-08-01",
        "final_due_on": "2026-10-01",
    }
    values.update(overrides)
    return literary.add_commission(conn, ACTOR, **values)  # type: ignore[arg-type]


def test_writer_links_to_people(house: sqlite3.Connection) -> None:
    writer = literary.get_writer(house, "ADA")
    assert writer["display_name"] == "A. Writer"
    assert writer["agent_name"] == "Agent One"  # from the person record
    with pytest.raises(ValidationError):  # no writer discipline
        literary.add_writer(house, ACTOR, "CY")
    with pytest.raises(ConflictError):
        literary.add_writer(house, ACTOR, "ADA")
    with pytest.raises(NotFoundError):
        literary.get_writer(house, "CY")
    assert [w["person_code"] for w in literary.list_writers(house)] == ["ADA", "BEN"]


def test_submission_two_reader_rule(house: sqlite3.Connection) -> None:
    submission = literary.add_submission(
        house,
        ACTOR,
        "ADA",
        title="New Play",
        received_on="2026-01-01",
        turnaround_target_days=30,
    )
    assert submission["turnaround_due_on"] == "2026-01-31"
    with pytest.raises(ConflictError):  # same live title
        literary.add_submission(house, ACTOR, "ADA", title="new play", received_on="2026-01-02")
    with pytest.raises(StateError):  # not in reading yet
        literary.add_reader_report(
            house,
            ACTOR,
            submission["id"],
            reader="Reader One",
            score=5,
            recommendation="consider",
            summary="Fine.",
            reported_on="2026-01-10",
        )
    literary.start_reading(house, ACTOR, submission["id"], started_on="2026-01-03")
    with pytest.raises(StateError):  # writer reporting on own script
        literary.add_reader_report(
            house,
            ACTOR,
            submission["id"],
            reader="Ada Writer",
            score=10,
            recommendation="shortlist",
            summary="Mine.",
            reported_on="2026-01-10",
        )
    with pytest.raises(ValidationError):  # score out of bounds
        literary.add_reader_report(
            house,
            ACTOR,
            submission["id"],
            reader="Reader One",
            score=11,
            recommendation="consider",
            summary="Fine.",
            reported_on="2026-01-10",
        )
    literary.add_reader_report(
        house,
        ACTOR,
        submission["id"],
        reader="Reader One",
        score=8,
        recommendation="shortlist",
        summary="Good.",
        reported_on="2026-01-10",
    )
    with pytest.raises(ConflictError):  # same reader twice is not two readers
        literary.add_reader_report(
            house,
            ACTOR,
            submission["id"],
            reader="reader one",
            score=9,
            recommendation="shortlist",
            summary="Again.",
            reported_on="2026-01-11",
        )
    with pytest.raises(StateError):  # one reader is not enough
        literary.shortlist_submission(house, ACTOR, submission["id"], decided_on="2026-01-15")
    literary.add_reader_report(
        house,
        ACTOR,
        submission["id"],
        reader="Reader Two",
        score=6,
        recommendation="consider",
        summary="Uneven.",
        reported_on="2026-01-12",
    )
    decided = literary.shortlist_submission(house, ACTOR, submission["id"], decided_on="2026-01-15")
    assert decided["status"] == "shortlisted"
    assert decided["reader_count"] == 2
    assert decided["mean_score"] == 7.0
    assert decided["turnaround_days"] == 14


def test_rejection_needs_category_and_withdrawal(house: sqlite3.Connection) -> None:
    first = literary.add_submission(
        house, ACTOR, "BEN", title="Too Big", received_on="2026-01-01", cast_size=40
    )
    with pytest.raises(ValidationError):
        literary.reject_submission(
            house, ACTOR, first["id"], category="meh", decided_on="2026-01-20"
        )
    rejected = literary.reject_submission(
        house,
        ACTOR,
        first["id"],
        category="cast_size",
        decided_on="2026-01-21",
        note="Forty actors is beyond us.",
    )
    assert rejected["status"] == "rejected"
    assert rejected["turnaround_days"] == 20
    with pytest.raises(StateError):
        literary.reject_submission(
            house, ACTOR, first["id"], category="quality", decided_on="2026-01-22"
        )
    second = literary.add_submission(
        house, ACTOR, "BEN", title="Withdrawn Play", received_on="2026-02-01"
    )
    withdrawn = literary.withdraw_submission(house, ACTOR, second["id"], withdrawn_on="2026-02-11")
    assert withdrawn["turnaround_days"] == 10


def test_pipeline_and_overdue_submissions(house: sqlite3.Connection) -> None:
    shortlisted(house)  # decided in 30 days
    rejected = literary.add_submission(house, ACTOR, "BEN", title="Nope", received_on="2026-01-01")
    literary.reject_submission(
        house, ACTOR, rejected["id"], category="not_for_us", decided_on="2026-01-11"
    )
    stale = literary.add_submission(
        house,
        ACTOR,
        "BEN",
        title="Stale",
        received_on="2026-01-01",
        turnaround_target_days=30,
    )
    pipeline = literary.pipeline_report(house, as_of="2026-02-15")
    assert pipeline["by_status"]["shortlisted"] == 1
    assert pipeline["by_status"]["rejected"] == 1
    assert pipeline["median_turnaround_days"] == 20.0  # (10 + 30) / 2
    assert pipeline["overdue"] == 1
    overdue = literary.overdue_submissions(house, as_of="2026-02-15")
    assert overdue["count"] == 1
    assert overdue["overdue"][0]["id"] == stale["id"]
    assert overdue["overdue"][0]["days_overdue"] == 15  # due Jan 31


def test_commission_split_allocates_exactly(house: sqlite3.Connection) -> None:
    with pytest.raises(ValidationError):  # sums to 90%
        commission(house, final_bp=1000)
    with pytest.raises(ValidationError):  # deadlines out of order
        commission(house, second_draft_due_on="2026-04-01")
    with pytest.raises(ValidationError):  # editor is the writer
        commission(house, editor="Ada Writer")
    made = commission(house)
    amounts = {m["kind"]: m["amount_cents"] for m in made["milestones"]}
    # 20/30/30/20 of 1,000,001: final takes the rounding remainder.
    assert amounts == {
        "signing": 200_000,
        "first_draft": 300_000,
        "second_draft": 300_000,
        "final": 200_001,
    }
    assert sum(amounts.values()) == 1_000_001
    assert made["outstanding_cents"] == 1_000_001
    with pytest.raises(ConflictError):
        commission(house)


def test_commission_from_submission_rules(house: sqlite3.Connection) -> None:
    undecided = literary.add_submission(
        house, ACTOR, "ADA", title="Undecided", received_on="2026-01-01"
    )
    with pytest.raises(StateError):
        commission(house, submission_id=undecided["id"])
    ready = shortlisted(house)
    with pytest.raises(ValidationError):  # Ben did not write Ada's script
        commission(house, writer_code="BEN", submission_id=ready["id"])
    made = commission(house, submission_id=ready["id"])
    assert made["submission_title"] == "The Glass Hour"


def test_draft_delivery_lateness_and_notes(house: sqlite3.Connection) -> None:
    commission(house)
    with pytest.raises(StateError):  # accept before any draft
        literary.accept_milestone(
            house,
            ACTOR,
            "COM1",
            "first_draft",
            accepted_by="Artistic Director",
            accepted_on="2026-05-02",
        )
    draft = literary.deliver_draft(
        house,
        ACTOR,
        "COM1",
        submitted_on="2026-05-11",
        page_count=88,
        word_count=14_500,
        milestone_kind="first_draft",
    )
    assert draft["draft_number"] == 1
    assert draft["deadline_on"] == "2026-05-01"
    assert draft["days_late"] == 10
    with pytest.raises(StateError):  # one draft per milestone
        literary.deliver_draft(
            house,
            ACTOR,
            "COM1",
            submitted_on="2026-05-12",
            page_count=90,
            word_count=15_000,
            milestone_kind="first_draft",
        )
    interim = literary.deliver_draft(
        house,
        ACTOR,
        "COM1",
        submitted_on="2026-06-01",
        page_count=91,
        word_count=15_100,
        deadline_on="2026-06-10",
    )
    assert interim["draft_number"] == 2
    assert interim["days_early"] == 9
    with pytest.raises(StateError):  # writer noting own draft
        literary.add_draft_note(
            house,
            ACTOR,
            draft["id"],
            author="A. Writer",
            verdict="accept",
            note="Perfect.",
            noted_on="2026-05-15",
        )
    noted = literary.add_draft_note(
        house,
        ACTOR,
        draft["id"],
        author="Dramaturg",
        verdict="revise",
        note="Act two needs the sister earlier.",
        noted_on="2026-05-15",
    )
    assert noted["notes"][0]["verdict"] == "revise"
    overdue = literary.overdue_deliveries(house, as_of="2026-08-15")
    assert overdue["count"] == 1  # second draft due Aug 1
    assert overdue["overdue"][0]["days_overdue"] == 14
    assert overdue["delivered_late"][0]["days_late"] == 10


def test_milestone_acceptance_separation_and_payment(house: sqlite3.Connection) -> None:
    commission(house)
    with pytest.raises(StateError):  # pay before accept
        literary.pay_milestone(
            house, ACTOR, "COM1", "signing", paid_on="2026-02-02", reference="PAY-1"
        )
    with pytest.raises(StateError):  # editor cannot accept
        literary.accept_milestone(
            house,
            ACTOR,
            "COM1",
            "signing",
            accepted_by="Ed Editor",
            accepted_on="2026-02-02",
        )
    with pytest.raises(StateError):  # writer cannot accept
        literary.accept_milestone(
            house,
            ACTOR,
            "COM1",
            "signing",
            accepted_by="Ada Writer",
            accepted_on="2026-02-02",
        )
    literary.accept_milestone(
        house,
        ACTOR,
        "COM1",
        "signing",
        accepted_by="Artistic Director",
        accepted_on="2026-02-02",
    )
    paid = literary.pay_milestone(
        house, ACTOR, "COM1", "signing", paid_on="2026-02-03", reference="PAY-1"
    )
    assert paid["paid_cents"] == 200_000
    with pytest.raises(StateError):  # paid exactly once
        literary.pay_milestone(
            house, ACTOR, "COM1", "signing", paid_on="2026-02-04", reference="PAY-2"
        )


def test_commission_completes_when_all_paid(house: sqlite3.Connection) -> None:
    commission(house)
    plan = [
        ("signing", None, "2026-02-02"),
        ("first_draft", "2026-04-20", "2026-04-25"),
        ("second_draft", "2026-07-20", "2026-07-25"),
        ("final", "2026-09-20", "2026-09-25"),
    ]
    result = None
    for kind, submitted, accepted in plan:
        if submitted:
            literary.deliver_draft(
                house,
                ACTOR,
                "COM1",
                submitted_on=submitted,
                page_count=90,
                word_count=15_000,
                milestone_kind=kind,
            )
        literary.accept_milestone(
            house,
            ACTOR,
            "COM1",
            kind,
            accepted_by="Artistic Director",
            accepted_on=accepted,
        )
        result = literary.pay_milestone(
            house, ACTOR, "COM1", kind, paid_on=accepted, reference=f"PAY-{kind}"
        )
    assert result is not None
    assert result["status"] == "completed"
    assert result["paid_cents"] == 1_000_001
    assert result["outstanding_cents"] == 0
    money = literary.commission_money_report(house)
    assert money["committed_cents"] == 1_000_001
    assert money["outstanding_cents"] == 0


def test_cancellation_kill_fee_on_unpaid_balance(house: sqlite3.Connection) -> None:
    commission(
        house,
        code="COM2",
        fee_cents=800_000,
        signing_bp=2500,
        first_draft_bp=2500,
        second_draft_bp=2500,
        final_bp=2500,
    )
    literary.accept_milestone(
        house,
        ACTOR,
        "COM2",
        "signing",
        accepted_by="Artistic Director",
        accepted_on="2026-02-02",
    )
    literary.pay_milestone(house, ACTOR, "COM2", "signing", paid_on="2026-02-03", reference="PAY-1")
    cancelled = literary.cancel_commission(
        house,
        ACTOR,
        "COM2",
        cancelled_on="2026-03-01",
        kill_fee_bp=1000,
        reason="Season reshaped.",
    )
    assert cancelled["kill_fee_cents"] == 60_000  # 10% of 600,000 unpaid
    assert {m["status"] for m in cancelled["milestones"]} == {"paid", "waived"}
    money = literary.commission_money_report(house)
    assert money["kill_fees_outstanding_cents"] == 60_000
    assert money["outstanding_cents"] == 60_000
    assert money["committed_cents"] == 260_000  # 200,000 paid + kill fee
    literary.pay_kill_fee(house, ACTOR, "COM2", paid_on="2026-03-05", reference="KILL-1")
    with pytest.raises(StateError):
        literary.pay_kill_fee(house, ACTOR, "COM2", paid_on="2026-03-06", reference="KILL-2")
    with pytest.raises(StateError):  # writer can now deactivate? COM2 is cancelled
        literary.set_writer_status(house, ACTOR, "ADA", "inactive")
        literary.add_submission(house, ACTOR, "ADA", title="Late", received_on="2026-04-01")


def test_readings_need_a_draft(house: sqlite3.Connection) -> None:
    commission(house)
    with pytest.raises(NotFoundError):
        literary.schedule_reading(
            house,
            ACTOR,
            999,
            kind="reading",
            scheduled_on="2026-05-20",
            room="Studio",
            cast_size=5,
        )
    draft = literary.deliver_draft(
        house,
        ACTOR,
        "COM1",
        submitted_on="2026-04-20",
        page_count=88,
        word_count=14_500,
        milestone_kind="first_draft",
    )
    with pytest.raises(ValidationError):  # before the draft existed
        literary.schedule_reading(
            house,
            ACTOR,
            draft["id"],
            kind="reading",
            scheduled_on="2026-04-19",
            room="Studio",
            cast_size=5,
        )
    reading = literary.schedule_reading(
        house,
        ACTOR,
        draft["id"],
        kind="workshop",
        scheduled_on="2026-05-20",
        room="Studio",
        cast_size=5,
        cost_cents=25_000,
    )
    with pytest.raises(ConflictError):
        literary.schedule_reading(
            house,
            ACTOR,
            draft["id"],
            kind="workshop",
            scheduled_on="2026-05-20",
            room="Studio",
            cast_size=5,
        )
    done = literary.complete_reading(
        house,
        ACTOR,
        reading["id"],
        outcome="revise",
        audience_size=30,
        notes="Ending lands; middle sags.",
    )
    assert done["status"] == "completed"
    assert done["completed_on"] == "2026-05-20"
    with pytest.raises(StateError):
        literary.complete_reading(house, ACTOR, reading["id"], outcome="proceed")
    assert len(literary.list_readings(house, commission_code="COM1")) == 1


def test_option_lifecycle_renew_exercise(house: sqlite3.Connection) -> None:
    ready = shortlisted(house)
    option = literary.add_option(
        house,
        ACTOR,
        code="OPT1",
        writer_code="ADA",
        fee_cents=500_000,
        starts_on="2026-01-31",
        period_months=1,
        submission_id=ready["id"],
    )
    assert option["expires_on"] == "2026-02-28"  # calendar month, clamped
    assert literary.get_submission(house, ready["id"])["status"] == "optioned"
    with pytest.raises(StateError):  # already optioned: no second live option
        literary.add_option(
            house,
            ACTOR,
            code="OPT2",
            writer_code="ADA",
            fee_cents=1,
            starts_on="2026-02-01",
            period_months=6,
            submission_id=ready["id"],
        )
    renewed = literary.renew_option(
        house,
        ACTOR,
        "OPT1",
        renewed_on="2026-02-15",
        extra_months=12,
        fee_cents=250_000,
    )
    assert renewed["expires_on"] == "2027-02-28"
    assert renewed["total_fee_cents"] == 750_000
    with pytest.raises(StateError):  # exercised after expiry
        literary.exercise_option(
            house, ACTOR, "OPT1", production_code="GLASS", exercised_on="2027-03-01"
        )
    with pytest.raises(NotFoundError):
        literary.exercise_option(
            house, ACTOR, "OPT1", production_code="NOPE", exercised_on="2026-06-01"
        )
    exercised = literary.exercise_option(
        house, ACTOR, "OPT1", production_code="GLASS", exercised_on="2026-06-01"
    )
    assert exercised["status"] == "exercised"
    assert exercised["production_code"] == "GLASS"


def test_option_lapse_returns_script_and_expiring_report(
    house: sqlite3.Connection,
) -> None:
    ready = shortlisted(house)
    with pytest.raises(ValidationError):  # both sources
        literary.add_option(
            house,
            ACTOR,
            code="OPTX",
            writer_code="ADA",
            fee_cents=1,
            starts_on="2026-02-01",
            period_months=6,
            submission_id=ready["id"],
            commission_code="COM1",
        )
    literary.add_option(
        house,
        ACTOR,
        code="OPT1",
        writer_code="ADA",
        fee_cents=100_000,
        starts_on="2026-02-01",
        period_months=6,
        submission_id=ready["id"],
    )
    expiring = literary.options_expiring(house, as_of="2026-07-15", within_days=30)
    assert expiring["count"] == 1  # expires 2022-08-01
    assert expiring["expiring"][0]["days_left"] == 17
    late = literary.options_expiring(house, as_of="2026-08-15", within_days=30)
    assert len(late["expired_active"]) == 1
    with pytest.raises(StateError):  # expired options cannot renew
        literary.renew_option(
            house, ACTOR, "OPT1", renewed_on="2026-08-15", extra_months=6, fee_cents=1
        )
    literary.lapse_option(house, ACTOR, "OPT1", lapsed_on="2026-08-15")
    assert literary.get_submission(house, ready["id"])["status"] == "shortlisted"


def test_writer_history_and_summary(house: sqlite3.Connection) -> None:
    ready = shortlisted(house)
    commission(house, submission_id=ready["id"])
    literary.add_option(
        house,
        ACTOR,
        code="OPT1",
        writer_code="ADA",
        fee_cents=100_000,
        starts_on="2026-02-01",
        period_months=12,
        commission_code="COM1",
    )
    history = literary.writer_history(house, "ADA")
    assert history["submission_count"] == 1
    assert history["commission_count"] == 1
    assert history["option_fees_cents"] == 100_000
    assert history["outstanding_cents"] == 1_000_001
    summary = literary.summary_report(house, as_of="2026-02-15")
    assert summary["writers"] == 2
    assert summary["options_expiring_90d"] == 0
    with pytest.raises(StateError):  # live commission blocks deactivation
        literary.set_writer_status(house, ACTOR, "ADA", "inactive")


def test_cli_round_trip(run: Callable[..., int], capsys: pytest.CaptureFixture[str]) -> None:
    assert (
        run("person", "add", "ada", "Ada Writer", "ada@example.com", "--discipline", "writer") == 0
    )
    assert run("production", "add", "glass", "The Glass Hour") == 0
    assert run("literary", "writer-add", "ADA") == 0
    assert run("literary", "submission-add", "ADA", "The Glass Hour", "2026-01-01") == 0
    assert run("literary", "submission-reading", "1", "2026-01-05") == 0
    assert (
        run(
            "literary",
            "reader-report",
            "1",
            "Reader One",
            "8",
            "shortlist",
            "2026-01-20",
            "--summary",
            "Strong.",
        )
        == 0
    )
    assert (
        run(
            "literary",
            "reader-report",
            "1",
            "Reader Two",
            "7",
            "consider",
            "2026-01-25",
            "--summary",
            "Playable.",
        )
        == 0
    )
    assert run("literary", "submission-shortlist", "1", "2026-01-31") == 0
    assert (
        run(
            "literary",
            "commission-add",
            "COM1",
            "ADA",
            "The Glass Hour",
            "10000",
            "Ed Editor",
            "2026-02-01",
            "--first-due",
            "2026-05-01",
            "--second-due",
            "2026-08-01",
            "--final-due",
            "2026-10-01",
            "--submission-id",
            "1",
        )
        == 0
    )
    assert (
        run("literary", "milestone-accept", "COM1", "signing", "Artistic Director", "2026-02-02")
        == 0
    )
    assert run("literary", "milestone-pay", "COM1", "signing", "2026-02-03", "PAY-1") == 0
    assert (
        run(
            "literary",
            "draft-deliver",
            "COM1",
            "2026-04-20",
            "88",
            "14500",
            "--milestone",
            "first_draft",
        )
        == 0
    )
    assert (
        run(
            "literary",
            "reading-schedule",
            "1",
            "reading",
            "2026-05-20",
            "Studio",
            "5",
            "--cost",
            "250",
        )
        == 0
    )
    assert run("literary", "reading-complete", "1", "proceed") == 0
    assert (
        run(
            "literary",
            "option-add",
            "OPT1",
            "ADA",
            "5000",
            "2026-03-01",
            "12",
            "--commission",
            "COM1",
        )
        == 0
    )
    out = capsys.readouterr().out
    assert "Option OPT1" in out
    assert run("literary", "pipeline", "2026-03-01") == 0
    assert run("literary", "money") == 1  # money still outstanding
    assert run("literary", "options-expiring", "2027-02-01") == 1
    assert run("literary", "option-exercise", "OPT1", "GLASS", "2026-06-01") == 0
    assert run("literary", "writer-history", "ADA") == 0
    assert run("literary", "report", "2026-06-01") == 0


def test_migration_and_export(house: sqlite3.Connection, tmp_path: Path) -> None:
    assert SCHEMA_VERSION >= 65
    assert [n for n, _ in MIGRATIONS] == sorted(n for n, _ in MIGRATIONS)
    conn = connect(tmp_path / "fresh.db")
    try:
        assert current_version(conn) == SCHEMA_VERSION
        tables = {
            row[0]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            ).fetchall()
        }
        assert {
            "literary_writers",
            "literary_submissions",
            "literary_reader_reports",
            "literary_commissions",
            "literary_milestones",
            "literary_drafts",
            "literary_draft_notes",
            "literary_readings",
            "literary_options",
            "literary_option_renewals",
        } <= tables
    finally:
        conn.close()
    from cuelight import portability

    shortlisted(house)
    target = tmp_path / "export.json"
    result = portability.export_to_file(house, ACTOR, target)
    payload = json.loads(target.read_text())
    assert result["counts"]["literary_writers"] == 2
    assert payload["tables"]["literary_submissions"][0]["title"] == "The Glass Hour"
    assert payload["tables"]["literary_reader_reports"][0]["score"] == 8


def test_cli_lists_reports_and_cancellation(run: Callable[..., int]) -> None:
    assert (
        run("person", "add", "ada", "Ada Writer", "ada@example.com", "--discipline", "writer") == 0
    )
    assert (
        run("person", "add", "ben", "Ben Writer", "ben@example.com", "--discipline", "writer") == 0
    )
    assert run("literary", "writer-add", "ADA", "--pen-name", "A. Writer") == 0
    assert run("literary", "writer-add", "BEN") == 0
    assert run("literary", "writers") == 0
    assert run("literary", "writer-status", "BEN", "inactive") == 0
    assert run("literary", "writer-status", "BEN", "active") == 0
    assert (
        run("literary", "submission-add", "ADA", "Too Big", "2026-01-01", "--cast-size", "40") == 0
    )
    assert (
        run("literary", "submission-reject", "1", "cast_size", "2026-01-20", "--note", "Beyond us.")
        == 0
    )
    assert run("literary", "submission-add", "ADA", "Withdrawn", "2026-01-02") == 0
    assert run("literary", "submission-withdraw", "2", "2026-01-12") == 0
    assert (
        run("literary", "submission-add", "BEN", "Stale", "2026-01-01", "--target-days", "30") == 0
    )
    assert run("literary", "submissions", "--status", "rejected") == 0
    assert run("literary", "submission-show", "1") == 0
    assert run("literary", "overdue-submissions", "2026-02-15") == 1
    for code in ("COM1", "COM2"):
        assert (
            run(
                "literary",
                "commission-add",
                code,
                "ADA",
                "Glass",
                "8000",
                "Ed Editor",
                "2026-02-01",
                "--first-due",
                "2026-05-01",
                "--second-due",
                "2026-08-01",
                "--final-due",
                "2026-10-01",
            )
            == 0
        )
    assert run("literary", "commissions", "--writer", "ADA") == 0
    assert run("literary", "commission-show", "COM1") == 0
    assert (
        run(
            "literary",
            "draft-deliver",
            "COM1",
            "2026-03-01",
            "80",
            "12000",
            "--deadline",
            "2026-03-10",
        )
        == 0
    )
    assert run("literary", "drafts", "COM1") == 0
    assert (
        run(
            "literary",
            "draft-note",
            "1",
            "Dramaturg",
            "revise",
            "2026-03-05",
            "--note",
            "Sister earlier.",
        )
        == 0
    )
    assert run("literary", "reading-schedule", "1", "workshop", "2026-03-20", "Studio", "5") == 0
    assert run("literary", "readings", "--commission", "COM1") == 0
    assert run("literary", "reading-cancel", "1", "Room lost.") == 0
    assert run("literary", "commission-cancel", "COM1", "2026-04-01", "10", "Season reshaped.") == 0
    assert run("literary", "kill-fee-pay", "COM1", "2026-04-05", "KILL-1") == 0
    assert run("literary", "overdue-deliveries", "2026-06-01") == 1  # COM2 first draft
    assert (
        run(
            "literary",
            "option-add",
            "OPT1",
            "ADA",
            "1000",
            "2026-03-01",
            "6",
            "--commission",
            "COM2",
        )
        == 0
    )
    assert run("literary", "options", "--status", "active") == 0
    assert run("literary", "option-show", "OPT1") == 0
    assert run("literary", "option-renew", "OPT1", "2026-08-01", "6", "500") == 0
    assert run("literary", "option-lapse", "OPT1", "2026-09-01") == 0
    assert run("literary", "money") == 1
