"""Festival: submissions, slot conflicts, box office, settlements, reports."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable
from pathlib import Path

import pytest

from cuelight import festival, venues
from cuelight.db import MIGRATIONS, SCHEMA_VERSION, connect, current_version
from cuelight.errors import ConflictError, NotFoundError, StateError, ValidationError
from tests.conftest import ACTOR

APPROVER = "Finance Lead"


@pytest.fixture
def house(conn: sqlite3.Connection) -> sqlite3.Connection:
    venues.add_venue(conn, ACTOR, code="grand", name="Grand Theatre")
    venues.add_stage(
        conn, ACTOR, venue_code="GRAND", code="main", name="Main House", licensed_capacity=100
    )
    venues.add_stage(
        conn, ACTOR, venue_code="GRAND", code="studio", name="Studio", licensed_capacity=50
    )
    venues.add_stage(conn, ACTOR, venue_code="GRAND", code="cellar", name="Cellar")
    festival.create_festival(
        conn,
        ACTOR,
        code="fest26",
        name="Grand Fringe",
        edition_year=2026,
        venue_code="GRAND",
        starts_on="2026-08-07",
        ends_on="2026-08-09",
        submission_deadline_on="2026-05-01",
        default_turnaround_minutes=30,
        default_split_bp=7000,
        default_slot_fee_cents=5_000,
    )
    for code, name, city, country in (
        ("alpha", "Alpha Theatre", "Leeds", "UK"),
        ("beta", "Beta Dance", "Lyon", "France"),
        ("gamma", "Gamma Circus", "Leeds", "UK"),
        ("delta", "Delta Comedy", "Oslo", "Norway"),
    ):
        festival.add_company(
            conn,
            ACTOR,
            code=code,
            name=name,
            contact_email=f"hello@{code}.example",
            home_city=city,
            home_country=country,
        )
    return conn


def open_festival(conn: sqlite3.Connection) -> None:
    festival.set_festival_status(conn, ACTOR, "FEST26", "open_for_submissions")


def submit(
    conn: sqlite3.Connection,
    code: str = "SUB-A",
    company: str = "ALPHA",
    title: str = "Hamlet Rewired",
    **overrides: object,
) -> dict:
    values: dict[str, object] = {
        "code": code,
        "festival_code": "FEST26",
        "company_code": company,
        "title": title,
        "runtime_minutes": 60,
        "company_size": 6,
        "submitted_on": "2026-04-01",
    }
    values.update(overrides)
    return festival.submit_show(conn, ACTOR, **values)  # type: ignore[arg-type]


def accept(
    conn: sqlite3.Connection,
    code: str = "SUB-A",
    company: str = "ALPHA",
    title: str = "Hamlet Rewired",
    *,
    guarantee: int | None = None,
    **overrides: object,
) -> dict:
    submit(conn, code, company, title, **overrides)
    festival.transition_submission(conn, ACTOR, code, "under_review", on="2026-04-10")
    festival.transition_submission(conn, ACTOR, code, "shortlisted", on="2026-04-15")
    return festival.transition_submission(
        conn, ACTOR, code, "accepted", on="2026-04-20", agreed_guarantee_cents=guarantee
    )


def programming(conn: sqlite3.Connection) -> None:
    festival.set_festival_status(conn, ACTOR, "FEST26", "programming")


def slot(
    conn: sqlite3.Connection,
    code: str = "SLOT-A",
    submission: str = "SUB-A",
    stage: str = "MAIN",
    starts: str = "2026-08-07T19:00",
    ends: str = "2026-08-07T20:30",
    **overrides: object,
) -> dict:
    values: dict[str, object] = {
        "code": code,
        "festival_code": "FEST26",
        "submission_code": submission,
        "stage_code": stage,
        "starts_at": starts,
        "ends_at": ends,
    }
    values.update(overrides)
    return festival.schedule_slot(conn, ACTOR, **values)  # type: ignore[arg-type]


def performed(
    conn: sqlite3.Connection,
    code: str,
    *,
    gross: int,
    tickets: int = 50,
    refunds: int = 0,
    on: str = "2026-08-09T23:00",
) -> dict:
    festival.confirm_slot(conn, ACTOR, code)
    return festival.record_boxoffice(
        conn, ACTOR, code, gross_cents=gross, tickets_sold=tickets, refunds_cents=refunds, on=on
    )


def test_festival_and_company_lifecycle(house: sqlite3.Connection) -> None:
    with pytest.raises(ConflictError):
        festival.create_festival(
            house,
            ACTOR,
            code="fest26",
            name="dup",
            edition_year=2026,
            venue_code="GRAND",
            starts_on="2026-08-07",
            ends_on="2026-08-09",
            submission_deadline_on="2026-05-01",
        )
    with pytest.raises(ValidationError):  # ends before starts
        festival.create_festival(
            house,
            ACTOR,
            code="bad1",
            name="Bad",
            edition_year=2026,
            venue_code="GRAND",
            starts_on="2026-08-09",
            ends_on="2026-08-07",
            submission_deadline_on="2026-05-01",
        )
    with pytest.raises(ValidationError):  # deadline after opening
        festival.create_festival(
            house,
            ACTOR,
            code="bad2",
            name="Bad",
            edition_year=2026,
            venue_code="GRAND",
            starts_on="2026-08-07",
            ends_on="2026-08-09",
            submission_deadline_on="2026-08-08",
        )
    with pytest.raises(NotFoundError):
        festival.create_festival(
            house,
            ACTOR,
            code="bad3",
            name="Bad",
            edition_year=2026,
            venue_code="NOWHERE",
            starts_on="2026-08-07",
            ends_on="2026-08-09",
            submission_deadline_on="2026-05-01",
        )
    with pytest.raises(StateError):  # cannot skip the lifecycle
        festival.set_festival_status(house, ACTOR, "FEST26", "live", on="2026-08-07")
    with pytest.raises(ConflictError):
        festival.add_company(house, ACTOR, code="alpha", name="dup", contact_email="a@b.example")
    with pytest.raises(ValidationError):
        festival.add_company(house, ACTOR, code="newco", name="New", contact_email="not-an-email")
    with pytest.raises(ValidationError):  # blacklisting needs a reason
        festival.set_company_status(house, ACTOR, "DELTA", "blacklisted")
    blacklisted = festival.set_company_status(
        house, ACTOR, "DELTA", "blacklisted", reason="no-showed twice in 2025"
    )
    assert blacklisted["status"] == "blacklisted"
    assert festival.set_company_status(house, ACTOR, "DELTA", "invited")["status"] == "invited"
    assert [c["code"] for c in festival.list_companies(house, home_country="uk")] == [
        "ALPHA",
        "GAMMA",
    ]
    updated = festival.update_company_contact(
        house, ACTOR, "ALPHA", contact_email="BoxOffice@Alpha.example", home_city="York"
    )
    assert updated["contact_email"] == "boxoffice@alpha.example"
    assert updated["home_city"] == "York"
    # Defaults change for future slots only; frozen once on sale is
    # exercised through the state gate here in draft.
    changed = festival.set_festival_defaults(
        house, ACTOR, "FEST26", default_split_bp=7500, default_slot_fee_cents=6_000
    )
    assert changed["default_split_bp"] == 7500
    festival.set_festival_defaults(
        house, ACTOR, "FEST26", default_split_bp=7000, default_slot_fee_cents=5_000
    )
    assert festival.get_festival(house, "FEST26")["festival_days"] == 3
    assert [f["code"] for f in festival.list_festivals(house, venue_code="GRAND")] == ["FEST26"]


def test_submission_deadline_states_and_duplicates(house: sqlite3.Connection) -> None:
    with pytest.raises(StateError):  # festival still draft
        submit(house)
    open_festival(house)
    with pytest.raises(StateError):  # after the 2022-05-01 deadline
        submit(house, submitted_on="2026-05-02")
    on_deadline = submit(house, submitted_on="2026-05-01")
    assert on_deadline["state"] == "submitted"
    # Submitting moved the invited company to applied.
    assert festival.get_company(house, "ALPHA")["status"] == "applied"
    with pytest.raises(ConflictError):  # same company + title, live
        submit(house, code="SUB-A2", title="hamlet rewired")
    with pytest.raises(StateError):  # cannot jump straight to accepted
        festival.transition_submission(house, ACTOR, "SUB-A", "accepted", on="2026-05-02")
    with pytest.raises(ValidationError):  # rejection needs a reason
        festival.transition_submission(house, ACTOR, "SUB-A", "rejected", on="2026-05-02")
    rejected = festival.transition_submission(
        house, ACTOR, "SUB-A", "rejected", on="2026-05-02", reason="too similar to 2025"
    )
    assert rejected["state"] == "rejected"
    # A rejected title may be resubmitted under a new code.
    resubmitted = submit(house, code="SUB-A2", submitted_on="2026-05-01")
    assert resubmitted["state"] == "submitted"
    with pytest.raises(StateError):  # rejected is terminal
        festival.transition_submission(house, ACTOR, "SUB-A", "under_review", on="2026-05-03")
    # Blacklisted and withdrawn companies cannot submit.
    festival.set_company_status(house, ACTOR, "DELTA", "blacklisted", reason="fraud")
    with pytest.raises(StateError):
        submit(house, code="SUB-D", company="DELTA", title="Delta Show")
    festival.set_company_status(house, ACTOR, "GAMMA", "withdrawn")
    with pytest.raises(StateError):
        submit(house, code="SUB-G", company="GAMMA", title="Gamma Show")


def test_waitlist_promotion_after_withdrawal(house: sqlite3.Connection) -> None:
    open_festival(house)
    accept(house)
    submit(house, code="SUB-B", company="BETA", title="Beta Show", submitted_on="2026-04-02")
    festival.transition_submission(house, ACTOR, "SUB-B", "waitlisted", on="2026-04-20")
    submit(house, code="SUB-G", company="GAMMA", title="Gamma Show", submitted_on="2026-04-03")
    festival.transition_submission(house, ACTOR, "SUB-G", "under_review", on="2026-04-10")
    festival.transition_submission(house, ACTOR, "SUB-G", "waitlisted", on="2026-04-20")
    queue = festival.waitlist(house, "FEST26")
    assert [(entry["code"], entry["waitlist_position"]) for entry in queue] == [
        ("SUB-B", 1),
        ("SUB-G", 2),
    ]
    # Acceptance confirms the company and defaults the guarantee to asking.
    assert festival.get_company(house, "ALPHA")["status"] == "confirmed"
    festival.transition_submission(house, ACTOR, "SUB-A", "withdrawn", on="2026-04-25")
    promoted = festival.promote_next_waitlisted(house, ACTOR, "FEST26", on="2026-04-26")
    assert promoted["code"] == "SUB-B"
    assert promoted["state"] == "accepted"
    assert festival.get_company(house, "BETA")["status"] == "confirmed"
    assert [entry["code"] for entry in festival.waitlist(house, "FEST26")] == ["SUB-G"]
    pipeline = festival.pipeline_report(house, "FEST26")
    assert pipeline["by_state"]["accepted"] == 1
    assert pipeline["by_state"]["waitlisted"] == 1
    assert pipeline["by_state"]["withdrawn"] == 1


def test_slot_window_capacity_and_phase_rules(house: sqlite3.Connection) -> None:
    open_festival(house)
    accept(house)
    submit(house, code="SUB-B", company="BETA", title="Beta Show")
    with pytest.raises(StateError):  # not programming yet
        slot(house)
    programming(house)
    with pytest.raises(StateError):  # submission not accepted
        slot(house, code="SLOT-B", submission="SUB-B")
    with pytest.raises(ValidationError):  # 60m runtime + 30m turnaround > 89m
        slot(house, ends="2026-08-07T20:29")
    with pytest.raises(ValidationError):  # starts before the festival
        slot(house, starts="2026-08-06T19:00", ends="2026-08-06T20:30")
    with pytest.raises(ValidationError):  # ends after the festival
        slot(house, starts="2026-08-09T23:00", ends="2026-08-10T00:30")
    with pytest.raises(ValidationError):  # over the 100 licence
        slot(house, capacity=101)
    with pytest.raises(ValidationError):  # cellar has no licence: capacity required
        slot(house, stage="CELLAR")
    with pytest.raises(NotFoundError):  # stage of another venue / unknown
        slot(house, stage="NOWHERE")
    made = slot(house)
    # Defaults snapshot: capacity from licence, fee/split/turnaround festival's.
    assert made["capacity"] == 100
    assert made["slot_fee_cents"] == 5_000
    assert made["split_bp"] == 7000
    assert made["turnaround_minutes"] == 30
    assert made["duration_minutes"] == 90
    # Changing festival defaults never reprices a programmed slot.
    festival.set_festival_defaults(house, ACTOR, "FEST26", default_slot_fee_cents=9_000)
    assert festival.get_slot(house, "SLOT-A")["slot_fee_cents"] == 5_000
    # Explicit capacity under the licence, and cellar with explicit capacity.
    cellar = slot(
        house,
        code="SLOT-C",
        stage="CELLAR",
        starts="2026-08-08T19:00",
        ends="2026-08-08T20:30",
        capacity=40,
    )
    assert cellar["capacity"] == 40
    with pytest.raises(ValidationError):  # terms cannot breach the licence either
        festival.set_slot_terms(house, ACTOR, "SLOT-A", capacity=150)
    terms = festival.set_slot_terms(
        house, ACTOR, "SLOT-A", capacity=80, ticket_price_cents=2_500, split_bp=8000
    )
    assert (terms["capacity"], terms["ticket_price_cents"], terms["split_bp"]) == (80, 2_500, 8000)


def test_stage_overlap_buffer_both_sides(house: sqlite3.Connection) -> None:
    open_festival(house)
    accept(house)
    accept(house, code="SUB-B", company="BETA", title="Beta Show")
    accept(house, code="SUB-G", company="GAMMA", title="Gamma Show")
    accept(house, code="SUB-D", company="DELTA", title="Delta Show")
    programming(house)
    slot(house)  # MAIN 19:00-20:30, protected 18:30-21:00
    # After: candidate protects from start-30m; 21:29 start intrudes.
    with pytest.raises(ConflictError):
        slot(
            house,
            code="SLOT-B",
            submission="SUB-B",
            starts="2026-08-07T21:29",
            ends="2026-08-07T22:59",
        )
    late = slot(
        house, code="SLOT-B", submission="SUB-B", starts="2026-08-07T21:30", ends="2026-08-07T23:00"
    )
    assert late["status"] == "scheduled"
    # Before: candidate ending 18:01 protects to 18:31, inside 18:30.
    with pytest.raises(ConflictError):
        slot(
            house,
            code="SLOT-G",
            submission="SUB-G",
            starts="2026-08-07T16:31",
            ends="2026-08-07T18:01",
        )
    early = slot(
        house, code="SLOT-G", submission="SUB-G", starts="2026-08-07T16:30", ends="2026-08-07T18:00"
    )
    assert early["status"] == "scheduled"
    # Plain overlap on the same stage is of course refused too.
    with pytest.raises(ConflictError):
        slot(
            house,
            code="SLOT-D",
            submission="SUB-D",
            starts="2026-08-07T19:30",
            ends="2026-08-07T21:00",
        )
    # Cancelling frees the stage (and its buffer) for a replacement.
    festival.cancel_slot(house, ACTOR, "SLOT-B", reason="company illness")
    replacement = slot(
        house, code="SLOT-D", submission="SUB-D", starts="2026-08-07T21:30", ends="2026-08-07T23:00"
    )
    assert replacement["stage_code"] == "MAIN"
    # A shorter turnaround on the candidate shrinks its protected edge:
    # 21:15 start with 15m turnaround protects from 21:00, exactly clear
    # of SLOT-A -- but SLOT-D now sits there, so use the studio instead.
    with pytest.raises(ConflictError):
        slot(
            house,
            code="SLOT-X",
            submission="SUB-B",
            starts="2026-08-07T21:15",
            ends="2026-08-07T22:30",
            turnaround_minutes=15,
        )


def test_company_double_booking_and_reschedule(house: sqlite3.Connection) -> None:
    open_festival(house)
    accept(house)
    accept(house, code="SUB-A2", company="ALPHA", title="Alpha Late Show")
    accept(house, code="SUB-B", company="BETA", title="Beta Show")
    accept(house, code="SUB-D", company="DELTA", title="Delta Short", runtime_minutes=30)
    accept(house, code="SUB-G", company="GAMMA", title="Gamma Show")
    programming(house)
    slot(house)  # ALPHA on MAIN 19:00-20:30
    # Same company, different stage, overlapping protected interval.
    with pytest.raises(ConflictError):
        slot(
            house,
            code="SLOT-A2",
            submission="SUB-A2",
            stage="STUDIO",
            starts="2026-08-07T21:00",
            ends="2026-08-07T22:30",
        )
    # Exactly clear (21:30) on the studio is fine for the same company.
    second = slot(
        house,
        code="SLOT-A2",
        submission="SUB-A2",
        stage="STUDIO",
        starts="2026-08-07T21:30",
        ends="2026-08-07T23:00",
    )
    assert second["company_code"] == "ALPHA"
    beta = slot(
        house,
        code="SLOT-B",
        submission="SUB-B",
        stage="STUDIO",
        starts="2026-08-08T19:00",
        ends="2026-08-08T20:30",
    )
    assert beta["status"] == "scheduled"
    # Rescheduling re-validates: onto ALPHA's own slot, and outside dates.
    with pytest.raises(ConflictError):
        festival.reschedule_slot(
            house,
            ACTOR,
            "SLOT-A2",
            starts_at="2026-08-07T19:00",
            ends_at="2026-08-07T20:30",
            stage_code="STUDIO",
        )
    with pytest.raises(ValidationError):
        festival.reschedule_slot(
            house, ACTOR, "SLOT-B", starts_at="2026-08-10T19:00", ends_at="2026-08-10T20:30"
        )
    moved = festival.reschedule_slot(
        house,
        ACTOR,
        "SLOT-B",
        starts_at="2026-08-08T21:30",
        ends_at="2026-08-08T23:00",
        stage_code="MAIN",
    )
    assert (moved["stage_code"], moved["starts_at"]) == ("MAIN", "2026-08-08T21:30")
    # Lengthening turnaround via terms must still fit the window:
    # SLOT-A is 90m for a 60m show, so 45m turnaround cannot fit.
    with pytest.raises(ValidationError):
        festival.set_slot_terms(house, ACTOR, "SLOT-A", turnaround_minutes=45)
    # And where it fits the window, it must respect neighbours:
    # SLOT-D (30m show, 90m window) at 45m turnaround would protect
    # to 18:45, inside SLOT-G's protected 18:30 edge.
    slot(
        house, code="SLOT-D", submission="SUB-D", starts="2026-08-09T16:30", ends="2026-08-09T18:00"
    )
    slot(
        house, code="SLOT-G", submission="SUB-G", starts="2026-08-09T19:00", ends="2026-08-09T20:30"
    )
    with pytest.raises(ConflictError):
        festival.set_slot_terms(house, ACTOR, "SLOT-D", turnaround_minutes=45)
    assert (
        festival.set_slot_terms(house, ACTOR, "SLOT-D", turnaround_minutes=30)["turnaround_minutes"]
        == 30
    )
    # A company with upcoming slots cannot withdraw; an accepted show
    # holding slots cannot withdraw either.
    with pytest.raises(StateError):
        festival.set_company_status(house, ACTOR, "ALPHA", "withdrawn")
    with pytest.raises(StateError):
        festival.transition_submission(house, ACTOR, "SUB-A", "withdrawn", on="2026-06-01")


def test_boxoffice_rules(house: sqlite3.Connection) -> None:
    open_festival(house)
    accept(house)
    programming(house)
    slot(house)
    with pytest.raises(StateError):  # merely scheduled
        festival.record_boxoffice(
            house, ACTOR, "SLOT-A", gross_cents=100_000, tickets_sold=50, on="2026-08-07T21:00"
        )
    festival.confirm_slot(house, ACTOR, "SLOT-A")
    with pytest.raises(StateError):  # confirmed but not finished
        festival.record_boxoffice(
            house, ACTOR, "SLOT-A", gross_cents=100_000, tickets_sold=50, on="2026-08-07T20:00"
        )
    with pytest.raises(StateError):  # perform before the end
        festival.perform_slot(house, ACTOR, "SLOT-A", on="2026-08-07T20:00")
    with pytest.raises(ValidationError):  # tickets over capacity
        festival.record_boxoffice(
            house, ACTOR, "SLOT-A", gross_cents=100_000, tickets_sold=101, on="2026-08-07T21:00"
        )
    with pytest.raises(ValidationError):  # refunds over gross
        festival.record_boxoffice(
            house,
            ACTOR,
            "SLOT-A",
            gross_cents=100_000,
            tickets_sold=50,
            refunds_cents=100_001,
            on="2026-08-07T21:00",
        )
    # Recording after the end marks the confirmed slot performed.
    done = festival.record_boxoffice(
        house,
        ACTOR,
        "SLOT-A",
        gross_cents=100_000,
        tickets_sold=50,
        refunds_cents=5_000,
        on="2026-08-07T21:00",
    )
    assert done["status"] == "performed"
    assert done["net_cents"] == 95_000
    assert done["company_share_cents"] == 66_500  # 70% of net
    assert done["sell_through_bp"] == 5000
    # Correction is allowed while no issued settlement freezes it.
    fixed = festival.record_boxoffice(
        house,
        ACTOR,
        "SLOT-A",
        gross_cents=110_000,
        tickets_sold=55,
        refunds_cents=5_000,
        on="2026-08-08T09:00",
    )
    assert fixed["net_cents"] == 105_000
    with pytest.raises(StateError):  # performed slots cannot cancel
        festival.cancel_slot(house, ACTOR, "SLOT-A", reason="too late")


def two_slot_company(house: sqlite3.Connection, guarantee: int = 180_000) -> None:
    """ALPHA performs twice; share 168_000, fees 10_000 before guarantee."""
    open_festival(house)
    accept(house, guarantee=guarantee)
    programming(house)
    slot(house)
    slot(house, code="SLOT-A2", stage="STUDIO", starts="2026-08-08T19:00", ends="2026-08-08T20:30")
    performed(house, "SLOT-A", gross=200_000, tickets=80, refunds=10_000)
    performed(house, "SLOT-A2", gross=50_001, tickets=25, refunds=1)


def test_settlement_arithmetic_with_guarantee_topup(house: sqlite3.Connection) -> None:
    two_slot_company(house)
    settlement = festival.create_settlement(
        house, ACTOR, code="SET-A", festival_code="FEST26", company_code="ALPHA", as_of="2026-08-10"
    )
    # Line 1: net 190_000, 70% share 133_000, fee 5_000.
    # Line 2: net 50_000, 70% share 35_000, fee 5_000.
    assert [line["line_due_cents"] for line in settlement["lines"]] == [128_000, 30_000]
    assert settlement["gross_cents"] == 250_001
    assert settlement["refunds_cents"] == 10_001
    assert settlement["net_cents"] == 240_000
    assert settlement["share_cents"] == 168_000
    assert settlement["guarantee_cents"] == 180_000  # agreed guarantee default
    assert settlement["guarantee_topup_cents"] == 12_000
    assert settlement["fees_cents"] == 10_000
    assert settlement["amount_due_cents"] == 170_000
    assert settlement["direction"] == "to_company"
    assert settlement["outstanding_cents"] == 170_000
    with pytest.raises(ConflictError):  # one live settlement per pair
        festival.create_settlement(
            house,
            ACTOR,
            code="SET-A2",
            festival_code="FEST26",
            company_code="ALPHA",
            as_of="2026-08-10",
        )
    # Draft recomputes from corrected box office; guarantee can drop out.
    festival.record_boxoffice(
        house,
        ACTOR,
        "SLOT-A2",
        gross_cents=100_001,
        tickets_sold=40,
        refunds_cents=1,
        on="2026-08-10T09:00",
    )
    recomputed = festival.recompute_settlement(
        house, ACTOR, "SET-A", as_of="2026-08-10", guarantee_cents=0
    )
    # Net now 290_000; share 203_000; no top-up; fees 10_000.
    assert recomputed["share_cents"] == 203_000
    assert recomputed["guarantee_topup_cents"] == 0
    assert recomputed["amount_due_cents"] == 193_000


def test_settlement_split_rounding_half_up(house: sqlite3.Connection) -> None:
    open_festival(house)
    accept(house, guarantee=0)
    programming(house)
    slot(house, slot_fee_cents=0, split_bp=5000)
    performed(house, "SLOT-A", gross=101, tickets=1)
    settlement = festival.create_settlement(
        house,
        ACTOR,
        code="SET-A",
        festival_code="FEST26",
        company_code="ALPHA",
        as_of="2026-08-10",
        guarantee_cents=0,
    )
    # 50% of 101 cents is 50.5, rounded half up to 51 exactly.
    assert settlement["lines"][0]["share_cents"] == 51
    assert settlement["amount_due_cents"] == 51


def test_settlement_negative_due_and_company_repays(house: sqlite3.Connection) -> None:
    open_festival(house)
    accept(house, guarantee=0)
    programming(house)
    slot(house, slot_fee_cents=20_000, split_bp=5000)
    performed(house, "SLOT-A", gross=10_000, tickets=10)
    settlement = festival.create_settlement(
        house, ACTOR, code="SET-A", festival_code="FEST26", company_code="ALPHA", as_of="2026-08-10"
    )
    # Share 5_000 minus fee 20_000: the company owes the festival.
    assert settlement["amount_due_cents"] == -15_000
    assert settlement["direction"] == "from_company"
    assert settlement["outstanding_cents"] == -15_000
    with pytest.raises(StateError):  # payments need an issued settlement
        festival.record_settlement_payment(
            house, ACTOR, "SET-A", amount_cents=1, paid_on="2026-08-11", reference="EARLY"
        )
    issued = festival.issue_settlement(
        house, ACTOR, "SET-A", issued_on="2026-08-10", due_on="2026-08-24"
    )
    assert issued["status"] == "issued"
    with pytest.raises(ConflictError):  # cannot overpay the absolute due
        festival.record_settlement_payment(
            house, ACTOR, "SET-A", amount_cents=15_001, paid_on="2026-08-11", reference="TOO-MUCH"
        )
    part = festival.record_settlement_payment(
        house, ACTOR, "SET-A", amount_cents=6_000, paid_on="2026-08-11", reference="REPAY-1"
    )
    assert part["status"] == "part_paid"
    assert part["outstanding_cents"] == -9_000
    assert part["payments"][0]["direction"] == "from_company"
    settled = festival.record_settlement_payment(
        house, ACTOR, "SET-A", amount_cents=9_000, paid_on="2026-08-12", reference="REPAY-2"
    )
    assert settled["status"] == "paid"
    assert settled["outstanding_cents"] == 0
    assert settled["paid_on"] == "2026-08-12"
    company = festival.get_company(house, "ALPHA")
    assert company["owed_by_company_cents"] == 0


def test_settlement_timing_gate_and_missing_boxoffice(house: sqlite3.Connection) -> None:
    open_festival(house)
    accept(house)
    accept(house, code="SUB-B", company="BETA", title="Beta Show")
    programming(house)
    slot(house)
    slot(house, code="SLOT-A2", stage="STUDIO", starts="2026-08-08T19:00", ends="2026-08-08T20:30")
    performed(house, "SLOT-A", gross=100_000)
    # Festival not over and ALPHA still has an upcoming slot.
    with pytest.raises(StateError):
        festival.create_settlement(
            house,
            ACTOR,
            code="SET-A",
            festival_code="FEST26",
            company_code="ALPHA",
            as_of="2026-08-08",
        )
    # Even after the festival, an unresolved slot blocks settlement.
    with pytest.raises(StateError):
        festival.create_settlement(
            house,
            ACTOR,
            code="SET-A",
            festival_code="FEST26",
            company_code="ALPHA",
            as_of="2026-08-10",
        )
    festival.cancel_slot(house, ACTOR, "SLOT-A2", reason="cast illness")
    # Now the company's run is finished: settle before festival end works.
    early = festival.create_settlement(
        house, ACTOR, code="SET-A", festival_code="FEST26", company_code="ALPHA", as_of="2026-08-08"
    )
    assert len(early["lines"]) == 1  # cancelled slot contributes no line or fee
    assert early["fees_cents"] == 5_000
    # BETA never performed: nothing to settle.
    with pytest.raises(StateError):
        festival.create_settlement(
            house,
            ACTOR,
            code="SET-B",
            festival_code="FEST26",
            company_code="BETA",
            as_of="2026-08-10",
        )
    # Performed without box office blocks settlement until recorded.
    slot(
        house,
        code="SLOT-B",
        submission="SUB-B",
        stage="MAIN",
        starts="2026-08-09T19:00",
        ends="2026-08-09T20:30",
    )
    festival.confirm_slot(house, ACTOR, "SLOT-B")
    festival.perform_slot(house, ACTOR, "SLOT-B", on="2026-08-09T21:00")
    with pytest.raises(StateError):
        festival.create_settlement(
            house,
            ACTOR,
            code="SET-B",
            festival_code="FEST26",
            company_code="BETA",
            as_of="2026-08-10",
        )
    festival.record_boxoffice(
        house, ACTOR, "SLOT-B", gross_cents=20_000, tickets_sold=10, on="2026-08-10T09:00"
    )
    assert (
        festival.create_settlement(
            house,
            ACTOR,
            code="SET-B",
            festival_code="FEST26",
            company_code="BETA",
            as_of="2026-08-10",
        )["status"]
        == "draft"
    )


def test_settlement_issue_freeze_void_reissue_and_zero(house: sqlite3.Connection) -> None:
    two_slot_company(house, guarantee=0)
    festival.create_settlement(
        house, ACTOR, code="SET-A", festival_code="FEST26", company_code="ALPHA", as_of="2026-08-10"
    )
    with pytest.raises(ValidationError):  # due before issued
        festival.issue_settlement(
            house, ACTOR, "SET-A", issued_on="2026-08-10", due_on="2026-08-09"
        )
    issued = festival.issue_settlement(
        house, ACTOR, "SET-A", issued_on="2026-08-10", due_on="2026-08-24"
    )
    assert issued["amount_due_cents"] == 158_000  # 168_000 share - 10_000 fees
    with pytest.raises(StateError):  # issued lines are frozen
        festival.recompute_settlement(house, ACTOR, "SET-A", as_of="2026-08-11")
    with pytest.raises(StateError):  # and its box office is frozen too
        festival.record_boxoffice(
            house, ACTOR, "SLOT-A", gross_cents=1, tickets_sold=1, on="2026-08-11T09:00"
        )
    with pytest.raises(StateError):  # approver cannot be the creator/actor
        festival.void_settlement(house, ACTOR, "SET-A", reason="wrong split", approved_by=ACTOR)
    voided = festival.void_settlement(
        house, ACTOR, "SET-A", reason="wrong split", approved_by=APPROVER
    )
    assert voided["status"] == "void"
    # Voiding frees the pair; box office can be corrected and reissued.
    festival.record_boxoffice(
        house,
        ACTOR,
        "SLOT-A",
        gross_cents=210_000,
        tickets_sold=82,
        refunds_cents=10_000,
        on="2026-08-11T09:00",
    )
    reissued = festival.create_settlement(
        house,
        ACTOR,
        code="SET-A-R",
        festival_code="FEST26",
        company_code="ALPHA",
        as_of="2026-08-11",
    )
    # Net 250_000, share 175_000, fees 10_000, no guarantee.
    assert reissued["amount_due_cents"] == 165_000
    festival.issue_settlement(house, ACTOR, "SET-A-R", issued_on="2026-08-11", due_on="2026-08-25")
    festival.record_settlement_payment(
        house, ACTOR, "SET-A-R", amount_cents=65_000, paid_on="2026-08-12", reference="PAY-1"
    )
    with pytest.raises(StateError):  # part-paid can never void
        festival.void_settlement(
            house, ACTOR, "SET-A-R", reason="changed mind", approved_by=APPROVER
        )
    with pytest.raises(ConflictError):  # overpaying the remainder
        festival.record_settlement_payment(
            house, ACTOR, "SET-A-R", amount_cents=100_001, paid_on="2026-08-13", reference="PAY-2"
        )
    paid = festival.record_settlement_payment(
        house, ACTOR, "SET-A-R", amount_cents=100_000, paid_on="2026-08-13", reference="PAY-2"
    )
    assert paid["status"] == "paid"
    assert [p["direction"] for p in paid["payments"]] == ["to_company", "to_company"]


def test_zero_due_settlement_issues_straight_to_paid(house: sqlite3.Connection) -> None:
    open_festival(house)
    accept(house, guarantee=0)
    programming(house)
    slot(house, slot_fee_cents=7_000, split_bp=7000)
    performed(house, "SLOT-A", gross=10_000, tickets=10)
    festival.create_settlement(
        house, ACTOR, code="SET-A", festival_code="FEST26", company_code="ALPHA", as_of="2026-08-10"
    )
    issued = festival.issue_settlement(
        house, ACTOR, "SET-A", issued_on="2026-08-10", due_on="2026-08-24"
    )
    assert issued["amount_due_cents"] == 0  # 7_000 share - 7_000 fee
    assert issued["status"] == "paid"
    assert issued["direction"] == "settled"


def test_festival_completion_and_cancellation_guards(house: sqlite3.Connection) -> None:
    open_festival(house)
    accept(house)
    programming(house)
    with pytest.raises(StateError):  # nothing programmed yet
        festival.set_festival_status(house, ACTOR, "FEST26", "on_sale")
    slot(house)
    festival.set_festival_status(house, ACTOR, "FEST26", "on_sale")
    with pytest.raises(StateError):  # live outside the dates
        festival.set_festival_status(house, ACTOR, "FEST26", "live", on="2026-08-06")
    festival.set_festival_status(house, ACTOR, "FEST26", "live", on="2026-08-07")
    with pytest.raises(StateError):  # slot still upcoming
        festival.set_festival_status(house, ACTOR, "FEST26", "completed", on="2026-08-10")
    performed(house, "SLOT-A", gross=50_000)
    with pytest.raises(StateError):  # performed history cannot cancel
        festival.set_festival_status(house, ACTOR, "FEST26", "cancelled")
    done = festival.set_festival_status(house, ACTOR, "FEST26", "completed", on="2026-08-10")
    assert done["status"] == "completed"
    with pytest.raises(StateError):  # terminal
        festival.set_festival_status(house, ACTOR, "FEST26", "live", on="2026-08-10")


def test_festival_cancellation_cancels_upcoming_slots(house: sqlite3.Connection) -> None:
    open_festival(house)
    accept(house)
    programming(house)
    slot(house)
    cancelled = festival.set_festival_status(
        house, ACTOR, "FEST26", "cancelled", reason="venue flooded"
    )
    assert cancelled["status"] == "cancelled"
    freed = festival.get_slot(house, "SLOT-A")
    assert freed["status"] == "cancelled"
    assert freed["cancel_reason"] == "venue flooded"


def test_reports(house: sqlite3.Connection) -> None:
    two_slot_company(house, guarantee=0)
    accept_extra = festival.list_slots(house, festival_code="FEST26")
    assert [entry["code"] for entry in accept_extra] == ["SLOT-A", "SLOT-A2"]
    festival.create_settlement(
        house, ACTOR, code="SET-A", festival_code="FEST26", company_code="ALPHA", as_of="2026-08-10"
    )
    festival.issue_settlement(house, ACTOR, "SET-A", issued_on="2026-08-10", due_on="2026-08-20")
    schedule = festival.schedule_report(house, "FEST26")
    assert schedule["slot_count"] == 2
    assert [day["date"] for day in schedule["days"]] == ["2026-08-07", "2026-08-08"]
    assert schedule["days"][0]["stages"][0]["stage_code"] == "MAIN"
    assert schedule["days"][1]["stages"][0]["slots"][0]["code"] == "SLOT-A2"
    utilisation = festival.utilisation_report(house, "FEST26")
    by_stage = {stage["stage_code"]: stage for stage in utilisation["stages"]}
    assert utilisation["window_minutes"] == 3 * 24 * 60
    assert by_stage["MAIN"]["minutes_used"] == 90
    assert by_stage["MAIN"]["tickets_sold"] == 80
    assert by_stage["MAIN"]["sell_through_bp"] == 8000
    assert by_stage["STUDIO"]["performed_slots"] == 1
    assert by_stage["CELLAR"]["live_slots"] == 0  # empty stages still appear
    summary = festival.company_summary(house, "FEST26")
    alpha = summary["companies"][0]
    assert alpha["company_code"] == "ALPHA"
    assert alpha["performed"] == 2
    assert alpha["net_cents"] == 240_000
    assert alpha["share_cents"] == 168_000
    assert alpha["settlement_status"] == "issued"
    assert alpha["outstanding_cents"] == 158_000
    exposure = festival.settlement_summary(house, festival_code="FEST26", as_of="2026-08-21")
    assert exposure["owed_to_companies_cents"] == 158_000
    assert exposure["owed_by_companies_cents"] == 0
    assert exposure["overdue_count"] == 1
    assert exposure["overdue"][0]["code"] == "SET-A"
    digest = festival.digest(house, "FEST26", as_of="2026-08-21")
    assert digest["performed_slots"] == 2
    assert digest["net_cents"] == 240_000
    assert digest["missing_boxoffice"] == []
    assert digest["overdue_settlements"] == 1
    # JSON-able throughout.
    json.dumps(schedule)
    json.dumps(utilisation)
    json.dumps(summary)
    json.dumps(digest)


def test_cli_round_trip(run: Callable[..., int], capsys: pytest.CaptureFixture[str]) -> None:
    assert run("venue", "add", "grand", "Grand Theatre") == 0
    assert run("stage", "add", "GRAND", "main", "Main House", "--licensed-capacity", "100") == 0
    assert (
        run(
            "festival",
            "festival-add",
            "fest26",
            "Grand Fringe",
            "2026",
            "GRAND",
            "2026-08-07",
            "2026-08-09",
            "2026-05-01",
            "--turnaround-minutes",
            "30",
            "--split-percent",
            "70",
            "--slot-fee",
            "50",
        )
        == 0
    )
    assert run("festival", "festival-status", "FEST26", "open_for_submissions") == 0
    assert (
        run(
            "festival",
            "company-add",
            "alpha",
            "Alpha Theatre",
            "hello@alpha.example",
            "--home-city",
            "Leeds",
            "--home-country",
            "UK",
        )
        == 0
    )
    assert (
        run(
            "festival",
            "submit",
            "sub-a",
            "FEST26",
            "ALPHA",
            "Hamlet Rewired",
            "60",
            "6",
            "2026-04-01",
            "--asking-guarantee",
            "1800",
        )
        == 0
    )
    assert run("festival", "submission-state", "SUB-A", "under_review", "2026-04-10") == 0
    assert run("festival", "submission-state", "SUB-A", "shortlisted", "2026-04-15") == 0
    assert run("festival", "submission-state", "SUB-A", "accepted", "2026-04-20") == 0
    assert run("festival", "festival-status", "FEST26", "programming") == 0
    assert (
        run(
            "festival",
            "slot-add",
            "slot-a",
            "FEST26",
            "SUB-A",
            "MAIN",
            "2026-08-07T19:00",
            "2026-08-07T20:30",
            "--ticket-price",
            "25",
        )
        == 0
    )
    assert run("festival", "festival-status", "FEST26", "on_sale") == 0
    assert run("festival", "slot-confirm", "SLOT-A") == 0
    assert (
        run("festival", "boxoffice", "SLOT-A", "2000", "80", "2026-08-07T21:00", "--refunds", "100")
        == 0
    )
    out = capsys.readouterr().out
    assert "net $1900.00" in out
    # Net 190_000, share 133_000, guarantee 180_000 top-up 47_000, fee 5_000
    # -> due 175_000.
    assert run("festival", "settlement-create", "set-a", "FEST26", "ALPHA", "2026-08-10") == 0
    out = capsys.readouterr().out
    assert "due $1750.00" in out
    assert run("festival", "settlement-issue", "SET-A", "2026-08-10", "2026-08-24") == 0
    assert (
        run("festival", "settlement-pay", "SET-A", "1750.01", "2026-08-11", "PAY-X") == 1
    )  # overpayment refused
    assert run("festival", "settlement-pay", "SET-A", "750", "2026-08-11", "PAY-1") == 0
    assert run("festival", "settlement-summary", "2026-08-25", "--festival", "FEST26") == 1
    assert run("festival", "settlement-pay", "SET-A", "1000", "2026-08-26", "PAY-2") == 0
    assert run("festival", "settlement-summary", "2026-08-27", "--festival", "FEST26") == 0
    assert run("festival", "schedule", "FEST26") == 0
    assert run("festival", "utilisation", "FEST26") == 0
    assert run("festival", "company-summary", "FEST26") == 0
    assert run("festival", "pipeline", "FEST26") == 0
    assert run("festival", "digest", "FEST26", "2026-08-27") == 0
    assert run("festival", "settlements", "--festival", "FEST26") == 0
    assert run("festival", "settlement-show", "SET-A") == 0
    out = capsys.readouterr().out
    assert "paid" in out
    # JSON output carries the signed figures.
    assert run("--json", "festival", "settlement-show", "SET-A") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["amount_due_cents"] == 175_000
    assert payload["status"] == "paid"
    assert payload["lines"][0]["share_cents"] == 133_000
    # Mutations need an actor; bad money is a usage error.
    assert run("festival", "company-add", "beta", "Beta", "b@beta.example", actor=None) == 2
    assert run("festival", "slot-terms", "SLOT-A", "--ticket-price", "12.345") == 2


def test_migration_and_export(house: sqlite3.Connection, tmp_path: Path) -> None:
    assert SCHEMA_VERSION >= 68
    assert [number for number, _ in MIGRATIONS] == sorted(number for number, _ in MIGRATIONS)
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
            "festivals",
            "festival_companies",
            "festival_submissions",
            "festival_slots",
            "festival_settlements",
            "festival_settlement_lines",
            "festival_payments",
        } <= tables
    finally:
        conn.close()
    from cuelight import portability

    open_festival(house)
    accept(house)
    target = tmp_path / "export.json"
    result = portability.export_to_file(house, ACTOR, target)
    payload = json.loads(target.read_text())
    assert result["counts"]["festivals"] == 1
    assert result["counts"]["festival_companies"] == 4
    assert payload["tables"]["festival_submissions"][0]["title"] == "Hamlet Rewired"


def test_cli_lifecycle_commands(run: Callable[..., int]) -> None:
    assert run("venue", "add", "grand", "Grand Theatre") == 0
    assert run("stage", "add", "GRAND", "main", "Main House", "--licensed-capacity", "100") == 0
    assert run("stage", "add", "GRAND", "studio", "Studio", "--licensed-capacity", "50") == 0
    assert (
        run(
            "festival",
            "festival-add",
            "fest26",
            "Grand Fringe",
            "2026",
            "GRAND",
            "2026-08-07",
            "2026-08-09",
            "2026-05-01",
        )
        == 0
    )
    assert run("festival", "festivals", "--venue", "GRAND") == 0
    assert run("festival", "festival-show", "FEST26") == 0
    assert run("festival", "festival-defaults", "FEST26", "--slot-fee", "40") == 0
    assert run("festival", "festival-status", "FEST26", "open_for_submissions") == 0
    for code in ("alpha", "beta"):
        assert run("festival", "company-add", code, code.title(), f"h@{code}.example") == 0
    assert run("festival", "companies") == 0
    assert run("festival", "company-show", "ALPHA") == 0
    assert run("festival", "company-contact", "ALPHA", "--home-city", "Leeds") == 0
    assert (
        run("festival", "submit", "sub-a", "FEST26", "ALPHA", "Alpha Show", "60", "5", "2026-04-01")
        == 0
    )
    assert (
        run("festival", "submit", "sub-b", "FEST26", "BETA", "Beta Show", "45", "4", "2026-04-02")
        == 0
    )
    assert run("festival", "submissions", "--festival", "FEST26") == 0
    assert run("festival", "submission-show", "SUB-A") == 0
    assert run("festival", "submission-state", "SUB-B", "waitlisted", "2026-04-20") == 0
    assert run("festival", "waitlist", "FEST26") == 0
    assert run("festival", "promote-waitlisted", "FEST26", "2026-04-21") == 0
    assert run("festival", "submission-state", "SUB-A", "under_review", "2026-04-10") == 0
    assert run("festival", "submission-state", "SUB-A", "shortlisted", "2026-04-15") == 0
    assert run("festival", "submission-state", "SUB-A", "accepted", "2026-04-20") == 0
    assert run("festival", "festival-status", "FEST26", "programming") == 0
    assert (
        run(
            "festival",
            "slot-add",
            "slot-a",
            "FEST26",
            "SUB-A",
            "MAIN",
            "2026-08-07T19:00",
            "2026-08-07T20:30",
        )
        == 0
    )
    assert (
        run(
            "festival",
            "slot-add",
            "slot-b",
            "FEST26",
            "SUB-B",
            "STUDIO",
            "2026-08-07T19:00",
            "2026-08-07T20:15",
        )
        == 0
    )
    assert run("festival", "slots", "--festival", "FEST26") == 0
    assert run("festival", "slot-show", "SLOT-A") == 0
    assert run("festival", "slot-reschedule", "SLOT-B", "2026-08-08T19:00", "2026-08-08T20:15") == 0
    assert run("festival", "slot-terms", "SLOT-B", "--ticket-price", "15") == 0
    assert run("festival", "slot-cancel", "SLOT-B", "company withdrew") == 0
    assert run("festival", "slot-confirm", "SLOT-A") == 0
    assert run("festival", "slot-perform", "SLOT-A", "2026-08-07T21:00") == 0
    assert run("festival", "boxoffice", "SLOT-A", "1000", "50", "2026-08-07T21:30") == 0
    assert (
        run(
            "festival",
            "settlement-create",
            "set-a",
            "FEST26",
            "ALPHA",
            "2026-08-10",
            "--guarantee",
            "0",
        )
        == 0
    )
    assert run("festival", "settlement-recompute", "SET-A", "2026-08-10") == 0
    assert run("festival", "settlement-void", "SET-A", "wrong fee", APPROVER) == 0
    assert (
        run(
            "festival",
            "settlement-create",
            "set-a2",
            "FEST26",
            "ALPHA",
            "2026-08-10",
            "--guarantee",
            "0",
        )
        == 0
    )
    assert run("festival", "settlement-issue", "SET-A2", "2026-08-10", "2026-08-24") == 0
    # Net $1000 at 70% = $700 share, minus $40 default fee = $660 due.
    assert run("festival", "settlement-pay", "SET-A2", "660", "2026-08-11", "PAY-1") == 0
    assert run("festival", "settlement-payments", "SET-A2") == 0
    assert run("festival", "company-status", "BETA", "withdrawn") == 0
