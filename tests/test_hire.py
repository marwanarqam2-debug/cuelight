"""Venue hire: quotes, conflicts, deposits, cancellation fees, reports."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable

import pytest

from cuelight import hire
from cuelight.errors import ConflictError, NotFoundError, StateError, ValidationError
from tests.conftest import ACTOR
from tests.test_show import add_performance, make_house


def make_space(conn: sqlite3.Connection, **overrides: object) -> dict:
    kwargs: dict = {
        "venue_code": "GRAND",
        "code": "FOYER",
        "name": "Grand Foyer",
        "kind": "foyer",
        "capacity": 200,
        "hourly_rate_cents": 10_000,
        "day_rate_cents": 80_000,
        "min_hours": 3,
    }
    kwargs.update(overrides)
    return hire.add_space(conn, ACTOR, **kwargs)


def make_client(conn: sqlite3.Connection, **overrides: object) -> dict:
    kwargs: dict = {
        "code": "ACME",
        "name": "Acme Ltd",
        "kind": "company",
        "email": "events@acme.example",
        "discount_bp": 1000,
    }
    kwargs.update(overrides)
    return hire.add_client(conn, ACTOR, **kwargs)


def make_booking(conn: sqlite3.Connection, **overrides: object) -> dict:
    kwargs: dict = {
        "code": "HIRE-1",
        "venue_code": "GRAND",
        "space_code": "FOYER",
        "client_code": "ACME",
        "title": "Product launch",
        "starts_at": "2026-11-10T18:00",
        "ends_at": "2026-11-10T22:30",
        "attendees": 120,
    }
    kwargs.update(overrides)
    return hire.add_booking(conn, ACTOR, **kwargs)


def test_space_and_client_rules(conn: sqlite3.Connection) -> None:
    make_house(conn)
    space = make_space(conn)
    assert space["status"] == "active"
    assert space["live_bookings"] == 0
    with pytest.raises(ConflictError):
        make_space(conn)
    with pytest.raises(ValidationError):  # no rate at all
        make_space(conn, code="BAR", hourly_rate_cents=0, day_rate_cents=0)
    with pytest.raises(ValidationError):
        make_space(conn, code="BAR", kind="roof")
    with pytest.raises(NotFoundError):
        make_space(conn, code="BAR", venue_code="NOWHERE")
    with pytest.raises(NotFoundError):
        hire.get_space(conn, "GRAND", "NOPE")
    client = make_client(conn)
    assert client["bookings"] == 0
    with pytest.raises(ConflictError):
        make_client(conn)
    with pytest.raises(ValidationError):
        make_client(conn, code="BAD", email="not-an-email")
    with pytest.raises(ValidationError):
        make_client(conn, code="BAD2", discount_bp=10_001)
    assert [c["code"] for c in hire.list_clients(conn, kind="company")] == ["ACME"]
    assert hire.list_clients(conn, kind="charity") == []
    assert [s["code"] for s in hire.list_spaces(conn, venue_code="GRAND")] == ["FOYER"]
    assert hire.list_spaces(conn, kind="bar") == []


def test_quote_hourly_minimum_and_discount(conn: sqlite3.Connection) -> None:
    make_house(conn)
    make_space(conn)
    make_client(conn)
    booking = make_booking(conn)
    # 4.5 hours rounds up to 5 billable hours at $100 = $500 gross,
    # less the client's 10% discount = $450; deposit 25% = $112.50.
    assert booking["billable_units"] == 5
    assert booking["gross_cents"] == 50_000
    assert booking["discount_cents"] == 5_000
    assert booking["total_cents"] == 45_000
    assert booking["deposit_due_cents"] == 11_250
    assert booking["balance_cents"] == 45_000
    assert booking["status"] == "enquiry"
    short = make_booking(
        conn, code="HIRE-2", starts_at="2026-11-12T10:00", ends_at="2026-11-12T11:00"
    )
    # One hour still bills the three-hour minimum.
    assert short["billable_units"] == 3
    assert short["gross_cents"] == 30_000


def test_quote_day_basis_and_capacity(conn: sqlite3.Connection) -> None:
    make_house(conn)
    make_space(conn)
    make_client(conn, discount_bp=0)
    booking = make_booking(
        conn,
        starts_at="2026-11-10T09:00",
        ends_at="2026-11-11T15:00",
        rate_basis="day",
    )
    # 30 hours is three part-days of twelve.
    assert booking["billable_units"] == 3
    assert booking["total_cents"] == 240_000
    with pytest.raises(ConflictError):  # over capacity
        make_booking(conn, code="HIRE-9", attendees=201)
    with pytest.raises(ValidationError):  # inverted window
        make_booking(conn, code="HIRE-9", starts_at="2026-11-10T22:00", ends_at="2026-11-10T18:00")
    with pytest.raises(ConflictError):
        make_booking(conn)  # duplicate code
    with pytest.raises(NotFoundError):
        hire.get_booking(conn, "NOPE")


def test_day_rate_missing_refused(conn: sqlite3.Connection) -> None:
    make_house(conn)
    make_space(conn, day_rate_cents=0)
    make_client(conn)
    with pytest.raises(ValidationError):
        make_booking(conn, rate_basis="day")


def test_extras_refresh_total_and_deposit(conn: sqlite3.Connection) -> None:
    make_house(conn)
    make_space(conn)
    make_client(conn)
    make_booking(conn)
    booking = hire.add_extra(
        conn,
        ACTOR,
        "HIRE-1",
        kind="staffing",
        description="Two ushers",
        quantity=2,
        unit_cents=15_000,
    )
    assert booking["extras_cents"] == 30_000
    assert booking["total_cents"] == 75_000
    assert booking["deposit_due_cents"] == 18_750
    extra_id = int(booking["extras"][0]["id"])
    booking = hire.remove_extra(conn, ACTOR, "HIRE-1", extra_id)
    assert booking["total_cents"] == 45_000
    with pytest.raises(NotFoundError):
        hire.remove_extra(conn, ACTOR, "HIRE-1", extra_id)
    with pytest.raises(ValidationError):
        hire.add_extra(conn, ACTOR, "HIRE-1", kind="pyro", description="x", unit_cents=100)


def test_lifecycle_deposit_gate_and_completion(conn: sqlite3.Connection) -> None:
    make_house(conn)
    make_space(conn)
    make_client(conn)
    make_booking(conn)
    with pytest.raises(StateError):  # cannot skip provisional
        hire.set_booking_status(conn, ACTOR, "HIRE-1", "confirmed")
    booking = hire.set_booking_status(conn, ACTOR, "HIRE-1", "provisional")
    assert booking["status"] == "provisional"
    with pytest.raises(StateError):  # deposit unpaid
        hire.set_booking_status(conn, ACTOR, "HIRE-1", "confirmed")
    booking = hire.record_payment(conn, ACTOR, "HIRE-1", amount_cents=11_250, paid_on="2026-10-01")
    assert booking["payments"][0]["kind"] == "deposit"
    assert booking["deposit_outstanding_cents"] == 0
    booking = hire.set_booking_status(conn, ACTOR, "HIRE-1", "confirmed")
    assert booking["status"] == "confirmed"
    with pytest.raises(ConflictError):  # overpayment
        hire.record_payment(conn, ACTOR, "HIRE-1", amount_cents=99_999, paid_on="2026-10-02")
    with pytest.raises(ValidationError):  # completion needs as_of
        hire.set_booking_status(conn, ACTOR, "HIRE-1", "completed")
    with pytest.raises(StateError):  # not finished yet
        hire.set_booking_status(conn, ACTOR, "HIRE-1", "completed", as_of="2026-11-10T20:00")
    with pytest.raises(StateError):  # balance outstanding
        hire.set_booking_status(conn, ACTOR, "HIRE-1", "completed", as_of="2026-11-10T23:00")
    booking = hire.record_payment(conn, ACTOR, "HIRE-1", amount_cents=33_750, paid_on="2026-11-09")
    assert booking["payments"][-1]["kind"] == "balance"
    assert booking["balance_cents"] == 0
    booking = hire.set_booking_status(conn, ACTOR, "HIRE-1", "completed", as_of="2026-11-10T23:00")
    assert booking["status"] == "completed"
    with pytest.raises(StateError):  # extras closed
        hire.add_extra(conn, ACTOR, "HIRE-1", kind="cleaning", description="x", unit_cents=100)
    client = hire.get_client(conn, "ACME")
    assert client["completed_value_cents"] == 45_000


def test_space_clash_between_live_bookings(conn: sqlite3.Connection) -> None:
    make_house(conn)
    make_space(conn)
    make_client(conn)
    make_booking(conn)
    make_booking(
        conn,
        code="HIRE-2",
        starts_at="2026-11-10T20:00",
        ends_at="2026-11-10T23:00",
    )
    hire.set_booking_status(conn, ACTOR, "HIRE-1", "provisional")
    with pytest.raises(ConflictError):
        hire.set_booking_status(conn, ACTOR, "HIRE-2", "provisional")
    # Back-to-back is fine.
    make_booking(
        conn,
        code="HIRE-3",
        starts_at="2026-11-10T22:30",
        ends_at="2026-11-11T01:00",
    )
    booking = hire.set_booking_status(conn, ACTOR, "HIRE-3", "provisional")
    assert booking["status"] == "provisional"
    with pytest.raises(ConflictError):  # space cannot retire under live bookings
        hire.set_space_status(conn, ACTOR, "GRAND", "FOYER", "inactive")


def test_performance_clash_on_stage_space(conn: sqlite3.Connection) -> None:
    make_house(conn)
    make_space(
        conn,
        code="MAIN-HIRE",
        name="Main House hire",
        kind="stage",
        stage_code="MAIN",
        capacity=0,
    )
    make_client(conn)
    add_performance(conn, "2026-11-10T19:30")  # doors 18:45, runtime 120m
    make_booking(
        conn,
        space_code="MAIN-HIRE",
        starts_at="2026-11-10T16:00",
        ends_at="2026-11-10T19:00",
    )
    with pytest.raises(ConflictError):
        hire.set_booking_status(conn, ACTOR, "HIRE-1", "provisional")
    # After curtain-down (21:30) the stage is free.
    make_booking(
        conn,
        code="HIRE-2",
        space_code="MAIN-HIRE",
        starts_at="2026-11-10T21:30",
        ends_at="2026-11-10T23:30",
    )
    booking = hire.set_booking_status(conn, ACTOR, "HIRE-2", "provisional")
    assert booking["status"] == "provisional"


@pytest.mark.parametrize(
    ("as_of", "expected_fee"),
    [
        ("2026-10-01T09:00", 0),  # 40 days notice: free
        ("2026-10-20T09:00", 11_250),  # 21 days: 25% of $450
        ("2026-11-01T09:00", 22_500),  # 9 days: 50%
        ("2026-11-09T09:00", 45_000),  # 1 day: full total
    ],
)
def test_cancellation_fee_scale(conn: sqlite3.Connection, as_of: str, expected_fee: int) -> None:
    make_house(conn)
    make_space(conn)
    make_client(conn)
    make_booking(conn)
    hire.set_booking_status(conn, ACTOR, "HIRE-1", "provisional")
    hire.record_payment(conn, ACTOR, "HIRE-1", amount_cents=20_000, paid_on="2026-09-15")
    booking = hire.set_booking_status(
        conn, ACTOR, "HIRE-1", "cancelled", as_of=as_of, reason="Client pulled out"
    )
    assert booking["cancellation_fee_cents"] == expected_fee
    assert booking["refund_due_cents"] == max(0, 20_000 - expected_fee)
    with pytest.raises(StateError):  # cancelled takes no payments
        hire.record_payment(conn, ACTOR, "HIRE-1", amount_cents=100, paid_on="2026-11-01")


def test_cancellation_needs_reason_and_as_of(conn: sqlite3.Connection) -> None:
    make_house(conn)
    make_space(conn)
    make_client(conn)
    make_booking(conn)
    with pytest.raises(ValidationError):
        hire.set_booking_status(conn, ACTOR, "HIRE-1", "cancelled", as_of="2026-10-01T09:00")
    with pytest.raises(ValidationError):
        hire.set_booking_status(conn, ACTOR, "HIRE-1", "cancelled", reason="x")
    booking = hire.set_booking_status(
        conn, ACTOR, "HIRE-1", "cancelled", as_of="2026-11-09T09:00", reason="No budget"
    )
    # An enquiry cancels free however late.
    assert booking["cancellation_fee_cents"] == 0


def test_refunds_capped_and_reduce_refund_due(conn: sqlite3.Connection) -> None:
    make_house(conn)
    make_space(conn)
    make_client(conn)
    make_booking(conn)
    hire.set_booking_status(conn, ACTOR, "HIRE-1", "provisional")
    hire.record_payment(conn, ACTOR, "HIRE-1", amount_cents=20_000, paid_on="2026-09-15")
    with pytest.raises(ConflictError):
        hire.record_payment(
            conn, ACTOR, "HIRE-1", amount_cents=20_001, paid_on="2026-09-16", refund=True
        )
    booking = hire.set_booking_status(
        conn, ACTOR, "HIRE-1", "cancelled", as_of="2026-10-01T09:00", reason="Moved"
    )
    assert booking["refund_due_cents"] == 20_000
    booking = hire.record_payment(
        conn, ACTOR, "HIRE-1", amount_cents=20_000, paid_on="2026-10-02", refund=True
    )
    assert booking["refund_due_cents"] == 0
    assert booking["paid_cents"] == 0
    assert booking["payments"][-1]["kind"] == "refund"


def test_reports(conn: sqlite3.Connection) -> None:
    make_house(conn)
    make_space(conn)
    make_space(conn, code="STUDIO", name="Studio", kind="studio", capacity=40)
    make_client(conn)
    make_booking(conn)
    hire.set_booking_status(conn, ACTOR, "HIRE-1", "provisional")
    make_booking(
        conn,
        code="HIRE-2",
        space_code="STUDIO",
        starts_at="2026-11-20T10:00",
        ends_at="2026-11-20T14:00",
        attendees=30,
    )
    hire.set_booking_status(conn, ACTOR, "HIRE-2", "provisional")
    hire.record_payment(conn, ACTOR, "HIRE-2", amount_cents=5_000, paid_on="2026-10-01")

    report = hire.utilisation_report(conn, since="2026-11-01", until="2026-11-30")
    assert report["total_bookings"] == 2
    foyer = next(s for s in report["spaces"] if s["space_code"] == "FOYER")
    assert foyer["booked_hours"] == 4.5
    assert foyer["revenue_cents"] == 45_000
    with pytest.raises(ValidationError):
        hire.utilisation_report(conn, since="2026-12-01", until="2026-11-01")

    outstanding = hire.outstanding_report(conn)
    assert len(outstanding["bookings"]) == 2
    assert outstanding["total_outstanding_cents"] == 45_000 + 31_000
    assert outstanding["deposit_outstanding_cents"] == 11_250 + 4_000

    upcoming = hire.upcoming_report(conn, as_of="2026-11-01T09:00", days=30)
    assert [b["code"] for b in upcoming["bookings"]] == ["HIRE-1", "HIRE-2"]
    assert upcoming["expected_revenue_cents"] == 45_000 + 36_000
    assert hire.list_bookings(conn, status="provisional", client_code="ACME")
    assert hire.list_bookings(conn, venue_code="GRAND")


def test_cli_hire_flow(run: Callable[..., int], capsys: pytest.CaptureFixture[str]) -> None:
    assert run("venue", "add", "grand", "Grand Theatre") == 0
    assert (
        run(
            "hire",
            "space-add",
            "GRAND",
            "FOYER",
            "Grand Foyer",
            "foyer",
            "--capacity",
            "200",
            "--hourly-rate",
            "100",
            "--day-rate",
            "800",
            "--min-hours",
            "3",
        )
        == 0
    )
    assert (
        run(
            "hire",
            "client-add",
            "ACME",
            "Acme Ltd",
            "--email",
            "events@acme.example",
            "--discount",
            "10",
        )
        == 0
    )
    assert (
        run(
            "hire",
            "booking-add",
            "HIRE-1",
            "GRAND",
            "FOYER",
            "ACME",
            "Product launch",
            "2026-11-10T18:00",
            "2026-11-10T22:30",
            "--attendees",
            "120",
        )
        == 0
    )
    out = capsys.readouterr().out
    assert "$450.00" in out
    assert run("hire", "booking-status", "HIRE-1", "provisional") == 0
    assert run("hire", "pay", "HIRE-1", "112.50", "2026-10-01") == 0
    assert run("hire", "booking-status", "HIRE-1", "confirmed") == 0
    assert run("hire", "extra-add", "HIRE-1", "catering", "Canapes", "25", "--quantity", "4") == 0
    assert run("hire", "booking-show", "HIRE-1") == 0
    assert run("hire", "booking-list", "--status", "confirmed") == 0
    assert run("hire", "space-list", "--venue", "GRAND") == 0
    assert run("hire", "client-list") == 0
    assert (
        run("hire", "report", "utilisation", "--since", "2026-11-01", "--until", "2026-11-30") == 0
    )
    assert run("hire", "report", "outstanding") == 0
    assert run("hire", "report", "upcoming", "--as-of", "2026-11-01T09:00") == 0
    assert run("hire", "report", "utilisation") == 2
    assert run("hire", "report", "upcoming") == 2
    assert run("hire", "refund", "HIRE-1", "10", "2026-10-05") == 0
    assert (
        run(
            "hire",
            "booking-status",
            "HIRE-1",
            "cancelled",
            "--as-of",
            "2026-10-06T09:00",
            "--reason",
            "Moved",
        )
        == 0
    )
    assert run("hire", "space-status", "GRAND", "FOYER", "inactive") == 0
    capsys.readouterr()
