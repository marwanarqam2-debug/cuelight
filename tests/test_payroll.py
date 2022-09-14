"""Payroll: rates, timesheet states, overtime maths, runs, payslips."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable

import pytest

from cuelight import payroll, people
from cuelight.errors import ConflictError, NotFoundError, StateError, ValidationError
from tests.conftest import ACTOR
from tests.test_show import add_person, make_house, sign_contract

MONDAY = "2026-09-07"


@pytest.fixture
def house(conn: sqlite3.Connection) -> sqlite3.Connection:
    make_house(conn)
    add_person(conn, "alice")
    add_person(conn, "bob", "technician")
    return conn


def hourly_rate(conn: sqlite3.Connection, person: str = "ALICE", **kwargs: object) -> dict:
    return payroll.add_rate(
        conn,
        ACTOR,
        person_code=person,
        kind="hourly",
        rate_cents=2_000,
        effective_from="2026-09-01",
        **kwargs,  # type: ignore[arg-type]
    )


def log(
    conn: sqlite3.Connection,
    person: str,
    day: str,
    hours: float,
    kind: str = "rehearsal",
    **kwargs: object,
) -> dict:
    return payroll.add_entry(
        conn,
        ACTOR,
        person_code=person,
        work_date=day,
        kind=kind,
        minutes=round(hours * 60),
        production_code="HAMLET",
        **kwargs,  # type: ignore[arg-type]
    )


def test_rate_overlap_and_resolution(house: sqlite3.Connection) -> None:
    conn = house
    hourly_rate(conn, effective_to="2026-09-30")
    with pytest.raises(ConflictError):  # overlapping general rate
        payroll.add_rate(
            conn,
            ACTOR,
            person_code="ALICE",
            kind="hourly",
            rate_cents=2_200,
            effective_from="2026-09-15",
        )
    # A production-scoped rate may overlap and wins resolution.
    payroll.add_rate(
        conn,
        ACTOR,
        person_code="ALICE",
        kind="hourly",
        rate_cents=3_000,
        effective_from="2026-09-01",
        production_code="HAMLET",
    )
    production = conn.execute("SELECT id FROM productions WHERE code = 'HAMLET'").fetchone()
    person = people.get_person(conn, "ALICE")
    resolved = payroll.resolve_rate(conn, int(person["id"]), int(production["id"]), "2026-09-10")
    assert resolved is not None and resolved["rate_cents"] == 3_000
    general = payroll.resolve_rate(conn, int(person["id"]), None, "2026-09-10")
    assert general is not None and general["rate_cents"] == 2_000
    assert payroll.resolve_rate(conn, int(person["id"]), None, "2026-10-01") is None
    assert len(payroll.list_rates(conn, person_code="ALICE")) == 2
    with pytest.raises(ValidationError):
        payroll.add_rate(
            conn,
            ACTOR,
            person_code="BOB",
            kind="daily",
            rate_cents=100,
            effective_from="2026-09-01",
        )


def test_rate_from_contract(house: sqlite3.Connection) -> None:
    conn = house
    sign_contract(conn, "ALICE", "cast")  # weekly fee 500.00
    contract = conn.execute("SELECT id FROM contracts").fetchone()
    rate = payroll.rate_from_contract(conn, ACTOR, int(contract["id"]))
    assert rate["kind"] == "weekly"
    assert rate["rate_cents"] == 50_000
    assert rate["production_code"] == "HAMLET"
    assert rate["effective_from"] == "2026-09-01"
    with pytest.raises(NotFoundError):
        payroll.rate_from_contract(conn, ACTOR, 999)


def test_entry_states_and_day_cap(house: sqlite3.Connection) -> None:
    conn = house
    entry = log(conn, "ALICE", MONDAY, 10)
    log(conn, "ALICE", MONDAY, 6, kind="tech")
    with pytest.raises(ConflictError):  # 17th hour in a day
        log(conn, "ALICE", MONDAY, 1, kind="office")
    with pytest.raises(StateError):  # draft cannot jump to approved
        payroll.set_entry_status(conn, ACTOR, int(entry["id"]), "approved")
    payroll.set_entry_status(conn, ACTOR, int(entry["id"]), "submitted")
    payroll.set_entry_status(conn, ACTOR, int(entry["id"]), "rejected")
    # Rejected time frees the day cap and can be deleted.
    log(conn, "ALICE", MONDAY, 1, kind="office")
    payroll.delete_entry(conn, ACTOR, int(entry["id"]))
    assert len(payroll.list_entries(conn, person_code="ALICE")) == 2
    result = payroll.approve_entries(conn, ACTOR, person_code="ALICE")
    assert result["approved"] == 2
    approved = payroll.list_entries(conn, status="approved")
    with pytest.raises(StateError):  # approved entries do not delete
        payroll.delete_entry(conn, ACTOR, int(approved[0]["id"]))


def test_entry_contract_and_performance_links(house: sqlite3.Connection) -> None:
    from tests.test_show import add_performance

    conn = house
    sign_contract(conn, "ALICE", "cast")
    contract_id = int(conn.execute("SELECT id FROM contracts").fetchone()["id"])
    entry = payroll.add_entry(
        conn,
        ACTOR,
        person_code="ALICE",
        work_date=MONDAY,
        kind="rehearsal",
        minutes=240,
        contract_id=contract_id,
    )
    assert entry["production_code"] == "HAMLET"  # inherited from contract
    with pytest.raises(ConflictError):  # someone else's contract
        payroll.add_entry(
            conn,
            ACTOR,
            person_code="BOB",
            work_date=MONDAY,
            kind="tech",
            minutes=60,
            contract_id=contract_id,
        )
    performance_id = add_performance(conn)
    show_entry = payroll.add_entry(
        conn,
        ACTOR,
        person_code="BOB",
        work_date="2026-10-01",
        kind="performance",
        minutes=150,
        performance_id=performance_id,
    )
    assert show_entry["production_code"] == "HAMLET"


def test_hourly_overtime_and_min_call(house: sqlite3.Connection) -> None:
    conn = house
    hourly_rate(conn)  # $20/h, 150% overtime, 3h min call
    for offset in range(5):  # Mon-Fri 8h rehearsals = 40 straight hours
        log(conn, "ALICE", f"2026-09-{7 + offset:02d}", 8)
    # Saturday performance logged 2h, billed at the 3h minimum, all overtime.
    log(conn, "ALICE", "2026-09-12", 2, kind="performance")
    summary = payroll.weekly_summary(conn, "ALICE", any_date="2026-09-09")
    assert summary["week_start"] == MONDAY
    assert summary["worked_minutes"] == 42 * 60
    assert summary["billed_minutes"] == 43 * 60
    assert summary["overtime_minutes"] == 3 * 60
    payroll.approve_entries(conn, ACTOR)
    run = payroll.create_run(
        conn,
        ACTOR,
        code="SEP-W1",
        period_start=MONDAY,
        period_end="2026-09-13",
        tax_bp=2_000,
        pension_bp=500,
        union_bp=100,
    )
    # 40h x $20 + 3h x $30 = $890 gross.
    assert run["gross_cents"] == 89_000
    assert run["entries"] == 6
    slip = payroll.payslip(conn, "SEP-W1", "ALICE")
    assert slip["tax_cents"] == 17_800
    assert slip["pension_cents"] == 4_450
    assert slip["union_cents"] == 890
    assert slip["net_cents"] == 89_000 - 17_800 - 4_450 - 890
    assert slip["lines"][0]["overtime_minutes"] == 180


def test_weekly_rate_fee_and_overtime(house: sqlite3.Connection) -> None:
    conn = house
    payroll.add_rate(
        conn,
        ACTOR,
        person_code="BOB",
        kind="weekly",
        rate_cents=40_000,
        effective_from="2026-09-01",
    )
    for offset in range(5):
        log(conn, "BOB", f"2026-09-{7 + offset:02d}", 8, kind="tech")
    log(conn, "BOB", "2026-09-12", 4, kind="tech")  # 44h week
    payroll.approve_entries(conn, ACTOR)
    run = payroll.create_run(
        conn, ACTOR, code="SEP-W1", period_start=MONDAY, period_end="2026-09-13"
    )
    # $400 fee + 4 overtime hours at ($400/40 x 1.5) = $15/h -> $460.
    assert run["gross_cents"] == 46_000
    lines = payroll.run_lines(conn, "SEP-W1")
    assert lines[0]["rate_kind"] == "weekly"
    assert lines[0]["overtime_minutes"] == 240


def test_run_lifecycle_locking_and_cancel(house: sqlite3.Connection) -> None:
    conn = house
    hourly_rate(conn)
    entry = log(conn, "ALICE", MONDAY, 8)
    payroll.approve_entries(conn, ACTOR)
    with pytest.raises(ConflictError):  # nothing approved in October
        payroll.create_run(
            conn, ACTOR, code="OCT", period_start="2026-10-01", period_end="2026-10-31"
        )
    run = payroll.create_run(
        conn, ACTOR, code="SEP", period_start="2026-09-01", period_end="2026-09-30"
    )
    assert run["status"] == "draft"
    with pytest.raises(StateError):  # locked into the draft run
        payroll.set_entry_status(conn, ACTOR, int(entry["id"]), "submitted")
    # New approved time joins on refresh.
    log(conn, "ALICE", "2026-09-08", 8)
    payroll.approve_entries(conn, ACTOR)
    refreshed = payroll.refresh_run(conn, ACTOR, "SEP")
    assert refreshed["entries"] == 2
    assert refreshed["gross_cents"] == 32_000
    # Cancelling releases entries; a fresh run can claim them again.
    payroll.set_run_status(conn, ACTOR, "SEP", "cancelled")
    assert payroll.unpaid_report(conn)["entries"] == 2
    payroll.create_run(
        conn, ACTOR, code="SEP-2", period_start="2026-09-01", period_end="2026-09-30"
    )
    with pytest.raises(StateError):  # draft cannot be paid
        payroll.set_run_status(conn, ACTOR, "SEP-2", "paid")
    payroll.set_run_status(conn, ACTOR, "SEP-2", "approved")
    with pytest.raises(StateError):  # approved runs do not refresh
        payroll.refresh_run(conn, ACTOR, "SEP-2")
    paid = payroll.set_run_status(conn, ACTOR, "SEP-2", "paid", pay_date="2026-10-05")
    assert paid["pay_date"] == "2026-10-05"
    assert payroll.unpaid_report(conn)["entries"] == 0
    totals = payroll.production_totals(conn, "SEP-2")
    assert totals["productions"][0]["production_code"] == "HAMLET"
    assert totals["gross_cents"] == 32_000


def test_run_refuses_unpriced_entries(house: sqlite3.Connection) -> None:
    conn = house
    log(conn, "ALICE", MONDAY, 8)  # no rate at all
    payroll.approve_entries(conn, ACTOR)
    with pytest.raises(ConflictError):
        payroll.create_run(
            conn, ACTOR, code="SEP", period_start="2026-09-01", period_end="2026-09-30"
        )
    assert payroll.list_runs(conn) == []
    with pytest.raises(ValidationError):  # deductions over 100%
        payroll.create_run(
            conn,
            ACTOR,
            code="SEP",
            period_start="2026-09-01",
            period_end="2026-09-30",
            tax_bp=6_000,
            pension_bp=5_000,
        )


def test_payroll_cli(run: Callable[..., int], capsys: pytest.CaptureFixture[str]) -> None:
    assert run("production", "add", "HAMLET", "Hamlet") == 0
    assert run("person", "add", "ALICE", "Alice A", "alice@example.com") == 0
    assert run("payroll", "rate-add", "ALICE", "hourly", "20", "2026-09-01") == 0
    assert run("payroll", "rate-list", "--person", "ALICE") == 0
    assert (
        run("payroll", "entry-add", "ALICE", MONDAY, "rehearsal", "7.5", "--production", "HAMLET")
        == 0
    )
    assert run("payroll", "entry-list", "--person", "ALICE") == 0
    assert run("payroll", "week", "ALICE", "2026-09-09") == 0
    assert run("payroll", "report", "unpaid") == 0
    assert run("payroll", "entry-approve-all") == 0
    assert (
        run(
            "payroll",
            "run-create",
            "SEP-W1",
            MONDAY,
            "2026-09-13",
            "--tax-percent",
            "20",
            "--union-percent",
            "1",
        )
        == 0
    )
    assert run("payroll", "run-show", "SEP-W1") == 0
    assert run("payroll", "run-list") == 0
    assert run("payroll", "payslip", "SEP-W1", "ALICE") == 0
    assert run("payroll", "report", "productions", "--run", "SEP-W1") == 0
    assert run("payroll", "run-status", "SEP-W1", "approved") == 0
    assert run("payroll", "run-status", "SEP-W1", "paid", "--pay-date", "2026-09-18") == 0
    out = capsys.readouterr().out
    assert "ALICE" in out
    assert run("payroll", "entry-add", "ALICE", MONDAY, "tech", "1", actor=None) == 2
