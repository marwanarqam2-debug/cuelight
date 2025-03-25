"""Tax relief: qualifying productions, expenditure, claims, amendments."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable
from pathlib import Path

import pytest

from cuelight import portability, productions, taxrelief
from cuelight.db import MIGRATIONS, SCHEMA_VERSION, current_version
from cuelight.errors import ConflictError, NotFoundError, StateError, ValidationError
from tests.conftest import ACTOR

SUBMITTER = "Devon Director"
DECIDER = "Ruth Revenue"


@pytest.fixture
def house(conn: sqlite3.Connection) -> sqlite3.Connection:
    productions.add_production(
        conn, ACTOR, code="hamlet", title="Hamlet", runtime_minutes=120, intervals=1
    )
    productions.add_production(
        conn, ACTOR, code="panto", title="Panto", runtime_minutes=90, intervals=1
    )
    return conn


def relief(conn: sqlite3.Connection, code: str = "rel1", **overrides: object) -> dict:
    values: dict[str, object] = {
        "code": code,
        "production_code": "HAMLET",
        "company_name": "Grand Theatre Productions Ltd",
        "period_from_on": "2026-04-01",
        "period_to_on": "2027-03-31",
        "enhancement_bp": 8000,  # 80%
        "relief_rate_bp": 2500,  # 25%
        "surrenderable_loss_cents": 100_000_000,
    }
    values.update(overrides)
    return taxrelief.add_relief_production(conn, ACTOR, **values)  # type: ignore[arg-type]


def category(conn: sqlite3.Connection, code: str = "cast", bp: int = 10_000) -> dict:
    return taxrelief.add_category(
        conn, ACTOR, code=code, name=f"Category {code.upper()}", qualifying_bp=bp
    )


def spend(conn: sqlite3.Connection, code: str = "exp1", **overrides: object) -> dict:
    values: dict[str, object] = {
        "code": code,
        "relief_production_code": "REL1",
        "category_code": "CAST",
        "description": "Cast wages, rehearsals",
        "spent_on": "2026-09-15",
        "amount_cents": 4_000_000,  # $40,000
        "supplier": "Payroll Co",
    }
    values.update(overrides)
    return taxrelief.add_expenditure(conn, ACTOR, **values)  # type: ignore[arg-type]


def stocked(conn: sqlite3.Connection, **relief_overrides: object) -> dict:
    relief(conn, **relief_overrides)
    category(conn)  # CAST 100%
    category(conn, "venue", 5000)  # VENUE 50%
    category(conn, "catering", 0)  # CATERING 0%
    spend(conn)  # $40,000 at 100%
    spend(
        conn,
        "exp2",
        category_code="VENUE",
        description="Venue hire",
        spent_on="2026-10-01",
        amount_cents=2_000_000,
    )  # $20,000 at 50% -> $10,000 qualifying
    spend(
        conn,
        "exp3",
        category_code="CATERING",
        description="Opening night drinks",
        spent_on="2026-10-02",
        amount_cents=100_000,
    )  # $1,000 at 0%
    return taxrelief.get_relief_production(conn, "REL1")


def claim(conn: sqlite3.Connection, code: str = "clm1", **overrides: object) -> dict:
    values: dict[str, object] = {"code": code, "relief_production_code": "REL1"}
    values.update(overrides)
    return taxrelief.create_claim(conn, ACTOR, **values)  # type: ignore[arg-type]


def submitted(conn: sqlite3.Connection, code: str = "clm1") -> dict:
    claim(conn, code)
    return taxrelief.submit_claim(conn, SUBMITTER, code, on="2027-04-15")


def paid(conn: sqlite3.Connection, code: str = "clm1") -> dict:
    filed = submitted(conn, code)
    taxrelief.decide_claim(conn, DECIDER, code, "accepted", on="2027-05-01")
    return taxrelief.pay_claim(
        conn,
        ACTOR,
        code,
        on="2027-05-20",
        amount_cents=int(filed["relief_cents"]),
        reference="HMRC-1",
    )


# ------------------------------------------------------------- productions


def test_relief_production_registration(house: sqlite3.Connection) -> None:
    made = relief(house)
    assert made["production_code"] == "HAMLET"
    assert made["expenditure_lines"] == 0
    assert made["relief_cents"] == 0
    assert made["latest_claim_code"] is None
    with pytest.raises(ConflictError, match="already exists"):
        relief(house, production_code="PANTO")
    with pytest.raises(ConflictError, match="already qualifies"):
        relief(house, "rel2")
    with pytest.raises(ValidationError, match="must not precede"):
        relief(
            house,
            "rel2",
            production_code="PANTO",
            period_from_on="2027-01-01",
            period_to_on="2026-01-01",
        )
    with pytest.raises(ValidationError):
        relief(house, "rel2", production_code="PANTO", relief_rate_bp=0)
    with pytest.raises(NotFoundError):
        relief(house, "rel2", production_code="NOPE")
    assert [p["code"] for p in taxrelief.list_relief_productions(house)] == ["REL1"]
    with pytest.raises(NotFoundError):
        taxrelief.get_relief_production(house, "NOPE")


def test_relief_arithmetic_and_loss_cap(house: sqlite3.Connection) -> None:
    view = stocked(house)
    # Qualifying: 40,000 + 50% of 20,000 + 0 = $50,000.
    assert view["total_spend_cents"] == 6_100_000
    assert view["qualifying_spend_cents"] == 5_000_000
    # Enhanced: 50,000 + 80% = $90,000. Relief 25% = $22,500.
    assert view["enhanced_deduction_cents"] == 9_000_000
    assert view["surrenderable_cents"] == 9_000_000
    assert view["relief_cents"] == 2_250_000
    assert view["capped_by_loss"] is False
    # A tighter surrenderable loss caps the claim.
    capped = taxrelief.update_relief_terms(house, ACTOR, "REL1", surrenderable_loss_cents=4_000_000)
    assert capped["surrenderable_cents"] == 4_000_000
    assert capped["relief_cents"] == 1_000_000
    assert capped["capped_by_loss"] is True
    figures = taxrelief.compute_relief(
        [(101, 5000), (105, 3333)],
        enhancement_bp=8000,
        relief_rate_bp=2500,
        surrenderable_loss_cents=10_000_000,
    )
    # Per-line rounding: 101*50% = 51 (50.5 up), 105*33.33% = 35.
    assert figures["qualifying_spend_cents"] == 86
    assert figures["enhanced_deduction_cents"] == 86 + 69  # 86*80% = 68.8 -> 69
    assert figures["relief_cents"] == 39  # 155*25% = 38.75 -> 39


def test_terms_update_and_close_gates(house: sqlite3.Connection) -> None:
    stocked(house)
    updated = taxrelief.update_relief_terms(
        house, ACTOR, "REL1", enhancement_bp=10_000, relief_rate_bp=2000
    )
    # Enhanced: 50,000 + 100% = 100,000; relief 20% = 20,000.
    assert updated["relief_cents"] == 2_000_000
    claim(house)
    with pytest.raises(StateError, match="claim in flight"):
        taxrelief.close_relief_production(house, ACTOR, "REL1")
    taxrelief.withdraw_claim(house, ACTOR, "CLM1")
    closed = taxrelief.close_relief_production(house, ACTOR, "REL1")
    assert closed["status"] == "closed"
    with pytest.raises(StateError, match="is closed"):
        taxrelief.close_relief_production(house, ACTOR, "REL1")
    with pytest.raises(StateError, match="is closed"):
        spend(house, "exp9")
    with pytest.raises(StateError, match="is closed"):
        claim(house, "clm2")
    with pytest.raises(StateError, match="is closed"):
        taxrelief.update_relief_terms(house, ACTOR, "REL1", relief_rate_bp=3000)


# -------------------------------------------------------------- categories


def test_categories(house: sqlite3.Connection) -> None:
    cast = category(house)
    assert cast["qualifying_bp"] == 10_000
    with pytest.raises(ConflictError, match="already exists"):
        category(house)
    with pytest.raises(ValidationError):
        category(house, "bad", 10_001)
    relief(house)
    spend(house)
    view = taxrelief.get_category(house, "CAST")
    assert view["expenditure_lines"] == 1
    assert view["spend_cents"] == 4_000_000
    assert view["qualifying_cents"] == 4_000_000
    rated = taxrelief.set_category_rate(house, ACTOR, "CAST", 8000)
    assert rated["qualifying_cents"] == 3_200_000
    retired = taxrelief.set_category_status(house, ACTOR, "CAST", "retired")
    assert retired["status"] == "retired"
    with pytest.raises(StateError, match="already retired"):
        taxrelief.set_category_status(house, ACTOR, "CAST", "retired")
    with pytest.raises(StateError, match="is retired"):
        spend(house, "exp2")
    taxrelief.set_category_status(house, ACTOR, "CAST", "active")
    assert [c["code"] for c in taxrelief.list_categories(house)] == ["CAST"]
    with pytest.raises(NotFoundError):
        taxrelief.get_category(house, "NOPE")


# ------------------------------------------------------------- expenditure


def test_expenditure_period_and_void(house: sqlite3.Connection) -> None:
    relief(house)
    category(house)
    line = spend(house)
    assert line["qualifying_cents"] == 4_000_000
    with pytest.raises(ConflictError, match="already exists"):
        spend(house)
    with pytest.raises(ValidationError, match="outside the production period"):
        spend(house, "exp2", spent_on="2026-03-31")
    with pytest.raises(ValidationError, match="outside the production period"):
        spend(house, "exp2", spent_on="2027-04-01")
    # Period boundaries themselves are inside.
    spend(house, "exp2", spent_on="2026-04-01", amount_cents=100)
    spend(house, "exp3", spent_on="2027-03-31", amount_cents=100)
    assert [e["code"] for e in taxrelief.list_expenditure(house)] == ["EXP2", "EXP1", "EXP3"]
    voided = taxrelief.void_expenditure(house, ACTOR, "EXP1", reason="Duplicate invoice")
    assert voided["status"] == "void"
    with pytest.raises(StateError, match="is void"):
        taxrelief.void_expenditure(house, ACTOR, "EXP1", reason="Again")
    view = taxrelief.get_relief_production(house, "REL1")
    assert view["total_spend_cents"] == 200
    with pytest.raises(NotFoundError):
        taxrelief.get_expenditure(house, "NOPE")


# ------------------------------------------------------------------- claims


def test_claim_snapshot_and_lifecycle(house: sqlite3.Connection) -> None:
    stocked(house)
    drafted = claim(house)
    assert drafted["status"] == "draft"
    assert drafted["version"] == 1
    assert drafted["line_count"] == 3
    assert drafted["relief_cents"] == 2_250_000
    assert drafted["relief_delta_cents"] is None
    with pytest.raises(ConflictError, match="already has draft"):
        claim(house, "clm2")
    with pytest.raises(ConflictError, match="already exists"):
        claim(house)
    # The creator cannot submit their own claim.
    with pytest.raises(ConflictError, match="cannot submit"):
        taxrelief.submit_claim(house, ACTOR, "CLM1", on="2027-04-15")
    filed = taxrelief.submit_claim(house, SUBMITTER, "CLM1", on="2027-04-15")
    assert filed["status"] == "submitted"
    assert filed["submitted_by"] == SUBMITTER
    with pytest.raises(StateError, match="is submitted"):
        taxrelief.submit_claim(house, SUBMITTER, "CLM1", on="2027-04-16")
    # Expenditure locks under the live claim.
    assert taxrelief.get_relief_production(house, "REL1")["expenditure_locked"]
    with pytest.raises(StateError, match="locked under a live claim"):
        spend(house, "exp9")
    with pytest.raises(StateError, match="locked under a live claim"):
        taxrelief.void_expenditure(house, ACTOR, "EXP1", reason="Wrong")
    with pytest.raises(StateError, match="locked under a live claim"):
        taxrelief.update_relief_terms(house, ACTOR, "REL1", relief_rate_bp=3000)
    # A fresh claim cannot jump over the live one.
    with pytest.raises(ConflictError, match="amend it instead"):
        claim(house, "clm2")
    # The submitter cannot decide.
    with pytest.raises(ConflictError, match="cannot decide"):
        taxrelief.decide_claim(house, SUBMITTER, "CLM1", "accepted", on="2027-05-01")
    with pytest.raises(ValidationError, match="before it was submitted"):
        taxrelief.decide_claim(house, DECIDER, "CLM1", "accepted", on="2027-04-01")
    accepted = taxrelief.decide_claim(house, DECIDER, "CLM1", "accepted", on="2027-05-01")
    assert accepted["status"] == "accepted"
    with pytest.raises(ConflictError, match="relief is 2250000"):
        taxrelief.pay_claim(
            house,
            ACTOR,
            "CLM1",
            on="2027-05-20",
            amount_cents=2_000_000,
            reference="HMRC-1",
        )
    with pytest.raises(ValidationError, match="before it was accepted"):
        taxrelief.pay_claim(
            house,
            ACTOR,
            "CLM1",
            on="2027-04-20",
            amount_cents=2_250_000,
            reference="HMRC-1",
        )
    settled = taxrelief.pay_claim(
        house,
        ACTOR,
        "CLM1",
        on="2027-05-20",
        amount_cents=2_250_000,
        reference="HMRC-1",
    )
    assert settled["status"] == "paid"
    assert settled["paid_cents"] == 2_250_000
    view = taxrelief.get_relief_production(house, "REL1")
    assert view["relief_paid_cents"] == 2_250_000
    assert view["latest_claim_status"] == "paid"
    with pytest.raises(StateError, match="only an accepted claim"):
        taxrelief.pay_claim(
            house,
            ACTOR,
            "CLM1",
            on="2027-05-21",
            amount_cents=2_250_000,
            reference="HMRC-2",
        )


def test_claim_rejection_and_fresh_claim(house: sqlite3.Connection) -> None:
    stocked(house)
    submitted(house)
    with pytest.raises(ValidationError, match="needs a reason"):
        taxrelief.decide_claim(house, DECIDER, "CLM1", "rejected", on="2027-05-01")
    rejected = taxrelief.decide_claim(
        house,
        DECIDER,
        "CLM1",
        "rejected",
        on="2027-05-01",
        reason="Venue hire evidence missing",
    )
    assert rejected["status"] == "rejected"
    # Rejection unlocks expenditure for corrections.
    spend(house, "exp9", amount_cents=1_000_000, spent_on="2026-11-01")
    fresh = claim(house, "clm2")
    assert fresh["version"] == 2
    assert fresh["supersedes_code"] == "CLM1"
    # Qualifying now $60,000; enhanced $108,000; relief $27,000.
    assert fresh["relief_cents"] == 2_700_000
    assert fresh["relief_delta_cents"] == 450_000
    taxrelief.submit_claim(house, SUBMITTER, "CLM2", on="2027-06-01")
    assert taxrelief.get_claim(house, "CLM1")["status"] == "superseded"


def test_amendment_supersedes_paid_claim(house: sqlite3.Connection) -> None:
    stocked(house)
    settled = paid(house)
    assert settled["relief_cents"] == 2_250_000
    amendment = taxrelief.amend_claim(
        house,
        ACTOR,
        code="clm2",
        supersedes_code="CLM1",
        notes="Late cast invoice found",
    )
    assert amendment["version"] == 2
    assert amendment["supersedes_code"] == "CLM1"
    assert amendment["relief_delta_cents"] == 0
    # Drafting the amendment unlocks expenditure.
    spend(house, "exp9", amount_cents=1_000_000, spent_on="2026-11-01")
    refreshed = taxrelief.refresh_claim(house, ACTOR, "CLM2")
    assert refreshed["relief_cents"] == 2_700_000
    assert refreshed["relief_delta_cents"] == 450_000
    assert refreshed["line_count"] == 4
    taxrelief.submit_claim(house, SUBMITTER, "CLM2", on="2027-07-01")
    assert taxrelief.get_claim(house, "CLM1")["status"] == "superseded"
    # The snapshot of the superseded claim is untouched.
    old = taxrelief.get_claim(house, "CLM1")
    assert old["relief_cents"] == 2_250_000
    assert old["line_count"] == 3
    taxrelief.decide_claim(house, DECIDER, "CLM2", "accepted", on="2027-07-15")
    taxrelief.pay_claim(
        house,
        ACTOR,
        "CLM2",
        on="2027-08-01",
        amount_cents=2_700_000,
        reference="HMRC-2",
    )
    view = taxrelief.get_relief_production(house, "REL1")
    assert view["relief_paid_cents"] == 2_700_000  # superseded payment excluded
    with pytest.raises(StateError, match="cannot be amended"):
        taxrelief.amend_claim(house, ACTOR, code="clm3", supersedes_code="CLM1")


def test_claim_empty_and_withdraw(house: sqlite3.Connection) -> None:
    relief(house)
    with pytest.raises(StateError, match="no live expenditure"):
        claim(house)
    category(house, "catering", 0)
    spend(house, category_code="CATERING")
    with pytest.raises(StateError, match="no qualifying spend"):
        claim(house)
    category(house)
    spend(house, "exp2")
    drafted = claim(house)
    assert drafted["status"] == "draft"
    withdrawn = taxrelief.withdraw_claim(house, ACTOR, "CLM1")
    assert withdrawn["status"] == "withdrawn"
    with pytest.raises(StateError, match="drafts only"):
        taxrelief.withdraw_claim(house, ACTOR, "CLM1")
    with pytest.raises(StateError, match="drafts only"):
        taxrelief.refresh_claim(house, ACTOR, "CLM1")
    # A withdrawn draft frees the slot for a new claim.
    assert claim(house, "clm2")["version"] == 2
    assert [c["code"] for c in taxrelief.list_claims(house, status="draft")] == ["CLM2"]
    with pytest.raises(NotFoundError):
        taxrelief.get_claim(house, "NOPE")


def test_category_rate_snapshot_isolation(house: sqlite3.Connection) -> None:
    stocked(house)
    filed = submitted(house)
    assert filed["qualifying_spend_cents"] == 5_000_000
    # Changing a rate afterwards does not rewrite the filed claim.
    taxrelief.set_category_rate(house, ACTOR, "VENUE", 10_000)
    assert taxrelief.get_claim(house, "CLM1")["qualifying_spend_cents"] == 5_000_000
    venue_line = next(
        line
        for line in taxrelief.get_claim(house, "CLM1")["lines"]
        if line["category_code"] == "VENUE"
    )
    assert venue_line["qualifying_bp"] == 5000


# ------------------------------------------------------------------ reports


def test_reports(house: sqlite3.Connection) -> None:
    stocked(house)
    paid(house)
    report = taxrelief.category_report(house, relief_production_code="REL1")
    assert report["spend_cents"] == 6_100_000
    assert report["qualifying_cents"] == 5_000_000
    assert report["categories"][0]["category_code"] == "CAST"
    venue = next(c for c in report["categories"] if c["category_code"] == "VENUE")
    assert venue["qualifying_cents"] == 1_000_000
    period = taxrelief.period_report(house, from_on="2027-04-01", to_on="2027-04-30")
    assert period["claim_count"] == 1
    assert period["by_status"] == {"paid": {"claims": 1, "relief_cents": 2_250_000}}
    assert period["relief_paid_cents"] == 2_250_000
    assert period["qualifying_spend_cents"] == 5_000_000
    empty = taxrelief.period_report(house, from_on="2027-06-01", to_on="2027-06-30")
    assert empty["claim_count"] == 0
    with pytest.raises(ValidationError, match="must not precede"):
        taxrelief.period_report(house, from_on="2027-06-30", to_on="2027-06-01")


def test_digest(house: sqlite3.Connection) -> None:
    stocked(house)
    digest = taxrelief.digest(house, as_of="2027-04-01")
    assert digest["active_productions"] == 1
    assert digest["qualifying_spend_cents"] == 5_000_000
    assert digest["potential_relief_cents"] == 2_250_000
    assert digest["attention_count"] == 0
    claim(house)
    digest = taxrelief.digest(house, as_of="2027-04-01")
    assert digest["draft_claims"] == 1
    assert digest["attention_count"] == 1
    taxrelief.submit_claim(house, SUBMITTER, "CLM1", on="2027-04-15")
    digest = taxrelief.digest(house, as_of="2027-08-01")
    assert digest["submitted_claims"] == 1
    assert digest["stale_submitted_claims"] == 1  # over 90 days awaiting decision
    assert digest["attention_count"] == 1
    taxrelief.decide_claim(house, DECIDER, "CLM1", "accepted", on="2027-08-05")
    digest = taxrelief.digest(house, as_of="2027-08-06")
    assert digest["accepted_unpaid_claims"] == 1
    assert digest["accepted_unpaid_cents"] == 2_250_000
    taxrelief.pay_claim(
        house,
        ACTOR,
        "CLM1",
        on="2027-08-20",
        amount_cents=2_250_000,
        reference="HMRC-1",
    )
    digest = taxrelief.digest(house, as_of="2027-08-21")
    assert digest["relief_paid_cents"] == 2_250_000
    assert digest["attention_count"] == 0


def test_schema_and_export(house: sqlite3.Connection, tmp_path: Path) -> None:
    assert SCHEMA_VERSION >= 77
    assert 77 in [number for number, _script in MIGRATIONS]
    assert current_version(house) == SCHEMA_VERSION
    for table in (
        "taxrelief_productions",
        "taxrelief_categories",
        "taxrelief_expenditure",
        "taxrelief_claims",
        "taxrelief_claim_lines",
    ):
        assert table in portability.EXPORT_TABLES
    stocked(house)
    submitted(house)
    target = tmp_path / "export.json"
    portability.export_to_file(house, ACTOR, target)
    payload = json.loads(target.read_text())
    assert payload["tables"]["taxrelief_claims"][0]["code"] == "CLM1"
    assert payload["tables"]["taxrelief_claim_lines"][0]["qualifying_cents"] > 0


# --------------------------------------------------------------------- CLI


def test_cli_round_trip(run: Callable[..., int], capsys: pytest.CaptureFixture[str]) -> None:
    assert run("production", "add", "hamlet", "Hamlet", "--runtime-minutes", "120") == 0
    capsys.readouterr()
    assert (
        run(
            "taxrelief",
            "production-add",
            "rel1",
            "HAMLET",
            "Grand Theatre Productions Ltd",
            "2026-04-01",
            "2027-03-31",
            "80",
            "25",
            "--surrenderable-loss",
            "1000000",
        )
        == 0
    )
    assert "enhancement 80.00%, relief rate 25.00%" in capsys.readouterr().out
    assert run("taxrelief", "productions") == 0
    assert "REL1" in capsys.readouterr().out
    assert run("taxrelief", "category-add", "cast", "Cast wages", "100") == 0
    assert "qualifies at 100.00%" in capsys.readouterr().out
    assert run("taxrelief", "category-add", "venue", "Venue hire", "50") == 0
    capsys.readouterr()
    assert run("taxrelief", "categories") == 0
    capsys.readouterr()
    assert run("taxrelief", "category-show", "CAST") == 0
    capsys.readouterr()
    assert (
        run(
            "taxrelief",
            "spend-add",
            "exp1",
            "REL1",
            "CAST",
            "Cast wages",
            "2026-09-15",
            "40000",
            "--supplier",
            "Payroll Co",
        )
        == 0
    )
    assert "$40000.00 qualifying" in capsys.readouterr().out
    assert (
        run(
            "taxrelief",
            "spend-add",
            "exp2",
            "REL1",
            "VENUE",
            "Venue hire",
            "2026-10-01",
            "20000",
        )
        == 0
    )
    capsys.readouterr()
    # Outside the period is unusable input (exit 2).
    assert (
        run(
            "taxrelief",
            "spend-add",
            "exp3",
            "REL1",
            "CAST",
            "Too early",
            "2026-01-15",
            "100",
        )
        == 2
    )
    capsys.readouterr()
    assert run("taxrelief", "spend", "--production", "REL1") == 0
    assert "EXP1" in capsys.readouterr().out
    assert run("taxrelief", "spend-show", "EXP1") == 0
    capsys.readouterr()
    assert run("taxrelief", "production-show", "REL1") == 0
    assert "Enhanced deduction $90000.00" in capsys.readouterr().out
    assert run("taxrelief", "category-report", "--production", "REL1") == 0
    assert "qualifying $50000.00" in capsys.readouterr().out
    assert run("taxrelief", "production-terms", "REL1", "--surrenderable-loss", "500000") == 0
    capsys.readouterr()
    assert run("taxrelief", "claim-add", "clm1", "REL1") == 0
    assert "relief $22500.00" in capsys.readouterr().out
    assert run("taxrelief", "claims", "--production", "REL1") == 0
    capsys.readouterr()
    assert run("taxrelief", "claim-show", "CLM1") == 0
    assert "EXP2" in capsys.readouterr().out
    assert run("taxrelief", "claim-refresh", "CLM1") == 0
    capsys.readouterr()
    # The drafter cannot submit; a second person can.
    assert run("taxrelief", "claim-submit", "CLM1", "2027-04-15") == 1
    capsys.readouterr()
    assert run("taxrelief", "claim-submit", "CLM1", "2027-04-15", actor=SUBMITTER) == 0
    assert "submitted by Devon Director" in capsys.readouterr().out
    assert run("taxrelief", "claim-decide", "CLM1", "accepted", "2027-05-01", actor=DECIDER) == 0
    assert "accepted by Ruth Revenue" in capsys.readouterr().out
    assert run("taxrelief", "digest", "2027-05-02") == 1  # accepted unpaid
    assert "1 accepted unpaid" in capsys.readouterr().out
    assert run("taxrelief", "claim-pay", "CLM1", "2027-05-20", "22500", "HMRC-1") == 0
    assert "paid $22500.00 under HMRC-1" in capsys.readouterr().out
    assert run("taxrelief", "period-report", "2027-04-01", "2027-04-30") == 0
    assert "relief claimed $22500.00" in capsys.readouterr().out
    # Amend the paid claim after a late invoice.
    assert run("taxrelief", "claim-amend", "clm2", "CLM1") == 0
    assert "delta $0.00" in capsys.readouterr().out
    assert (
        run(
            "taxrelief",
            "spend-add",
            "exp9",
            "REL1",
            "CAST",
            "Late cast invoice",
            "2026-11-01",
            "10000",
        )
        == 0
    )
    capsys.readouterr()
    assert run("taxrelief", "claim-refresh", "CLM2") == 0
    assert "relief $27000.00" in capsys.readouterr().out
    assert run("taxrelief", "spend-void", "EXP9", "Not our invoice") == 0
    capsys.readouterr()
    assert run("taxrelief", "claim-refresh", "CLM2") == 0
    assert "relief $22500.00" in capsys.readouterr().out
    assert run("taxrelief", "claim-withdraw", "CLM2") == 0
    capsys.readouterr()
    assert run("taxrelief", "category-rate", "VENUE", "60") == 0
    assert "now qualifies at 60.00%" in capsys.readouterr().out
    assert run("taxrelief", "category-status", "VENUE", "retired") == 0
    capsys.readouterr()
    # Terms lock under the paid claim.
    assert run("taxrelief", "production-terms", "REL1", "--surrenderable-loss", "500000") == 1
    capsys.readouterr()
    assert run("taxrelief", "production-close", "REL1") == 0
    assert "closed" in capsys.readouterr().out
    assert run("taxrelief", "digest", "2027-06-01") == 0
    capsys.readouterr()
    assert run("--json", "taxrelief", "claim-show", "CLM1") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["status"] == "paid"
    assert run("taxrelief", "claim-show", "NOPE") == 1
    capsys.readouterr()
    # Mutations without an actor are unusable input (exit 2).
    assert run("taxrelief", "category-add", "new", "New", "50", actor=None) == 2
    capsys.readouterr()
