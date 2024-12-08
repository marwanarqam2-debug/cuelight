"""Hospitality: spaces, packages, bookings, payments, invoices, reports."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable
from pathlib import Path

import pytest

from cuelight import boxoffice, hospitality, productions, venues
from cuelight.db import MIGRATIONS, SCHEMA_VERSION, connect, current_version
from cuelight.errors import ConflictError, NotFoundError, StateError, ValidationError
from tests.conftest import ACTOR

APPROVER = "Finance Lead"


@pytest.fixture
def house(conn: sqlite3.Connection) -> sqlite3.Connection:
    venues.add_venue(conn, ACTOR, code="grand", name="Grand Theatre")
    venues.add_stage(conn, ACTOR, venue_code="GRAND", code="main", name="Main House")
    productions.add_production(conn, ACTOR, code="hamlet", title="Hamlet", runtime_minutes=120)
    productions.set_production_status(conn, ACTOR, "HAMLET", "approved")
    for starts in ("2026-10-01T19:30", "2026-10-02T19:30", "2026-11-15T19:30"):
        boxoffice.add_performance(
            conn,
            ACTOR,
            production_code="HAMLET",
            venue_code="GRAND",
            stage_code="MAIN",
            starts_at=starts,
        )
    hospitality.add_space(
        conn,
        ACTOR,
        "GRAND",
        code="suite",
        name="Royal Suite",
        kind="suite",
        capacity=20,
        hire_fee_cents=50_000,
    )
    hospitality.add_space(
        conn,
        ACTOR,
        "GRAND",
        code="lounge",
        name="Circle Lounge",
        kind="lounge",
        capacity=40,
        hire_fee_cents=20_000,
    )
    hospitality.add_package(
        conn,
        ACTOR,
        code="prem",
        name="Premium Night",
        tier="premium",
        price_per_person_cents=15_000,
        includes="Champagne, canapes, programmes",
        min_guests=8,
        max_guests=30,
        production_code="HAMLET",
        valid_from="2026-09-01",
        valid_to="2026-12-31",
        tax_bp=1000,
    )
    hospitality.set_package_status(conn, ACTOR, "PREM", "on_sale")
    hospitality.add_package(
        conn,
        ACTOR,
        code="std",
        name="Standard Reception",
        price_per_person_cents=8_000,
        min_guests=4,
        max_guests=50,
        valid_from="2026-01-01",
    )
    hospitality.set_package_status(conn, ACTOR, "STD", "on_sale")
    return conn


def book(conn: sqlite3.Connection, code: str = "B1", **overrides: object) -> dict:
    values: dict[str, object] = {
        "code": code,
        "venue_code": "GRAND",
        "space_code": "SUITE",
        "package_code": "PREM",
        "performance_id": 1,
        "organisation": "Acme Ltd",
        "contact_name": "Jo Bloggs",
        "contact_email": "jo@acme.example",
        "guests": 12,
        "enquiry_on": "2026-08-01",
        "deposit_bp": 2500,
        "deposit_due_on": "2026-08-15",
        "balance_due_on": "2026-09-20",
    }
    values.update(overrides)
    return hospitality.create_booking(conn, ACTOR, **values)  # type: ignore[arg-type]


def hold_and_deposit(conn: sqlite3.Connection, code: str = "B1") -> dict:
    hospitality.hold_booking(conn, ACTOR, code, on="2026-08-02", hold_days=30)
    booking = hospitality.get_booking(conn, code)
    return hospitality.record_payment(
        conn,
        ACTOR,
        code,
        kind="deposit",
        amount_cents=int(booking["deposit_due_cents"]),
        paid_on="2026-08-10",
        reference=f"DEP-{code}",
    )


def confirmed(conn: sqlite3.Connection, code: str = "B1") -> dict:
    hold_and_deposit(conn, code)
    return hospitality.confirm_booking(conn, ACTOR, code, on="2026-08-11")


def test_space_and_package_lifecycle(house: sqlite3.Connection) -> None:
    with pytest.raises(ConflictError):
        hospitality.add_space(house, ACTOR, "GRAND", code="suite", name="dup", capacity=5)
    with pytest.raises(ConflictError):
        hospitality.add_package(
            house,
            ACTOR,
            code="prem",
            name="dup",
            price_per_person_cents=100,
            max_guests=10,
            valid_from="2026-01-01",
        )
    with pytest.raises(ValidationError):  # max below min
        hospitality.add_package(
            house,
            ACTOR,
            code="bad",
            name="Bad",
            price_per_person_cents=100,
            min_guests=10,
            max_guests=5,
            valid_from="2026-01-01",
        )
    with pytest.raises(StateError):  # never back to draft
        hospitality.set_package_status(house, ACTOR, "PREM", "draft")
    assert [s["code"] for s in hospitality.list_spaces(house, "GRAND")] == [
        "LOUNGE",
        "SUITE",
    ]
    assert len(hospitality.list_packages(house, tier="premium")) == 1
    assert len(hospitality.list_packages(house, production_code="HAMLET")) == 1
    with pytest.raises(NotFoundError):
        hospitality.get_package(house, "ZZ")
    # Price/fee changes never reprice an existing booking (snapshots).
    booking = book(house)
    assert booking["total_cents"] == 253_000  # (12*15000+50000) + 10% tax
    hospitality.set_package_price(house, ACTOR, "PREM", 20_000)
    hospitality.set_space_hire_fee(house, ACTOR, "GRAND", "SUITE", 60_000)
    assert hospitality.get_booking(house, "B1")["total_cents"] == 253_000
    assert book(house, "B2", space_code="LOUNGE")["total_cents"] == 286_000
    # (12*20000 + 20000) + 10% tax


def test_booking_validation(house: sqlite3.Connection) -> None:
    with pytest.raises(ValidationError):  # below package minimum
        book(house, guests=5)
    with pytest.raises(ValidationError):  # above package maximum
        book(house, guests=31, space_code="LOUNGE")
    with pytest.raises(ValidationError):  # above space capacity
        book(house, guests=45, package_code="STD", space_code="LOUNGE")
    with pytest.raises(ValidationError):  # balance due after performance
        book(house, balance_due_on="2026-10-05")
    with pytest.raises(ValidationError):  # deposit after balance
        book(house, deposit_due_on="2026-09-21")
    hospitality.add_package(
        house,
        ACTOR,
        code="draft-pkg",
        name="Draft",
        price_per_person_cents=100,
        max_guests=10,
        valid_from="2026-01-01",
    )
    with pytest.raises(StateError):  # draft package
        book(house, package_code="DRAFT-PKG")
    # A production-linked package refuses another production's performance.
    productions.add_production(house, ACTOR, code="othello", title="Othello")
    productions.set_production_status(house, ACTOR, "OTHELLO", "approved")
    other = boxoffice.add_performance(
        house,
        ACTOR,
        production_code="OTHELLO",
        venue_code="GRAND",
        stage_code="MAIN",
        starts_at="2026-10-03T19:30",
    )
    with pytest.raises(ConflictError):
        book(house, performance_id=int(other["id"]))
    # Outside the package validity window.
    late = boxoffice.add_performance(
        house,
        ACTOR,
        production_code="HAMLET",
        venue_code="GRAND",
        stage_code="MAIN",
        starts_at="2027-02-01T19:30",
    )
    with pytest.raises(ValidationError):
        book(
            house,
            performance_id=int(late["id"]),
            deposit_due_on="2026-12-01",
            balance_due_on="2027-01-15",
        )
    # Space at another venue than the performance.
    venues.add_venue(house, ACTOR, code="studio", name="Studio")
    hospitality.add_space(house, ACTOR, "STUDIO", code="suite", name="Studio Suite", capacity=20)
    with pytest.raises(ConflictError):
        book(house, venue_code="STUDIO")
    with pytest.raises(NotFoundError):
        book(house, performance_id=999)


def test_hold_conflict_expiry_and_extension(house: sqlite3.Connection) -> None:
    book(house, "B1")
    book(house, "B2", organisation="Beta plc")
    held = hospitality.hold_booking(house, ACTOR, "B1", on="2026-08-02", hold_days=10)
    assert held["hold_expires_on"] == "2026-08-12"
    with pytest.raises(ConflictError):  # same space + performance
        hospitality.hold_booking(house, ACTOR, "B2", on="2026-08-03")
    extended = hospitality.extend_hold(house, ACTOR, "B1", on="2026-08-05", extra_days=5)
    assert extended["hold_expires_on"] == "2026-08-17"
    with pytest.raises(StateError):  # cannot confirm after the hold lapses
        hospitality.confirm_booking(house, ACTOR, "B1", on="2026-08-18")
    released = hospitality.expire_holds(house, ACTOR, on="2026-08-18")
    assert released == {"on": "2026-08-18", "expired": ["B1"], "count": 1}
    assert hospitality.get_booking(house, "B1")["status"] == "enquiry"
    # The space is free for the competing enquiry now.
    hospitality.hold_booking(house, ACTOR, "B2", on="2026-08-18")
    # A different performance in the same space never conflicts.
    book(house, "B3", performance_id=2)
    hospitality.hold_booking(house, ACTOR, "B3", on="2026-08-18")


def test_deposit_balance_and_confirm_rules(house: sqlite3.Connection) -> None:
    booking = book(house)
    assert booking["deposit_due_cents"] == 63_250  # 25% of 253000
    with pytest.raises(StateError):  # enquiry cannot take money
        hospitality.record_payment(
            house,
            ACTOR,
            "B1",
            kind="deposit",
            amount_cents=100,
            paid_on="2026-08-02",
            reference="X",
        )
    hospitality.hold_booking(house, ACTOR, "B1", on="2026-08-02", hold_days=30)
    with pytest.raises(StateError):  # balance before deposit
        hospitality.record_payment(
            house,
            ACTOR,
            "B1",
            kind="balance",
            amount_cents=100,
            paid_on="2026-08-03",
            reference="X",
        )
    with pytest.raises(ConflictError):  # deposit entries capped at deposit due
        hospitality.record_payment(
            house,
            ACTOR,
            "B1",
            kind="deposit",
            amount_cents=63_251,
            paid_on="2026-08-03",
            reference="X",
        )
    hospitality.record_payment(
        house,
        ACTOR,
        "B1",
        kind="deposit",
        amount_cents=30_000,
        paid_on="2026-08-03",
        reference="DEP-1",
    )
    with pytest.raises(StateError):  # deposit still short
        hospitality.confirm_booking(house, ACTOR, "B1", on="2026-08-04")
    hospitality.record_payment(
        house,
        ACTOR,
        "B1",
        kind="deposit",
        amount_cents=33_250,
        paid_on="2026-08-05",
        reference="DEP-2",
        method="card",
    )
    confirmed_booking = hospitality.confirm_booking(house, ACTOR, "B1", on="2026-08-06")
    assert confirmed_booking["status"] == "confirmed"
    assert confirmed_booking["balance_cents"] == 189_750
    with pytest.raises(ConflictError):  # overpay
        hospitality.record_payment(
            house,
            ACTOR,
            "B1",
            kind="balance",
            amount_cents=189_751,
            paid_on="2026-09-01",
            reference="BAL",
        )
    paid = hospitality.record_payment(
        house,
        ACTOR,
        "B1",
        kind="balance",
        amount_cents=189_750,
        paid_on="2026-09-01",
        reference="BAL-1",
    )
    assert paid["balance_cents"] == 0
    assert [p["kind"] for p in hospitality.list_payments(house, "B1")] == [
        "deposit",
        "deposit",
        "balance",
    ]


def test_addons_guests_and_paid_floor(house: sqlite3.Connection) -> None:
    book(house)
    with_addon = hospitality.add_addon(
        house,
        ACTOR,
        "B1",
        kind="champagne",
        quantity=6,
        unit_price_cents=9_000,
        description="House champagne",
        added_on="2026-08-05",
    )
    # subtotal 230000 + 54000 = 284000, tax 28400
    assert with_addon["total_cents"] == 312_400
    addon_id = int(with_addon["addon_id"])
    reduced = hospitality.set_guests(house, ACTOR, "B1", guests=10, on="2026-08-06")
    assert reduced["total_cents"] == 279_400  # (150000+50000+54000)*1.1
    removed = hospitality.remove_addon(
        house, ACTOR, "B1", addon_id, on="2026-08-07", reason="client cut back"
    )
    assert removed["total_cents"] == 220_000
    with pytest.raises(StateError):  # already removed
        hospitality.remove_addon(house, ACTOR, "B1", addon_id, on="2026-08-07", reason="again")
    # Pay the deposit, then try to shrink below what is paid.
    hospitality.hold_booking(house, ACTOR, "B1", on="2026-08-08", hold_days=30)
    hospitality.record_payment(
        house,
        ACTOR,
        "B1",
        kind="deposit",
        amount_cents=55_000,
        paid_on="2026-08-09",
        reference="DEP",
    )
    hospitality.set_guests(house, ACTOR, "B1", guests=8, on="2026-08-10")
    # total now (120000+50000)*1.1 = 187000, still above 55000 paid;
    # an adjustment refund needs a separate approver.
    with pytest.raises(StateError):  # approver is the actor/booker
        hospitality.record_payment(
            house,
            ACTOR,
            "B1",
            kind="refund",
            amount_cents=10_000,
            paid_on="2026-08-11",
            reference="REF",
            approved_by=ACTOR,
            reason="fewer guests",
        )
    refunded = hospitality.record_payment(
        house,
        ACTOR,
        "B1",
        kind="refund",
        amount_cents=10_000,
        paid_on="2026-08-11",
        reference="REF",
        approved_by=APPROVER,
        reason="fewer guests",
    )
    assert refunded["paid_cents"] == 45_000


def test_total_below_paid_needs_refund_first(house: sqlite3.Connection) -> None:
    book(house, guests=20)
    hospitality.hold_booking(house, ACTOR, "B1", on="2026-08-02", hold_days=30)
    booking = hospitality.get_booking(house, "B1")
    assert booking["total_cents"] == 385_000  # (300000+50000)*1.1
    # Settle in full as one balance payment (allowed: settles booking).
    hospitality.record_payment(
        house,
        ACTOR,
        "B1",
        kind="balance",
        amount_cents=385_000,
        paid_on="2026-08-03",
        reference="FULL",
    )
    with pytest.raises(ConflictError):  # 8 guests would total 187000 < paid
        hospitality.set_guests(house, ACTOR, "B1", guests=8, on="2026-08-04")


def test_requirements_and_final_numbers_lock(house: sqlite3.Connection) -> None:
    book(house)
    view = hospitality.set_requirement(
        house,
        ACTOR,
        "B1",
        kind="dietary",
        label="vegetarian",
        guest_count=3,
        on="2026-08-05",
    )
    assert view["requirements"][0]["guest_count"] == 3
    view = hospitality.set_requirement(
        house,
        ACTOR,
        "B1",
        kind="dietary",
        label="vegetarian",
        guest_count=4,
        on="2026-08-06",
    )
    assert len(view["requirements"]) == 1  # upsert, not duplicate
    assert view["requirements"][0]["guest_count"] == 4
    with pytest.raises(ValidationError):  # more than the party
        hospitality.set_requirement(
            house,
            ACTOR,
            "B1",
            kind="access",
            label="step-free",
            guest_count=13,
            on="2026-08-06",
        )
    hospitality.set_requirement(
        house,
        ACTOR,
        "B1",
        kind="dietary",
        label="vegetarian",
        guest_count=10,
        on="2026-08-07",
    )
    with pytest.raises(ConflictError):  # guests below a requirement count
        hospitality.set_guests(house, ACTOR, "B1", guests=8, on="2026-08-07")
    # Final numbers lock 7 days before 2022-10-01, i.e. after 2022-09-24.
    hospitality.set_requirement(
        house,
        ACTOR,
        "B1",
        kind="dietary",
        label="vegetarian",
        guest_count=2,
        on="2026-08-07",
    )
    with pytest.raises(StateError):
        hospitality.set_guests(house, ACTOR, "B1", guests=10, on="2026-09-25")
    with pytest.raises(StateError):  # override cannot be the booker (actor)
        hospitality.set_guests(
            house, ACTOR, "B1", guests=10, on="2026-09-25", manager_override=ACTOR
        )
    changed = hospitality.set_guests(
        house,
        ACTOR,
        "B1",
        guests=10,
        on="2026-09-25",
        manager_override="House Manager",
    )
    assert changed["guests"] == 10
    with pytest.raises(StateError):  # requirements lock too
        hospitality.set_requirement(
            house,
            ACTOR,
            "B1",
            kind="access",
            label="hearing loop",
            guest_count=1,
            on="2026-09-26",
        )
    hospitality.remove_requirement(
        house, ACTOR, "B1", kind="dietary", label="vegetarian", on="2026-09-01"
    )
    assert hospitality.get_booking(house, "B1")["requirements"] == []


def test_refund_policy_boundaries() -> None:
    assert hospitality.refund_policy_bp(45) == 9000
    assert hospitality.refund_policy_bp(30) == 9000
    assert hospitality.refund_policy_bp(29) == 5000
    assert hospitality.refund_policy_bp(14) == 5000
    assert hospitality.refund_policy_bp(13) == 2500
    assert hospitality.refund_policy_bp(7) == 2500
    assert hospitality.refund_policy_bp(6) == 0
    assert hospitality.refund_policy_bp(0) == 0


@pytest.mark.parametrize(
    ("space", "performance_id", "cancel_on", "expected_bp"),
    [
        ("SUITE", 1, "2026-09-01", 9000),  # 30 days before 2022-10-01
        ("LOUNGE", 1, "2026-09-17", 5000),  # 14 days
        ("SUITE", 2, "2026-09-25", 2500),  # 7 days before 2022-10-02
        ("LOUNGE", 2, "2026-09-27", 0),  # 5 days
    ],
)
def test_cancellation_tiers(
    house: sqlite3.Connection,
    space: str,
    performance_id: int,
    cancel_on: str,
    expected_bp: int,
) -> None:
    book(house, space_code=space, performance_id=performance_id)
    paid = hold_and_deposit(house)
    deposit = int(paid["paid_cents"])
    with pytest.raises(ValidationError):  # reason required (empty)
        hospitality.cancel_booking(house, ACTOR, "B1", on=cancel_on, reason=" ")
    if expected_bp:
        with pytest.raises(ValidationError):  # approver required
            hospitality.cancel_booking(house, ACTOR, "B1", on=cancel_on, reason="budget cut")
        with pytest.raises(StateError):  # approver cannot be booker/actor
            hospitality.cancel_booking(
                house,
                ACTOR,
                "B1",
                on=cancel_on,
                reason="budget cut",
                refund_approved_by=ACTOR,
            )
    cancelled = hospitality.cancel_booking(
        house,
        ACTOR,
        "B1",
        on=cancel_on,
        reason="budget cut",
        refund_approved_by=APPROVER,
    )
    expected_due = (deposit * expected_bp + 5_000) // 10_000
    assert cancelled["status"] == "cancelled"
    assert cancelled["refund_bp"] == expected_bp
    assert cancelled["refund_due_cents"] == expected_due
    credit_notes = [i for i in cancelled["invoices"] if i["kind"] == "credit_note"]
    assert len(credit_notes) == (1 if expected_due else 0)
    if expected_due:
        assert credit_notes[0]["total_cents"] == expected_due
        assert credit_notes[0]["subtotal_cents"] + credit_notes[0]["tax_cents"] == expected_due
        with pytest.raises(ConflictError):  # refund overpay
            hospitality.record_payment(
                house,
                ACTOR,
                "B1",
                kind="refund",
                amount_cents=expected_due + 1,
                paid_on=cancel_on,
                reference="REF",
                approved_by=APPROVER,
                reason="cancellation",
            )
        settled = hospitality.record_payment(
            house,
            ACTOR,
            "B1",
            kind="refund",
            amount_cents=expected_due,
            paid_on=cancel_on,
            reference="REF-1",
            approved_by=APPROVER,
            reason="cancellation",
        )
        assert settled["refund_outstanding_cents"] == 0
    with pytest.raises(StateError):  # add-ons closed after cancellation
        hospitality.add_addon(house, ACTOR, "B1", kind="host", quantity=1, unit_price_cents=100)


def test_invoice_freeze_void_and_paid_marking(house: sqlite3.Connection) -> None:
    book(house)
    with pytest.raises(StateError):  # enquiry cannot be invoiced
        hospitality.issue_invoice(house, ACTOR, "B1", issued_on="2026-08-05", due_on="2026-09-20")
    confirmed(house)
    invoice = hospitality.issue_invoice(
        house, ACTOR, "B1", issued_on="2026-08-12", due_on="2026-09-20"
    )
    assert invoice["number"] == "INV-2026-0001"
    assert invoice["subtotal_cents"] == 230_000
    assert invoice["tax_cents"] == 23_000
    assert invoice["status"] == "issued"
    with pytest.raises(ConflictError):  # one live invoice
        hospitality.issue_invoice(house, ACTOR, "B1", issued_on="2026-08-13", due_on="2026-09-20")
    with pytest.raises(StateError):  # price frozen while invoice live
        hospitality.set_guests(house, ACTOR, "B1", guests=14, on="2026-08-14")
    with pytest.raises(StateError):  # void approver cannot be issuer/actor
        hospitality.void_invoice(house, ACTOR, "INV-2026-0001", reason="reprice", approved_by=ACTOR)
    voided = hospitality.void_invoice(
        house, ACTOR, "INV-2026-0001", reason="reprice", approved_by=APPROVER
    )
    assert voided["status"] == "void"
    hospitality.set_guests(house, ACTOR, "B1", guests=14, on="2026-08-14")
    second = hospitality.issue_invoice(
        house, ACTOR, "B1", issued_on="2026-08-15", due_on="2026-09-20"
    )
    assert second["number"] == "INV-2026-0002"  # sequence never reuses
    booking = hospitality.get_booking(house, "B1")
    hospitality.record_payment(
        house,
        ACTOR,
        "B1",
        kind="balance",
        amount_cents=int(booking["balance_cents"]),
        paid_on="2026-09-01",
        reference="BAL",
    )
    assert hospitality.get_invoice(house, "INV-2026-0002")["status"] == "paid"
    assert len(hospitality.list_invoices(house, kind="invoice")) == 2


def test_cancellation_credits_live_invoice(house: sqlite3.Connection) -> None:
    book(house)
    confirmed(house)
    hospitality.issue_invoice(house, ACTOR, "B1", issued_on="2026-08-12", due_on="2026-09-20")
    cancelled = hospitality.cancel_booking(
        house,
        ACTOR,
        "B1",
        on="2026-09-01",
        reason="event dropped",
        refund_approved_by=APPROVER,
    )
    # 30 days out: 90% of the 63250 deposit = 56925, split 51750 + 5175 tax.
    assert cancelled["refund_due_cents"] == 56_925
    documents = {i["number"]: i for i in cancelled["invoices"]}
    assert documents["INV-2026-0001"]["status"] == "credited"
    assert documents["CN-2026-0001"]["subtotal_cents"] == 51_750
    assert documents["CN-2026-0001"]["tax_cents"] == 5_175


def test_fulfil_and_no_show(house: sqlite3.Connection) -> None:
    book(house, "B1")
    confirmed(house, "B1")
    with pytest.raises(StateError):  # performance not yet happened
        hospitality.fulfil_booking(house, ACTOR, "B1", on="2026-09-30")
    with pytest.raises(StateError):  # balance outstanding
        hospitality.fulfil_booking(house, ACTOR, "B1", on="2026-10-01")
    booking = hospitality.get_booking(house, "B1")
    hospitality.record_payment(
        house,
        ACTOR,
        "B1",
        kind="balance",
        amount_cents=int(booking["balance_cents"]),
        paid_on="2026-09-15",
        reference="BAL",
    )
    fulfilled = hospitality.fulfil_booking(house, ACTOR, "B1", on="2026-10-01", actual_guests=11)
    assert fulfilled["status"] == "fulfilled"
    assert fulfilled["actual_guests"] == 11
    with pytest.raises(StateError):  # closed for add-ons
        hospitality.add_addon(house, ACTOR, "B1", kind="host", quantity=1, unit_price_cents=100)
    book(house, "B2", space_code="LOUNGE", organisation="Beta plc")
    confirmed(house, "B2")
    no_show = hospitality.mark_no_show(house, ACTOR, "B2", on="2026-10-02", note="never arrived")
    assert no_show["status"] == "no_show"
    assert int(no_show["balance_cents"]) > 0
    # The balance stays collectable after a no-show.
    settled = hospitality.record_payment(
        house,
        ACTOR,
        "B2",
        kind="balance",
        amount_cents=int(no_show["balance_cents"]),
        paid_on="2026-10-10",
        reference="LATE",
    )
    assert settled["balance_cents"] == 0


def test_space_status_blocked_by_live_booking(house: sqlite3.Connection) -> None:
    book(house)
    confirmed(house)
    with pytest.raises(StateError):
        hospitality.set_space_status(house, ACTOR, "GRAND", "SUITE", "maintenance")
    hospitality.set_package_status(house, ACTOR, "PREM", "withdrawn")
    book(house, "B2", space_code="LOUNGE", package_code="STD")
    hospitality.set_package_status(house, ACTOR, "STD", "withdrawn")
    with pytest.raises(StateError):  # withdrawn package cannot be held
        hospitality.hold_booking(house, ACTOR, "B2", on="2026-08-05")


def test_reports(house: sqlite3.Connection) -> None:
    book(house, "B1")
    confirmed(house, "B1")  # recognised, balance due 2022-09-20
    book(house, "B2", space_code="LOUNGE", organisation="Beta plc")
    hospitality.hold_booking(house, ACTOR, "B2", on="2026-08-02", hold_days=10)
    book(
        house,
        "B3",
        performance_id=3,
        organisation="Gamma LLP",
        deposit_due_on="2026-10-01",
        balance_due_on="2026-11-01",
    )
    pipeline = hospitality.pipeline_report(house, on="2026-08-05")
    assert pipeline["by_status"]["confirmed"]["bookings"] == 1
    assert pipeline["by_status"]["provisional"]["bookings"] == 1
    assert pipeline["by_status"]["enquiry"]["bookings"] == 1
    assert pipeline["holds_expiring_within_7d"] == ["B2"]
    revenue = hospitality.revenue_report(house)
    assert revenue["recognised_cents"] == 253_000
    assert revenue["by_package"][0]["package_code"] == "PREM"
    assert revenue["by_month"] == [
        {
            "month": "2026-10",
            "bookings": 1,
            "guests": 12,
            "total_cents": 253_000,
            "paid_cents": 63_250,
            "balance_cents": 189_750,
        }
    ]
    assert revenue["pipeline_value_cents"] > 0
    outstanding = hospitality.outstanding_report(house, on="2026-09-21")
    # B1 (confirmed) and B2 (provisional) both miss the 2022-09-20 deadline.
    assert outstanding["overdue_balance_count"] == 2
    assert outstanding["overdue_balance_cents"] == 189_750 + 220_000
    assert outstanding["overdue_deposit_cents"] > 0  # B2 never paid deposit
    utilisation = hospitality.utilisation_report(house, from_on="2026-10-01", to_on="2026-10-31")
    suite = next(s for s in utilisation["spaces"] if s["space_code"] == "SUITE")
    assert suite["available_performances"] == 2
    assert suite["booked_performances"] == 1
    assert suite["utilisation_bp"] == 5000
    # Cancel the enquiry-free provisional after paying its deposit.
    hospitality.record_payment(
        house,
        ACTOR,
        "B2",
        kind="deposit",
        amount_cents=int(hospitality.get_booking(house, "B2")["deposit_due_cents"]),
        paid_on="2026-08-10",
        reference="DEP-B2",
    )
    hospitality.cancel_booking(
        house,
        ACTOR,
        "B2",
        on="2026-09-01",
        reason="budget cut",
        refund_approved_by=APPROVER,
    )
    refunds = hospitality.refunds_report(house)
    assert refunds["cancellations"] == 1
    assert refunds["by_tier"][0]["refund_bp"] == 9000
    assert refunds["refund_outstanding_cents"] == refunds["refund_due_cents"]
    digest = hospitality.digest(house, on="2026-09-21")
    assert digest["overdue_balance_count"] == 1
    assert digest["refund_outstanding_cents"] > 0
    assert [u["code"] for u in digest["upcoming_30d"]] == ["B1"]
    assert len(hospitality.list_bookings(house, organisation="acme")) == 1
    assert len(hospitality.list_bookings(house, status="confirmed")) == 1


def test_cli_round_trip(run: Callable[..., int], capsys: pytest.CaptureFixture[str]) -> None:
    assert run("venue", "add", "grand", "Grand Theatre") == 0
    assert run("stage", "add", "GRAND", "main", "Main House") == 0
    assert run("production", "add", "hamlet", "Hamlet") == 0
    assert run("production", "status", "HAMLET", "approved") == 0
    assert run("performance", "add", "HAMLET", "GRAND", "MAIN", "2026-10-01T19:30") == 0
    assert (
        run(
            "hospitality",
            "space-add",
            "GRAND",
            "suite",
            "Royal Suite",
            "20",
            "--hire-fee",
            "500",
        )
        == 0
    )
    assert (
        run(
            "hospitality",
            "package-add",
            "prem",
            "Premium Night",
            "150",
            "30",
            "2026-09-01",
            "--min-guests",
            "8",
            "--production",
            "HAMLET",
            "--valid-to",
            "2026-12-31",
            "--tax-percent",
            "10",
        )
        == 0
    )
    assert run("hospitality", "package-status", "PREM", "on_sale") == 0
    assert (
        run(
            "hospitality",
            "booking-add",
            "B1",
            "GRAND",
            "SUITE",
            "PREM",
            "1",
            "Acme Ltd",
            "Jo Bloggs",
            "12",
            "2026-08-15",
            "2026-09-20",
            "--enquiry-on",
            "2026-08-01",
        )
        == 0
    )
    out = capsys.readouterr().out
    assert "total $2530.00" in out
    assert run("hospitality", "hold", "B1", "2026-08-02", "--hold-days", "30") == 0
    assert run("hospitality", "pay", "B1", "deposit", "632.50", "2026-08-10", "DEP-1") == 0
    assert run("hospitality", "confirm", "B1", "2026-08-11") == 0
    assert run("hospitality", "invoice-issue", "B1", "2026-08-12", "2026-09-20") == 0
    out = capsys.readouterr().out
    assert "INV-2026-0001" in out
    assert run("hospitality", "outstanding", "2026-09-01") == 0
    assert run("hospitality", "outstanding", "2026-09-21") == 1  # overdue balance
    assert run("hospitality", "digest", "2026-09-21") == 1
    assert run("hospitality", "bookings", "--status", "confirmed") == 0
    assert run("hospitality", "booking-show", "B1") == 0
    assert run("hospitality", "pipeline", "2026-08-05") == 0
    assert run("hospitality", "revenue") == 0
    assert run("hospitality", "utilisation", "2026-10-01", "2026-10-31") == 0
    assert run("hospitality", "refunds") == 0
    assert run("hospitality", "spaces", "GRAND") == 0
    assert run("hospitality", "packages") == 0
    assert run("hospitality", "invoices") == 0
    assert run("hospitality", "payments", "B1") == 0


def test_migration_and_export(house: sqlite3.Connection, tmp_path: Path) -> None:
    assert SCHEMA_VERSION >= 66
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
            "hospitality_spaces",
            "hospitality_packages",
            "hospitality_bookings",
            "hospitality_payments",
            "hospitality_addons",
            "hospitality_requirements",
            "hospitality_invoices",
        } <= tables
    finally:
        conn.close()
    from cuelight import portability

    book(house)
    target = tmp_path / "export.json"
    result = portability.export_to_file(house, ACTOR, target)
    payload = json.loads(target.read_text())
    assert result["counts"]["hospitality_spaces"] == 2
    assert payload["tables"]["hospitality_bookings"][0]["total_cents"] == 253_000


def test_cli_lifecycle_commands(run: Callable[..., int]) -> None:
    assert run("venue", "add", "grand", "Grand Theatre") == 0
    assert run("stage", "add", "GRAND", "main", "Main House") == 0
    assert run("production", "add", "hamlet", "Hamlet") == 0
    assert run("production", "status", "HAMLET", "approved") == 0
    assert run("performance", "add", "HAMLET", "GRAND", "MAIN", "2026-10-01T19:30") == 0
    assert run("performance", "add", "HAMLET", "GRAND", "MAIN", "2026-10-02T19:30") == 0
    assert (
        run(
            "hospitality",
            "space-add",
            "GRAND",
            "suite",
            "Royal Suite",
            "20",
            "--hire-fee",
            "500",
        )
        == 0
    )
    assert (
        run(
            "hospitality",
            "space-add",
            "GRAND",
            "lounge",
            "Circle Lounge",
            "40",
            "--kind",
            "lounge",
            "--hire-fee",
            "200",
        )
        == 0
    )
    assert run("hospitality", "space-fee", "GRAND", "LOUNGE", "250") == 0
    assert (
        run(
            "hospitality",
            "package-add",
            "prem",
            "Premium Night",
            "150",
            "30",
            "2026-09-01",
            "--min-guests",
            "8",
            "--tax-percent",
            "10",
        )
        == 0
    )
    assert run("hospitality", "package-price", "PREM", "160") == 0
    assert run("hospitality", "package-status", "PREM", "on_sale") == 0
    # B1: enquiry -> hold -> extend -> guests/add-on/requirement -> cancel.
    assert (
        run(
            "hospitality",
            "booking-add",
            "B1",
            "GRAND",
            "SUITE",
            "PREM",
            "1",
            "Acme Ltd",
            "Jo Bloggs",
            "12",
            "2026-08-15",
            "2026-09-20",
            "--enquiry-on",
            "2026-08-01",
        )
        == 0
    )
    assert run("hospitality", "hold", "B1", "2026-08-02", "--hold-days", "10") == 0
    assert run("hospitality", "hold-extend", "B1", "2026-08-05", "20") == 0
    assert run("hospitality", "guests", "B1", "14", "2026-08-06") == 0
    assert (
        run(
            "hospitality",
            "addon-add",
            "B1",
            "champagne",
            "4",
            "90",
            "--added-on",
            "2026-08-06",
        )
        == 0
    )
    assert run("hospitality", "addon-remove", "B1", "1", "2026-08-07", "cut back") == 0
    assert (
        run(
            "hospitality",
            "requirement-set",
            "B1",
            "dietary",
            "vegetarian",
            "3",
            "--on",
            "2026-08-07",
        )
        == 0
    )
    assert (
        run(
            "hospitality",
            "requirement-remove",
            "B1",
            "dietary",
            "vegetarian",
            "--on",
            "2026-08-08",
        )
        == 0
    )
    # Total is (14*160 + 500) * 1.1 = $3014; deposit 25% = $753.50.
    assert run("hospitality", "pay", "B1", "deposit", "753.50", "2026-08-10", "DEP-1") == 0
    assert run("hospitality", "invoice-issue", "B1", "2026-08-11", "2026-09-20") == 0
    assert run("hospitality", "invoice-void", "INV-2026-0001", "reprice", "Finance Lead") == 0
    assert (
        run(
            "hospitality",
            "cancel",
            "B1",
            "2026-09-01",
            "budget cut",
            "--refund-approved-by",
            "Finance Lead",
        )
        == 0
    )
    assert run("hospitality", "refunds") == 1  # refund outstanding
    assert (
        run(
            "hospitality",
            "pay",
            "B1",
            "refund",
            "678.15",
            "2026-09-02",
            "REF-1",
            "--approved-by",
            "Finance Lead",
            "--reason",
            "cancellation",
        )
        == 0
    )
    assert run("hospitality", "refunds") == 0
    # B2: full run to fulfilment; B3: no-show; B4: hold expires.
    assert (
        run(
            "hospitality",
            "booking-add",
            "B2",
            "GRAND",
            "LOUNGE",
            "PREM",
            "1",
            "Beta plc",
            "Al Smith",
            "10",
            "2026-08-15",
            "2026-09-20",
            "--enquiry-on",
            "2026-08-01",
        )
        == 0
    )
    assert run("hospitality", "hold", "B2", "2026-08-02", "--hold-days", "30") == 0
    # Total (10*160 + 250) * 1.1 = $2035; deposit $508.75, balance $1526.25.
    assert run("hospitality", "pay", "B2", "deposit", "508.75", "2026-08-10", "DEP-2") == 0
    assert run("hospitality", "confirm", "B2", "2026-08-11") == 0
    assert run("hospitality", "pay", "B2", "balance", "1526.25", "2026-09-01", "BAL-2") == 0
    assert run("hospitality", "fulfil", "B2", "2026-10-01", "--actual-guests", "9") == 0
    assert (
        run(
            "hospitality",
            "booking-add",
            "B3",
            "GRAND",
            "SUITE",
            "PREM",
            "2",
            "Gamma LLP",
            "Cy Jones",
            "10",
            "2026-08-15",
            "2026-09-20",
            "--enquiry-on",
            "2026-08-01",
        )
        == 0
    )
    assert run("hospitality", "hold", "B3", "2026-08-02", "--hold-days", "30") == 0
    # Total (10*160 + 500) * 1.1 = $2310; deposit $577.50.
    assert run("hospitality", "pay", "B3", "deposit", "577.50", "2026-08-10", "DEP-3") == 0
    assert run("hospitality", "confirm", "B3", "2026-08-11") == 0
    assert run("hospitality", "no-show", "B3", "2026-10-03") == 1  # balance owed
    assert (
        run(
            "hospitality",
            "booking-add",
            "B4",
            "GRAND",
            "LOUNGE",
            "PREM",
            "2",
            "Delta Inc",
            "Di Ray",
            "10",
            "2026-08-15",
            "2026-09-20",
            "--enquiry-on",
            "2026-08-01",
        )
        == 0
    )
    assert run("hospitality", "hold", "B4", "2026-08-02", "--hold-days", "5") == 0
    assert run("hospitality", "expire-holds", "2026-08-10") == 1  # one released
    assert run("hospitality", "space-status", "GRAND", "LOUNGE", "maintenance") == 0
    assert run("hospitality", "bookings", "--organisation", "acme") == 0
    assert run("hospitality", "invoices", "--kind", "credit_note") == 0
