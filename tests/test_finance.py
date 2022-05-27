"""Finance: budget freezes, variance, invoice lifecycle, aging, cost."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable

import pytest

from cuelight import finance, foh, productions, rights
from cuelight.errors import ConflictError, NotFoundError, StateError, ValidationError
from tests.conftest import ACTOR
from tests.test_show import add_performance, add_person, make_house, perform, sign_contract


def make_budget(conn: sqlite3.Connection) -> tuple[dict, dict, dict]:
    budget = finance.add_budget(
        conn,
        ACTOR,
        code="ham26",
        production_code="HAMLET",
        name="Hamlet 2022",
        contingency_bp=1000,  # 10%
    )
    set_line = finance.add_budget_line(
        conn,
        ACTOR,
        budget_code="HAM26",
        category="set",
        planned_cents=100_000,
        committed_cents=80_000,
        description="Set build",
    )
    costume_line = finance.add_budget_line(
        conn,
        ACTOR,
        budget_code="HAM26",
        category="costume",
        planned_cents=50_000,
        description="Costumes",
    )
    return budget, set_line, costume_line


def test_budget_totals_contingency_and_variance(conn: sqlite3.Connection) -> None:
    make_house(conn)
    budget, set_line, _ = make_budget(conn)
    assert budget["code"] == "HAM26"
    shown = finance.get_budget(conn, "HAM26")
    assert shown["planned_cents"] == 150_000
    assert shown["contingency_cents"] == 15_000
    assert shown["planned_with_contingency_cents"] == 165_000
    assert shown["committed_cents"] == 80_000
    assert shown["remaining_cents"] == 165_000
    finance.update_budget_line(conn, ACTOR, int(set_line["id"]), actual_cents=110_000)
    variance = finance.budget_variance(conn, "HAM26")
    by_category = {row["category"]: row for row in variance["categories"]}
    assert by_category["set"]["over_budget"] is True
    assert by_category["set"]["spent_bp"] == 11_000
    assert by_category["set"]["remaining_cents"] == -10_000
    assert by_category["costume"]["spent_bp"] == 0
    assert variance["over_budget_categories"] == ["set"]
    assert variance["actual_cents"] == 110_000
    assert variance["remaining_cents"] == 55_000
    with pytest.raises(ConflictError):
        finance.add_budget(conn, ACTOR, code="HAM26", production_code="HAMLET", name="Again")
    with pytest.raises(NotFoundError):
        finance.get_budget(conn, "NOPE")
    assert len(finance.list_budgets(conn, production_code="HAMLET")) == 1


def test_budget_freeze_states(conn: sqlite3.Connection) -> None:
    make_house(conn)
    empty = finance.add_budget(conn, ACTOR, code="empty", production_code="HAMLET", name="Empty")
    assert empty["line_count"] == 0
    with pytest.raises(StateError):  # nothing planned to approve
        finance.set_budget_status(conn, ACTOR, "EMPTY", "approved")
    _, set_line, _ = make_budget(conn)
    with pytest.raises(StateError):  # cannot skip approval to locked
        finance.set_budget_status(conn, ACTOR, "HAM26", "locked")
    finance.update_budget(conn, ACTOR, "HAM26", contingency_bp=500)
    assert finance.get_budget(conn, "HAM26")["contingency_cents"] == 7_500
    finance.set_budget_status(conn, ACTOR, "HAM26", "approved")
    with pytest.raises(StateError):  # planned frozen
        finance.update_budget_line(conn, ACTOR, int(set_line["id"]), planned_cents=90_000)
    with pytest.raises(StateError):  # no new lines
        finance.add_budget_line(
            conn, ACTOR, budget_code="HAM26", category="props", planned_cents=1_000
        )
    with pytest.raises(StateError):  # contingency frozen
        finance.update_budget(conn, ACTOR, "HAM26", contingency_bp=100)
    moved = finance.update_budget_line(
        conn, ACTOR, int(set_line["id"]), committed_cents=95_000, actual_cents=40_000
    )
    assert moved["actual_cents"] == 40_000
    finance.set_budget_status(conn, ACTOR, "HAM26", "locked")
    with pytest.raises(StateError):  # everything frozen
        finance.update_budget_line(conn, ACTOR, int(set_line["id"]), actual_cents=41_000)
    with pytest.raises(StateError):  # no invoices against a locked budget
        finance.add_invoice(conn, ACTOR, code="INV1", payee_name="Timber Co", budget_code="HAM26")
    finance.set_budget_status(conn, ACTOR, "HAM26", "closed")
    with pytest.raises(StateError):  # terminal
        finance.set_budget_status(conn, ACTOR, "HAM26", "approved")
    assert len(finance.list_budgets(conn, status="closed")) == 1


def test_invoice_tax_issue_posts_actual_once_and_void_reverses(
    conn: sqlite3.Connection,
) -> None:
    make_house(conn)
    _, set_line, costume_line = make_budget(conn)
    finance.set_budget_status(conn, ACTOR, "HAM26", "approved")
    invoice = finance.add_invoice(
        conn,
        ACTOR,
        code="inv1",
        payee_name="Timber Co",
        payee_email="sales@timber.example",
        budget_code="HAM26",
        tax_bp=1000,  # 10%
    )
    assert invoice["production_code"] == "HAMLET"  # derived from the budget
    with pytest.raises(StateError):  # no lines yet
        finance.issue_invoice(conn, ACTOR, "INV1", issued_on="2026-09-15")
    with pytest.raises(ConflictError):  # line from another budget
        other = finance.add_budget(
            conn, ACTOR, code="other", production_code="HAMLET", name="Other"
        )
        foreign = finance.add_budget_line(
            conn, ACTOR, budget_code=str(other["code"]), category="set", planned_cents=100
        )
        finance.add_invoice_line(
            conn,
            ACTOR,
            invoice_code="INV1",
            description="Foreign",
            unit_cents=100,
            budget_line_id=int(foreign["id"]),
        )
    finance.add_invoice_line(
        conn,
        ACTOR,
        invoice_code="INV1",
        description="Plywood sheets",
        unit_cents=2_500,
        quantity=4,
        budget_line_id=int(set_line["id"]),
    )
    finance.add_invoice_line(
        conn,
        ACTOR,
        invoice_code="INV1",
        description="Fabric",
        unit_cents=10_000,
        budget_line_id=int(costume_line["id"]),
    )
    shown = finance.get_invoice(conn, "INV1")
    assert shown["subtotal_cents"] == 20_000
    assert shown["tax_cents"] == 2_000
    assert shown["total_cents"] == 22_000
    issued = finance.issue_invoice(conn, ACTOR, "INV1", issued_on="2026-09-15")
    assert issued["status"] == "issued"
    assert issued["due_on"] == "2026-10-15"  # default 30-day terms
    budget = finance.get_budget(conn, "HAM26")
    actuals = {line["category"]: line["actual_cents"] for line in budget["lines"]}
    assert actuals == {"set": 10_000, "costume": 10_000}
    with pytest.raises(StateError):  # cannot issue twice (no double posting)
        finance.issue_invoice(conn, ACTOR, "INV1", issued_on="2026-09-16")
    with pytest.raises(StateError):  # lines frozen after issue
        finance.add_invoice_line(
            conn, ACTOR, invoice_code="INV1", description="Late", unit_cents=100
        )
    voided = finance.void_invoice(conn, ACTOR, "INV1")
    assert voided["status"] == "void"
    budget = finance.get_budget(conn, "HAM26")
    assert all(line["actual_cents"] == 0 for line in budget["lines"])


def test_invoice_payments_overdue_and_void_rules(conn: sqlite3.Connection) -> None:
    make_house(conn)
    finance.add_invoice(conn, ACTOR, code="inv2", payee_name="Hire Co")
    finance.add_invoice_line(
        conn, ACTOR, invoice_code="INV2", description="Lighting hire", unit_cents=30_000
    )
    with pytest.raises(StateError):  # draft cannot take payment
        finance.pay_invoice(conn, ACTOR, "INV2", amount_cents=100, paid_on="2026-09-20")
    finance.issue_invoice(conn, ACTOR, "INV2", issued_on="2026-09-15", due_on="2026-09-30")
    with pytest.raises(ConflictError):  # overpayment
        finance.pay_invoice(conn, ACTOR, "INV2", amount_cents=30_001, paid_on="2026-09-20")
    with pytest.raises(ValidationError):  # paid before issued
        finance.pay_invoice(conn, ACTOR, "INV2", amount_cents=100, paid_on="2026-09-01")
    partial = finance.pay_invoice(conn, ACTOR, "INV2", amount_cents=10_000, paid_on="2026-09-20")
    assert partial["status"] == "partially_paid"
    assert partial["balance_cents"] == 20_000
    with pytest.raises(StateError):  # payments block voiding
        finance.void_invoice(conn, ACTOR, "INV2")
    swept = finance.mark_overdue(conn, ACTOR, as_of="2026-10-05")
    assert [row["code"] for row in swept] == ["INV2"]
    still = finance.pay_invoice(conn, ACTOR, "INV2", amount_cents=5_000, paid_on="2026-10-06")
    assert still["status"] == "overdue"  # part payment does not clear overdue
    settled = finance.pay_invoice(
        conn, ACTOR, "INV2", amount_cents=15_000, paid_on="2026-10-07", method="card"
    )
    assert settled["status"] == "paid"
    assert settled["balance_cents"] == 0
    assert len(settled["payments"]) == 3
    with pytest.raises(StateError):
        finance.pay_invoice(conn, ACTOR, "INV2", amount_cents=1, paid_on="2026-10-08")
    assert finance.mark_overdue(conn, ACTOR, as_of="2026-12-01") == []


def test_invoice_zero_total_and_production_mismatch(conn: sqlite3.Connection) -> None:
    make_house(conn)
    productions.add_production(conn, ACTOR, code="othello", title="Othello")
    make_budget(conn)
    with pytest.raises(ConflictError):
        finance.add_invoice(
            conn,
            ACTOR,
            code="invx",
            payee_name="X",
            budget_code="HAM26",
            production_code="OTHELLO",
        )
    finance.add_invoice(conn, ACTOR, code="free", payee_name="Sponsor")
    finance.add_invoice_line(conn, ACTOR, invoice_code="FREE", description="Donated", unit_cents=0)
    with pytest.raises(StateError):
        finance.issue_invoice(conn, ACTOR, "FREE", issued_on="2026-09-15")
    assert len(finance.list_invoices(conn, status="draft")) == 1


def test_aging_buckets(conn: sqlite3.Connection) -> None:
    make_house(conn)
    cases = (
        ("CUR", "2026-11-01"),  # not yet due at as_of
        ("D10", "2026-10-06"),  # 10 days over
        ("D45", "2026-09-01"),  # 45 days over
        ("D90", "2026-07-18"),  # 90 days over
    )
    for code, due in cases:
        finance.add_invoice(conn, ACTOR, code=code, payee_name=f"Payee {code}")
        finance.add_invoice_line(
            conn, ACTOR, invoice_code=code, description="Work", unit_cents=10_000
        )
        finance.issue_invoice(conn, ACTOR, code, issued_on="2026-07-01", due_on=due)
    report = finance.aging_report(conn, as_of="2026-10-16")
    buckets = {row["bucket"]: row for row in report["buckets"]}
    assert buckets["current"]["invoices"] == 1
    assert buckets["1_30"]["balance_cents"] == 10_000
    assert buckets["31_60"]["invoices"] == 1
    assert buckets["over_60"]["invoices"] == 1
    assert report["outstanding_cents"] == 40_000
    by_code = {row["code"]: row for row in report["invoices"]}
    assert by_code["D45"]["days_overdue"] == 45
    assert by_code["CUR"]["bucket"] == "current"


def test_production_cost_components(conn: sqlite3.Connection) -> None:
    make_house(conn)
    performance_id = add_performance(conn)
    _, set_line, _ = make_budget(conn)
    finance.set_budget_status(conn, ACTOR, "HAM26", "approved")
    finance.add_invoice(conn, ACTOR, code="inv1", payee_name="Timber Co", budget_code="HAM26")
    finance.add_invoice_line(
        conn,
        ACTOR,
        invoice_code="INV1",
        description="Plywood",
        unit_cents=10_000,
        budget_line_id=int(set_line["id"]),
    )
    finance.issue_invoice(conn, ACTOR, "INV1", issued_on="2026-09-15")
    finance.pay_invoice(conn, ACTOR, "INV1", amount_cents=4_000, paid_on="2026-09-20")
    # Contract estimate: 2022-09-01..2026-12-31 is 122 days = 18 weeks
    # at $500/week, no per-performance fee.
    add_person(conn, "alice")
    sign_contract(conn, "ALICE", "cast")
    # FOH payroll: one completed 3h usher shift at $20/hr.
    shift = foh.add_shift(
        conn,
        ACTOR,
        performance_id=performance_id,
        role="usher",
        starts_at="2026-10-01T18:15",
        ends_at="2026-10-01T21:15",
        hourly_rate_cents=2_000,
    )
    add_person(conn, "uma", "front_of_house")
    assignment = foh.assign(conn, ACTOR, shift_id=int(shift["id"]), person_code="UMA")
    foh.confirm(conn, ACTOR, int(assignment["id"]))
    foh.complete(conn, ACTOR, int(assignment["id"]))
    perform(conn, performance_id)
    # Royalty: $30 minimum for the one performed night, unpaid.
    rights.add_licensor(conn, ACTOR, code="estate", name="The Estate", kind="estate")
    licence = rights.add_licence(
        conn,
        ACTOR,
        production_code="HAMLET",
        licensor_code="ESTATE",
        kind="play",
        starts_on="2026-09-01",
        ends_on="2026-12-31",
        royalty_bp=1000,
        minimum_per_performance_cents=3_000,
    )
    rights.set_licence_status(conn, ACTOR, int(licence["id"]), "active")
    statement = rights.generate_statement(
        conn,
        ACTOR,
        int(licence["id"]),
        period_start="2026-10-01",
        period_end="2026-10-31",
    )
    rights.issue_statement(conn, ACTOR, int(statement["id"]), issued_on="2026-11-01")
    cost = finance.production_cost(conn, "HAMLET")
    assert cost["performed_performances"] == 1
    assert cost["budget_planned_cents"] == 150_000
    assert cost["budget_actual_cents"] == 10_000
    assert cost["invoices_paid_cents"] == 4_000
    assert cost["invoices_outstanding_cents"] == 6_000
    assert cost["royalty_due_cents"] == 3_000
    assert cost["royalty_balance_cents"] == 3_000
    assert cost["contract_estimate_cents"] == 18 * 50_000
    assert cost["foh_payroll_cents"] == 6_000
    assert cost["outstanding_cents"] == 9_000


def test_finance_cli_round_trip(run: Callable[..., int], capsys: pytest.CaptureFixture) -> None:
    assert run("venue", "add", "GRAND", "Grand Theatre") == 0
    assert run("stage", "add", "GRAND", "MAIN", "Main House") == 0
    assert run("section", "add", "GRAND", "MAIN", "STALLS", "Stalls") == 0
    assert run("seat", "add-row", "GRAND", "MAIN", "STALLS", "A", "10") == 0
    assert run("production", "add", "HAMLET", "Hamlet") == 0
    assert (
        run(
            "finance",
            "budget-add",
            "HAM26",
            "HAMLET",
            "Hamlet 2022",
            "--contingency-percent",
            "10",
        )
        == 0
    )
    assert (
        run(
            "finance",
            "budget-line-add",
            "HAM26",
            "set",
            "--planned",
            "1000",
            "--description",
            "Set build",
        )
        == 0
    )
    assert run("finance", "budget-show", "HAM26") == 0
    assert run("finance", "budget-list") == 0
    assert run("finance", "budget-status", "HAM26", "approved") == 0
    assert run("finance", "budget-variance", "HAM26") == 0
    assert (
        run(
            "finance",
            "invoice-add",
            "INV1",
            "Timber Co",
            "--budget",
            "HAM26",
            "--tax-percent",
            "10",
        )
        == 0
    )
    assert (
        run(
            "finance",
            "invoice-line-add",
            "INV1",
            "Plywood",
            "25",
            "--quantity",
            "4",
            "--budget-line",
            "1",
        )
        == 0
    )
    assert run("finance", "invoice-issue", "INV1", "2026-09-15") == 0
    assert run("finance", "invoice-pay", "INV1", "40", "2026-09-20") == 0
    assert run("finance", "invoice-show", "INV1") == 0
    assert run("finance", "invoice-list", "--status", "partially_paid") == 0
    assert run("finance", "aging", "2026-10-16") == 0
    assert run("finance", "invoice-overdue", "2026-10-16") == 0
    assert run("finance", "production-cost", "HAMLET") == 0
    out = capsys.readouterr().out
    assert "$110.00" in out  # $100 + 10% tax
    assert run("finance", "invoice-void", "INV1", actor=None) == 2
