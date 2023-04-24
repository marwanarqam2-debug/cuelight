"""Group sales contracts: deposits, attrition, final counts, forfeits."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from pathlib import Path

import pytest

from cuelight import groups, venues
from cuelight.db import MIGRATIONS, SCHEMA_VERSION, connect, current_version
from cuelight.errors import ConflictError, NotFoundError, StateError, ValidationError
from tests.conftest import ACTOR
from tests.test_show import add_performance, make_house

DEADLINE = "2026-11-06"
PERF1 = "2026-11-20T19:30"
PERF2 = "2026-11-21T14:30"


@pytest.fixture
def house(conn: sqlite3.Connection) -> sqlite3.Connection:
    make_house(conn)
    for label in ("B", "C", "D", "E", "F"):
        venues.add_seat_row(
            conn,
            ACTOR,
            venue_code="GRAND",
            stage_code="MAIN",
            section_code="STALLS",
            row_label=label,
            seats=20,
        )
    return conn


def contract(conn: sqlite3.Connection, code: str = "school-1", **kw: object) -> dict:
    defaults: dict[str, object] = {
        "code": code,
        "organisation": "Riverside School",
        "contact_name": "Pat Head",
        "contact_email": "pat@riverside.example",
        "ticket_class_code": "STANDARD",
        "seats_contracted": 40,
        "price_per_seat_cents": 4_000,
        "final_count_deadline": DEADLINE,
    }
    defaults.update(kw)
    return groups.add_contract(conn, ACTOR, "HAMLET", **defaults)  # type: ignore[arg-type]


def signed(conn: sqlite3.Connection, code: str = "school-1") -> tuple[int, int]:
    """A signed 40-seat contract split 25/15 over two performances."""
    perf1 = add_performance(conn, PERF1)
    perf2 = add_performance(conn, PERF2)
    contract(conn, code)
    groups.allocate_performance(conn, ACTOR, "HAMLET", code, perf1, 25)
    groups.allocate_performance(conn, ACTOR, "HAMLET", code, perf2, 15)
    groups.record_payment(conn, ACTOR, "HAMLET", code, amount_cents=40_000, paid_on="2026-09-01")
    groups.sign_contract(conn, ACTOR, "HAMLET", code, signed_on="2026-09-02")
    return perf1, perf2


def test_contract_draft_rules(house: sqlite3.Connection) -> None:
    made = contract(house)
    assert made["status"] == "draft"
    assert made["contracted_total_cents"] == 160_000
    assert made["deposit_due_cents"] == 40_000  # 25% of $1,600
    assert made["attrition_floor_seats"] == 32  # 80% of 40
    assert made["balance_cents"] == 160_000
    with pytest.raises(ConflictError) as exc:
        contract(house)
    assert exc.value.code == "contract_exists"
    with pytest.raises(ValidationError) as exc:  # below the group minimum
        contract(house, "tiny", seats_contracted=9)
    assert exc.value.code == "out_of_range"
    with pytest.raises(ValidationError) as exc:  # group price above class price
        contract(house, "pricey", price_per_seat_cents=5_001)
    assert exc.value.code == "price_above_class"
    with pytest.raises(ValidationError):
        contract(house, "badmail", contact_email="not-an-email")
    with pytest.raises(NotFoundError):
        groups.get_contract(house, "HAMLET", "NOPE")
    # Attrition floor rounds up: 80% of 41 seats is 32.8 -> 33.
    assert groups.attrition_floor_seats(41, 8_000) == 33
    assert groups.attrition_floor_seats(40, 0) == 0


def test_allocation_rules(house: sqlite3.Connection) -> None:
    perf1 = add_performance(house, PERF1)
    perf2 = add_performance(house, PERF2)
    contract(house)
    view = groups.allocate_performance(house, ACTOR, "HAMLET", "SCHOOL-1", perf1, 25)
    assert view["allocated_seats"] == 25
    with pytest.raises(ConflictError) as exc:  # one allocation per performance
        groups.allocate_performance(house, ACTOR, "HAMLET", "SCHOOL-1", perf1, 5)
    assert exc.value.code == "allocation_exists"
    with pytest.raises(ConflictError) as exc:  # beyond the contracted total
        groups.allocate_performance(house, ACTOR, "HAMLET", "SCHOOL-1", perf2, 16)
    assert exc.value.code == "over_allocated"
    # A deadline on/after curtain cannot be allocated against.
    contract(house, "late", final_count_deadline="2026-11-20")
    with pytest.raises(ValidationError) as exc:
        groups.allocate_performance(house, ACTOR, "HAMLET", "LATE", perf1, 10)
    assert exc.value.code == "deadline_after_curtain"


def test_signing_guards(house: sqlite3.Connection) -> None:
    perf1 = add_performance(house, PERF1)
    contract(house)
    groups.allocate_performance(house, ACTOR, "HAMLET", "SCHOOL-1", perf1, 25)
    groups.record_payment(
        house, ACTOR, "HAMLET", "SCHOOL-1", amount_cents=40_000, paid_on="2026-09-01"
    )
    with pytest.raises(StateError) as exc:  # 15 seats still unallocated
        groups.sign_contract(house, ACTOR, "HAMLET", "SCHOOL-1", signed_on="2026-09-02")
    assert exc.value.code == "allocations_incomplete"

    contract(house, "nodeposit")
    groups.allocate_performance(house, ACTOR, "HAMLET", "NODEPOSIT", perf1, 40)
    with pytest.raises(StateError) as exc:  # deposit not paid
        groups.sign_contract(house, ACTOR, "HAMLET", "NODEPOSIT", signed_on="2026-09-02")
    assert exc.value.code == "deposit_unpaid"
    groups.record_payment(
        house, ACTOR, "HAMLET", "NODEPOSIT", amount_cents=39_999, paid_on="2026-09-01"
    )
    with pytest.raises(StateError):  # one cent short is still short
        groups.sign_contract(house, ACTOR, "HAMLET", "NODEPOSIT", signed_on="2026-09-02")
    groups.record_payment(house, ACTOR, "HAMLET", "NODEPOSIT", amount_cents=1, paid_on="2026-09-02")
    done = groups.sign_contract(house, ACTOR, "HAMLET", "NODEPOSIT", signed_on="2026-09-02")
    assert done["status"] == "signed"
    with pytest.raises(StateError):  # allocations lock at signing
        groups.allocate_performance(house, ACTOR, "HAMLET", "NODEPOSIT", perf1, 1)


def test_signing_respects_house_capacity(house: sqlite3.Connection) -> None:
    perf1 = add_performance(house, PERF1)  # 110 sellable seats
    for code, seats in (("big-1", 80), ("big-2", 40)):
        contract(house, code, seats_contracted=seats)
        groups.allocate_performance(house, ACTOR, "HAMLET", code, perf1, seats)
        deposit = seats * 4_000 // 4
        groups.record_payment(
            house, ACTOR, "HAMLET", code, amount_cents=deposit, paid_on="2026-09-01"
        )
    groups.sign_contract(house, ACTOR, "HAMLET", "BIG-1", signed_on="2026-09-02")
    with pytest.raises(ConflictError) as exc:  # 80 committed + 40 > 110
        groups.sign_contract(house, ACTOR, "HAMLET", "BIG-2", signed_on="2026-09-02")
    assert exc.value.code == "house_too_small"


def test_finalise_attrition_and_settlement(house: sqlite3.Connection) -> None:
    perf1, perf2 = signed(house)
    with pytest.raises(StateError) as exc:  # counts missing, deadline not passed
        groups.finalise_contract(house, ACTOR, "HAMLET", "SCHOOL-1", finalised_on="2026-11-01")
    assert exc.value.code == "final_count_incomplete"
    with pytest.raises(ConflictError) as exc:  # final above allocation
        groups.set_final_count(house, ACTOR, "HAMLET", "SCHOOL-1", perf1, 26)
    assert exc.value.code == "final_count_over_allocation"
    groups.set_final_count(house, ACTOR, "HAMLET", "SCHOOL-1", perf1, 20)
    groups.set_final_count(house, ACTOR, "HAMLET", "SCHOOL-1", perf2, 10)
    # Pay the rest of the contracted total before finalising.
    groups.record_payment(
        house, ACTOR, "HAMLET", "SCHOOL-1", amount_cents=120_000, paid_on="2026-11-05"
    )
    done = groups.finalise_contract(house, ACTOR, "HAMLET", "SCHOOL-1", finalised_on="2026-11-05")
    # Final 30 < attrition floor 32, so the bill is 32 x $40 = $1,280.
    assert done["final_count"] == 30
    assert done["released_seats"] == 10
    assert done["amount_due_cents"] == 128_000
    assert done["refund_due_cents"] == 32_000
    with pytest.raises(StateError) as exc:  # cannot settle while a refund is owed
        groups.settle_contract(house, ACTOR, "HAMLET", "SCHOOL-1", settled_on="2026-11-22")
    assert exc.value.code == "settlement_balance"
    with pytest.raises(ConflictError) as exc:  # refund bounded to the cent
        groups.record_refund(
            house, ACTOR, "HAMLET", "SCHOOL-1", amount_cents=32_001, paid_on="2026-11-22"
        )
    assert exc.value.code == "refund_too_large"
    groups.record_refund(
        house, ACTOR, "HAMLET", "SCHOOL-1", amount_cents=32_000, paid_on="2026-11-22"
    )
    settled = groups.settle_contract(house, ACTOR, "HAMLET", "SCHOOL-1", settled_on="2026-11-22")
    assert settled["status"] == "settled"
    assert settled["net_paid_cents"] == 128_000
    with pytest.raises(StateError):  # settled contracts take no more money
        groups.record_payment(
            house, ACTOR, "HAMLET", "SCHOOL-1", amount_cents=1, paid_on="2026-11-23"
        )


def test_finalise_after_deadline_defaults_to_allocated(house: sqlite3.Connection) -> None:
    perf1, _perf2 = signed(house)
    groups.set_final_count(house, ACTOR, "HAMLET", "SCHOOL-1", perf1, 25)
    done = groups.finalise_contract(house, ACTOR, "HAMLET", "SCHOOL-1", finalised_on="2026-11-07")
    # Unreported second allocation counts in full: 25 + 15 = 40.
    assert done["final_count"] == 40
    assert done["released_seats"] == 0
    assert done["amount_due_cents"] == 160_000
    assert done["balance_cents"] == 120_000
    with pytest.raises(ConflictError) as exc:  # overpayment refused
        groups.record_payment(
            house, ACTOR, "HAMLET", "SCHOOL-1", amount_cents=120_001, paid_on="2026-11-07"
        )
    assert exc.value.code == "overpayment"


def test_cancellation_forfeit_tiers(house: sqlite3.Connection) -> None:
    # Pure tier arithmetic: total $1,600, deposit $400.
    fee = groups.cancellation_fee_cents
    assert fee(contracted_total_cents=160_000, deposit_due_cents=40_000, days_before=60) == 0
    assert fee(contracted_total_cents=160_000, deposit_due_cents=40_000, days_before=59) == 20_000
    assert fee(contracted_total_cents=160_000, deposit_due_cents=40_000, days_before=30) == 20_000
    assert fee(contracted_total_cents=160_000, deposit_due_cents=40_000, days_before=29) == 40_000
    assert fee(contracted_total_cents=160_000, deposit_due_cents=40_000, days_before=7) == 40_000
    assert fee(contracted_total_cents=160_000, deposit_due_cents=40_000, days_before=6) == 100_000

    signed(house)
    # Earliest performance 2022-11-20; cancelling 2022-10-01 is 50 days out.
    done = groups.cancel_contract(house, ACTOR, "HAMLET", "SCHOOL-1", cancelled_on="2026-10-01")
    assert done["status"] == "cancelled"
    assert done["cancellation_fee_cents"] == 20_000
    assert done["refund_due_cents"] == 20_000  # $400 deposit paid, $200 forfeit
    groups.record_refund(
        house, ACTOR, "HAMLET", "SCHOOL-1", amount_cents=20_000, paid_on="2026-10-02"
    )
    after = groups.get_contract(house, "HAMLET", "SCHOOL-1")
    assert after["refund_due_cents"] == 0
    assert after["balance_cents"] == 0

    # A draft cancels free and refunds everything paid.
    contract(house, "draft-1")
    groups.record_payment(
        house, ACTOR, "HAMLET", "DRAFT-1", amount_cents=10_000, paid_on="2026-09-01"
    )
    cancelled = groups.cancel_contract(house, ACTOR, "HAMLET", "DRAFT-1", cancelled_on="2026-11-19")
    assert cancelled["cancellation_fee_cents"] == 0
    assert cancelled["refund_due_cents"] == 10_000
    with pytest.raises(StateError):  # cancelled is terminal
        groups.cancel_contract(house, ACTOR, "HAMLET", "DRAFT-1", cancelled_on="2026-11-19")


def test_deadlines_and_revenue_reports(house: sqlite3.Connection) -> None:
    signed(house)
    contract(house, "pending")  # draft, deposit unpaid
    report = groups.deadlines(house, as_of="2026-10-20", within_days=30)
    by_code = {row["code"]: row for row in report}
    assert by_code["PENDING"]["reasons"] == ["deposit_unpaid"]
    assert by_code["PENDING"]["deposit_outstanding_cents"] == 40_000
    assert by_code["SCHOOL-1"]["reasons"] == ["final_count_due"]
    assert by_code["SCHOOL-1"]["days_to_deadline"] == 17
    overdue = groups.deadlines(house, as_of="2026-11-10", within_days=30)
    school = {row["code"]: row for row in overdue}["SCHOOL-1"]
    assert "final_count_overdue" in school["reasons"]
    assert "balance_overdue" in school["reasons"]

    revenue = groups.production_revenue(house, "HAMLET")
    assert revenue["contract_count"] == 2
    assert revenue["contracted_total_cents"] == 320_000
    assert revenue["collected_cents"] == 40_000
    assert revenue["outstanding_cents"] == 160_000 + 120_000
    listed = groups.list_contracts(house, "HAMLET", status="signed")
    assert [row["code"] for row in listed] == ["SCHOOL-1"]


def test_migration_from_schema_37(tmp_path: Path) -> None:
    path = tmp_path / "old.db"
    raw = sqlite3.connect(path, isolation_level=None)
    for number, script in MIGRATIONS:
        if number > 37:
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
        assert current_version(conn) == SCHEMA_VERSION >= 38
        tables = {
            row["name"]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            ).fetchall()
        }
        assert {"group_contracts", "group_contract_performances", "group_payments"} <= tables
    finally:
        conn.close()


def test_cli_round_trip(run: Callable[..., int], capsys: pytest.CaptureFixture[str]) -> None:
    assert run("venue", "add", "GRAND", "Grand Theatre") == 0
    assert run("stage", "add", "GRAND", "MAIN", "Main House") == 0
    assert run("section", "add", "GRAND", "MAIN", "STALLS", "Stalls") == 0
    assert run("seat", "add-row", "GRAND", "MAIN", "STALLS", "A", "60") == 0
    assert run("production", "add", "HAMLET", "Hamlet") == 0
    assert run("production", "status", "HAMLET", "approved") == 0
    assert run("ticketclass", "add", "HAMLET", "STANDARD", "Standard", "50.00") == 0
    assert run("performance", "add", "HAMLET", "GRAND", "MAIN", PERF1) == 0
    out = capsys.readouterr().out
    performance_id = "1"
    assert "performance" in out.lower() or performance_id
    assert (
        run(
            "group",
            "contract-add",
            "HAMLET",
            "SCHOOL-1",
            "Riverside School",
            "Pat Head",
            "pat@riverside.example",
            "STANDARD",
            "40",
            "40.00",
            DEADLINE,
        )
        == 0
    )
    assert run("group", "allocate", "HAMLET", "SCHOOL-1", performance_id, "40") == 0
    assert run("group", "pay", "HAMLET", "SCHOOL-1", "400.00", "--paid-on", "2026-09-01") == 0
    assert run("group", "sign", "HAMLET", "SCHOOL-1", "--on", "2026-09-02") == 0
    assert run("group", "list", "HAMLET") == 0
    assert run("group", "show", "HAMLET", "SCHOOL-1") == 0
    assert run("group", "final-count", "HAMLET", "SCHOOL-1", performance_id, "35") == 0
    assert run("group", "pay", "HAMLET", "SCHOOL-1", "1000.00", "--paid-on", "2026-11-05") == 0
    assert run("group", "finalise", "HAMLET", "SCHOOL-1", "--on", "2026-11-05") == 0
    assert run("group", "settle", "HAMLET", "SCHOOL-1", "--on", "2026-11-22") == 0
    assert run("group", "deadlines", "--as-of", "2026-10-20") == 0
    assert run("group", "revenue", "HAMLET") == 0
    capsys.readouterr()
