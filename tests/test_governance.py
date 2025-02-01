"""Governance: trustees, quorum, conflicts, filings, risks."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable
from pathlib import Path

import pytest

from cuelight import governance
from cuelight.db import MIGRATIONS, SCHEMA_VERSION, connect, current_version
from cuelight.errors import ConflictError, NotFoundError, StateError, ValidationError
from tests.conftest import ACTOR

BOARD = ("CHAIR", "TREASURER", "SECRETARY", "T4", "T5", "T6")


@pytest.fixture
def house(conn: sqlite3.Connection) -> sqlite3.Connection:
    specs = [
        ("chair", "Ada Chair", "chair", True, "2027-03-31", 2, 3),
        ("treasurer", "Tom Treasurer", "treasurer", True, "2027-03-31", 1, 3),
        ("secretary", "Sue Secretary", "secretary", True, "2026-06-30", 3, 3),
        ("t4", "Tess Four", "trustee", True, "2027-03-31", 1, 3),
        ("t5", "Theo Five", "trustee", False, "2027-03-31", 1, 3),
        ("t6", "Tara Six", "trustee", True, "2028-03-31", 1, 2),
    ]
    for code, name, role, independent, ends, served, maximum in specs:
        governance.appoint_trustee(
            conn,
            ACTOR,
            code=code,
            name=name,
            email=f"{code}@example.com",
            appointed_on="2024-04-01",
            term_ends_on=ends,
            role=role,
            independent=independent,
            terms_served=served,
            max_terms=maximum,
        )
    return conn


def board_meeting(conn: sqlite3.Connection, present: tuple[str, ...] = BOARD) -> dict:
    governance.schedule_meeting(
        conn,
        ACTOR,
        code="board-mar",
        title="March board",
        scheduled_at="2026-03-10T18:00",
    )
    for code in present:
        governance.record_attendance(conn, ACTOR, "BOARD-MAR", code, "present")
    return governance.hold_meeting(conn, ACTOR, "BOARD-MAR", on="2026-03-10")


def decision(
    conn: sqlite3.Connection,
    code: str = "item-1",
    *,
    proposer: str = "CHAIR",
    seconder: str = "T4",
    **overrides: object,
) -> dict:
    values: dict[str, object] = {
        "code": code,
        "meeting_code": "BOARD-MAR",
        "title": "Approve the season budget",
        "proposer_code": proposer,
        "seconder_code": seconder,
    }
    values.update(overrides)
    return governance.add_agenda_item(conn, ACTOR, **values)  # type: ignore[arg-type]


# ---------------------------------------------------------------- trustees


def test_appoint_validation(house: sqlite3.Connection) -> None:
    with pytest.raises(ConflictError, match="already exists"):
        governance.appoint_trustee(
            house,
            ACTOR,
            code="chair",
            name="Copy",
            email="copy@example.com",
            appointed_on="2026-01-01",
            term_ends_on="2029-01-01",
        )
    with pytest.raises(ConflictError, match="already holds a serving seat"):
        governance.appoint_trustee(
            house,
            ACTOR,
            code="new",
            name="Copy",
            email="CHAIR@example.com",
            appointed_on="2026-01-01",
            term_ends_on="2029-01-01",
        )
    with pytest.raises(ConflictError, match="already serves as chair"):
        governance.appoint_trustee(
            house,
            ACTOR,
            code="new",
            name="New Chair",
            email="new@example.com",
            appointed_on="2026-01-01",
            term_ends_on="2029-01-01",
            role="chair",
        )
    with pytest.raises(ValidationError, match="may not exceed 5 years"):
        governance.appoint_trustee(
            house,
            ACTOR,
            code="new",
            name="Long",
            email="new@example.com",
            appointed_on="2026-01-01",
            term_ends_on="2031-01-02",
        )
    with pytest.raises(ValidationError, match="must fall after"):
        governance.appoint_trustee(
            house,
            ACTOR,
            code="new",
            name="Backwards",
            email="new@example.com",
            appointed_on="2026-01-01",
            term_ends_on="2026-01-01",
        )
    with pytest.raises(ValidationError, match="reappointment limit"):
        governance.appoint_trustee(
            house,
            ACTOR,
            code="new",
            name="Over",
            email="new@example.com",
            appointed_on="2026-01-01",
            term_ends_on="2029-01-01",
            terms_served=4,
            max_terms=3,
        )
    with pytest.raises(NotFoundError):
        governance.get_trustee(house, "NOPE")
    chair = governance.get_trustee(house, "CHAIR", as_of="2026-03-10")
    assert chair["independent"] is True
    assert chair["terms_remaining"] == 1
    assert chair["rotation_due"] is False
    assert chair["days_of_term_left"] == 386
    assert chair["serving_on_as_of"] is True
    assert len(governance.list_trustees(house, status="serving")) == 6
    assert len(governance.list_trustees(house, role="trustee")) == 3
    with pytest.raises(ValidationError):
        governance.list_trustees(house, status="bogus")


def test_reappoint_role_and_leave(house: sqlite3.Connection) -> None:
    # Secretary has served the maximum: rotation, not reappointment.
    with pytest.raises(StateError, match="retire by rotation"):
        governance.reappoint_trustee(house, ACTOR, "SECRETARY", new_term_ends_on="2029-06-30")
    chair = governance.reappoint_trustee(house, ACTOR, "CHAIR", new_term_ends_on="2030-03-31")
    assert chair["terms_served"] == 3
    assert chair["term_ends_on"] == "2030-03-31"
    assert chair["rotation_due"] is True
    with pytest.raises(ValidationError, match="must fall after"):
        governance.reappoint_trustee(house, ACTOR, "T4", new_term_ends_on="2027-03-31")
    with pytest.raises(ConflictError, match="already serves as treasurer"):
        governance.set_trustee_role(house, ACTOR, "T4", "treasurer")
    with pytest.raises(StateError, match="already serves as chair"):
        governance.set_trustee_role(house, ACTOR, "CHAIR", "chair")
    vice = governance.set_trustee_role(house, ACTOR, "T4", "vice_chair")
    assert vice["role"] == "vice_chair"
    # A trustee owning a live risk cannot leave until it is handed over.
    governance.create_risk(
        house,
        ACTOR,
        code="risk-1",
        title="Box office outage",
        owner_code="T5",
        likelihood=3,
        impact=4,
        review_due_on="2026-04-01",
    )
    with pytest.raises(StateError, match="owns 1 live risk"):
        governance.leave_trustee(
            house, ACTOR, "T5", "resigned", on="2026-03-01", reason="Moved away"
        )
    governance.hand_over_risk(house, ACTOR, "RISK-1", owner_code="T6")
    left = governance.leave_trustee(
        house, ACTOR, "T5", "resigned", on="2026-03-01", reason="Moved away"
    )
    assert left["status"] == "resigned"
    assert left["left_on"] == "2026-03-01"
    with pytest.raises(StateError, match="already resigned"):
        governance.leave_trustee(house, ACTOR, "T5", "retired", on="2026-03-02", reason="Again")
    with pytest.raises(StateError, match="only a serving"):
        governance.reappoint_trustee(house, ACTOR, "T5", new_term_ends_on="2030-03-31")
    # The freed email and seat can be filled again.
    replacement = governance.appoint_trustee(
        house,
        ACTOR,
        code="t7",
        name="New Five",
        email="t5@example.com",
        appointed_on="2026-03-15",
        term_ends_on="2029-03-14",
    )
    assert replacement["status"] == "serving"


# -------------------------------------------------------------- committees


def test_committee_membership_and_quorum(house: sqlite3.Connection) -> None:
    committee = governance.create_committee(
        house,
        ACTOR,
        code="finance",
        name="Finance committee",
        kind="finance",
        quorum_bp=6700,
        quorum_minimum=3,
    )
    assert committee["members"] == 0
    governance.add_committee_member(
        house, ACTOR, "FINANCE", "TREASURER", joined_on="2025-01-01", member_role="chair"
    )
    for code in ("CHAIR", "T4", "T6"):
        governance.add_committee_member(house, ACTOR, "FINANCE", code, joined_on="2025-01-01")
    committee = governance.get_committee(house, "FINANCE")
    assert committee["members"] == 4
    assert committee["chair_code"] == "TREASURER"
    # Two-thirds of four rounds up to three; the floor is also three.
    assert committee["quorum_now"] == 3
    with pytest.raises(ConflictError, match="already sits"):
        governance.add_committee_member(house, ACTOR, "FINANCE", "T4", joined_on="2025-02-01")
    with pytest.raises(ConflictError, match="already chairs"):
        governance.add_committee_member(
            house, ACTOR, "FINANCE", "T5", joined_on="2025-02-01", member_role="chair"
        )
    with pytest.raises(ConflictError, match="already exists"):
        governance.create_committee(house, ACTOR, code="finance", name="Again")
    governance.remove_committee_member(house, ACTOR, "FINANCE", "T6", on="2026-01-01")
    assert governance.get_committee(house, "FINANCE")["members"] == 3
    with pytest.raises(NotFoundError, match="does not sit"):
        governance.remove_committee_member(house, ACTOR, "FINANCE", "T6", on="2026-01-02")
    # A committee meeting is quorate from its own membership, not the board.
    governance.schedule_meeting(
        house,
        ACTOR,
        code="fin-mar",
        title="Finance March",
        scheduled_at="2026-03-12T10:00",
        committee_code="FINANCE",
    )
    meeting = governance.get_meeting(house, "FIN-MAR")
    assert meeting["serving_count"] == 3
    assert meeting["quorum_required"] == 3
    with pytest.raises(ConflictError, match="not entitled"):
        governance.record_attendance(house, ACTOR, "FIN-MAR", "SECRETARY", "present")
    for code in ("TREASURER", "CHAIR"):
        governance.record_attendance(house, ACTOR, "FIN-MAR", code, "present")
    governance.record_attendance(house, ACTOR, "FIN-MAR", "T4", "apologies")
    held = governance.hold_meeting(house, ACTOR, "FIN-MAR", on="2026-03-12")
    assert held["quorate"] is False
    # Dissolving cancels scheduled meetings and ends memberships.
    governance.schedule_meeting(
        house,
        ACTOR,
        code="fin-apr",
        title="Finance April",
        scheduled_at="2026-04-12T10:00",
        committee_code="FINANCE",
    )
    dissolved = governance.dissolve_committee(
        house, ACTOR, "FINANCE", on="2026-03-20", reason="Merged into board"
    )
    assert dissolved["status"] == "dissolved"
    assert dissolved["members"] == 0
    assert governance.get_meeting(house, "FIN-APR")["status"] == "cancelled"
    with pytest.raises(StateError, match="dissolved"):
        governance.schedule_meeting(
            house,
            ACTOR,
            code="fin-may",
            title="Finance May",
            scheduled_at="2026-05-12T10:00",
            committee_code="FINANCE",
        )
    assert len(governance.list_committees(house, status="dissolved")) == 1


def test_quorum_arithmetic() -> None:
    assert governance.quorum_for(6, 5000, 3) == 3
    assert governance.quorum_for(7, 5000, 3) == 4
    assert governance.quorum_for(4, 6700, 2) == 3
    assert governance.quorum_for(2, 5000, 3) == 2
    assert governance.quorum_for(0, 5000, 3) == 3
    assert governance.quorum_for(10, 1000, 2) == 2


# ---------------------------------------------------------------- meetings


def test_board_meeting_decision_passes(house: sqlite3.Connection) -> None:
    meeting = board_meeting(house, present=("CHAIR", "TREASURER", "T4", "T6"))
    assert meeting["serving_count"] == 6
    assert meeting["quorum_required"] == 3
    assert meeting["present"] == 4
    assert meeting["quorate"] is True
    governance.record_attendance(house, ACTOR, "BOARD-MAR", "SECRETARY", "apologies")
    governance.record_attendance(house, ACTOR, "BOARD-MAR", "T5", "absent")
    decision(house)
    decided = governance.decide_agenda_item(
        house,
        ACTOR,
        "ITEM-1",
        votes_for=3,
        votes_against=1,
        abstentions=0,
        on="2026-03-10",
    )
    assert decided["status"] == "passed"
    assert decided["eligible_voters"] == 4
    with pytest.raises(StateError, match="already passed"):
        governance.decide_agenda_item(
            house,
            ACTOR,
            "ITEM-1",
            votes_for=4,
            votes_against=0,
            abstentions=0,
            on="2026-03-10",
        )
    # A tie fails an ordinary resolution.
    decision(house, "item-2", proposer="TREASURER", seconder="T6")
    tied = governance.decide_agenda_item(
        house,
        ACTOR,
        "ITEM-2",
        votes_for=2,
        votes_against=2,
        abstentions=0,
        on="2026-03-10",
    )
    assert tied["status"] == "rejected"
    # Special majority needs two thirds of votes cast: 2-1 passes, 3-2 fails.
    decision(house, "item-3", special_majority=True)
    special = governance.decide_agenda_item(
        house,
        ACTOR,
        "ITEM-3",
        votes_for=2,
        votes_against=1,
        abstentions=1,
        on="2026-03-10",
    )
    assert special["status"] == "passed"
    decision(house, "item-4", special_majority=True)
    failed = governance.decide_agenda_item(
        house,
        ACTOR,
        "ITEM-4",
        votes_for=2,
        votes_against=2,
        abstentions=0,
        on="2026-03-10",
    )
    assert failed["status"] == "rejected"
    minutes = governance.approve_minutes(house, ACTOR, "BOARD-MAR", on="2026-04-01")
    assert minutes["minutes_approved_on"] == "2026-04-01"
    with pytest.raises(StateError, match="frozen"):
        governance.record_attendance(house, ACTOR, "BOARD-MAR", "T5", "present")


def test_decision_guards(house: sqlite3.Connection) -> None:
    # Only two present: below the quorum of three.
    board_meeting(house, present=("CHAIR", "T4"))
    decision(house)
    with pytest.raises(StateError, match="not quorate"):
        governance.decide_agenda_item(
            house,
            ACTOR,
            "ITEM-1",
            votes_for=2,
            votes_against=0,
            abstentions=0,
            on="2026-03-10",
        )
    with pytest.raises(StateError, match="still proposed"):
        governance.approve_minutes(house, ACTOR, "BOARD-MAR", on="2026-03-20")
    settled = governance.settle_agenda_item(
        house, ACTOR, "ITEM-1", "deferred", on="2026-03-10", note="Inquorate"
    )
    assert settled["status"] == "deferred"


def test_decision_ballot_and_presence_guards(house: sqlite3.Connection) -> None:
    board_meeting(house, present=("CHAIR", "TREASURER", "T4"))
    decision(house)
    with pytest.raises(ConflictError, match="ballots exceed"):
        governance.decide_agenda_item(
            house,
            ACTOR,
            "ITEM-1",
            votes_for=3,
            votes_against=1,
            abstentions=0,
            on="2026-03-10",
        )
    with pytest.raises(ValidationError, match="at least one vote"):
        governance.decide_agenda_item(
            house,
            ACTOR,
            "ITEM-1",
            votes_for=0,
            votes_against=0,
            abstentions=3,
            on="2026-03-10",
        )
    # Seconder absent: the motion cannot be moved.
    decision(house, "item-2", proposer="CHAIR", seconder="T6")
    with pytest.raises(ConflictError, match="seconder was not present"):
        governance.decide_agenda_item(
            house,
            ACTOR,
            "ITEM-2",
            votes_for=3,
            votes_against=0,
            abstentions=0,
            on="2026-03-10",
        )
    with pytest.raises(ValidationError, match="different trustees"):
        decision(house, "item-3", proposer="CHAIR", seconder="CHAIR")
    with pytest.raises(ValidationError, match="proposer and a seconder"):
        governance.add_agenda_item(
            house,
            ACTOR,
            code="item-4",
            meeting_code="BOARD-MAR",
            title="Unseconded",
            proposer_code="CHAIR",
        )


def test_conflicts_block_voting(house: sqlite3.Connection) -> None:
    board_meeting(house, present=("CHAIR", "TREASURER", "T4", "T6"))
    # A standing declaration against the counterparty conflicts T6.
    governance.declare_interest(
        house,
        ACTOR,
        code="int-1",
        trustee_code="T6",
        organisation="Acme Staging Ltd",
        nature="Shareholder",
        declared_on="2025-06-01",
    )
    item = decision(house, counterparty="acme staging ltd")
    assert item["conflicted_codes"] == ["T6"]
    decided = governance.decide_agenda_item(
        house,
        ACTOR,
        "ITEM-1",
        votes_for=2,
        votes_against=1,
        abstentions=0,
        on="2026-03-10",
    )
    assert decided["eligible_voters"] == 3
    assert decided["status"] == "passed"
    # A conflicted proposer cannot move the item at all.
    governance.declare_interest(
        house,
        ACTOR,
        code="int-2",
        trustee_code="CHAIR",
        organisation="Acme Staging Ltd",
        nature="Director",
        declared_on="2025-06-01",
    )
    decision(house, "item-2", counterparty="Acme Staging Ltd")
    with pytest.raises(ConflictError, match="proposer is conflicted"):
        governance.decide_agenda_item(
            house,
            ACTOR,
            "ITEM-2",
            votes_for=2,
            votes_against=0,
            abstentions=0,
            on="2026-03-10",
        )
    # Withdrawing the declaration unblocks the vote; the remaining
    # conflict (T6) still shrinks the eligible pool to quorum.
    governance.withdraw_interest(
        house, ACTOR, "INT-2", on="2026-03-10", reason="Resigned directorship"
    )
    decided = governance.decide_agenda_item(
        house,
        ACTOR,
        "ITEM-2",
        votes_for=3,
        votes_against=0,
        abstentions=0,
        on="2026-03-10",
    )
    assert decided["status"] == "passed"
    assert decided["eligible_voters"] == 3
    # An expired declaration does not conflict.
    governance.declare_interest(
        house,
        ACTOR,
        code="int-3",
        trustee_code="TREASURER",
        organisation="Old Supplier",
        nature="Former employee",
        declared_on="2024-01-01",
        valid_until_on="2025-12-31",
    )
    item = decision(
        house, "item-3", proposer="TREASURER", seconder="T4", counterparty="Old Supplier"
    )
    assert item["conflicted_codes"] == []
    # An item-specific declaration conflicts regardless of counterparty.
    governance.declare_interest(
        house,
        ACTOR,
        code="int-4",
        trustee_code="T4",
        organisation="Family trust",
        nature="Beneficiary",
        declared_on="2026-03-01",
        agenda_item_code="ITEM-3",
    )
    assert governance.get_agenda_item(house, "ITEM-3")["conflicted_codes"] == ["T4"]
    with pytest.raises(ConflictError, match="seconder is conflicted"):
        governance.decide_agenda_item(
            house,
            ACTOR,
            "ITEM-3",
            votes_for=2,
            votes_against=0,
            abstentions=0,
            on="2026-03-10",
        )
    assert len(governance.list_interests(house, status="active")) == 3
    with pytest.raises(StateError, match="already withdrawn"):
        governance.withdraw_interest(house, ACTOR, "INT-2", on="2026-03-11", reason="x")


def test_conflicts_can_break_quorum(house: sqlite3.Connection) -> None:
    board_meeting(house, present=("CHAIR", "TREASURER", "T4"))
    governance.declare_interest(
        house,
        ACTOR,
        code="int-1",
        trustee_code="TREASURER",
        organisation="Acme",
        nature="Shareholder",
        declared_on="2025-01-01",
    )
    decision(house, counterparty="Acme")
    # Three present meet quorum, but only two may vote on this item.
    with pytest.raises(StateError, match="unconflicted"):
        governance.decide_agenda_item(
            house,
            ACTOR,
            "ITEM-1",
            votes_for=2,
            votes_against=0,
            abstentions=0,
            on="2026-03-10",
        )


def test_meeting_lifecycle_guards(house: sqlite3.Connection) -> None:
    governance.schedule_meeting(
        house, ACTOR, code="m1", title="April board", scheduled_at="2026-04-10T18:00"
    )
    with pytest.raises(ConflictError, match="already exists"):
        governance.schedule_meeting(
            house, ACTOR, code="m1", title="Again", scheduled_at="2026-04-11T18:00"
        )
    governance.add_agenda_item(
        house,
        ACTOR,
        code="note-1",
        meeting_code="M1",
        title="Artistic director report",
        kind="information",
    )
    with pytest.raises(StateError, match="only a decision"):
        governance.decide_agenda_item(
            house,
            ACTOR,
            "NOTE-1",
            votes_for=1,
            votes_against=0,
            abstentions=0,
            on="2026-04-10",
        )
    noted = governance.settle_agenda_item(house, ACTOR, "NOTE-1", "noted", on="2026-04-10")
    assert noted["status"] == "noted"
    governance.add_agenda_item(
        house,
        ACTOR,
        code="item-x",
        meeting_code="M1",
        title="Later",
        proposer_code="CHAIR",
        seconder_code="T4",
    )
    cancelled = governance.cancel_meeting(house, ACTOR, "M1", reason="Venue dark")
    assert cancelled["status"] == "cancelled"
    assert governance.get_agenda_item(house, "ITEM-X")["status"] == "withdrawn"
    with pytest.raises(StateError, match="cancelled"):
        governance.record_attendance(house, ACTOR, "M1", "CHAIR", "present")
    with pytest.raises(StateError, match="only a scheduled"):
        governance.cancel_meeting(house, ACTOR, "M1", reason="Again")
    assert len(governance.list_meetings(house, status="cancelled")) == 1
    assert len(governance.list_agenda_items(house, meeting_code="M1")) == 2


# ----------------------------------------------------------------- filings


def test_filing_deadlines_and_penalties(house: sqlite3.Connection) -> None:
    annual = governance.create_filing(
        house, ACTOR, code="ar25", kind="annual_return", period_ends_on="2025-03-31"
    )
    assert annual["due_on"] == "2026-01-31"
    accounts = governance.create_filing(
        house, ACTOR, code="ac25", kind="annual_accounts", period_ends_on="2025-01-31"
    )
    # Ten calendar months from 31 January clamps to 30 November.
    assert accounts["due_on"] == "2025-11-30"
    tax = governance.create_filing(
        house, ACTOR, code="tax25", kind="tax_return", period_ends_on="2025-03-31"
    )
    assert tax["due_on"] == "2026-03-31"
    notice = governance.create_filing(
        house,
        ACTOR,
        code="tn1",
        kind="trustee_notification",
        period_ends_on="2026-03-01",
    )
    assert notice["due_on"] == "2026-03-31"
    with pytest.raises(ConflictError, match="already covers"):
        governance.create_filing(
            house, ACTOR, code="ar25b", kind="annual_return", period_ends_on="2025-03-31"
        )
    view = governance.get_filing(house, "AR25", as_of="2026-02-15")
    assert view["overdue"] is True
    assert view["days_overdue"] == 15
    assert view["penalty_if_filed_cents"] == 15_000
    # Filed 43 days late: second penalty band.
    filed = governance.file_filing(house, ACTOR, "AR25", filed_on="2026-03-15", reference="CH-123")
    assert filed["late_days"] == 43
    assert filed["penalty_cents"] == 37_500
    with pytest.raises(StateError, match="already filed"):
        governance.file_filing(house, ACTOR, "AR25", filed_on="2026-03-16", reference="x")
    on_time = governance.file_filing(
        house, ACTOR, "TAX25", filed_on="2026-03-31", reference="HMRC-9"
    )
    assert on_time["late_days"] == 0
    assert on_time["penalty_cents"] == 0
    with pytest.raises(ValidationError, match="period end"):
        governance.file_filing(house, ACTOR, "TN1", filed_on="2026-03-01", reference="x")
    assert governance.late_penalty_cents(0) == 0
    assert governance.late_penalty_cents(30) == 15_000
    assert governance.late_penalty_cents(91) == 75_000
    assert governance.late_penalty_cents(500) == 150_000
    assert len(governance.list_filings(house, status="pending")) == 2


# ------------------------------------------------------------------- risks


def test_risk_scoring_review_and_close(house: sqlite3.Connection) -> None:
    risk = governance.create_risk(
        house,
        ACTOR,
        code="risk-fire",
        title="Stage fire",
        owner_code="CHAIR",
        likelihood=2,
        impact=5,
        review_due_on="2026-04-01",
        category="compliance",
        mitigation="Sprinklers serviced",
        residual_likelihood=1,
        residual_impact=5,
    )
    assert risk["score"] == 10
    assert risk["band"] == "medium"
    assert risk["residual_score"] == 5
    assert risk["effective_score"] == 5
    assert risk["status"] == "mitigating"
    with pytest.raises(ValidationError, match="may not exceed"):
        governance.create_risk(
            house,
            ACTOR,
            code="risk-bad",
            title="Bad",
            owner_code="CHAIR",
            likelihood=1,
            impact=2,
            review_due_on="2026-04-01",
            residual_likelihood=3,
            residual_impact=3,
        )
    with pytest.raises(ValidationError, match="together"):
        governance.create_risk(
            house,
            ACTOR,
            code="risk-bad",
            title="Bad",
            owner_code="CHAIR",
            likelihood=1,
            impact=2,
            review_due_on="2026-04-01",
            residual_likelihood=1,
        )
    reviewed = governance.review_risk(
        house,
        ACTOR,
        "RISK-FIRE",
        on="2026-03-15",
        next_review_due_on="2026-09-15",
        likelihood=3,
        residual_likelihood=2,
    )
    assert reviewed["score"] == 15
    assert reviewed["band"] == "high"
    assert reviewed["residual_score"] == 10
    assert reviewed["last_reviewed_on"] == "2026-03-15"
    with pytest.raises(ValidationError, match="after the review date"):
        governance.review_risk(
            house, ACTOR, "RISK-FIRE", on="2026-03-16", next_review_due_on="2026-03-16"
        )
    accepted = governance.close_risk(
        house, ACTOR, "RISK-FIRE", "accepted", on="2026-03-20", reason="Within appetite"
    )
    assert accepted["status"] == "accepted"
    with pytest.raises(StateError, match="only a live risk"):
        governance.review_risk(
            house, ACTOR, "RISK-FIRE", on="2026-03-21", next_review_due_on="2026-09-21"
        )
    governance.create_risk(
        house,
        ACTOR,
        code="risk-cash",
        title="Cashflow gap",
        owner_code="TREASURER",
        likelihood=5,
        impact=4,
        review_due_on="2026-03-01",
        category="financial",
    )
    listed = governance.list_risks(house, as_of="2026-03-10")
    assert listed[0]["code"] == "RISK-CASH"
    assert listed[0]["score"] == 20
    assert listed[0]["band"] == "extreme"
    assert listed[0]["review_overdue"] is True
    assert listed[0]["days_review_overdue"] == 9
    closed = governance.close_risk(
        house, ACTOR, "RISK-CASH", "closed", on="2026-03-12", reason="Facility agreed"
    )
    assert closed["closed_on"] == "2026-03-12"
    assert governance.risk_band(1) == "low"
    assert governance.risk_band(6) == "medium"
    assert governance.risk_band(12) == "high"
    assert governance.risk_band(25) == "extreme"


# ----------------------------------------------------------------- reports


def test_reports_and_digest(house: sqlite3.Connection) -> None:
    board = governance.board_composition(house, as_of="2026-03-10")
    assert board["serving"] == 6
    assert board["independent"] == 5
    assert board["independent_bp"] == 8333
    assert board["quorum_required"] == 3
    assert board["officers_missing"] == ["vice_chair"]
    assert [row["code"] for row in board["terms_expiring"]] == ["SECRETARY"]
    assert board["terms_expiring"][0]["days_left"] == 112
    assert [row["code"] for row in board["rotation_due"]] == ["SECRETARY"]

    board_meeting(house, present=("CHAIR", "TREASURER", "T4", "T6"))
    governance.record_attendance(house, ACTOR, "BOARD-MAR", "SECRETARY", "apologies")
    attendance = governance.attendance_report(house)
    assert attendance["held_meetings"] == 1
    assert attendance["quorate_meetings"] == 1
    assert attendance["quorum_bp"] == 10_000
    by_code = {row["trustee_code"]: row for row in attendance["by_trustee"]}
    assert by_code["CHAIR"]["attendance_bp"] == 10_000
    assert by_code["SECRETARY"]["apologies"] == 1
    assert by_code["SECRETARY"]["attendance_bp"] == 0
    assert by_code["T5"]["unrecorded"] == 1

    governance.create_filing(
        house, ACTOR, code="ar25", kind="annual_return", period_ends_on="2025-03-31"
    )
    governance.create_filing(
        house, ACTOR, code="tax25", kind="tax_return", period_ends_on="2025-03-31"
    )
    filings = governance.filings_report(house, as_of="2026-03-10", due_within_days=30)
    assert filings["overdue_count"] == 1
    assert filings["overdue"][0]["code"] == "AR25"
    assert filings["penalty_exposure_cents"] == 37_500
    assert [row["code"] for row in filings["due_soon"]] == ["TAX25"]

    governance.create_risk(
        house,
        ACTOR,
        code="risk-1",
        title="Cashflow",
        owner_code="TREASURER",
        likelihood=4,
        impact=5,
        review_due_on="2026-03-01",
        category="financial",
    )
    risks = governance.risks_report(house, as_of="2026-03-10")
    assert risks["live_risks"] == 1
    assert risks["by_band"] == {"extreme": 1}
    assert risks["review_overdue_count"] == 1
    assert risks["top_risks"][0]["code"] == "RISK-1"

    digest = governance.digest(house, as_of="2026-03-10")
    assert digest["board"]["serving"] == 6
    assert digest["meetings_by_status"]["held"] == 1
    # Overdue filing + overdue risk review + rotation due.
    assert digest["attention_count"] == 3


# --------------------------------------------------------- migration/export


def test_migration_from_schema_70_and_export(house: sqlite3.Connection, tmp_path: Path) -> None:
    assert SCHEMA_VERSION >= 71
    assert [number for number, _ in MIGRATIONS] == sorted(number for number, _ in MIGRATIONS)
    path = tmp_path / "old.db"
    raw = sqlite3.connect(path, isolation_level=None)
    raw.row_factory = sqlite3.Row
    for number, script in MIGRATIONS:
        if number > 70:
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
        assert current_version(conn) == SCHEMA_VERSION
        tables = {
            row["name"]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            ).fetchall()
        }
        assert {
            "gov_trustees",
            "gov_committees",
            "gov_committee_members",
            "gov_meetings",
            "gov_attendance",
            "gov_agenda_items",
            "gov_interests",
            "gov_filings",
            "gov_risks",
        } <= tables
        assert conn.execute("SELECT code FROM venues").fetchone()["code"] == "GRAND"
    finally:
        conn.close()
    from cuelight import portability

    board_meeting(house)
    target = tmp_path / "export.json"
    result = portability.export_to_file(house, ACTOR, target)
    payload = json.loads(target.read_text())
    assert result["counts"]["gov_trustees"] == 6
    assert result["counts"]["gov_meetings"] == 1
    assert payload["tables"]["gov_trustees"][0]["role"] == "chair"


# --------------------------------------------------------------------- CLI


def test_cli_round_trip(run: Callable[..., int], capsys: pytest.CaptureFixture[str]) -> None:
    people = [
        ("chair", "Ada Chair", "chair"),
        ("treasurer", "Tom Treasurer", "treasurer"),
        ("t4", "Tess Four", "trustee"),
        ("t5", "Theo Five", "trustee"),
    ]
    for code, name, role in people:
        assert (
            run(
                "governance",
                "trustee-add",
                code,
                name,
                f"{code}@example.com",
                "2024-04-01",
                "2027-03-31",
                "--role",
                role,
            )
            == 0
        )
        capsys.readouterr()
    assert run("governance", "board", "2026-03-10") == 0
    assert "4 serving trustee(s)" in capsys.readouterr().out
    assert (
        run(
            "governance",
            "meeting-add",
            "board-mar",
            "March board",
            "2026-03-10T18:00",
        )
        == 0
    )
    assert "quorum 3 of 4" in capsys.readouterr().out
    for code, _name, _role in people:
        assert run("governance", "attendance", "BOARD-MAR", code.upper(), "present") == 0
        capsys.readouterr()
    assert run("governance", "meeting-hold", "BOARD-MAR", "2026-03-10") == 0
    assert "quorate yes" in capsys.readouterr().out
    assert (
        run(
            "governance",
            "agenda-add",
            "item-1",
            "BOARD-MAR",
            "Approve budget",
            "--proposer",
            "CHAIR",
            "--seconder",
            "T4",
        )
        == 0
    )
    capsys.readouterr()
    assert run("governance", "agenda-decide", "ITEM-1", "3", "1", "0", "2026-03-10") == 0
    assert "ITEM-1 passed" in capsys.readouterr().out
    assert run("governance", "minutes-approve", "BOARD-MAR", "2026-04-01") == 0
    capsys.readouterr()
    assert run("governance", "filing-add", "ar25", "annual_return", "2025-03-31") == 0
    assert "due 2022-01-31" in capsys.readouterr().out
    # Overdue filings report is a negative answer (exit 1).
    assert run("governance", "filings-report", "2026-03-10") == 1
    assert "1 overdue" in capsys.readouterr().out
    assert run("governance", "filing-file", "AR25", "2026-03-15", "CH-123") == 0
    assert "penalty $375.00" in capsys.readouterr().out
    assert (
        run(
            "governance",
            "risk-add",
            "risk-1",
            "Cashflow gap",
            "TREASURER",
            "4",
            "5",
            "2026-04-01",
            "--category",
            "financial",
        )
        == 0
    )
    assert "scored 20 (extreme)" in capsys.readouterr().out
    assert run("--json", "governance", "risk-show", "RISK-1") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["score"] == 20
    assert payload["owner_code"] == "TREASURER"
    assert run("governance", "attendance-report") == 0
    assert "1 of 1 held meeting(s) quorate" in capsys.readouterr().out
    assert run("governance", "digest", "2026-03-10") == 0
    assert "4 serving trustee(s)" in capsys.readouterr().out
    # Mutations without an actor are unusable input (exit 2).
    assert (
        run(
            "governance",
            "trustee-add",
            "x",
            "X",
            "x@example.com",
            "2026-01-01",
            "2029-01-01",
            actor=None,
        )
        == 2
    )
    capsys.readouterr()
    assert run("governance", "trustee-show", "NOPE") == 1
    capsys.readouterr()
