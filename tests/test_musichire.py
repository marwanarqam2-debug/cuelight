"""Music hire: agreement lifecycle, accrual, deposit arithmetic, closure."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from pathlib import Path

import pytest

from cuelight import boxoffice, musichire, orchestra, people
from cuelight.db import MIGRATIONS, SCHEMA_VERSION, connect, current_version
from cuelight.errors import ConflictError, NotFoundError, StateError, ValidationError
from tests.conftest import ACTOR
from tests.test_show import add_performance, make_house


@pytest.fixture
def house(conn: sqlite3.Connection) -> sqlite3.Connection:
    make_house(conn)
    people.add_person(
        conn,
        ACTOR,
        code="flute1",
        name="Flute One",
        email="flute1@example.com",
        disciplines=("musician",),
    )
    orchestra.add_part(
        conn,
        ACTOR,
        "HAMLET",
        code="flute-parts",
        title="Flute parts",
        instrument="flute",
        copies=2,
        hire_fee_cents=20_000,
        replacement_cents=15_000,
    )
    return conn


def agreement(conn: sqlite3.Connection) -> None:
    musichire.add_agreement(
        conn,
        ACTOR,
        "HAMLET",
        code="hire-1",
        publisher="Grand Music Library",
        per_performance_fee_cents=12_500,
        parts_rental_cents=40_000,
        deposit_cents=50_000,
        starts_on="2026-09-01",
        ends_on="2026-12-31",
    )
    musichire.link_part(conn, ACTOR, "HAMLET", "HIRE-1", "FLUTE-PARTS")


def active(conn: sqlite3.Connection) -> None:
    agreement(conn)
    musichire.record_payment(
        conn,
        ACTOR,
        "HAMLET",
        "HIRE-1",
        kind="deposit",
        amount_cents=50_000,
        paid_on="2026-09-01",
    )
    musichire.set_agreement_status(conn, ACTOR, "HAMLET", "HIRE-1", "active")


def perform(conn: sqlite3.Connection, starts_at: str) -> int:
    performance_id = add_performance(conn, starts_at)
    boxoffice.set_performance_status(conn, ACTOR, performance_id, "on_sale")
    boxoffice.set_performance_status(
        conn, ACTOR, performance_id, "performed", now="2027-03-01T00:00"
    )
    return performance_id


def test_agreement_validation_and_link_rules(house: sqlite3.Connection) -> None:
    conn = house
    with pytest.raises(ValidationError):
        musichire.add_agreement(
            conn,
            ACTOR,
            "HAMLET",
            code="x",
            publisher="P",
            starts_on="2026-12-31",
            ends_on="2026-09-01",
        )
    agreement(conn)
    with pytest.raises(ConflictError):
        musichire.add_agreement(
            conn,
            ACTOR,
            "HAMLET",
            code="hire-1",
            publisher="Other",
            starts_on="2026-09-01",
            ends_on="2026-12-31",
        )
    musichire.add_agreement(
        conn,
        ACTOR,
        "HAMLET",
        code="hire-2",
        publisher="Other Library",
        starts_on="2026-09-01",
        ends_on="2026-12-31",
    )
    with pytest.raises(ConflictError) as exc:
        musichire.link_part(conn, ACTOR, "HAMLET", "HIRE-2", "FLUTE-PARTS")
    assert exc.value.code == "part_already_linked"
    with pytest.raises(NotFoundError):
        musichire.get_agreement(conn, "HAMLET", "NOPE")


def test_activation_needs_parts_and_full_deposit(house: sqlite3.Connection) -> None:
    conn = house
    musichire.add_agreement(
        conn,
        ACTOR,
        "HAMLET",
        code="hire-1",
        publisher="Grand Music Library",
        deposit_cents=50_000,
        starts_on="2026-09-01",
        ends_on="2026-12-31",
    )
    with pytest.raises(StateError) as exc:
        musichire.set_agreement_status(conn, ACTOR, "HAMLET", "HIRE-1", "active")
    assert exc.value.code == "no_parts_linked"
    musichire.link_part(conn, ACTOR, "HAMLET", "HIRE-1", "FLUTE-PARTS")
    with pytest.raises(StateError) as exc:
        musichire.set_agreement_status(conn, ACTOR, "HAMLET", "HIRE-1", "active")
    assert exc.value.code == "deposit_not_held"
    musichire.record_payment(
        conn,
        ACTOR,
        "HAMLET",
        "HIRE-1",
        kind="deposit",
        amount_cents=20_000,
        paid_on="2026-09-01",
    )
    with pytest.raises(StateError) as exc:
        musichire.record_payment(
            conn,
            ACTOR,
            "HAMLET",
            "HIRE-1",
            kind="deposit",
            amount_cents=30_001,
            paid_on="2026-09-02",
        )
    assert exc.value.code == "deposit_overpaid"
    musichire.record_payment(
        conn,
        ACTOR,
        "HAMLET",
        "HIRE-1",
        kind="deposit",
        amount_cents=30_000,
        paid_on="2026-09-02",
    )
    assert (
        musichire.set_agreement_status(conn, ACTOR, "HAMLET", "HIRE-1", "active")["status"]
        == "active"
    )
    with pytest.raises(StateError) as exc:
        musichire.set_agreement_status(conn, ACTOR, "HAMLET", "HIRE-1", "draft")
    assert exc.value.code == "bad_transition"


def test_accrual_from_performed_performances_only(house: sqlite3.Connection) -> None:
    conn = house
    active(conn)
    perform(conn, "2026-10-01T19:30")
    perform(conn, "2026-10-02T19:30")
    add_performance(conn, "2026-10-03T19:30")  # scheduled, not performed
    perform(conn, "2027-02-01T19:30")  # outside the agreement window
    result = musichire.accrue(conn, ACTOR, "HAMLET", "HIRE-1", charged_on="2026-10-05")
    assert len(result["charges_created"]) == 3  # rental + 2 performances
    assert result["charges_cents"] == 40_000 + 2 * 12_500
    assert result["balance_due_cents"] == 65_000
    again = musichire.accrue(conn, ACTOR, "HAMLET", "HIRE-1", charged_on="2026-10-06")
    assert again["charges_created"] == []
    assert again["charges_cents"] == 65_000


def test_damage_loss_charges_and_issue_link(house: sqlite3.Connection) -> None:
    conn = house
    active(conn)
    issued = orchestra.issue_part(
        conn,
        ACTOR,
        "HAMLET",
        "FLUTE-PARTS",
        "FLUTE1",
        issued_on="2026-09-10",
        due_on="2026-11-30",
    )
    issue_id = int(issued["issue_id"])
    with pytest.raises(ValidationError) as exc:
        musichire.record_charge(
            conn,
            ACTOR,
            "HAMLET",
            "HIRE-1",
            kind="per_performance",
            amount_cents=100,
            charged_on="2026-10-01",
        )
    assert exc.value.code == "charge_accrues"
    with pytest.raises(ValidationError) as exc:
        musichire.record_charge(
            conn,
            ACTOR,
            "HAMLET",
            "HIRE-1",
            kind="damage",
            amount_cents=100,
            charged_on="2026-10-01",
            issue_id=999,
        )
    assert exc.value.code == "issue_not_linked"
    result = musichire.record_charge(
        conn,
        ACTOR,
        "HAMLET",
        "HIRE-1",
        kind="damage",
        amount_cents=7_250,
        charged_on="2026-10-01",
        description="Water damage to part 2",
        issue_id=issue_id,
    )
    assert result["balance_due_cents"] == 7_250


def test_deposit_arithmetic_exact_to_cent(house: sqlite3.Connection) -> None:
    conn = house
    active(conn)
    perform(conn, "2026-10-01T19:30")
    musichire.accrue(conn, ACTOR, "HAMLET", "HIRE-1", charged_on="2026-10-05")
    # Charges 52_500, deposit held 50_000: only 0 refundable.
    view = musichire.get_agreement(conn, "HAMLET", "HIRE-1")
    assert view["refundable_cents"] == 0
    with pytest.raises(StateError) as exc:
        musichire.record_payment(
            conn,
            ACTOR,
            "HAMLET",
            "HIRE-1",
            kind="deposit_refund",
            amount_cents=1,
            paid_on="2026-10-06",
        )
    assert exc.value.code == "deposit_not_refundable"
    with pytest.raises(StateError) as exc:
        musichire.record_payment(
            conn,
            ACTOR,
            "HAMLET",
            "HIRE-1",
            kind="payment",
            amount_cents=52_501,
            paid_on="2026-10-06",
        )
    assert exc.value.code == "overpayment"
    musichire.record_payment(
        conn,
        ACTOR,
        "HAMLET",
        "HIRE-1",
        kind="payment",
        amount_cents=20_000,
        paid_on="2026-10-06",
        reference="INV-1",
    )
    # Balance 32_500; apply 32_500 of deposit, refund the 17_500 rest.
    with pytest.raises(StateError):
        musichire.record_payment(
            conn,
            ACTOR,
            "HAMLET",
            "HIRE-1",
            kind="deposit_applied",
            amount_cents=32_501,
            paid_on="2026-10-07",
        )
    musichire.record_payment(
        conn,
        ACTOR,
        "HAMLET",
        "HIRE-1",
        kind="deposit_applied",
        amount_cents=32_500,
        paid_on="2026-10-07",
    )
    view = musichire.get_agreement(conn, "HAMLET", "HIRE-1")
    assert view["balance_due_cents"] == 0
    assert view["deposit_held_cents"] == 17_500
    assert view["refundable_cents"] == 17_500
    musichire.record_payment(
        conn,
        ACTOR,
        "HAMLET",
        "HIRE-1",
        kind="deposit_refund",
        amount_cents=17_500,
        paid_on="2026-10-08",
    )
    view = musichire.get_agreement(conn, "HAMLET", "HIRE-1")
    assert view["deposit_held_cents"] == 0
    assert view["paid_cents"] == 52_500


def test_closure_blocked_until_settled(house: sqlite3.Connection) -> None:
    conn = house
    active(conn)
    issued = orchestra.issue_part(
        conn,
        ACTOR,
        "HAMLET",
        "FLUTE-PARTS",
        "FLUTE1",
        issued_on="2026-09-10",
        due_on="2026-11-30",
    )
    with pytest.raises(StateError) as exc:
        musichire.set_agreement_status(conn, ACTOR, "HAMLET", "HIRE-1", "closed")
    assert exc.value.code == "closure_blocked"
    assert "still out" in exc.value.message
    assert "deposit still held" in exc.value.message
    orchestra.return_part(conn, ACTOR, int(issued["issue_id"]), returned_on="2026-11-01")
    musichire.record_payment(
        conn,
        ACTOR,
        "HAMLET",
        "HIRE-1",
        kind="deposit_refund",
        amount_cents=50_000,
        paid_on="2026-11-02",
    )
    closed = musichire.set_agreement_status(conn, ACTOR, "HAMLET", "HIRE-1", "closed")
    assert closed["status"] == "closed"
    with pytest.raises(StateError):
        musichire.record_payment(
            conn,
            ACTOR,
            "HAMLET",
            "HIRE-1",
            kind="payment",
            amount_cents=1,
            paid_on="2026-11-03",
        )


def test_cancel_draft_refunds_deposit_first(house: sqlite3.Connection) -> None:
    conn = house
    agreement(conn)
    musichire.record_payment(
        conn,
        ACTOR,
        "HAMLET",
        "HIRE-1",
        kind="deposit",
        amount_cents=10_000,
        paid_on="2026-09-01",
    )
    with pytest.raises(StateError) as exc:
        musichire.set_agreement_status(conn, ACTOR, "HAMLET", "HIRE-1", "cancelled")
    assert exc.value.code == "deposit_held"
    musichire.record_payment(
        conn,
        ACTOR,
        "HAMLET",
        "HIRE-1",
        kind="deposit_refund",
        amount_cents=10_000,
        paid_on="2026-09-02",
    )
    assert (
        musichire.set_agreement_status(conn, ACTOR, "HAMLET", "HIRE-1", "cancelled")["status"]
        == "cancelled"
    )


def test_overdue_and_statement_reports(house: sqlite3.Connection) -> None:
    conn = house
    active(conn)
    orchestra.issue_part(
        conn,
        ACTOR,
        "HAMLET",
        "FLUTE-PARTS",
        "FLUTE1",
        issued_on="2026-09-10",
        due_on="2026-11-30",
    )
    perform(conn, "2026-10-01T19:30")
    musichire.accrue(conn, ACTOR, "HAMLET", "HIRE-1", charged_on="2026-10-05")
    report = musichire.overdue_report(conn, as_of="2026-12-15", production_code="HAMLET")
    assert report["count"] == 1
    assert report["overdue"][0]["part_code"] == "FLUTE-PARTS"
    assert report["overdue"][0]["days_overdue"] == 15
    assert musichire.overdue_report(conn, as_of="2026-11-01")["count"] == 0
    statement = musichire.statement(conn, "HAMLET", "HIRE-1")
    assert statement["performances_charged"] == 1
    assert statement["charges_by_kind"] == {"parts_rental": 40_000, "per_performance": 12_500}
    production = musichire.production_report(conn, "HAMLET")
    assert production["balance_due_cents"] == 52_500
    assert production["parts_out"] == 1


def test_migration_from_schema_33(tmp_path: Path) -> None:
    path = tmp_path / "old.db"
    raw = sqlite3.connect(path, isolation_level=None)
    for number, script in MIGRATIONS:
        if number > 33:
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
        assert current_version(conn) == SCHEMA_VERSION >= 34
        tables = {
            row["name"]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            ).fetchall()
        }
        assert {
            "music_hire_agreements",
            "music_hire_parts",
            "music_hire_charges",
            "music_hire_payments",
        } <= tables
    finally:
        conn.close()


def test_cli_round_trip(run: Callable[..., int], capsys: pytest.CaptureFixture[str]) -> None:
    assert run("venue", "add", "GRAND", "Grand Theatre") == 0
    assert run("stage", "add", "GRAND", "MAIN", "Main House") == 0
    assert run("section", "add", "GRAND", "MAIN", "STALLS", "Stalls") == 0
    assert run("seat", "add-row", "GRAND", "MAIN", "STALLS", "A", "10") == 0
    assert run("production", "add", "HAMLET", "Hamlet") == 0
    assert run("production", "status", "HAMLET", "approved") == 0
    assert run("ticketclass", "add", "HAMLET", "STANDARD", "Standard", "50") == 0
    assert run("performance", "add", "HAMLET", "GRAND", "MAIN", "2026-10-01T19:30") == 0
    assert run("performance", "status", "1", "on_sale") == 0
    assert run("performance", "status", "1", "performed", "--now", "2026-10-02T00:00") == 0
    assert run("person", "add", "FLUTE1", "Flute One", "flute1@example.com") == 0
    assert (
        run(
            "orchestra",
            "part-add",
            "HAMLET",
            "FLUTE-PARTS",
            "Flute parts",
            "--instrument",
            "flute",
            "--copies",
            "2",
        )
        == 0
    )
    assert (
        run(
            "musichire",
            "add",
            "HAMLET",
            "HIRE-1",
            "Grand Music Library",
            "2026-09-01",
            "2026-12-31",
            "--per-performance-fee",
            "125",
            "--parts-rental",
            "400",
            "--deposit",
            "500",
        )
        == 0
    )
    assert run("musichire", "link", "HAMLET", "HIRE-1", "FLUTE-PARTS") == 0
    assert run("musichire", "status", "HAMLET", "HIRE-1", "active") == 1  # no deposit
    assert (
        run("musichire", "pay", "HAMLET", "HIRE-1", "deposit", "500", "--paid-on", "2026-09-01")
        == 0
    )
    assert run("musichire", "status", "HAMLET", "HIRE-1", "active") == 0
    assert run("musichire", "accrue", "HAMLET", "HIRE-1", "--charged-on", "2026-10-05") == 0
    assert (
        run(
            "musichire",
            "charge",
            "HAMLET",
            "HIRE-1",
            "damage",
            "72.50",
            "--charged-on",
            "2026-10-06",
            "--description",
            "Water damage",
        )
        == 0
    )
    capsys.readouterr()
    assert run("--json", "musichire", "statement", "HAMLET", "HIRE-1") == 0
    assert '"balance_due_cents": 59750' in capsys.readouterr().out
    assert run("musichire", "show", "HAMLET", "HIRE-1") == 0
    assert run("musichire", "list", "HAMLET") == 0
    assert run("musichire", "overdue", "--as-of", "2026-12-15") == 0
    assert run("musichire", "report", "HAMLET") == 0
    assert (
        run("musichire", "pay", "HAMLET", "HIRE-1", "payment", "97.50", "--paid-on", "2026-10-07")
        == 0
    )
    assert (
        run(
            "musichire",
            "pay",
            "HAMLET",
            "HIRE-1",
            "deposit_applied",
            "500",
            "--paid-on",
            "2026-10-07",
        )
        == 0
    )
    assert run("musichire", "status", "HAMLET", "HIRE-1", "closed") == 0
