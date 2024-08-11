"""Commissioning: milestones, tranches, premiere exclusivity, reports."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable
from pathlib import Path

import pytest

from cuelight import commissioning, people, venues
from cuelight.db import MIGRATIONS, SCHEMA_VERSION, connect, current_version
from cuelight.errors import ConflictError, NotFoundError, StateError, ValidationError
from cuelight.render import money_rows
from cuelight.validation import bounded_cents
from tests.conftest import ACTOR

APPROVER = "Artistic Director"
FEE = 1_200_000  # $12,000


@pytest.fixture
def house(conn: sqlite3.Connection) -> sqlite3.Connection:
    venues.add_venue(conn, ACTOR, code="grand", name="Grand Theatre")
    venues.add_venue(conn, ACTOR, code="riverside", name="Riverside Arts")
    people.add_person(
        conn,
        ACTOR,
        code="ada",
        name="Ada Writer",
        email="ada@example.com",
        disciplines=("writer",),
    )
    commissioning.create_commissioner(
        conn,
        ACTOR,
        code="grand-co",
        name="Grand Theatre Trust",
        contact_email="commission@grand.example",
        kind="venue",
        home_city="Leeds",
        home_country="UK",
    )
    commissioning.create_commissioner(
        conn,
        ACTOR,
        code="river-co",
        name="Riverside Trust",
        contact_email="commission@river.example",
        kind="venue",
    )
    commissioning.create_artist(
        conn,
        ACTOR,
        code="ada-artist",
        name="Ada Writer",
        contact_email="ada@studio.example",
        person_code="ADA",
    )
    commissioning.create_artist(
        conn,
        ACTOR,
        code="beta-co",
        name="Beta Collective",
        contact_email="hello@beta.example",
        kind="collective",
    )
    return conn


def propose(
    conn: sqlite3.Connection,
    code: str = "COM-A",
    *,
    commissioner: str = "GRAND-CO",
    artist: str = "ADA-ARTIST",
    title: str = "The Glass Orchard",
    fee: int = FEE,
    **overrides: object,
) -> dict:
    values: dict[str, object] = {
        "code": code,
        "title": title,
        "commissioner_code": commissioner,
        "artist_code": artist,
        "brief": "A two-act play about an orchard that remembers.",
        "fee_cents": fee,
        "proposed_on": "2026-01-10",
        "premiere_venue_code": "GRAND",
        "exclusivity_starts_on": "2027-03-01",
        "exclusivity_ends_on": "2027-05-31",
    }
    values.update(overrides)
    return commissioning.create_commission(conn, ACTOR, **values)  # type: ignore[arg-type]


def milestones(conn: sqlite3.Connection, code: str = "COM-A") -> None:
    """Three tranches summing exactly to the default fee."""
    commissioning.add_milestone(
        conn,
        ACTOR,
        code=f"{code}-M1",
        commission_code=code,
        seq=1,
        title="Outline",
        due_on="2026-03-01",
        amount_cents=200_000,
        kind="outline",
    )
    commissioning.add_milestone(
        conn,
        ACTOR,
        code=f"{code}-M2",
        commission_code=code,
        seq=2,
        title="First draft",
        due_on="2026-06-01",
        amount_cents=500_000,
    )
    commissioning.add_milestone(
        conn,
        ACTOR,
        code=f"{code}-M3",
        commission_code=code,
        seq=3,
        title="Final draft",
        due_on="2026-10-01",
        amount_cents=500_000,
        kind="final",
    )


def contracted(conn: sqlite3.Connection, code: str = "COM-A") -> dict:
    propose(conn, code)
    milestones(conn, code)
    return commissioning.transition_commission(conn, ACTOR, code, "contracted", on="2026-01-20")


def approve(conn: sqlite3.Connection, code: str, on: str = "2026-03-05") -> dict:
    commissioning.transition_milestone(conn, ACTOR, code, "submitted", on="2026-03-01")
    return commissioning.transition_milestone(conn, APPROVER, code, "approved", on=on)


# ------------------------------------------------------------ shared helpers


def test_shared_money_helpers() -> None:
    assert bounded_cents(0, "fee") == 0
    assert bounded_cents(100_000_000, "fee") == 100_000_000
    with pytest.raises(ValidationError):
        bounded_cents(-1, "fee")
    with pytest.raises(ValidationError):
        bounded_cents(100_000_001, "fee")
    assert money_rows([{"fee_cents": 150, "x": 1}], {"fee_cents": "fee"}) == [
        {"fee_cents": 150, "x": 1, "fee": "$1.50"}
    ]
    assert money_rows([{"fee_cents": None}], {"fee_cents": "fee"})[0]["fee"] == "-"


# ------------------------------------------------------------------- parties


def test_parties_register_and_list(house: sqlite3.Connection) -> None:
    commissioner = commissioning.get_commissioner(house, "grand-co")
    assert commissioner["kind"] == "venue"
    assert commissioner["commissions"] == 0
    artist = commissioning.get_artist(house, "ADA-ARTIST")
    assert artist["person_code"] == "ADA"
    assert [row["code"] for row in commissioning.list_artists(house, kind="collective")] == [
        "BETA-CO"
    ]
    assert len(commissioning.list_commissioners(house, status="active")) == 2
    with pytest.raises(ConflictError, match="already exists"):
        commissioning.create_commissioner(
            house, ACTOR, code="GRAND-CO", name="Again", contact_email="a@b.example"
        )
    with pytest.raises(ConflictError, match="already registered"):
        commissioning.create_artist(
            house,
            ACTOR,
            code="ada-again",
            name="Ada Again",
            contact_email="ada2@example.com",
            person_code="ADA",
        )
    with pytest.raises(NotFoundError):
        commissioning.get_artist(house, "NOPE")
    with pytest.raises(ValidationError):
        commissioning.create_artist(
            house, ACTOR, code="bad", name="Bad", contact_email="not-an-email"
        )
    with pytest.raises(ValidationError, match="actor"):
        commissioning.create_commissioner(
            house, "", code="x-co", name="X", contact_email="x@example.com"
        )


def test_party_status_rules(house: sqlite3.Connection) -> None:
    with pytest.raises(ValidationError, match="reason"):
        commissioning.set_artist_status(house, ACTOR, "BETA-CO", "blocked")
    blocked = commissioning.set_artist_status(
        house, ACTOR, "BETA-CO", "blocked", reason="plagiarism finding"
    )
    assert blocked["status"] == "blocked"
    with pytest.raises(StateError, match="already blocked"):
        commissioning.set_artist_status(house, ACTOR, "BETA-CO", "blocked", reason="again")
    with pytest.raises(StateError, match=r"not active|is blocked"):
        propose(house, "COM-B", artist="BETA-CO", title="Blocked Work")
    commissioning.set_artist_status(house, ACTOR, "BETA-CO", "active")
    contracted(house)
    with pytest.raises(StateError, match="live commission"):
        commissioning.set_artist_status(house, ACTOR, "ADA-ARTIST", "inactive")
    with pytest.raises(StateError, match="live commission"):
        commissioning.set_commissioner_status(house, ACTOR, "GRAND-CO", "inactive")


# --------------------------------------------------------------- commissions


def test_propose_and_terms(house: sqlite3.Connection) -> None:
    commission = propose(house)
    assert commission["status"] == "proposed"
    assert commission["fee_cents"] == FEE
    assert commission["premiere_venue_code"] == "GRAND"
    assert commission["unscheduled_cents"] == FEE
    with pytest.raises(ConflictError, match="already commissions"):
        propose(house, "COM-DUP")
    with pytest.raises(ValidationError, match="both"):
        propose(house, "COM-X", title="Half Window", exclusivity_ends_on=None)
    with pytest.raises(ValidationError, match="premiere venue"):
        propose(
            house,
            "COM-Y",
            title="No Venue",
            premiere_venue_code=None,
        )
    with pytest.raises(ValidationError, match="must not be before"):
        propose(
            house,
            "COM-Z",
            title="Backwards",
            exclusivity_starts_on="2027-06-01",
            exclusivity_ends_on="2027-05-01",
        )
    updated = commissioning.update_commission_terms(
        house, ACTOR, "COM-A", fee_cents=1_500_000, form="musical"
    )
    assert updated["fee_cents"] == 1_500_000
    assert updated["form"] == "musical"
    with pytest.raises(ValidationError, match="nothing"):
        commissioning.update_commission_terms(house, ACTOR, "COM-A")


def test_fee_cannot_drop_below_scheduled(house: sqlite3.Connection) -> None:
    propose(house)
    milestones(house)
    with pytest.raises(ConflictError, match="below"):
        commissioning.update_commission_terms(house, ACTOR, "COM-A", fee_cents=FEE - 1)
    same = commissioning.update_commission_terms(house, ACTOR, "COM-A", fee_cents=FEE)
    assert same["scheduled_cents"] == FEE
    assert same["unscheduled_cents"] == 0


def test_contracting_gate_requires_exact_milestone_sum(house: sqlite3.Connection) -> None:
    propose(house)
    with pytest.raises(StateError, match="at least one milestone"):
        commissioning.transition_commission(house, ACTOR, "COM-A", "contracted", on="2026-01-20")
    commissioning.add_milestone(
        house,
        ACTOR,
        code="M1",
        commission_code="COM-A",
        seq=1,
        title="Outline",
        due_on="2026-03-01",
        amount_cents=200_000,
    )
    with pytest.raises(ConflictError, match="sum exactly"):
        commissioning.transition_commission(house, ACTOR, "COM-A", "contracted", on="2026-01-20")
    with pytest.raises(ConflictError, match="ceiling"):
        commissioning.add_milestone(
            house,
            ACTOR,
            code="M2",
            commission_code="COM-A",
            seq=2,
            title="Too much",
            due_on="2026-06-01",
            amount_cents=FEE,
        )
    commissioning.add_milestone(
        house,
        ACTOR,
        code="M2",
        commission_code="COM-A",
        seq=2,
        title="Rest",
        due_on="2026-06-01",
        amount_cents=FEE - 200_000,
    )
    with pytest.raises(ValidationError, match="precede the proposal"):
        commissioning.transition_commission(house, ACTOR, "COM-A", "contracted", on="2026-01-01")
    done = commissioning.transition_commission(house, ACTOR, "COM-A", "contracted", on="2026-01-20")
    assert done["status"] == "contracted"
    assert done["contracted_on"] == "2026-01-20"
    with pytest.raises(StateError, match="frozen"):
        commissioning.update_commission_terms(house, ACTOR, "COM-A", fee_cents=FEE + 1)
    with pytest.raises(StateError, match="cannot move"):
        commissioning.transition_commission(house, ACTOR, "COM-A", "delivered", on="2026-02-01")


def test_milestone_sequence_and_due_order(house: sqlite3.Connection) -> None:
    propose(house)
    commissioning.add_milestone(
        house,
        ACTOR,
        code="M2",
        commission_code="COM-A",
        seq=2,
        title="Draft",
        due_on="2026-06-01",
        amount_cents=100_000,
    )
    with pytest.raises(ConflictError, match="sequence 2"):
        commissioning.add_milestone(
            house,
            ACTOR,
            code="M2B",
            commission_code="COM-A",
            seq=2,
            title="Dup",
            due_on="2026-06-02",
            amount_cents=100_000,
        )
    with pytest.raises(ValidationError, match="backwards"):
        commissioning.add_milestone(
            house,
            ACTOR,
            code="M1",
            commission_code="COM-A",
            seq=1,
            title="Late outline",
            due_on="2026-07-01",
            amount_cents=100_000,
        )
    with pytest.raises(ValidationError, match="backwards"):
        commissioning.add_milestone(
            house,
            ACTOR,
            code="M3",
            commission_code="COM-A",
            seq=3,
            title="Early final",
            due_on="2026-05-01",
            amount_cents=100_000,
        )
    ok = commissioning.add_milestone(
        house,
        ACTOR,
        code="M1",
        commission_code="COM-A",
        seq=1,
        title="Outline",
        due_on="2026-06-01",
        amount_cents=100_000,
    )
    assert ok["state"] == "pending"
    assert [
        row["seq"] for row in commissioning.list_milestones(house, commission_code="COM-A")
    ] == [1, 2]


# ------------------------------------------------------- premiere exclusivity


def test_premiere_exclusivity_conflict(house: sqlite3.Connection) -> None:
    propose(house)
    # Same work promised to a different venue in an overlapping window.
    with pytest.raises(ConflictError, match="already promised"):
        propose(
            house,
            "COM-B",
            commissioner="RIVER-CO",
            premiere_venue_code="RIVERSIDE",
            exclusivity_starts_on="2027-05-31",
            exclusivity_ends_on="2027-08-31",
        )
    # Touching windows (starting the day after) are fine.
    touching = propose(
        house,
        "COM-B",
        commissioner="RIVER-CO",
        premiere_venue_code="RIVERSIDE",
        exclusivity_starts_on="2027-06-01",
        exclusivity_ends_on="2027-08-31",
    )
    assert touching["premiere_venue_code"] == "RIVERSIDE"
    # Co-commissioning for the same venue in the same window is fine.
    commissioning.create_commissioner(
        house,
        ACTOR,
        code="fund-co",
        name="Arts Fund",
        contact_email="fund@example.com",
        kind="funder",
    )
    co = propose(house, "COM-C", commissioner="FUND-CO")
    assert co["premiere_venue_code"] == "GRAND"
    # A different work by the same artist is unaffected.
    other = propose(
        house,
        "COM-D",
        commissioner="RIVER-CO",
        title="Another Play",
        premiere_venue_code="RIVERSIDE",
    )
    assert other["title"] == "Another Play"
    # Moving a promise into conflict is refused; clearing frees it.
    with pytest.raises(ConflictError, match="already promised"):
        commissioning.set_premiere_promise(
            house,
            ACTOR,
            "COM-B",
            venue_code="RIVERSIDE",
            exclusivity_starts_on="2027-04-01",
            exclusivity_ends_on="2027-04-30",
        )
    commissioning.set_premiere_promise(house, ACTOR, "COM-C", venue_code=None)
    cleared = commissioning.set_premiere_promise(house, ACTOR, "COM-A", venue_code=None)
    assert cleared["premiere_venue_code"] is None
    moved = commissioning.set_premiere_promise(
        house,
        ACTOR,
        "COM-B",
        venue_code="RIVERSIDE",
        exclusivity_starts_on="2027-04-01",
        exclusivity_ends_on="2027-04-30",
    )
    assert moved["exclusivity_starts_on"] == "2027-04-01"


def test_cancelled_commission_releases_promise(house: sqlite3.Connection) -> None:
    propose(house)
    commissioning.transition_commission(
        house, ACTOR, "COM-A", "cancelled", on="2026-02-01", reason="funding withdrawn"
    )
    replacement = propose(house, "COM-B", commissioner="RIVER-CO", premiere_venue_code="RIVERSIDE")
    assert replacement["status"] == "proposed"
    with pytest.raises(StateError, match="cannot change"):
        commissioning.set_premiere_promise(house, ACTOR, "COM-A", venue_code="GRAND")


# ------------------------------------------------------ milestones & payments


def test_milestone_decisions_need_second_eyes(house: sqlite3.Connection) -> None:
    contracted(house)
    with pytest.raises(StateError, match="cannot move"):
        commissioning.transition_milestone(house, APPROVER, "COM-A-M1", "approved", on="2026-03-01")
    commissioning.transition_milestone(house, ACTOR, "COM-A-M1", "submitted", on="2026-03-01")
    with pytest.raises(ValidationError, match="differ"):
        commissioning.transition_milestone(house, ACTOR, "COM-A-M1", "approved", on="2026-03-02")
    with pytest.raises(ValidationError, match="reason"):
        commissioning.transition_milestone(house, APPROVER, "COM-A-M1", "rejected", on="2026-03-02")
    rejected = commissioning.transition_milestone(
        house, APPROVER, "COM-A-M1", "rejected", on="2026-03-02", reason="thin outline"
    )
    assert rejected["decision_reason"] == "thin outline"
    resubmitted = commissioning.transition_milestone(
        house, ACTOR, "COM-A-M1", "submitted", on="2026-03-10"
    )
    assert resubmitted["decided_on"] is None
    approved = commissioning.transition_milestone(
        house, APPROVER, "COM-A-M1", "approved", on="2026-03-12"
    )
    assert approved["state"] == "approved"
    with pytest.raises(StateError, match="cannot move"):
        commissioning.transition_milestone(
            house, APPROVER, "COM-A-M1", "waived", on="2026-03-13", reason="no"
        )


def test_payments_only_against_approved_and_never_overpay(house: sqlite3.Connection) -> None:
    contracted(house)
    with pytest.raises(StateError, match="only approved"):
        commissioning.record_payment(
            house,
            ACTOR,
            milestone_code="COM-A-M1",
            amount_cents=1,
            paid_on="2026-03-06",
            reference="PAY-0",
        )
    approve(house, "COM-A-M1")
    with pytest.raises(ValidationError, match="before"):
        commissioning.record_payment(
            house,
            ACTOR,
            milestone_code="COM-A-M1",
            amount_cents=1,
            paid_on="2026-03-01",
            reference="PAY-EARLY",
        )
    with pytest.raises(ConflictError, match="exceeds"):
        commissioning.record_payment(
            house,
            ACTOR,
            milestone_code="COM-A-M1",
            amount_cents=200_001,
            paid_on="2026-03-06",
            reference="PAY-BIG",
        )
    part = commissioning.record_payment(
        house,
        ACTOR,
        milestone_code="COM-A-M1",
        amount_cents=120_000,
        paid_on="2026-03-06",
        reference="PAY-1",
    )
    assert part["paid_cents"] == 120_000
    assert part["approved_unpaid_cents"] == 80_000
    with pytest.raises(ConflictError, match="reference"):
        commissioning.record_payment(
            house,
            ACTOR,
            milestone_code="COM-A-M1",
            amount_cents=80_000,
            paid_on="2026-03-07",
            reference="PAY-1",
        )
    rest = commissioning.record_payment(
        house,
        ACTOR,
        milestone_code="COM-A-M1",
        amount_cents=80_000,
        paid_on="2026-03-07",
        reference="PAY-2",
    )
    assert rest["paid_cents"] == 200_000
    milestone = commissioning.get_milestone(house, "COM-A-M1")
    assert milestone["unpaid_cents"] == 0
    ledger = commissioning.list_payments(house, "COM-A")
    assert [row["reference"] for row in ledger] == ["PAY-1", "PAY-2"]
    assert sum(int(row["amount_cents"]) for row in ledger) == 200_000


def test_waived_tranche_is_never_payable(house: sqlite3.Connection) -> None:
    contracted(house)
    with pytest.raises(ValidationError, match="reason"):
        commissioning.transition_milestone(house, APPROVER, "COM-A-M2", "waived", on="2026-04-01")
    waived = commissioning.transition_milestone(
        house, APPROVER, "COM-A-M2", "waived", on="2026-04-01", reason="scope reduced"
    )
    assert waived["state"] == "waived"
    with pytest.raises(StateError, match="only approved"):
        commissioning.record_payment(
            house,
            ACTOR,
            milestone_code="COM-A-M2",
            amount_cents=1,
            paid_on="2026-04-02",
            reference="PAY-W",
        )
    commission = commissioning.get_commission(house, "COM-A")
    assert commission["waived_cents"] == 500_000


def test_full_lifecycle_to_premiere_pays_exactly_the_fee(house: sqlite3.Connection) -> None:
    contracted(house)
    with pytest.raises(ValidationError, match="before the contract"):
        commissioning.transition_commission(
            house, ACTOR, "COM-A", "in_development", on="2026-01-01"
        )
    commissioning.transition_commission(house, ACTOR, "COM-A", "in_development", on="2026-02-01")
    approve(house, "COM-A-M1")
    with pytest.raises(StateError, match="still"):
        commissioning.transition_commission(house, ACTOR, "COM-A", "delivered", on="2026-11-01")
    commissioning.transition_milestone(house, ACTOR, "COM-A-M2", "submitted", on="2026-06-01")
    commissioning.transition_milestone(house, APPROVER, "COM-A-M2", "approved", on="2026-06-05")
    commissioning.transition_milestone(house, ACTOR, "COM-A-M3", "submitted", on="2026-10-01")
    commissioning.transition_milestone(house, APPROVER, "COM-A-M3", "approved", on="2026-10-05")
    with pytest.raises(ValidationError, match="last milestone"):
        commissioning.transition_commission(house, ACTOR, "COM-A", "delivered", on="2026-10-02")
    delivered = commissioning.transition_commission(
        house, ACTOR, "COM-A", "delivered", on="2026-10-10"
    )
    assert delivered["approved_cents"] == FEE
    for code, amount, reference in (
        ("COM-A-M1", 200_000, "PAY-1"),
        ("COM-A-M2", 500_000, "PAY-2"),
        ("COM-A-M3", 500_000, "PAY-3"),
    ):
        commissioning.record_payment(
            house,
            ACTOR,
            milestone_code=code,
            amount_cents=amount,
            paid_on="2026-10-15",
            reference=reference,
        )
    paid = commissioning.get_commission(house, "COM-A")
    assert paid["paid_cents"] == FEE
    assert paid["remaining_cents"] == 0
    with pytest.raises(ConflictError, match="outside the exclusivity"):
        commissioning.transition_commission(house, ACTOR, "COM-A", "premiered", on="2027-06-15")
    premiered = commissioning.transition_commission(
        house, ACTOR, "COM-A", "premiered", on="2027-03-15"
    )
    assert premiered["status"] == "premiered"
    with pytest.raises(StateError, match="cannot move"):
        commissioning.transition_commission(
            house, ACTOR, "COM-A", "cancelled", on="2027-04-01", reason="too late"
        )


def test_cancel_after_payment_needs_second_approver(house: sqlite3.Connection) -> None:
    contracted(house)
    approve(house, "COM-A-M1")
    commissioning.record_payment(
        house,
        ACTOR,
        milestone_code="COM-A-M1",
        amount_cents=50_000,
        paid_on="2026-03-06",
        reference="PAY-1",
    )
    commissioning.add_reading(
        house,
        ACTOR,
        code="READ-1",
        commission_code="COM-A",
        scheduled_at="2026-04-01T19:00",
        venue_code="GRAND",
    )
    with pytest.raises(ValidationError, match="reason"):
        commissioning.transition_commission(house, ACTOR, "COM-A", "cancelled", on="2026-04-02")
    with pytest.raises(ValidationError, match="second approver"):
        commissioning.transition_commission(
            house, ACTOR, "COM-A", "cancelled", on="2026-04-02", reason="funding cut"
        )
    with pytest.raises(ValidationError, match="differ"):
        commissioning.transition_commission(
            house,
            ACTOR,
            "COM-A",
            "cancelled",
            on="2026-04-02",
            reason="funding cut",
            approved_by=ACTOR,
        )
    cancelled = commissioning.transition_commission(
        house,
        ACTOR,
        "COM-A",
        "cancelled",
        on="2026-04-02",
        reason="funding cut",
        approved_by=APPROVER,
    )
    assert cancelled["cancel_approved_by"] == APPROVER
    assert commissioning.get_reading(house, "READ-1")["status"] == "cancelled"


# ------------------------------------------------------------------- readings


def test_reading_conflicts_venue_and_artist(house: sqlite3.Connection) -> None:
    contracted(house)
    propose(
        house,
        "COM-B",
        commissioner="RIVER-CO",
        title="Second Work",
        premiere_venue_code="RIVERSIDE",
        exclusivity_starts_on="2028-01-01",
        exclusivity_ends_on="2028-03-31",
    )
    milestones(house, "COM-B")
    commissioning.transition_commission(house, ACTOR, "COM-B", "contracted", on="2026-01-21")
    reading = commissioning.add_reading(
        house,
        ACTOR,
        code="READ-1",
        commission_code="COM-A",
        scheduled_at="2026-04-01T19:00",
        venue_code="GRAND",
        duration_minutes=120,
        audience_capacity=40,
    )
    assert reading["status"] == "scheduled"
    with pytest.raises(ConflictError, match="venue"):
        commissioning.add_reading(
            house,
            ACTOR,
            code="READ-2",
            commission_code="COM-B",
            scheduled_at="2026-04-01T20:00",
            venue_code="GRAND",
        )
    with pytest.raises(ConflictError, match="artist"):
        commissioning.add_reading(
            house,
            ACTOR,
            code="READ-3",
            commission_code="COM-B",
            scheduled_at="2026-04-01T20:30",
            venue_code="RIVERSIDE",
        )
    # Back-to-back, touching exactly, is fine.
    touching = commissioning.add_reading(
        house,
        ACTOR,
        code="READ-4",
        commission_code="COM-B",
        scheduled_at="2026-04-01T21:00",
        venue_code="GRAND",
    )
    assert touching["scheduled_at"] == "2026-04-01T21:00"
    with pytest.raises(ConflictError, match="capacity"):
        commissioning.complete_reading(house, ACTOR, "READ-1", audience_count=41, outcome="Packed.")
    completed = commissioning.complete_reading(
        house, ACTOR, "READ-1", audience_count=38, outcome="Second act landed."
    )
    assert completed["audience_count"] == 38
    with pytest.raises(StateError, match="only scheduled"):
        commissioning.cancel_reading(house, ACTOR, "READ-1", reason="done already")
    moved = commissioning.reschedule_reading(
        house, ACTOR, "READ-4", scheduled_at="2026-04-02T19:00"
    )
    assert moved["scheduled_at"] == "2026-04-02T19:00"
    cancelled = commissioning.cancel_reading(house, ACTOR, "READ-4", reason="artist ill")
    assert cancelled["status"] == "cancelled"
    assert len(commissioning.list_readings(house, status="completed")) == 1


def test_reading_needs_contracted_commission(house: sqlite3.Connection) -> None:
    propose(house)
    with pytest.raises(StateError, match="contracted"):
        commissioning.add_reading(
            house,
            ACTOR,
            code="READ-1",
            commission_code="COM-A",
            scheduled_at="2026-04-01T19:00",
        )


# -------------------------------------------------------------------- reports


def test_reports_pipeline_overdue_money_digest(house: sqlite3.Connection) -> None:
    contracted(house)
    propose(
        house,
        "COM-B",
        commissioner="RIVER-CO",
        title="Pipeline Work",
        premiere_venue_code="RIVERSIDE",
        exclusivity_starts_on="2028-01-01",
        exclusivity_ends_on="2028-03-31",
    )
    approve(house, "COM-A-M1")
    commissioning.record_payment(
        house,
        ACTOR,
        milestone_code="COM-A-M1",
        amount_cents=200_000,
        paid_on="2026-03-06",
        reference="PAY-1",
    )
    pipeline = commissioning.pipeline(house)
    assert pipeline["by_status"]["contracted"] == {"commissions": 1, "fee_cents": FEE}
    assert pipeline["by_status"]["proposed"]["commissions"] == 1
    assert pipeline["total"] == 2
    overdue = commissioning.overdue_milestones(house, as_of="2026-06-15")
    assert [row["code"] for row in overdue] == ["COM-A-M2"]
    assert overdue[0]["days_overdue"] == 14
    assert commissioning.overdue_milestones(house, as_of="2026-06-01") == []
    money = commissioning.money_report(house)
    assert money["committed_cents"] == FEE
    assert money["proposed_cents"] == FEE
    assert money["approved_cents"] == 200_000
    assert money["paid_cents"] == 200_000
    assert money["approved_unpaid_cents"] == 0
    assert money["committed_unpaid_cents"] == FEE - 200_000
    by_commissioner = {row["commissioner_code"]: row for row in money["by_commissioner"]}
    assert by_commissioner["GRAND-CO"]["outstanding_cents"] == FEE - 200_000
    assert by_commissioner["RIVER-CO"]["committed_cents"] == 0
    digest = commissioning.digest(house, as_of="2026-06-15")
    assert digest["overdue_count"] == 1
    assert digest["money"]["paid_cents"] == 200_000


def test_list_filters(house: sqlite3.Connection) -> None:
    contracted(house)
    propose(
        house,
        "COM-B",
        commissioner="RIVER-CO",
        title="Other Work",
        premiere_venue_code="RIVERSIDE",
        exclusivity_starts_on="2028-01-01",
        exclusivity_ends_on="2028-03-31",
    )
    assert [row["code"] for row in commissioning.list_commissions(house, status="proposed")] == [
        "COM-B"
    ]
    assert len(commissioning.list_commissions(house, artist_code="ADA-ARTIST")) == 2
    assert len(commissioning.list_milestones(house, state="pending")) == 3
    with pytest.raises(ValidationError):
        commissioning.list_commissions(house, status="bogus")


# ------------------------------------------------------------- migration/export


def test_migration_from_schema_68_and_export(house: sqlite3.Connection, tmp_path: Path) -> None:
    assert SCHEMA_VERSION >= 69
    assert [number for number, _ in MIGRATIONS] == sorted(number for number, _ in MIGRATIONS)
    path = tmp_path / "old.db"
    raw = sqlite3.connect(path, isolation_level=None)
    raw.row_factory = sqlite3.Row
    for number, script in MIGRATIONS:
        if number > 68:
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
            "commissioners",
            "commissioning_artists",
            "commissions",
            "commission_milestones",
            "commission_payments",
            "commission_readings",
        } <= tables
        assert conn.execute("SELECT code FROM venues").fetchone()["code"] == "GRAND"
    finally:
        conn.close()
    from cuelight import portability

    contracted(house)
    target = tmp_path / "export.json"
    result = portability.export_to_file(house, ACTOR, target)
    payload = json.loads(target.read_text())
    assert result["counts"]["commissions"] == 1
    assert result["counts"]["commission_milestones"] == 3
    assert payload["tables"]["commissions"][0]["title"] == "The Glass Orchard"


# ------------------------------------------------------------------------ CLI


def test_cli_round_trip(run: Callable[..., int], capsys: pytest.CaptureFixture[str]) -> None:
    assert run("venue", "add", "grand", "Grand Theatre") == 0
    capsys.readouterr()
    assert (
        run(
            "commissioning",
            "commissioner-add",
            "grand-co",
            "Grand Trust",
            "commission@grand.example",
            "--kind",
            "venue",
        )
        == 0
    )
    assert "Commissioner GRAND-CO registered" in capsys.readouterr().out
    assert run("commissioning", "artist-add", "ada-artist", "Ada Writer", "ada@example.com") == 0
    capsys.readouterr()
    assert (
        run(
            "commissioning",
            "create",
            "com-a",
            "The Glass Orchard",
            "GRAND-CO",
            "ADA-ARTIST",
            "A play about an orchard.",
            "12000",
            "2026-01-10",
            "--premiere-venue",
            "GRAND",
            "--exclusivity-starts",
            "2027-03-01",
            "--exclusivity-ends",
            "2027-05-31",
        )
        == 0
    )
    out = capsys.readouterr().out
    assert "fee $12000.00" in out
    for code, seq, title, due, amount in (
        ("com-a-m1", "1", "Outline", "2026-03-01", "2000"),
        ("com-a-m2", "2", "First draft", "2026-06-01", "5000"),
        ("com-a-m3", "3", "Final draft", "2026-10-01", "5000"),
    ):
        assert run("commissioning", "milestone-add", code, "COM-A", seq, title, due, amount) == 0
    capsys.readouterr()
    assert run("commissioning", "transition", "COM-A", "contracted", "2026-01-20") == 0
    assert "is now contracted" in capsys.readouterr().out
    # Paying an unapproved milestone is a negative answer (exit 1).
    assert run("commissioning", "pay", "COM-A-M1", "2000", "2026-03-06", "PAY-1") == 1
    capsys.readouterr()
    assert run("commissioning", "milestone-state", "COM-A-M1", "submitted", "2026-03-01") == 0
    capsys.readouterr()
    # The submitter cannot approve their own milestone.
    assert run("commissioning", "milestone-state", "COM-A-M1", "approved", "2026-03-05") == 2
    capsys.readouterr()
    assert (
        run(
            "commissioning",
            "milestone-state",
            "COM-A-M1",
            "approved",
            "2026-03-05",
            actor=APPROVER,
        )
        == 0
    )
    capsys.readouterr()
    assert run("commissioning", "pay", "COM-A-M1", "2000", "2026-03-06", "PAY-1") == 0
    out = capsys.readouterr().out
    assert "$2000.00 of $12000.00 paid" in out
    assert run("commissioning", "payments", "COM-A") == 0
    assert "PAY-1" in capsys.readouterr().out
    assert (
        run(
            "commissioning",
            "reading-add",
            "read-1",
            "COM-A",
            "2026-04-01T19:00",
            "--venue",
            "GRAND",
            "--audience-capacity",
            "40",
        )
        == 0
    )
    capsys.readouterr()
    assert run("commissioning", "reading-complete", "READ-1", "38", "Landed well.") == 0
    assert "before 38 people" in capsys.readouterr().out
    assert run("--json", "commissioning", "show", "COM-A") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["code"] == "COM-A"
    assert payload["paid_cents"] == 200_000
    assert payload["milestones_by_state"] == {"approved": 1, "pending": 2}
    assert run("commissioning", "commissions", "--status", "contracted") == 0
    assert "The Glass Orchard" in capsys.readouterr().out
    assert run("commissioning", "pipeline") == 0
    assert "contracted" in capsys.readouterr().out
    assert run("commissioning", "money") == 0
    assert "Committed $12000.00" in capsys.readouterr().out
    # Overdue report exits 1 while a milestone is past due.
    assert run("commissioning", "overdue", "2026-06-15") == 1
    assert "COM-A-M2" in capsys.readouterr().out
    assert run("commissioning", "digest", "2026-06-15") == 1
    assert "1 overdue milestone" in capsys.readouterr().out
    assert run("commissioning", "digest", "2026-03-15") == 0
    capsys.readouterr()
    # Mutations without an actor are unusable input (exit 2).
    assert run("commissioning", "artist-add", "x", "X", "x@example.com", actor=None) == 2
    capsys.readouterr()
    assert run("commissioning", "show", "NOPE") == 1
    capsys.readouterr()
