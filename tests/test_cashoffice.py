"""Cash office: tills, variance sign-off, banking, card settlement."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable
from pathlib import Path

import pytest

from cuelight import boxoffice, cashoffice, portability, venues
from cuelight.db import MIGRATIONS, SCHEMA_VERSION, current_version
from cuelight.errors import ConflictError, NotFoundError, StateError, ValidationError
from tests.conftest import ACTOR
from tests.test_boxoffice import make_house


@pytest.fixture
def house(conn: sqlite3.Connection) -> sqlite3.Connection:
    make_house(conn)
    return conn


def open_till(conn: sqlite3.Connection, code: str = "t1", **overrides: object) -> dict:
    values: dict[str, object] = {
        "code": code,
        "venue_code": "GRAND",
        "operator_name": "Nora Till",
        "till_label": "BOX1",
        "business_on": "2026-10-01",
        "opened_at": "2026-10-01T17:00",
        "opening_float_cents": 10_000,
    }
    values.update(overrides)
    return cashoffice.open_session(conn, ACTOR, **values)  # type: ignore[arg-type]


def move(
    conn: sqlite3.Connection,
    code: str,
    kind: str,
    amount: int,
    *,
    session: str = "T1",
    **overrides: object,
) -> dict:
    values: dict[str, object] = {
        "code": code,
        "kind": kind,
        "amount_cents": amount,
        "occurred_at": "2026-10-01T18:00",
    }
    values.update(overrides)
    return cashoffice.add_movement(conn, ACTOR, session, **values)  # type: ignore[arg-type]


def traded_till(conn: sqlite3.Connection) -> dict:
    """Float $100; cash takings $250, card $400, voucher $30 in;
    cash refund $25, safe drop $200, card refund $50."""
    open_till(conn)
    move(conn, "m1", "pay_in", 25_000)
    move(conn, "m2", "pay_in", 40_000, tender="card")
    move(conn, "m3", "pay_in", 3_000, tender="voucher")
    move(conn, "m4", "refund_payout", 2_500, reference="ORD-9")
    move(conn, "m5", "safe_drop", 20_000, reference="SAFE-1")
    return move(conn, "m6", "refund_payout", 5_000, tender="card", reference="ORD-10")


def closed_till(
    conn: sqlite3.Connection,
    code: str = "t1",
    *,
    operator: str = "Nora Till",
    till: str = "BOX1",
    cash_in: int = 25_000,
    counted_cash: int = 35_000,
) -> dict:
    open_till(conn, code, operator_name=operator, till_label=till)
    if cash_in:
        move(conn, f"{code}-in", "pay_in", cash_in, session=code.upper())
    cashoffice.count_session(
        conn,
        ACTOR,
        code.upper(),
        counted_cents={"cash": counted_cash},
        counted_at="2026-10-01T22:30",
        explanation="Counted twice with the duty manager.",
    )
    cashoffice.sign_off_session(
        conn,
        ACTOR,
        code.upper(),
        signer_name="Marta Manager",
        signed_off_at="2026-10-01T22:40",
    )
    return cashoffice.close_session(conn, ACTOR, code.upper(), closed_at="2026-10-01T22:45")


# ------------------------------------------------------------- arithmetic


def test_expected_and_variance_arithmetic(house: sqlite3.Connection) -> None:
    expected = cashoffice.compute_expected(
        10_000,
        [
            {"kind": "pay_in", "tender": "cash", "amount_cents": 25_000},
            {"kind": "pay_out", "tender": "cash", "amount_cents": 1_000},
            {"kind": "safe_drop", "tender": "cash", "amount_cents": 20_000},
            {"kind": "pay_in", "tender": "card", "amount_cents": 40_000},
            {"kind": "refund_payout", "tender": "card", "amount_cents": 5_000},
        ],
    )
    assert expected == {"cash": 14_000, "card": 35_000, "voucher": 0, "other": 0}
    variance = cashoffice.compute_variance(expected, {"cash": 13_900, "card": 35_600}, 500)
    assert variance["by_tender"]["cash"] == -100
    assert variance["by_tender"]["card"] == 600
    assert variance["total_cents"] == 500
    # Total sits on the threshold, but one tender exceeds it.
    assert variance["largest_tender_cents"] == 600
    assert variance["over_threshold"] is True
    calm = cashoffice.compute_variance(expected, dict(expected), 500)
    assert calm["total_cents"] == 0
    assert calm["over_threshold"] is False
    with pytest.raises(ValidationError):
        cashoffice.compute_expected(0, [{"kind": "steal", "tender": "cash", "amount_cents": 1}])


def test_settlement_figures_rounding() -> None:
    # 1.75% of $1,000.01 is $17.50 (1750.0175 cents rounds down).
    figures = cashoffice.settlement_figures(100_001, 175, 2_500)
    assert figures["fee_cents"] == 1_750
    assert figures["net_cents"] == 100_001 - 1_750 - 2_500
    # Half a cent rounds up: 2.5% of $1.00 is 2.5c -> 3c.
    assert cashoffice.settlement_figures(100, 250, 0)["fee_cents"] == 3
    negative = cashoffice.settlement_figures(1_000, 200, 5_000)
    assert negative["net_cents"] == 1_000 - 20 - 5_000
    with pytest.raises(ValidationError):
        cashoffice.settlement_figures(1_000, 10_001, 0)


# ---------------------------------------------------------------- sessions


def test_open_session_rules(house: sqlite3.Connection) -> None:
    session = open_till(house, performance_id=1)
    assert session["status"] == "open"
    assert session["expected_cents"]["cash"] == 10_000
    assert session["counted_cents"] is None
    assert session["variance"] is None
    assert session["production_code"] == "HAMLET"
    with pytest.raises(ConflictError, match="already exists"):
        open_till(house, operator_name="Other", till_label="BOX2")
    # Same operator, another till: still one live session.
    with pytest.raises(ConflictError, match="still live"):
        open_till(house, "t2", till_label="BOX2")
    # Same till, another operator (case-insensitive).
    with pytest.raises(ConflictError, match="still live"):
        open_till(house, "t2", operator_name="Pete Till", till_label="box1")
    with pytest.raises(ValidationError, match="business date"):
        open_till(
            house,
            "t2",
            operator_name="Pete Till",
            till_label="BOX2",
            opened_at="2026-10-02T17:00",
        )
    with pytest.raises(NotFoundError, match="performance"):
        open_till(
            house,
            "t2",
            operator_name="Pete Till",
            till_label="BOX2",
            performance_id=999,
        )
    with pytest.raises(ValidationError, match="business date"):
        open_till(
            house,
            "t2",
            operator_name="Pete Till",
            till_label="BOX2",
            business_on="2026-10-02",
            opened_at="2026-10-02T17:00",
            performance_id=1,
        )
    venues.add_venue(house, ACTOR, code="studio", name="Studio")
    with pytest.raises(ValidationError, match="different venue"):
        open_till(
            house,
            "t2",
            venue_code="STUDIO",
            operator_name="Pete Till",
            till_label="BOX2",
            performance_id=1,
        )
    with pytest.raises(ValidationError, match="actor"):
        cashoffice.open_session(
            house,
            "",
            code="t9",
            venue_code="GRAND",
            operator_name="X",
            till_label="BOX9",
            business_on="2026-10-01",
            opened_at="2026-10-01T17:00",
        )


def test_boxoffice_sales_are_informational(house: sqlite3.Connection) -> None:
    boxoffice.sell(
        house,
        ACTOR,
        performance_id=1,
        ticket_class_code="STANDARD",
        seat_refs=("STALLS:A3", "STALLS:A4"),
        buyer_name="Nora Buyer",
        now="2026-10-01T18:00",
    )
    session = open_till(house, performance_id=1)
    # Two $50 tickets show as order money, but expected cash is the
    # float alone: orders carry no tender split.
    assert session["boxoffice_sales_cents"] == 10_000
    assert session["expected_cents"] == {
        "cash": 10_000,
        "card": 0,
        "voucher": 0,
        "other": 0,
    }
    plain = open_till(house, "t2", operator_name="Pete Till", till_label="BOX2")
    assert plain["boxoffice_sales_cents"] is None


def test_movement_rules(house: sqlite3.Connection) -> None:
    session = traded_till(house)
    assert session["expected_cents"] == {
        "cash": 12_500,
        "card": 35_000,
        "voucher": 3_000,
        "other": 0,
    }
    assert session["movements_by_kind"]["pay_in"] == {
        "count": 3,
        "amount_cents": 68_000,
    }
    movements = cashoffice.list_movements(house, "T1")
    assert [item["code"] for item in movements] == [
        "M1",
        "M2",
        "M3",
        "M4",
        "M5",
        "M6",
    ]
    with pytest.raises(ConflictError, match="already exists"):
        move(house, "m1", "pay_in", 100)
    with pytest.raises(ValidationError, match="cash only"):
        move(house, "m7", "safe_drop", 100, tender="card", reference="S")
    with pytest.raises(ValidationError, match="reference"):
        move(house, "m7", "refund_payout", 100)
    with pytest.raises(ValidationError, match="reference"):
        move(house, "m7", "safe_drop", 100)
    # Safe drop beyond expected cash is refused, to the cent.
    with pytest.raises(ConflictError, match="below zero"):
        move(house, "m7", "safe_drop", 12_501, reference="SAFE-2")
    exact = move(house, "m7", "safe_drop", 12_500, reference="SAFE-2")
    assert exact["expected_cents"]["cash"] == 0
    with pytest.raises(ValidationError, match="predate"):
        move(house, "m8", "pay_in", 100, occurred_at="2026-10-01T16:59")
    with pytest.raises(ValidationError):
        move(house, "m8", "pay_in", 0)
    with pytest.raises(NotFoundError):
        move(house, "m8", "pay_in", 100, session="NOPE")


def test_count_close_within_threshold(house: sqlite3.Connection) -> None:
    traded_till(house)
    counted = cashoffice.count_session(
        house,
        ACTOR,
        "T1",
        counted_cents={"cash": 12_400, "card": 35_000, "voucher": 3_000},
        counted_at="2026-10-01T22:30",
    )
    assert counted["status"] == "counted"
    assert counted["variance"]["by_tender"]["cash"] == -100
    assert counted["variance"]["total_cents"] == -100
    assert counted["variance"]["over_threshold"] is False
    assert counted["bankable_cash_cents"] == 2_400
    # Movements stop once counted.
    with pytest.raises(StateError, match="open session"):
        move(house, "m9", "pay_in", 100)
    closed = cashoffice.close_session(house, ACTOR, "T1", closed_at="2026-10-01T22:45")
    assert closed["status"] == "closed"
    with pytest.raises(StateError, match="cannot be counted"):
        cashoffice.count_session(
            house, ACTOR, "T1", counted_cents={}, counted_at="2026-10-01T23:00"
        )
    with pytest.raises(StateError, match="count it before closing"):
        cashoffice.close_session(house, ACTOR, "T1", closed_at="2026-10-01T23:00")
    # The operator and till are free again after closing.
    again = open_till(house, "t2")
    assert again["status"] == "open"


def test_over_threshold_needs_explanation_and_signoff(
    house: sqlite3.Connection,
) -> None:
    traded_till(house)
    counted = cashoffice.count_session(
        house,
        ACTOR,
        "T1",
        counted_cents={"cash": 11_000, "card": 35_000, "voucher": 3_000},
        counted_at="2026-10-01T22:30",
    )
    assert counted["variance"]["total_cents"] == -1_500
    assert counted["variance"]["over_threshold"] is True
    with pytest.raises(StateError, match="unexplained"):
        cashoffice.close_session(house, ACTOR, "T1", closed_at="2026-10-01T22:45")
    with pytest.raises(StateError, match="explanation"):
        cashoffice.sign_off_session(
            house,
            ACTOR,
            "T1",
            signer_name="Marta Manager",
            signed_off_at="2026-10-01T22:40",
        )
    cashoffice.explain_variance(
        house, ACTOR, "T1", explanation="Two $20 notes stuck in the drawer runner."
    )
    with pytest.raises(StateError, match="sign-off"):
        cashoffice.close_session(house, ACTOR, "T1", closed_at="2026-10-01T22:45")
    with pytest.raises(ConflictError, match="own count"):
        cashoffice.sign_off_session(
            house,
            ACTOR,
            "T1",
            signer_name="nora till",
            signed_off_at="2026-10-01T22:40",
        )
    with pytest.raises(ValidationError, match="predate"):
        cashoffice.sign_off_session(
            house,
            ACTOR,
            "T1",
            signer_name="Marta Manager",
            signed_off_at="2026-10-01T22:29",
        )
    signed = cashoffice.sign_off_session(
        house,
        ACTOR,
        "T1",
        signer_name="Marta Manager",
        signed_off_at="2026-10-01T22:40",
    )
    assert signed["signer_name"] == "Marta Manager"
    closed = cashoffice.close_session(house, ACTOR, "T1", closed_at="2026-10-01T22:45")
    assert closed["status"] == "closed"
    assert closed["variance_explanation"].startswith("Two $20")


def test_recount_clears_signoff(house: sqlite3.Connection) -> None:
    traded_till(house)
    cashoffice.count_session(
        house,
        ACTOR,
        "T1",
        counted_cents={"cash": 11_000, "card": 35_000, "voucher": 3_000},
        counted_at="2026-10-01T22:30",
        explanation="Drawer runner.",
    )
    cashoffice.sign_off_session(
        house,
        ACTOR,
        "T1",
        signer_name="Marta Manager",
        signed_off_at="2026-10-01T22:40",
    )
    recounted = cashoffice.count_session(
        house,
        ACTOR,
        "T1",
        counted_cents={"cash": 12_500, "card": 35_000, "voucher": 3_000},
        counted_at="2026-10-01T22:50",
    )
    assert recounted["signer_name"] == ""
    assert recounted["variance_explanation"] == ""
    assert recounted["variance"]["total_cents"] == 0
    closed = cashoffice.close_session(house, ACTOR, "T1", closed_at="2026-10-01T23:00")
    assert closed["status"] == "closed"


def test_void_and_listing(house: sqlite3.Connection) -> None:
    open_till(house)
    move(house, "m1", "pay_in", 100)
    with pytest.raises(StateError, match="movements"):
        cashoffice.void_session(house, ACTOR, "T1", reason="Opened twice")
    open_till(house, "t2", operator_name="Pete Till", till_label="BOX2")
    voided = cashoffice.void_session(house, ACTOR, "T2", reason="Opened twice")
    assert voided["status"] == "void"
    with pytest.raises(StateError, match="cannot be voided"):
        cashoffice.void_session(house, ACTOR, "T2", reason="Again")
    assert [s["code"] for s in cashoffice.list_sessions(house, status="open")] == ["T1"]
    assert [s["code"] for s in cashoffice.list_sessions(house, operator_name="pete till")] == ["T2"]
    assert len(cashoffice.list_sessions(house, venue_code="GRAND")) == 2
    assert len(cashoffice.list_sessions(house, business_on="2026-10-01")) == 2
    with pytest.raises(ValidationError):
        cashoffice.list_sessions(house, status="lost")
    with pytest.raises(NotFoundError):
        cashoffice.get_session(house, "NOPE")


# ----------------------------------------------------------------- banking


def test_banking_sweeps_bankable_cash_once(house: sqlite3.Connection) -> None:
    first = closed_till(house)
    assert first["bankable_cash_cents"] == 25_000
    second = closed_till(
        house,
        "t2",
        operator="Pete Till",
        till="BOX2",
        cash_in=10_000,
        counted_cash=19_900,
    )
    assert second["bankable_cash_cents"] == 9_900
    batch = cashoffice.create_banking_batch(
        house,
        ACTOR,
        code="b1",
        venue_code="GRAND",
        bank_reference="DEP-100",
        deposit_on="2026-10-02",
        session_codes=["T1", "T2"],
    )
    assert batch["total_cents"] == 34_900
    assert batch["session_count"] == 2
    swept = {row["session_code"]: row for row in batch["sessions"]}
    assert swept["T1"]["banked_cents"] == 25_000
    assert swept["T1"]["retained_float_cents"] == 10_000
    assert swept["T2"]["retained_float_cents"] == 10_000
    assert cashoffice.get_session(house, "T1")["banking_batch_code"] == "B1"
    with pytest.raises(ConflictError, match="already banked"):
        cashoffice.create_banking_batch(
            house,
            ACTOR,
            code="b2",
            venue_code="GRAND",
            bank_reference="DEP-101",
            deposit_on="2026-10-03",
            session_codes=["T1"],
        )
    third = closed_till(house, "t3")
    with pytest.raises(ConflictError, match="already used"):
        cashoffice.create_banking_batch(
            house,
            ACTOR,
            code="b2",
            venue_code="GRAND",
            bank_reference="DEP-100",
            deposit_on="2026-10-03",
            session_codes=["T3"],
        )
    with pytest.raises(ValidationError, match="predate"):
        cashoffice.create_banking_batch(
            house,
            ACTOR,
            code="b2",
            venue_code="GRAND",
            bank_reference="DEP-102",
            deposit_on="2026-09-30",
            session_codes=["T3"],
        )
    assert third["code"] == "T3"
    assert [b["code"] for b in cashoffice.list_banking_batches(house)] == ["B1"]
    with pytest.raises(NotFoundError):
        cashoffice.get_banking_batch(house, "NOPE")


def test_banking_refusals(house: sqlite3.Connection) -> None:
    open_till(house)
    with pytest.raises(StateError, match="only closed"):
        cashoffice.create_banking_batch(
            house,
            ACTOR,
            code="b1",
            venue_code="GRAND",
            bank_reference="DEP-1",
            deposit_on="2026-10-02",
            session_codes=["T1"],
        )
    with pytest.raises(ValidationError, match="needs sessions"):
        cashoffice.create_banking_batch(
            house,
            ACTOR,
            code="b1",
            venue_code="GRAND",
            bank_reference="DEP-1",
            deposit_on="2026-10-02",
            session_codes=[],
        )
    with pytest.raises(ValidationError, match="twice"):
        cashoffice.create_banking_batch(
            house,
            ACTOR,
            code="b1",
            venue_code="GRAND",
            bank_reference="DEP-1",
            deposit_on="2026-10-02",
            session_codes=["T1", "t1"],
        )
    venues.add_venue(house, ACTOR, code="studio", name="Studio")
    closed = closed_till(house, "t2", operator="Pete Till", till="BOX2")
    assert closed["status"] == "closed"
    with pytest.raises(ValidationError, match="not STUDIO"):
        cashoffice.create_banking_batch(
            house,
            ACTOR,
            code="b1",
            venue_code="STUDIO",
            bank_reference="DEP-1",
            deposit_on="2026-10-02",
            session_codes=["T2"],
        )
    # Counted cash at or below the float leaves nothing to bank.
    flat = closed_till(
        house,
        "t3",
        operator="Ann Till",
        till="BOX3",
        cash_in=0,
        counted_cash=10_000,
    )
    assert flat["bankable_cash_cents"] == 0
    with pytest.raises(ConflictError, match="no bankable cash"):
        cashoffice.create_banking_batch(
            house,
            ACTOR,
            code="b1",
            venue_code="GRAND",
            bank_reference="DEP-1",
            deposit_on="2026-10-02",
            session_codes=["T3"],
        )


# ------------------------------------------------------------- settlements


def settlement(conn: sqlite3.Connection, code: str = "s1", **overrides: object) -> dict:
    values: dict[str, object] = {
        "code": code,
        "venue_code": "GRAND",
        "provider": "CardCo",
        "period_from_on": "2026-10-01",
        "period_to_on": "2026-10-07",
        "gross_cents": 200_000,
        "fee_bp": 175,
    }
    values.update(overrides)
    return cashoffice.create_settlement(conn, ACTOR, **values)  # type: ignore[arg-type]


def test_settlement_lifecycle(house: sqlite3.Connection) -> None:
    created = settlement(house)
    assert created["fee_cents"] == 3_500
    assert created["net_cents"] == 196_500
    assert created["status"] == "pending"
    with pytest.raises(ConflictError, match="already exists"):
        settlement(house, period_from_on="2026-11-01", period_to_on="2026-11-07")
    with pytest.raises(ConflictError, match="already covers"):
        settlement(house, "s2", period_from_on="2026-10-07", period_to_on="2026-10-14")
    with pytest.raises(ValidationError, match="must not precede"):
        settlement(house, "s2", period_from_on="2026-10-08", period_to_on="2026-10-07")
    # A different provider may cover the same days.
    other = settlement(house, "s2", provider="PayGate", gross_cents=50_000)
    assert other["provider"] == "PayGate"
    with pytest.raises(ValidationError, match="before its period ends"):
        cashoffice.settle_settlement(house, ACTOR, "S1", settled_on="2026-10-06", reference="STL-1")
    settled = cashoffice.settle_settlement(
        house, ACTOR, "S1", settled_on="2026-10-09", reference="STL-1"
    )
    assert settled["status"] == "settled"
    with pytest.raises(StateError, match="is settled"):
        cashoffice.settle_settlement(house, ACTOR, "S1", settled_on="2026-10-10", reference="STL-2")
    with pytest.raises(StateError, match="cannot be voided"):
        cashoffice.void_settlement(house, ACTOR, "S1", reason="Wrong period")
    assert [s["code"] for s in cashoffice.list_settlements(house, status="pending")] == ["S2"]
    assert [s["code"] for s in cashoffice.list_settlements(house, provider="cardco")] == ["S1"]
    with pytest.raises(NotFoundError):
        cashoffice.get_settlement(house, "NOPE")


def test_chargebacks_reduce_a_later_settlement(house: sqlite3.Connection) -> None:
    settlement(house)
    cashoffice.settle_settlement(house, ACTOR, "S1", settled_on="2026-10-09", reference="STL-1")
    first = cashoffice.add_chargeback(
        house,
        ACTOR,
        code="cb1",
        settlement_code="S1",
        amount_cents=12_000,
        reason="Cardholder disputes two premium seats",
        received_on="2026-10-12",
    )
    assert first["status"] == "pending"
    assert first["applied_settlement_code"] is None
    cashoffice.add_chargeback(
        house,
        ACTOR,
        code="cb2",
        settlement_code="S1",
        amount_cents=3_000,
        reason="Duplicate charge claim",
        received_on="2026-10-13",
    )
    with pytest.raises(ConflictError, match="exceed its gross"):
        cashoffice.add_chargeback(
            house,
            ACTOR,
            code="cb3",
            settlement_code="S1",
            amount_cents=200_000,
            reason="Everything",
            received_on="2026-10-13",
        )
    # The next CardCo settlement absorbs both chargebacks.
    later = settlement(
        house,
        "s2",
        period_from_on="2026-10-08",
        period_to_on="2026-10-14",
        gross_cents=100_000,
        fee_bp=200,
    )
    assert later["chargeback_cents"] == 15_000
    assert later["fee_cents"] == 2_000
    assert later["net_cents"] == 83_000
    assert later["applied_chargebacks"] == 2
    assert [c["code"] for c in later["chargebacks"]] == ["CB1", "CB2"]
    applied = cashoffice.get_chargeback(house, "CB1")
    assert applied["status"] == "applied"
    assert applied["applied_settlement_code"] == "S2"
    with pytest.raises(StateError, match="cannot be voided"):
        cashoffice.void_chargeback(house, ACTOR, "CB1", reason="Won")
    # Voiding the pending settlement hands the chargebacks back.
    voided = cashoffice.void_settlement(house, ACTOR, "S2", reason="Wrong gross")
    assert voided["status"] == "void"
    assert cashoffice.get_chargeback(house, "CB1")["status"] == "pending"
    assert [c["code"] for c in cashoffice.list_chargebacks(house, status="pending")] == [
        "CB1",
        "CB2",
    ]
    # Opting out leaves them pending for the settlement after.
    skipped = settlement(
        house,
        "s3",
        period_from_on="2026-10-08",
        period_to_on="2026-10-14",
        gross_cents=100_000,
        fee_bp=200,
        apply_chargebacks=False,
    )
    assert skipped["chargeback_cents"] == 0
    assert skipped["net_cents"] == 98_000
    won = cashoffice.void_chargeback(house, ACTOR, "CB2", reason="Representment won")
    assert won["status"] == "void"
    assert [c["code"] for c in cashoffice.list_chargebacks(house, settlement_code="S1")] == [
        "CB1",
        "CB2",
    ]


def test_chargeback_refusals(house: sqlite3.Connection) -> None:
    settlement(house)
    with pytest.raises(ValidationError, match="predate"):
        cashoffice.add_chargeback(
            house,
            ACTOR,
            code="cb1",
            settlement_code="S1",
            amount_cents=100,
            reason="Too early",
            received_on="2026-09-30",
        )
    cashoffice.add_chargeback(
        house,
        ACTOR,
        code="cb1",
        settlement_code="S1",
        amount_cents=100,
        reason="Dispute",
        received_on="2026-10-05",
    )
    with pytest.raises(ConflictError, match="already exists"):
        cashoffice.add_chargeback(
            house,
            ACTOR,
            code="cb1",
            settlement_code="S1",
            amount_cents=100,
            reason="Again",
            received_on="2026-10-06",
        )
    cashoffice.void_settlement(house, ACTOR, "S1", reason="Duplicate file")
    with pytest.raises(StateError, match="is void"):
        cashoffice.add_chargeback(
            house,
            ACTOR,
            code="cb2",
            settlement_code="S1",
            amount_cents=100,
            reason="Dispute",
            received_on="2026-10-06",
        )
    with pytest.raises(NotFoundError):
        cashoffice.get_chargeback(house, "NOPE")


# ----------------------------------------------------------------- reports


def test_reports(house: sqlite3.Connection) -> None:
    closed_till(house)
    closed_till(
        house,
        "t2",
        operator="Pete Till",
        till="BOX2",
        cash_in=10_000,
        counted_cash=19_000,
    )
    open_till(house, "t3", operator_name="Ann Till", till_label="BOX3")
    unbanked = cashoffice.unbanked_report(house)
    assert unbanked["unbanked_sessions"] == 2
    assert unbanked["unbanked_cash_cents"] == 25_000 + 9_000
    assert unbanked["by_venue"][0]["oldest_business_on"] == "2026-10-01"
    assert unbanked["live_sessions"] == 1
    assert unbanked["live_expected_cash_cents"] == 10_000
    cashoffice.create_banking_batch(
        house,
        ACTOR,
        code="b1",
        venue_code="GRAND",
        bank_reference="DEP-1",
        deposit_on="2026-10-02",
        session_codes=["T1"],
    )
    after = cashoffice.unbanked_report(house, venue_code="GRAND")
    assert after["unbanked_cash_cents"] == 9_000

    variance = cashoffice.variance_report(house, from_on="2026-10-01", to_on="2026-10-31")
    assert variance["sessions"] == 2
    assert variance["net_variance_cents"] == -1_000
    assert variance["over_threshold"] == 1
    pete = variance["by_operator"][0]
    assert pete["operator_name"] == "Pete Till"
    assert pete["worst_session"] == "T2"
    assert pete["worst_variance_cents"] == -1_000
    only_nora = cashoffice.variance_report(
        house, from_on="2026-10-01", to_on="2026-10-31", operator_name="Nora Till"
    )
    assert only_nora["sessions"] == 1
    with pytest.raises(ValidationError, match="must not precede"):
        cashoffice.variance_report(house, from_on="2026-10-02", to_on="2026-10-01")

    settlement(house)
    cashoffice.add_chargeback(
        house,
        ACTOR,
        code="cb1",
        settlement_code="S1",
        amount_cents=4_000,
        reason="Dispute",
        received_on="2026-10-05",
    )
    unsettled = cashoffice.unsettled_report(house)
    assert unsettled["pending_settlements"] == 1
    assert unsettled["gross_cents"] == 200_000
    assert unsettled["net_cents"] == 196_500
    assert unsettled["pending_chargebacks"] == 1
    assert unsettled["pending_chargeback_cents"] == 4_000
    assert unsettled["by_provider"][0]["provider"] == "CardCo"


def test_digest_flags_stale_tills(house: sqlite3.Connection) -> None:
    open_till(house, performance_id=1)
    fresh = cashoffice.digest(house, as_of="2026-10-01")
    assert fresh["stale_count"] == 0
    assert fresh["attention_count"] == 0
    stale = cashoffice.digest(house, as_of="2026-10-04")
    assert stale["live_sessions"] == 1
    assert stale["stale_count"] == 1
    assert stale["stale_sessions"][0]["code"] == "T1"
    assert stale["stale_sessions"][0]["days_stale"] == 3
    assert stale["stale_sessions"][0]["performance_date"] == "2026-10-01"
    assert stale["attention_count"] == 1
    # A counted-but-unclosed till is stale too; a closed one is not,
    # but its unbanked cash still needs attention.
    cashoffice.count_session(
        house,
        ACTOR,
        "T1",
        counted_cents={"cash": 10_000},
        counted_at="2026-10-01T22:30",
    )
    assert cashoffice.digest(house, as_of="2026-10-04")["stale_count"] == 1
    cashoffice.close_session(house, ACTOR, "T1", closed_at="2026-10-01T22:45")
    done = cashoffice.digest(house, as_of="2026-10-04")
    assert done["stale_count"] == 0
    assert done["attention_count"] == 1


def test_schema_and_export(house: sqlite3.Connection, tmp_path: Path) -> None:
    assert SCHEMA_VERSION >= 73
    assert 73 in [number for number, _script in MIGRATIONS]
    assert current_version(house) == SCHEMA_VERSION
    for table in (
        "till_sessions",
        "till_movements",
        "till_counts",
        "banking_batches",
        "banking_batch_sessions",
        "card_settlements",
        "card_chargebacks",
    ):
        assert table in portability.EXPORT_TABLES
    closed_till(house)
    settlement(house)
    target = tmp_path / "export.json"
    portability.export_to_file(house, ACTOR, target)
    payload = json.loads(target.read_text())
    assert payload["tables"]["till_sessions"][0]["code"] == "T1"
    assert payload["tables"]["card_settlements"][0]["code"] == "S1"


# --------------------------------------------------------------------- CLI


def test_cli_round_trip(run: Callable[..., int], capsys: pytest.CaptureFixture[str]) -> None:
    assert run("venue", "add", "grand", "Grand Theatre") == 0
    capsys.readouterr()
    assert (
        run(
            "cashoffice",
            "session-open",
            "t1",
            "GRAND",
            "Nora Till",
            "BOX1",
            "2026-10-01",
            "2026-10-01T17:00",
            "--float",
            "100",
        )
        == 0
    )
    assert "float $100.00" in capsys.readouterr().out
    assert (
        run(
            "cashoffice",
            "movement-add",
            "T1",
            "m1",
            "pay_in",
            "250",
            "2026-10-01T18:00",
        )
        == 0
    )
    assert "expected cash $350.00" in capsys.readouterr().out
    assert (
        run(
            "cashoffice",
            "movement-add",
            "T1",
            "m2",
            "pay_in",
            "400",
            "2026-10-01T18:05",
            "--tender",
            "card",
        )
        == 0
    )
    capsys.readouterr()
    assert run("cashoffice", "movements", "T1") == 0
    assert "pay_in" in capsys.readouterr().out
    assert (
        run(
            "cashoffice",
            "session-count",
            "T1",
            "2026-10-01T22:30",
            "--cash",
            "330",
            "--card",
            "400",
        )
        == 0
    )
    assert "over threshold" in capsys.readouterr().out
    # Closing unexplained is a negative answer (exit 1).
    assert run("cashoffice", "session-close", "T1", "2026-10-01T22:45") == 1
    capsys.readouterr()
    assert run("cashoffice", "session-explain", "T1", "Notes in drawer runner") == 0
    capsys.readouterr()
    assert (
        run(
            "cashoffice",
            "session-signoff",
            "T1",
            "Marta Manager",
            "2026-10-01T22:40",
        )
        == 0
    )
    assert "signed off by Marta Manager" in capsys.readouterr().out
    assert run("cashoffice", "session-close", "T1", "2026-10-01T22:45") == 0
    assert "bankable cash $230.00" in capsys.readouterr().out
    assert run("cashoffice", "sessions", "--status", "closed") == 0
    assert "Nora Till" in capsys.readouterr().out
    assert run("--json", "cashoffice", "session-show", "T1") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["variance"]["total_cents"] == -2_000
    assert payload["expected_cents"]["card"] == 40_000
    # Unbanked cash is a negative answer until banked.
    assert run("cashoffice", "unbanked") == 1
    assert "$230.00" in capsys.readouterr().out
    assert (
        run(
            "cashoffice",
            "bank-add",
            "b1",
            "GRAND",
            "DEP-1",
            "2026-10-02",
            "T1",
        )
        == 0
    )
    assert "$230.00 from 1 session(s)" in capsys.readouterr().out
    assert run("cashoffice", "banks") == 0
    capsys.readouterr()
    assert run("cashoffice", "bank-show", "B1") == 0
    assert "Float kept" in capsys.readouterr().out
    assert run("cashoffice", "unbanked") == 0
    capsys.readouterr()
    assert run("cashoffice", "variance", "2026-10-01", "2026-10-31") == 0
    assert "1 over threshold" in capsys.readouterr().out
    assert (
        run(
            "cashoffice",
            "settlement-add",
            "s1",
            "GRAND",
            "CardCo",
            "2026-10-01",
            "2026-10-07",
            "2000",
            "--fee-percent",
            "1.75",
        )
        == 0
    )
    assert "net $1,965.00" not in capsys.readouterr().out  # no thousands commas
    assert (
        run(
            "cashoffice",
            "chargeback-add",
            "cb1",
            "S1",
            "120",
            "2026-10-12",
            "Dispute",
        )
        == 0
    )
    capsys.readouterr()
    assert run("cashoffice", "chargebacks", "--status", "pending") == 0
    assert "CB1" in capsys.readouterr().out
    assert run("cashoffice", "settlements") == 0
    capsys.readouterr()
    assert run("cashoffice", "settlement-show", "S1") == 0
    capsys.readouterr()
    assert run("cashoffice", "unsettled") == 0
    assert "1 pending chargeback(s) of $120.00" in capsys.readouterr().out
    assert run("cashoffice", "settlement-settle", "S1", "2026-10-09", "STL-1") == 0
    capsys.readouterr()
    assert (
        run(
            "cashoffice",
            "settlement-add",
            "s2",
            "GRAND",
            "CardCo",
            "2026-10-08",
            "2026-10-14",
            "1000",
            "--fee-percent",
            "2",
        )
        == 0
    )
    assert "chargebacks $120.00, net $860.00" in capsys.readouterr().out
    assert run("cashoffice", "settlement-void", "S2", "Wrong gross") == 0
    capsys.readouterr()
    assert run("cashoffice", "chargeback-void", "CB1", "Representment won") == 0
    capsys.readouterr()
    # Digest: nothing stale or unbanked now.
    assert run("cashoffice", "digest", "2026-10-20") == 0
    capsys.readouterr()
    # Mutations without an actor are unusable input (exit 2).
    assert (
        run(
            "cashoffice",
            "session-open",
            "t2",
            "GRAND",
            "Pete",
            "BOX2",
            "2026-10-01",
            "2026-10-01T17:00",
            actor=None,
        )
        == 2
    )
    capsys.readouterr()
    assert run("cashoffice", "session-show", "NOPE") == 1
    capsys.readouterr()
    assert run("cashoffice", "session-void", "T1", "Too late") == 1
    capsys.readouterr()
