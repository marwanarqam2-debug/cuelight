"""Settlements: agreements, statements, contra, lifecycle, reports."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable

import pytest

from cuelight import portability, productions, settlements
from cuelight.db import MIGRATIONS, SCHEMA_VERSION, current_version
from cuelight.errors import ConflictError, NotFoundError, StateError, ValidationError
from tests.conftest import ACTOR

ISSUER = "Ivy Issuer"
DECIDER = "Cora Company"


@pytest.fixture
def house(conn: sqlite3.Connection) -> sqlite3.Connection:
    productions.add_production(
        conn, ACTOR, code="hamlet", title="Hamlet", runtime_minutes=120, intervals=1
    )
    productions.add_production(
        conn, ACTOR, code="panto", title="Panto", runtime_minutes=90, intervals=1
    )
    return conn


def agreement(conn: sqlite3.Connection, code: str = "agr1", **overrides: object) -> dict:
    values: dict[str, object] = {
        "code": code,
        "production_code": "HAMLET",
        "company_name": "Touring Players Ltd",
        "run_from_on": "2026-09-01",
        "run_to_on": "2026-09-30",
        "guarantee_cents": 5_000_000,  # $50,000
        "company_bp": 7000,  # 70% of net
        "vat_bp": 1000,  # 10%
        "card_fee_bp": 250,  # 2.5%
        "levy_bp": 100,  # 1%
    }
    values.update(overrides)
    return settlements.add_agreement(conn, ACTOR, **values)  # type: ignore[arg-type]


def statement(conn: sqlite3.Connection, code: str = "st1", **overrides: object) -> dict:
    values: dict[str, object] = {
        "code": code,
        "agreement_code": "AGR1",
        "period_from_on": "2026-09-01",
        "period_to_on": "2026-09-07",
        "performances": 8,
        "gross_cents": 10_000_000,  # $100,000
    }
    values.update(overrides)
    return settlements.add_statement(conn, ACTOR, **values)  # type: ignore[arg-type]


def issued(conn: sqlite3.Connection, code: str = "st1") -> dict:
    statement(conn, code)
    return settlements.issue_statement(conn, ISSUER, code, on="2026-09-08")


def agreed(conn: sqlite3.Connection, code: str = "st1") -> dict:
    issued(conn, code)
    return settlements.decide_statement(conn, DECIDER, code, "agreed", on="2026-09-10")


# ---------------------------------------------------------------- arithmetic


def test_compute_settlement_exact() -> None:
    figures = settlements.compute_settlement(
        10_000_000,
        guarantee_cents=5_000_000,
        company_bp=7000,
        vat_bp=1000,
        card_fee_bp=250,
        levy_bp=100,
        contra_cents=350_000,
    )
    assert figures["vat_cents"] == 1_000_000
    assert figures["card_fee_cents"] == 250_000
    assert figures["levy_cents"] == 100_000
    assert figures["net_cents"] == 8_650_000
    assert figures["split_share_cents"] == 6_055_000
    assert figures["company_share_cents"] == 6_055_000
    assert figures["guarantee_applied"] == 0
    assert figures["payable_cents"] == 5_705_000
    assert figures["venue_share_cents"] == 2_595_000


def test_compute_settlement_guarantee_floor_and_rounding() -> None:
    figures = settlements.compute_settlement(
        2_000_000,
        guarantee_cents=1_500_000,
        company_bp=7000,
        vat_bp=1000,
        card_fee_bp=250,
        levy_bp=100,
        contra_cents=0,
    )
    assert figures["net_cents"] == 1_730_000
    assert figures["split_share_cents"] == 1_211_000
    assert figures["company_share_cents"] == 1_500_000
    assert figures["guarantee_applied"] == 1
    # Half-up rounding per step on odd cents.
    odd = settlements.compute_settlement(
        101,
        guarantee_cents=0,
        company_bp=5000,
        vat_bp=5000,
        card_fee_bp=0,
        levy_bp=0,
        contra_cents=0,
    )
    assert odd["vat_cents"] == 51  # 50.5 rounds up
    assert odd["net_cents"] == 50
    assert odd["split_share_cents"] == 25


# ---------------------------------------------------------------- agreements


def test_agreement_registration(house: sqlite3.Connection) -> None:
    made = agreement(house, contact_email="Box@Touring.example")
    assert made["code"] == "AGR1"
    assert made["production_code"] == "HAMLET"
    assert made["contact_email"] == "box@touring.example"
    assert made["statements"] == 0
    assert made["status"] == "active"
    assert [row["code"] for row in settlements.list_agreements(house)] == ["AGR1"]
    assert settlements.list_agreements(house, production_code="PANTO") == []
    assert len(settlements.list_agreements(house, status="active")) == 1
    with pytest.raises(ValidationError):
        settlements.list_agreements(house, status="bogus")


def test_agreement_refusals(house: sqlite3.Connection) -> None:
    agreement(house)
    with pytest.raises(ConflictError) as exc:
        agreement(house)
    assert exc.value.code == "agreement_exists"
    with pytest.raises(NotFoundError):
        agreement(house, "agr2", production_code="NOPE")
    with pytest.raises(ValidationError) as exc:
        agreement(house, "agr2", run_from_on="2026-09-30", run_to_on="2026-09-01")
    assert exc.value.code == "bad_run_dates"
    with pytest.raises(ValidationError):
        agreement(house, "agr2", company_bp=0)
    with pytest.raises(ValidationError):
        agreement(house, "agr2", company_bp=10_001)
    with pytest.raises(ValidationError) as exc:
        agreement(house, "agr2", vat_bp=9000, card_fee_bp=2000)
    assert exc.value.code == "deductions_exceed_gross"
    with pytest.raises(ValidationError):
        agreement(house, "agr2", guarantee_cents=-1)
    with pytest.raises(ValidationError):
        agreement(house, "agr2", contact_email="not-an-email")
    with pytest.raises(NotFoundError) as exc:
        settlements.get_agreement(house, "NOPE")
    assert exc.value.code == "agreement_not_found"
    productions.set_production_status(house, ACTOR, "PANTO", "cancelled")
    with pytest.raises(StateError) as exc:
        agreement(house, "agr2", production_code="PANTO")
    assert exc.value.code == "production_cancelled"


def test_agreement_terms_recompute_drafts_then_lock(house: sqlite3.Connection) -> None:
    agreement(house)
    drafted = statement(house)
    assert drafted["payable_cents"] == 6_055_000
    updated = settlements.update_agreement_terms(house, ACTOR, "AGR1", company_bp=8000)
    assert updated["company_bp"] == 8000
    # 80% of $86,500 net.
    assert settlements.get_statement(house, "ST1")["payable_cents"] == 6_920_000
    settlements.issue_statement(house, ISSUER, "ST1", on="2026-09-08")
    with pytest.raises(StateError) as exc:
        settlements.update_agreement_terms(house, ACTOR, "AGR1", company_bp=9000)
    assert exc.value.code == "terms_locked"
    with pytest.raises(ValidationError):
        settlements.update_agreement_terms(house, ACTOR, "AGR1", vat_bp=99_999)


def test_agreement_close(house: sqlite3.Connection) -> None:
    agreement(house)
    statement(house)
    with pytest.raises(StateError) as exc:
        settlements.close_agreement(house, ACTOR, "AGR1")
    assert exc.value.code == "statement_in_flight"
    settlements.withdraw_statement(house, ACTOR, "ST1")
    closed = settlements.close_agreement(house, ACTOR, "AGR1")
    assert closed["status"] == "closed"
    with pytest.raises(StateError):
        settlements.close_agreement(house, ACTOR, "AGR1")
    with pytest.raises(StateError) as exc:
        statement(house, "st2")
    assert exc.value.code == "agreement_closed"
    with pytest.raises(StateError):
        settlements.update_agreement_terms(house, ACTOR, "AGR1", company_bp=8000)


# ---------------------------------------------------------------- statements


def test_statement_draft_figures(house: sqlite3.Connection) -> None:
    agreement(house)
    made = statement(house)
    assert made["status"] == "draft"
    assert made["net_cents"] == 8_650_000
    assert made["company_share_cents"] == 6_055_000
    assert made["guarantee_applied"] is False
    assert made["venue_share_cents"] == 2_595_000
    assert made["outstanding_cents"] == 0
    assert made["contra"] == []
    view = settlements.get_agreement(house, "AGR1")
    assert view["statements"] == 1
    assert view["gross_cents"] == 10_000_000
    assert view["net_cents"] == 8_650_000
    assert [row["code"] for row in settlements.list_statements(house)] == ["ST1"]
    assert settlements.list_statements(house, status="paid") == []


def test_statement_guarantee_applies_on_poor_week(house: sqlite3.Connection) -> None:
    agreement(house, guarantee_cents=1_500_000)
    made = statement(house, gross_cents=2_000_000)
    assert made["split_share_cents"] == 1_211_000
    assert made["company_share_cents"] == 1_500_000
    assert made["guarantee_applied"] is True
    assert made["payable_cents"] == 1_500_000


def test_statement_refusals(house: sqlite3.Connection) -> None:
    agreement(house)
    statement(house)
    with pytest.raises(ConflictError) as exc:
        statement(house)
    assert exc.value.code == "statement_exists"
    with pytest.raises(ConflictError) as exc:
        statement(house, "st2", period_from_on="2026-09-07", period_to_on="2026-09-14")
    assert exc.value.code == "period_overlap"
    with pytest.raises(ValidationError) as exc:
        statement(house, "st2", period_from_on="2026-08-25", period_to_on="2026-08-31")
    assert exc.value.code == "period_outside_run"
    with pytest.raises(ValidationError) as exc:
        statement(house, "st2", period_from_on="2026-10-01", period_to_on="2026-10-07")
    assert exc.value.code == "period_outside_run"
    with pytest.raises(ValidationError) as exc:
        statement(house, "st2", period_from_on="2026-09-14", period_to_on="2026-09-08")
    assert exc.value.code == "bad_period_dates"
    with pytest.raises(ValidationError):
        statement(house, "st2", performances=0)
    with pytest.raises(ValidationError):
        statement(house, "st2", gross_cents=-5)
    with pytest.raises(NotFoundError):
        statement(house, "st2", agreement_code="NOPE")
    with pytest.raises(NotFoundError) as exc:
        settlements.get_statement(house, "NOPE")
    assert exc.value.code == "statement_not_found"
    # A withdrawn statement frees its period.
    settlements.withdraw_statement(house, ACTOR, "ST1")
    replacement = statement(house, "st2")
    assert replacement["status"] == "draft"


def test_statement_gross_correction(house: sqlite3.Connection) -> None:
    agreement(house)
    statement(house)
    fixed = settlements.update_statement_gross(
        house, ACTOR, "ST1", gross_cents=12_000_000, performances=9
    )
    assert fixed["performances"] == 9
    assert fixed["net_cents"] == 10_380_000
    assert fixed["payable_cents"] == 7_266_000
    settlements.issue_statement(house, ISSUER, "ST1", on="2026-09-08")
    with pytest.raises(StateError) as exc:
        settlements.update_statement_gross(house, ACTOR, "ST1", gross_cents=1)
    assert exc.value.code == "statement_locked"


# -------------------------------------------------------------------- contra


def test_contra_lines_move_payable(house: sqlite3.Connection) -> None:
    agreement(house)
    statement(house)
    line = settlements.add_contra(
        house,
        ACTOR,
        code="con1",
        statement_code="ST1",
        kind="staffing",
        description="Extra front-of-house ushers",
        amount_cents=300_000,
    )
    assert line["statement_code"] == "ST1"
    settlements.add_contra(
        house,
        ACTOR,
        code="con2",
        statement_code="ST1",
        kind="marketing",
        description="Poster run",
        amount_cents=50_000,
    )
    view = settlements.get_statement(house, "ST1")
    assert view["contra_cents"] == 350_000
    assert view["payable_cents"] == 5_705_000
    assert view["contra_lines"] == 2
    assert len(view["contra"]) == 2
    assert [row["code"] for row in settlements.list_contra(house, kind="staffing")] == ["CON1"]
    voided = settlements.void_contra(house, ACTOR, "CON2", reason="Charged twice")
    assert voided["status"] == "void"
    view = settlements.get_statement(house, "ST1")
    assert view["contra_cents"] == 300_000
    assert view["payable_cents"] == 5_755_000
    with pytest.raises(StateError):
        settlements.void_contra(house, ACTOR, "CON2", reason="Again")


def test_contra_refusals_and_locking(house: sqlite3.Connection) -> None:
    agreement(house)
    statement(house)
    with pytest.raises(ValidationError):
        settlements.add_contra(
            house,
            ACTOR,
            code="con1",
            statement_code="ST1",
            kind="catering",
            description="Nope",
            amount_cents=100,
        )
    with pytest.raises(ValidationError):
        settlements.add_contra(
            house,
            ACTOR,
            code="con1",
            statement_code="ST1",
            kind="other",
            description="Nope",
            amount_cents=0,
        )
    settlements.add_contra(
        house,
        ACTOR,
        code="con1",
        statement_code="ST1",
        kind="equipment",
        description="Followspot hire",
        amount_cents=100_000,
    )
    with pytest.raises(ConflictError) as exc:
        settlements.add_contra(
            house,
            ACTOR,
            code="con1",
            statement_code="ST1",
            kind="other",
            description="Dupe",
            amount_cents=100,
        )
    assert exc.value.code == "contra_exists"
    with pytest.raises(NotFoundError):
        settlements.get_contra(house, "NOPE")
    settlements.issue_statement(house, ISSUER, "ST1", on="2026-09-08")
    with pytest.raises(StateError) as exc:
        settlements.add_contra(
            house,
            ACTOR,
            code="con2",
            statement_code="ST1",
            kind="other",
            description="Late charge",
            amount_cents=100,
        )
    assert exc.value.code == "statement_locked"
    with pytest.raises(StateError):
        settlements.void_contra(house, ACTOR, "CON1", reason="Too late")


def test_contra_exceeding_share_blocks_issue(house: sqlite3.Connection) -> None:
    agreement(house, guarantee_cents=0)
    statement(house, gross_cents=100_000)  # share $605.50
    settlements.add_contra(
        house,
        ACTOR,
        code="con1",
        statement_code="ST1",
        kind="staffing",
        description="Full crew recharge",
        amount_cents=100_000,
    )
    view = settlements.get_statement(house, "ST1")
    assert view["payable_cents"] < 0
    with pytest.raises(StateError) as exc:
        settlements.issue_statement(house, ISSUER, "ST1", on="2026-09-08")
    assert exc.value.code == "contra_exceeds_share"
    settlements.void_contra(house, ACTOR, "CON1", reason="Waived")
    assert settlements.issue_statement(house, ISSUER, "ST1", on="2026-09-08")["status"] == (
        "issued"
    )


# ------------------------------------------------------------ state machine


def test_issue_rules(house: sqlite3.Connection) -> None:
    agreement(house)
    statement(house)
    with pytest.raises(ConflictError) as exc:
        settlements.issue_statement(house, ACTOR, "ST1", on="2026-09-08")
    assert exc.value.code == "issuer_is_creator"
    with pytest.raises(ValidationError) as exc:
        settlements.issue_statement(house, ISSUER, "ST1", on="2026-09-06")
    assert exc.value.code == "bad_issue_date"
    made = settlements.issue_statement(house, ISSUER, "ST1", on="2026-09-07")
    assert made["status"] == "issued"
    assert made["issued_by"] == ISSUER
    assert made["outstanding_cents"] == 6_055_000
    with pytest.raises(StateError):
        settlements.issue_statement(house, ISSUER, "ST1", on="2026-09-08")
    with pytest.raises(StateError):
        settlements.withdraw_statement(house, ACTOR, "ST1")


def test_decide_and_dispute_reopen(house: sqlite3.Connection) -> None:
    agreement(house)
    issued(house)
    with pytest.raises(ConflictError) as exc:
        settlements.decide_statement(house, ISSUER, "ST1", "agreed", on="2026-09-10")
    assert exc.value.code == "decider_is_issuer"
    with pytest.raises(ValidationError) as exc:
        settlements.decide_statement(house, DECIDER, "ST1", "disputed", on="2026-09-10")
    assert exc.value.code == "reason_required"
    with pytest.raises(ValidationError) as exc:
        settlements.decide_statement(house, DECIDER, "ST1", "agreed", on="2026-09-01")
    assert exc.value.code == "bad_decision_date"
    disputed = settlements.decide_statement(
        house, DECIDER, "ST1", "disputed", on="2026-09-10", reason="Contra not agreed"
    )
    assert disputed["status"] == "disputed"
    assert disputed["dispute_reason"] == "Contra not agreed"
    reopened = settlements.reopen_statement(house, ACTOR, "ST1")
    assert reopened["status"] == "draft"
    assert reopened["issued_by"] == ""
    assert reopened["dispute_reason"] == ""
    # Contra unlocks again after reopening.
    settlements.add_contra(
        house,
        ACTOR,
        code="con1",
        statement_code="ST1",
        kind="other",
        description="Agreed recharge",
        amount_cents=10_000,
    )
    settlements.issue_statement(house, ISSUER, "ST1", on="2026-09-12")
    made = settlements.decide_statement(house, DECIDER, "ST1", "agreed", on="2026-09-13")
    assert made["status"] == "agreed"
    with pytest.raises(StateError):
        settlements.reopen_statement(house, ACTOR, "ST1")
    with pytest.raises(StateError):
        settlements.decide_statement(house, DECIDER, "ST1", "agreed", on="2026-09-14")


def test_pay_exact_amount(house: sqlite3.Connection) -> None:
    agreement(house)
    made = agreed(house)
    assert made["payable_cents"] == 6_055_000
    with pytest.raises(ConflictError) as exc:
        settlements.pay_statement(
            house, ACTOR, "ST1", on="2026-09-15", amount_cents=6_054_999, reference="BACS-1"
        )
    assert exc.value.code == "payment_mismatch"
    with pytest.raises(ValidationError) as exc:
        settlements.pay_statement(
            house, ACTOR, "ST1", on="2026-09-09", amount_cents=6_055_000, reference="BACS-1"
        )
    assert exc.value.code == "bad_payment_date"
    paid = settlements.pay_statement(
        house, ACTOR, "ST1", on="2026-09-15", amount_cents=6_055_000, reference="BACS-1"
    )
    assert paid["status"] == "paid"
    assert paid["paid_cents"] == 6_055_000
    assert paid["outstanding_cents"] == 0
    with pytest.raises(StateError):
        settlements.pay_statement(
            house, ACTOR, "ST1", on="2026-09-16", amount_cents=6_055_000, reference="BACS-2"
        )
    view = settlements.get_agreement(house, "AGR1")
    assert view["paid_cents"] == 6_055_000
    assert view["outstanding_cents"] == 0
    # With everything settled the agreement closes.
    assert settlements.close_agreement(house, ACTOR, "AGR1")["status"] == "closed"


def test_pay_requires_agreed(house: sqlite3.Connection) -> None:
    agreement(house)
    issued(house)
    with pytest.raises(StateError):
        settlements.pay_statement(
            house, ACTOR, "ST1", on="2026-09-15", amount_cents=6_055_000, reference="BACS-1"
        )


# ------------------------------------------------------------------ reports


def stocked(house: sqlite3.Connection) -> None:
    agreement(house)
    agreement(
        house,
        "agr2",
        production_code="PANTO",
        company_name="Panto People",
        guarantee_cents=0,
    )
    statement(house)  # ST1 draft, payable 6,055,000
    statement(
        house,
        "st2",
        period_from_on="2026-09-08",
        period_to_on="2026-09-14",
        gross_cents=2_000_000,
    )
    settlements.issue_statement(house, ISSUER, "ST2", on="2026-09-15")
    settlements.decide_statement(house, DECIDER, "ST2", "agreed", on="2026-09-16")
    statement(
        house,
        "st3",
        agreement_code="AGR2",
        period_from_on="2026-09-01",
        period_to_on="2026-09-07",
        gross_cents=4_000_000,
    )
    settlements.issue_statement(house, ISSUER, "ST3", on="2026-09-08")
    settlements.decide_statement(
        house, DECIDER, "ST3", "disputed", on="2026-09-09", reason="Gross understated"
    )


def test_production_report(house: sqlite3.Connection) -> None:
    stocked(house)
    report = settlements.production_report(house)
    assert report["production_count"] == 2
    assert report["gross_cents"] == 16_000_000
    hamlet = next(row for row in report["productions"] if row["production_code"] == "HAMLET")
    assert hamlet["statements"] == 2
    assert hamlet["companies"][0]["company_name"] == "Touring Players Ltd"
    # ST2 agreed: guarantee $50,000 beats the $12,110 split.
    assert hamlet["outstanding_cents"] == 5_000_000
    only = settlements.production_report(house, production_code="panto")
    assert only["production_count"] == 1
    assert only["production_code"] == "PANTO"


def test_outstanding_report(house: sqlite3.Connection) -> None:
    stocked(house)
    report = settlements.outstanding_report(house)
    assert report["statement_count"] == 2
    assert report["agreed_cents"] == 5_000_000
    # ST3: gross $40,000, net $34,600, 70% split, no guarantee.
    assert report["disputed_cents"] == 2_422_000
    assert report["outstanding_cents"] == 7_422_000
    assert report["companies"][0]["agreement_code"] == "AGR1"


def test_digest_flags_stale_and_agreed(house: sqlite3.Connection) -> None:
    stocked(house)
    fresh = settlements.digest(house, as_of="2026-09-17")
    assert fresh["active_agreements"] == 2
    assert fresh["draft_statements"] == 1
    assert fresh["stale_draft_statements"] == 0
    assert fresh["disputed_statements"] == 1
    assert fresh["agreed_unpaid_statements"] == 1
    assert fresh["agreed_unpaid_cents"] == 5_000_000
    assert fresh["guarantee_statements"] == 1
    assert fresh["attention_count"] == 1
    stale = settlements.digest(house, as_of="2026-10-15")
    assert stale["stale_draft_statements"] == 1
    assert stale["stale_disputed_statements"] == 1
    assert stale["attention_count"] == 3
    settlements.pay_statement(
        house, ACTOR, "ST2", on="2026-10-16", amount_cents=5_000_000, reference="BACS-9"
    )
    after = settlements.digest(house, as_of="2026-10-16")
    assert after["paid_cents"] == 5_000_000
    assert after["agreed_unpaid_statements"] == 0


def test_schema_and_export_tables(house: sqlite3.Connection) -> None:
    assert SCHEMA_VERSION >= 78
    assert 78 in [number for number, _script in MIGRATIONS]
    assert current_version(house) == SCHEMA_VERSION
    for table in (
        "settlement_agreements",
        "settlement_statements",
        "settlement_contra_lines",
    ):
        assert table in portability.EXPORT_TABLES


def test_actor_required(house: sqlite3.Connection) -> None:
    with pytest.raises(ValidationError):
        settlements.add_agreement(
            house,
            "",
            code="agr1",
            production_code="HAMLET",
            company_name="X",
            run_from_on="2026-09-01",
            run_to_on="2026-09-30",
            company_bp=7000,
        )


# ---------------------------------------------------------------------- CLI


def test_cli_flow(run: Callable[..., int], capsys: pytest.CaptureFixture[str]) -> None:
    assert run("production", "add", "hamlet", "Hamlet") == 0
    capsys.readouterr()
    assert (
        run(
            "settlements",
            "agreement-add",
            "agr1",
            "HAMLET",
            "Touring Players Ltd",
            "2026-09-01",
            "2026-09-30",
            "70",
            "--guarantee",
            "50000",
            "--vat-percent",
            "10",
            "--card-fee-percent",
            "2.5",
            "--levy-percent",
            "1",
        )
        == 0
    )
    assert "guarantee $50000.00 vs 70.00% of net" in capsys.readouterr().out
    assert run("settlements", "agreements") == 0
    assert "AGR1" in capsys.readouterr().out
    assert run("settlements", "agreement-show", "AGR1") == 0
    assert "VAT 10.00%" in capsys.readouterr().out
    assert (
        run(
            "settlements",
            "statement-add",
            "st1",
            "AGR1",
            "2026-09-01",
            "2026-09-07",
            "8",
            "100000",
        )
        == 0
    )
    assert "payable $60550.00" in capsys.readouterr().out
    assert (
        run(
            "settlements",
            "contra-add",
            "con1",
            "ST1",
            "staffing",
            "Extra ushers",
            "3000",
        )
        == 0
    )
    assert "Contra CON1 (staffing) $3000.00" in capsys.readouterr().out
    assert run("settlements", "contra", "--statement", "ST1") == 0
    assert "CON1" in capsys.readouterr().out
    assert run("settlements", "statement-show", "ST1") == 0
    assert "venue share $25950.00" in capsys.readouterr().out
    assert run("settlements", "statements", "--status", "draft") == 0
    capsys.readouterr()
    # The drafter cannot issue; a second person can.
    assert run("settlements", "statement-issue", "ST1", "2026-09-08") == 1
    capsys.readouterr()
    assert run("settlements", "statement-issue", "ST1", "2026-09-08", actor=ISSUER) == 0
    assert "payable $57550.00" in capsys.readouterr().out
    # Contra is locked once issued.
    assert run("settlements", "contra-add", "con2", "ST1", "other", "Late", "10") == 1
    capsys.readouterr()
    assert (
        run(
            "settlements",
            "statement-decide",
            "ST1",
            "disputed",
            "2026-09-10",
            "--reason",
            "Ushers not agreed",
            actor=DECIDER,
        )
        == 0
    )
    assert "ST1 disputed" in capsys.readouterr().out
    assert run("settlements", "digest", "2026-10-01") == 1  # stale dispute
    assert "1 disputed (1 stale)" in capsys.readouterr().out
    assert run("settlements", "statement-reopen", "ST1") == 0
    capsys.readouterr()
    assert run("settlements", "contra-void", "CON1", "Waived after dispute") == 0
    capsys.readouterr()
    assert run("settlements", "statement-gross", "ST1", "100000") == 0
    assert "payable $60550.00" in capsys.readouterr().out
    assert run("settlements", "statement-issue", "ST1", "2026-09-12", actor=ISSUER) == 0
    capsys.readouterr()
    assert run("settlements", "outstanding-report") == 0
    assert "Outstanding $60550.00" in capsys.readouterr().out
    assert run("settlements", "statement-decide", "ST1", "agreed", "2026-09-13", actor=DECIDER) == 0
    capsys.readouterr()
    assert run("settlements", "production-report") == 0
    assert "outstanding $60550.00" in capsys.readouterr().out
    assert run("settlements", "statement-pay", "ST1", "2026-09-15", "60550", "BACS-1") == 0
    assert "paid $60550.00 under BACS-1" in capsys.readouterr().out
    assert run("settlements", "agreement-terms", "AGR1", "--guarantee", "40000") == 1
    capsys.readouterr()
    assert run("settlements", "agreement-close", "AGR1") == 0
    assert "closed" in capsys.readouterr().out
    assert run("settlements", "digest", "2026-09-16") == 0
    capsys.readouterr()
    assert run("--json", "settlements", "statement-show", "ST1") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["status"] == "paid"
    assert payload["payable_cents"] == 6_055_000
    assert run("settlements", "statement-show", "NOPE") == 1
    capsys.readouterr()
    # Mutations without an actor are unusable input (exit 2).
    assert (
        run(
            "settlements",
            "agreement-add",
            "agr9",
            "HAMLET",
            "X",
            "2026-09-01",
            "2026-09-30",
            "70",
            actor=None,
        )
        == 2
    )
    capsys.readouterr()
