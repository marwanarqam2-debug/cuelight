"""Co-productions: shares, pool entries, exact settlements."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable

import pytest

from cuelight import coproduction
from cuelight.errors import ConflictError, StateError, ValidationError
from tests.conftest import ACTOR
from tests.test_show import make_house


@pytest.fixture
def deal(conn: sqlite3.Connection) -> sqlite3.Connection:
    make_house(conn)
    coproduction.add_coproduction(conn, ACTOR, code="hamlet-co", production_code="HAMLET")
    coproduction.add_partner(
        conn,
        ACTOR,
        "HAMLET-CO",
        code="house",
        name="Grand Theatre",
        share_bp=6000,
        is_lead=True,
    )
    coproduction.add_partner(conn, ACTOR, "HAMLET-CO", code="tourco", name="TourCo", share_bp=4000)
    return conn


def activate(conn: sqlite3.Connection) -> None:
    coproduction.set_status(conn, ACTOR, "HAMLET-CO", "agreed")
    coproduction.set_status(conn, ACTOR, "HAMLET-CO", "active")


def test_allocate_largest_remainder_exact() -> None:
    assert coproduction.allocate(101, [3333, 3333, 3334]) == [34, 33, 34]
    assert coproduction.allocate(100, [6000, 4000]) == [60, 40]
    assert coproduction.allocate(1, [5000, 5000]) == [1, 0]
    assert sum(coproduction.allocate(999_999, [1234, 3456, 5310])) == 999_999
    assert coproduction.allocate(500, []) == []


def test_share_gates(deal: sqlite3.Connection) -> None:
    conn = deal
    with pytest.raises(ValidationError):  # already 10000bp
        coproduction.add_partner(conn, ACTOR, "HAMLET-CO", code="extra", name="Extra", share_bp=1)
    with pytest.raises(ConflictError):  # second lead (share fits after re-cut)
        coproduction.set_share(conn, ACTOR, "HAMLET-CO", "TOURCO", 3000)
        coproduction.add_partner(
            conn,
            ACTOR,
            "HAMLET-CO",
            code="extra",
            name="Extra",
            share_bp=1000,
            is_lead=True,
        )
    with pytest.raises(StateError):  # shares now 9000bp, cannot agree
        coproduction.set_status(conn, ACTOR, "HAMLET-CO", "agreed")
    coproduction.add_partner(conn, ACTOR, "HAMLET-CO", code="extra", name="Extra", share_bp=1000)
    activate(conn)
    with pytest.raises(StateError):  # shares frozen after draft
        coproduction.set_share(conn, ACTOR, "HAMLET-CO", "HOUSE", 5000)
    with pytest.raises(ConflictError):  # production already shared
        coproduction.add_coproduction(conn, ACTOR, code="again", production_code="HAMLET")


def test_entries_and_settlement_arithmetic(deal: sqlite3.Connection) -> None:
    conn = deal
    with pytest.raises(StateError):  # money cannot move while draft
        coproduction.add_entry(
            conn,
            ACTOR,
            "HAMLET-CO",
            kind="cost",
            amount_cents=100,
            occurred_on="2026-09-01",
        )
    activate(conn)
    with pytest.raises(ValidationError):  # contribution needs a partner
        coproduction.add_entry(
            conn,
            ACTOR,
            "HAMLET-CO",
            kind="contribution",
            amount_cents=100,
            occurred_on="2026-09-01",
        )
    coproduction.add_entry(
        conn,
        ACTOR,
        "HAMLET-CO",
        kind="contribution",
        amount_cents=100_000,
        occurred_on="2026-09-01",
        partner_code="HOUSE",
    )
    coproduction.add_entry(
        conn,
        ACTOR,
        "HAMLET-CO",
        kind="contribution",
        amount_cents=50_000,
        occurred_on="2026-09-01",
        partner_code="TOURCO",
    )
    coproduction.add_entry(
        conn,
        ACTOR,
        "HAMLET-CO",
        kind="cost",
        amount_cents=90_001,
        occurred_on="2026-09-15",
        category="set",
    )
    coproduction.add_entry(
        conn,
        ACTOR,
        "HAMLET-CO",
        kind="revenue",
        amount_cents=30_000,
        occurred_on="2026-09-20",
        category="box office",
    )
    view = coproduction.get_coproduction(conn, "HAMLET-CO")
    assert view["pool_balance_cents"] == 89_999
    settlement = coproduction.create_settlement(
        conn, ACTOR, "HAMLET-CO", period_from="2026-09-01", period_to="2026-09-30"
    )
    lines = {line["partner_code"]: line for line in settlement["lines"]}
    # Costs 90001 at 60/40 -> 54001/36000 (largest remainder to HOUSE).
    assert lines["HOUSE"]["cost_share_cents"] == 54_001
    assert lines["TOURCO"]["cost_share_cents"] == 36_000
    assert lines["HOUSE"]["net_cents"] == 100_000 + 18_000 - 54_001
    assert lines["TOURCO"]["net_cents"] == 50_000 + 12_000 - 36_000
    assert sum(line["net_cents"] for line in lines.values()) == 89_999
    with pytest.raises(StateError):  # claimed entries are frozen
        entry = coproduction.list_entries(conn, "HAMLET-CO")[0]
        coproduction.void_entry(conn, ACTOR, int(entry["id"]))
    with pytest.raises(StateError):  # nothing left in period
        coproduction.create_settlement(
            conn, ACTOR, "HAMLET-CO", period_from="2026-09-01", period_to="2026-09-30"
        )


def test_void_settlement_releases_entries(deal: sqlite3.Connection) -> None:
    conn = deal
    activate(conn)
    entry = coproduction.add_entry(
        conn,
        ACTOR,
        "HAMLET-CO",
        kind="cost",
        amount_cents=10_000,
        occurred_on="2026-09-10",
    )
    settlement = coproduction.create_settlement(
        conn, ACTOR, "HAMLET-CO", period_from="2026-09-01", period_to="2026-09-30"
    )
    coproduction.set_settlement_status(conn, ACTOR, int(settlement["id"]), "void")
    assert coproduction.get_coproduction(conn, "HAMLET-CO")["unsettled_entries"] == 1
    coproduction.void_entry(conn, ACTOR, int(entry["id"]))
    assert coproduction.get_coproduction(conn, "HAMLET-CO")["costs_cents"] == 0


def test_pay_lines_both_directions_and_close(deal: sqlite3.Connection) -> None:
    conn = deal
    activate(conn)
    # Only HOUSE contributes; costs exceed it, so TOURCO owes the pool.
    coproduction.add_entry(
        conn,
        ACTOR,
        "HAMLET-CO",
        kind="contribution",
        amount_cents=60_000,
        occurred_on="2026-09-01",
        partner_code="HOUSE",
    )
    coproduction.add_entry(
        conn,
        ACTOR,
        "HAMLET-CO",
        kind="cost",
        amount_cents=100_000,
        occurred_on="2026-09-10",
    )
    settlement = coproduction.create_settlement(
        conn, ACTOR, "HAMLET-CO", period_from="2026-09-01", period_to="2026-09-30"
    )
    lines = {line["partner_code"]: line for line in settlement["lines"]}
    assert lines["HOUSE"]["net_cents"] == 0
    assert lines["TOURCO"]["net_cents"] == -40_000
    assert lines["TOURCO"]["direction"] == "from_partner"
    with pytest.raises(StateError):  # not issued yet
        coproduction.pay_line(
            conn,
            ACTOR,
            int(settlement["id"]),
            "TOURCO",
            amount_cents=40_000,
            paid_on="2026-10-01",
        )
    coproduction.set_settlement_status(conn, ACTOR, int(settlement["id"]), "issued")
    with pytest.raises(ValidationError):  # overpayment
        coproduction.pay_line(
            conn,
            ACTOR,
            int(settlement["id"]),
            "TOURCO",
            amount_cents=40_001,
            paid_on="2026-10-01",
        )
    paid = coproduction.pay_line(
        conn,
        ACTOR,
        int(settlement["id"]),
        "TOURCO",
        amount_cents=40_000,
        paid_on="2026-10-01",
        method="transfer",
    )
    assert paid["status"] == "paid"  # HOUSE line was zero, already settled
    coproduction.set_status(conn, ACTOR, "HAMLET-CO", "settling")
    closed = coproduction.set_status(conn, ACTOR, "HAMLET-CO", "closed")
    assert closed["status"] == "closed"


def test_close_blocked_by_unsettled(deal: sqlite3.Connection) -> None:
    conn = deal
    activate(conn)
    coproduction.add_entry(
        conn,
        ACTOR,
        "HAMLET-CO",
        kind="revenue",
        amount_cents=5_000,
        occurred_on="2026-09-10",
    )
    coproduction.set_status(conn, ACTOR, "HAMLET-CO", "settling")
    with pytest.raises(StateError):
        coproduction.set_status(conn, ACTOR, "HAMLET-CO", "closed")


def test_reports(deal: sqlite3.Connection) -> None:
    conn = deal
    activate(conn)
    coproduction.add_entry(
        conn,
        ACTOR,
        "HAMLET-CO",
        kind="contribution",
        amount_cents=10_000,
        occurred_on="2026-09-01",
        partner_code="HOUSE",
    )
    coproduction.add_entry(
        conn,
        ACTOR,
        "HAMLET-CO",
        kind="cost",
        amount_cents=4_000,
        occurred_on="2026-09-05",
        category="costumes",
    )
    report = coproduction.deal_report(conn, "HAMLET-CO")
    assert report["pool_balance_cents"] == 6_000
    assert report["unsettled_entries"] == 2
    assert {row["category"] for row in report["by_category"]} == {"", "costumes"}
    statement = coproduction.partner_statement(conn, "HAMLET-CO", "HOUSE")
    assert statement["share_bp"] == 6000
    assert statement["contributions_cents"] == 10_000
    assert len(statement["entries"]) == 1


def test_cli_round_trip(run: Callable[..., int], capsys: pytest.CaptureFixture[str]) -> None:
    assert run("production", "add", "HAMLET", "Hamlet") == 0
    assert run("coprod", "add", "HAMLET-CO", "HAMLET") == 0
    assert run("coprod", "partner-add", "HAMLET-CO", "HOUSE", "Grand", "6000", "--lead") == 0
    assert run("coprod", "partner-add", "HAMLET-CO", "TOURCO", "TourCo", "4000") == 0
    assert run("coprod", "status", "HAMLET-CO", "agreed") == 0
    assert run("coprod", "status", "HAMLET-CO", "active") == 0
    assert (
        run(
            "coprod",
            "entry-add",
            "HAMLET-CO",
            "contribution",
            "1000.00",
            "2026-09-01",
            "--partner",
            "HOUSE",
        )
        == 0
    )
    assert (
        run(
            "coprod",
            "entry-add",
            "HAMLET-CO",
            "cost",
            "400.00",
            "2026-09-10",
            "--category",
            "set",
        )
        == 0
    )
    assert run("coprod", "settle", "HAMLET-CO", "2026-09-01", "2026-09-30") == 0
    assert run("coprod", "settlement-status", "1", "issued") == 0
    assert run("coprod", "report", "deal", "HAMLET-CO") == 0
    assert run("coprod", "report", "partner", "HAMLET-CO", "--partner", "HOUSE") == 0
    out = capsys.readouterr().out
    assert "HAMLET-CO" in out
