"""Payroll: pay rates, timesheets, weekly overtime, pay runs, payslips.

A **pay rate** prices one person's time from an effective date,
optionally scoped to a production (a production rate beats a general
one). Rates are ``hourly`` or ``weekly`` and carry an overtime
multiplier (basis points, default 150%) and a minimum performance
call (default three hours). Overlapping rates for the same person and
scope clash. A rate can be seeded from an existing contract's weekly
fee instead of retyping it; contracts stay the engagement record,
rates are the pricing record.

**Timesheet entries** record minutes by kind (rehearsal, performance,
tech, office, travel), optionally against a production, contract and
performance, and walk ``draft -> submitted -> approved`` (or
``rejected``, back to ``draft``). Nobody logs more than sixteen hours
in a day. Approved entries are what payroll pays.

A **pay run** sweeps every approved, unpaid entry in its period,
locks those entries to the run, and computes gross per person and
production. The arithmetic, in billed minutes (performance calls are
floored at the minimum call):

* the first 40 billed hours of each Monday-start week are straight
  time; anything beyond is overtime at the rate's multiplier,
  allocated chronologically so later entries earn the premium;
* hourly rates pay per billed minute; a weekly rate pays its fee once
  per week with any weekly-rated work, and overtime beyond 40 hours
  at the fee's hourly equivalent (fee / 40) times the multiplier.

Runs walk ``draft -> approved -> paid``; a draft may be refreshed
(re-sweeping the period) or cancelled (releasing its entries), after
approval its entries are locked for good. Deductions — tax, pension,
union — are basis-point rates on gross, shown on each **payslip** with
the net. Reports cover weekly hours, production totals per run and
approved-but-unpaid time.
"""

from __future__ import annotations

import sqlite3
from datetime import date, timedelta
from typing import Any

from cuelight import audit, boxoffice, people, productions
from cuelight.db import mutate, row_dict, rows_list
from cuelight.errors import (
    ConflictError,
    NotFoundError,
    StateError,
    ValidationError,
    require_not_none,
)
from cuelight.validation import apply_bp, bounded_int, clean_code, clean_text, parse_date
from cuelight.validation import choice as _choice

RATE_KINDS = ("hourly", "weekly")
ENTRY_KINDS = ("rehearsal", "performance", "tech", "office", "travel")
ENTRY_STATUSES = ("draft", "submitted", "approved", "rejected")
RUN_STATUSES = ("draft", "approved", "paid", "cancelled")
STRAIGHT_WEEK_MINUTES = 40 * 60
MAX_DAY_MINUTES = 16 * 60


def week_start(day: date) -> date:
    """Monday of the week containing ``day``."""
    return day - timedelta(days=day.weekday())


def _round_ratio(numerator: int, denominator: int) -> int:
    """Integer division rounding half up (both operands non-negative)."""
    return (numerator + denominator // 2) // denominator


# -------------------------------------------------------------------- rates


def _rate_view(conn: sqlite3.Connection, rate_id: int) -> dict[str, Any]:
    row = conn.execute(
        "SELECT r.*, p.code AS person_code, p.name AS person_name,"
        " pr.code AS production_code FROM pay_rates r"
        " JOIN people p ON p.id = r.person_id"
        " LEFT JOIN productions pr ON pr.id = r.production_id WHERE r.id = ?",
        (rate_id,),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"pay rate #{rate_id} not found", code="rate_not_found")
    result = row_dict(row)
    result = require_not_none(result, "result")
    return result


def add_rate(
    conn: sqlite3.Connection,
    actor: str,
    *,
    person_code: str,
    kind: str,
    rate_cents: int,
    effective_from: str,
    production_code: str | None = None,
    effective_to: str | None = None,
    overtime_bp: int = 15_000,
    min_call_minutes: int = 180,
) -> dict[str, Any]:
    """Add an effective-dated pay rate; same-scope overlaps clash."""
    _choice(kind, RATE_KINDS, "kind")
    bounded_int(rate_cents, "rate", minimum=1, maximum=100_000_000)
    bounded_int(overtime_bp, "overtime", minimum=10_000, maximum=40_000)
    bounded_int(min_call_minutes, "min_call_minutes", minimum=0, maximum=720)
    starts = parse_date(effective_from, "effective_from")
    ends = parse_date(effective_to, "effective_to") if effective_to else None
    if ends is not None and ends < starts:
        raise ValidationError("effective_to is before effective_from", code="bad_date_range")
    with mutate(conn):
        person = people.get_person(conn, person_code)
        production_id = (
            int(productions.get_production(conn, production_code)["id"])
            if production_code is not None
            else None
        )
        clash = conn.execute(
            "SELECT id FROM pay_rates WHERE person_id = ?"
            " AND COALESCE(production_id, 0) = COALESCE(?, 0)"
            " AND effective_from <= COALESCE(?, '9999-12-31')"
            " AND COALESCE(effective_to, '9999-12-31') >= ?",
            (
                int(person["id"]),
                production_id,
                ends.isoformat() if ends else None,
                starts.isoformat(),
            ),
        ).fetchone()
        if clash is not None:
            raise ConflictError(
                f"{person['code']} already has a rate covering that window" f" (#{clash['id']})",
                code="rate_overlap",
            )
        cursor = conn.execute(
            "INSERT INTO pay_rates (person_id, production_id, kind, rate_cents,"
            " effective_from, effective_to, overtime_bp, min_call_minutes)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                int(person["id"]),
                production_id,
                kind,
                rate_cents,
                starts.isoformat(),
                ends.isoformat() if ends else None,
                overtime_bp,
                min_call_minutes,
            ),
        )
        rate_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "payroll.rate_add",
            "pay_rate",
            rate_id,
            {"person": person["code"], "kind": kind},
        )
    return _rate_view(conn, rate_id)


def rate_from_contract(
    conn: sqlite3.Connection, actor: str, contract_id: int, *, effective_from: str | None = None
) -> dict[str, Any]:
    """Seed a weekly pay rate from a contract's weekly fee."""
    row = conn.execute(
        "SELECT c.*, p.code AS person_code, pr.code AS production_code FROM contracts c"
        " JOIN people p ON p.id = c.person_id"
        " JOIN productions pr ON pr.id = c.production_id WHERE c.id = ?",
        (contract_id,),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"contract #{contract_id} not found", code="contract_not_found")
    contract = row_dict(row)
    contract = require_not_none(contract, "contract")
    if int(contract["weekly_fee_cents"]) <= 0:
        raise ValidationError(
            "contract has no weekly fee to seed a rate from", code="no_weekly_fee"
        )
    return add_rate(
        conn,
        actor,
        person_code=str(contract["person_code"]),
        kind="weekly",
        rate_cents=int(contract["weekly_fee_cents"]),
        effective_from=effective_from or str(contract["starts_on"]),
        effective_to=str(contract["ends_on"]),
        production_code=str(contract["production_code"]),
    )


def list_rates(conn: sqlite3.Connection, *, person_code: str | None = None) -> list[dict[str, Any]]:
    """List pay rates, optionally for one person."""
    params: list[Any] = []
    where = ""
    if person_code is not None:
        where = "WHERE r.person_id = ?"
        params.append(int(people.get_person(conn, person_code)["id"]))
    rows = conn.execute(
        f"SELECT r.id FROM pay_rates r {where} ORDER BY r.effective_from, r.id", params
    ).fetchall()
    return [_rate_view(conn, int(row["id"])) for row in rows]


def resolve_rate(
    conn: sqlite3.Connection, person_id: int, production_id: int | None, day: str
) -> dict[str, Any] | None:
    """Rate pricing a person's day: production scope beats general."""
    row = conn.execute(
        "SELECT * FROM pay_rates WHERE person_id = ? AND effective_from <= ?"
        " AND (effective_to IS NULL OR effective_to >= ?)"
        " AND (production_id IS NULL OR production_id = ?)"
        " ORDER BY (production_id IS NULL), effective_from DESC LIMIT 1",
        (person_id, day, day, production_id),
    ).fetchone()
    return row_dict(row)


# ------------------------------------------------------------------ entries


def _entry_view(conn: sqlite3.Connection, entry_id: int) -> dict[str, Any]:
    row = conn.execute(
        "SELECT e.*, p.code AS person_code, p.name AS person_name,"
        " pr.code AS production_code, r.code AS pay_run_code"
        " FROM timesheet_entries e JOIN people p ON p.id = e.person_id"
        " LEFT JOIN productions pr ON pr.id = e.production_id"
        " LEFT JOIN pay_runs r ON r.id = e.pay_run_id WHERE e.id = ?",
        (entry_id,),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"timesheet entry #{entry_id} not found", code="entry_not_found")
    result = row_dict(row)
    result = require_not_none(result, "result")
    result["hours"] = round(int(result["minutes"]) / 60, 2)
    return result


def add_entry(
    conn: sqlite3.Connection,
    actor: str,
    *,
    person_code: str,
    work_date: str,
    kind: str,
    minutes: int,
    production_code: str | None = None,
    contract_id: int | None = None,
    performance_id: int | None = None,
    note: str = "",
) -> dict[str, Any]:
    """Log timesheet minutes; a day may not exceed sixteen hours."""
    _choice(kind, ENTRY_KINDS, "kind")
    bounded_int(minutes, "minutes", minimum=1, maximum=MAX_DAY_MINUTES)
    day = parse_date(work_date, "work_date")
    with mutate(conn):
        person = people.get_person(conn, person_code)
        production_id = (
            int(productions.get_production(conn, production_code)["id"])
            if production_code is not None
            else None
        )
        if contract_id is not None:
            contract = conn.execute(
                "SELECT * FROM contracts WHERE id = ?", (contract_id,)
            ).fetchone()
            if contract is None:
                raise NotFoundError(f"contract #{contract_id} not found", code="contract_not_found")
            if int(contract["person_id"]) != int(person["id"]):
                raise ConflictError("contract belongs to a different person", code="wrong_person")
            if production_id is not None and int(contract["production_id"]) != production_id:
                raise ConflictError(
                    "contract is for a different production", code="wrong_production"
                )
            production_id = int(contract["production_id"])
        if performance_id is not None:
            performance = boxoffice.get_performance(conn, performance_id)
            if production_id is not None and int(performance["production_id"]) != production_id:
                raise ConflictError(
                    "performance is for a different production", code="wrong_production"
                )
            production_id = int(performance["production_id"])
        logged = conn.execute(
            "SELECT COALESCE(SUM(minutes), 0) AS total FROM timesheet_entries"
            " WHERE person_id = ? AND work_date = ? AND status != 'rejected'",
            (int(person["id"]), day.isoformat()),
        ).fetchone()
        if int(logged["total"]) + minutes > MAX_DAY_MINUTES:
            raise ConflictError(
                f"{person['code']} would exceed sixteen hours on {day.isoformat()}",
                code="day_too_long",
            )
        cursor = conn.execute(
            "INSERT INTO timesheet_entries (person_id, production_id, contract_id,"
            " performance_id, work_date, kind, minutes, note)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                int(person["id"]),
                production_id,
                contract_id,
                performance_id,
                day.isoformat(),
                kind,
                minutes,
                clean_text(note, "note", max_length=500, allow_empty=True),
            ),
        )
        entry_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "payroll.entry_add",
            "timesheet_entry",
            entry_id,
            {"person": person["code"], "kind": kind, "minutes": minutes},
        )
    return _entry_view(conn, entry_id)


def set_entry_status(
    conn: sqlite3.Connection, actor: str, entry_id: int, status: str
) -> dict[str, Any]:
    """Move an entry draft/submitted/approved/rejected; run-locked is final."""
    _choice(status, ENTRY_STATUSES, "status")
    with mutate(conn):
        entry = _entry_view(conn, entry_id)
        if entry["pay_run_id"] is not None:
            raise StateError(
                f"entry #{entry_id} is locked in pay run {entry['pay_run_code']}",
                code="entry_locked",
            )
        allowed: dict[str, tuple[str, ...]] = {
            "draft": ("submitted",),
            "submitted": ("approved", "rejected", "draft"),
            "approved": ("submitted",),
            "rejected": ("draft",),
        }
        if status not in allowed[str(entry["status"])]:
            raise StateError(
                f"entry #{entry_id} is {entry['status']}; cannot become {status}",
                code="bad_transition",
            )
        conn.execute("UPDATE timesheet_entries SET status = ? WHERE id = ?", (status, entry_id))
        audit.record(
            conn,
            actor,
            "payroll.entry_status",
            "timesheet_entry",
            entry_id,
            {"from": entry["status"], "to": status},
        )
    return _entry_view(conn, entry_id)


def approve_entries(
    conn: sqlite3.Connection,
    actor: str,
    *,
    person_code: str | None = None,
    until: str | None = None,
) -> dict[str, Any]:
    """Submit-and-approve every draft/submitted entry in scope at once."""
    clauses = ["status IN ('draft', 'submitted')", "pay_run_id IS NULL"]
    params: list[Any] = []
    with mutate(conn):
        if person_code is not None:
            clauses.append("person_id = ?")
            params.append(int(people.get_person(conn, person_code)["id"]))
        if until is not None:
            clauses.append("work_date <= ?")
            params.append(parse_date(until, "until").isoformat())
        where = " AND ".join(clauses)
        cursor = conn.execute(
            f"UPDATE timesheet_entries SET status = 'approved' WHERE {where}", params
        )
        approved = int(cursor.rowcount)
        audit.record(
            conn,
            actor,
            "payroll.entries_approve",
            "timesheet_entry",
            None,
            {"approved": approved},
        )
    return {"approved": approved}


def delete_entry(conn: sqlite3.Connection, actor: str, entry_id: int) -> dict[str, Any]:
    """Delete a draft/rejected entry that no pay run has claimed."""
    with mutate(conn):
        entry = _entry_view(conn, entry_id)
        if entry["pay_run_id"] is not None or entry["status"] not in ("draft", "rejected"):
            raise StateError(
                f"entry #{entry_id} is {entry['status']}; only draft/rejected entries delete",
                code="not_deletable",
            )
        conn.execute("DELETE FROM timesheet_entries WHERE id = ?", (entry_id,))
        audit.record(conn, actor, "payroll.entry_delete", "timesheet_entry", entry_id, {})
    return entry


def list_entries(
    conn: sqlite3.Connection,
    *,
    person_code: str | None = None,
    status: str | None = None,
    since: str | None = None,
    until: str | None = None,
) -> list[dict[str, Any]]:
    """List timesheet entries in date order, optionally filtered."""
    clauses: list[str] = []
    params: list[Any] = []
    if person_code is not None:
        clauses.append("e.person_id = ?")
        params.append(int(people.get_person(conn, person_code)["id"]))
    if status is not None:
        clauses.append("e.status = ?")
        params.append(_choice(status, ENTRY_STATUSES, "status"))
    if since is not None:
        clauses.append("e.work_date >= ?")
        params.append(parse_date(since, "since").isoformat())
    if until is not None:
        clauses.append("e.work_date <= ?")
        params.append(parse_date(until, "until").isoformat())
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"SELECT e.id FROM timesheet_entries e {where}" " ORDER BY e.work_date, e.person_id, e.id",
        params,
    ).fetchall()
    return [_entry_view(conn, int(row["id"])) for row in rows]


def billed_minutes(entry: dict[str, Any], rate: dict[str, Any] | None) -> int:
    """Minutes payroll bills: performance calls floor at the minimum."""
    minutes = int(entry["minutes"])
    if entry["kind"] == "performance" and rate is not None:
        return max(minutes, int(rate["min_call_minutes"]))
    return minutes


def weekly_summary(conn: sqlite3.Connection, person_code: str, *, any_date: str) -> dict[str, Any]:
    """One person's week: minutes by kind, billed, straight, overtime."""
    person = people.get_person(conn, person_code)
    monday = week_start(parse_date(any_date, "date"))
    sunday = monday + timedelta(days=6)
    rows = conn.execute(
        "SELECT * FROM timesheet_entries WHERE person_id = ?"
        " AND work_date BETWEEN ? AND ? AND status != 'rejected'"
        " ORDER BY work_date, id",
        (int(person["id"]), monday.isoformat(), sunday.isoformat()),
    ).fetchall()
    by_kind: dict[str, int] = {}
    worked = 0
    billed = 0
    for row in rows:
        entry = row_dict(row)
        entry = require_not_none(entry, "entry")
        rate = resolve_rate(
            conn,
            int(person["id"]),
            int(entry["production_id"]) if entry["production_id"] is not None else None,
            str(entry["work_date"]),
        )
        by_kind[str(entry["kind"])] = by_kind.get(str(entry["kind"]), 0) + int(entry["minutes"])
        worked += int(entry["minutes"])
        billed += billed_minutes(entry, rate)
    straight = min(billed, STRAIGHT_WEEK_MINUTES)
    return {
        "person_code": person["code"],
        "week_start": monday.isoformat(),
        "week_end": sunday.isoformat(),
        "entries": len(rows),
        "minutes_by_kind": by_kind,
        "worked_minutes": worked,
        "billed_minutes": billed,
        "straight_minutes": straight,
        "overtime_minutes": billed - straight,
    }


# ----------------------------------------------------------------- pay runs


def _compute_lines(conn: sqlite3.Connection, entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Gross lines per person/production/rate-kind for approved entries.

    Raises :class:`ConflictError` naming the first entry no rate prices.
    Pure calculation over ``entries`` (already sorted person, date, id).
    """
    lines: dict[tuple[int, int | None, str], dict[str, Any]] = {}
    straight_left: dict[tuple[int, str], int] = {}
    weekly_paid: set[tuple[int, str, int]] = set()

    def line_for(person_id: int, production_id: int | None, kind: str) -> dict[str, Any]:
        key = (person_id, production_id, kind)
        if key not in lines:
            lines[key] = {
                "person_id": person_id,
                "production_id": production_id,
                "rate_kind": kind,
                "entries": 0,
                "straight_minutes": 0,
                "overtime_minutes": 0,
                "billed_minutes": 0,
                "gross_cents": 0,
            }
        return lines[key]

    for entry in entries:
        person_id = int(entry["person_id"])
        production_id = int(entry["production_id"]) if entry["production_id"] is not None else None
        rate = resolve_rate(conn, person_id, production_id, str(entry["work_date"]))
        if rate is None:
            raise ConflictError(
                f"no pay rate prices entry #{entry['id']}"
                f" ({entry['person_code']} on {entry['work_date']})",
                code="no_rate",
            )
        billed = billed_minutes(entry, rate)
        monday = week_start(parse_date(str(entry["work_date"]), "work_date")).isoformat()
        remaining = straight_left.get((person_id, monday), STRAIGHT_WEEK_MINUTES)
        straight = min(billed, remaining)
        overtime = billed - straight
        straight_left[(person_id, monday)] = remaining - straight
        line = line_for(person_id, production_id, str(rate["kind"]))
        line["entries"] += 1
        line["straight_minutes"] += straight
        line["overtime_minutes"] += overtime
        line["billed_minutes"] += billed
        rate_cents = int(rate["rate_cents"])
        if rate["kind"] == "hourly":
            line["gross_cents"] += _round_ratio(rate_cents * straight, 60)
            line["gross_cents"] += _round_ratio(
                rate_cents * overtime * int(rate["overtime_bp"]), 60 * 10_000
            )
        else:
            fee_key = (person_id, monday, int(rate["id"]))
            if fee_key not in weekly_paid:
                weekly_paid.add(fee_key)
                line["gross_cents"] += rate_cents
            # Overtime at the fee's hourly equivalent (fee per 40 hours).
            line["gross_cents"] += _round_ratio(
                rate_cents * overtime * int(rate["overtime_bp"]),
                STRAIGHT_WEEK_MINUTES * 10_000,
            )
    return sorted(
        lines.values(),
        key=lambda item: (item["person_id"], item["production_id"] or 0, item["rate_kind"]),
    )


def _sweep(
    conn: sqlite3.Connection, start: str, end: str, run_id: int | None
) -> list[dict[str, Any]]:
    """Approved entries a run would claim: unpaid in period, plus its own."""
    rows = conn.execute(
        "SELECT e.*, p.code AS person_code FROM timesheet_entries e"
        " JOIN people p ON p.id = e.person_id"
        " WHERE e.status = 'approved' AND e.work_date BETWEEN ? AND ?"
        " AND (e.pay_run_id IS NULL OR e.pay_run_id = ?)"
        " ORDER BY e.person_id, e.work_date, e.id",
        (start, end, run_id),
    ).fetchall()
    return rows_list(rows)


def _run_view(conn: sqlite3.Connection, run_id: int) -> dict[str, Any]:
    row = conn.execute("SELECT * FROM pay_runs WHERE id = ?", (run_id,)).fetchone()
    if row is None:
        raise NotFoundError(f"pay run #{run_id} not found", code="run_not_found")
    result = row_dict(row)
    result = require_not_none(result, "result")
    totals = conn.execute(
        "SELECT COALESCE(SUM(gross_cents), 0) AS gross, COALESCE(SUM(entries), 0) AS entries,"
        " COUNT(DISTINCT person_id) AS people FROM pay_run_lines WHERE pay_run_id = ?",
        (run_id,),
    ).fetchone()
    gross = int(totals["gross"])
    deductions = (
        apply_bp(gross, int(result["tax_bp"]))
        + apply_bp(gross, int(result["pension_bp"]))
        + apply_bp(gross, int(result["union_bp"]))
    )
    result["gross_cents"] = gross
    result["deductions_cents"] = deductions
    result["net_cents"] = gross - deductions
    result["entries"] = int(totals["entries"])
    result["people"] = int(totals["people"])
    return result


def get_run(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """Fetch one pay run by code, with gross/deduction/net totals."""
    row = conn.execute(
        "SELECT id FROM pay_runs WHERE code = ?", (clean_code(code, "run code"),)
    ).fetchone()
    if row is None:
        raise NotFoundError(f"pay run {code} not found", code="run_not_found")
    return _run_view(conn, int(row["id"]))


def _store_lines(
    conn: sqlite3.Connection,
    run_id: int,
    entries: list[dict[str, Any]],
    lines: list[dict[str, Any]],
) -> None:
    """Replace a run's lines and claim its entries. Call inside mutate."""
    conn.execute("DELETE FROM pay_run_lines WHERE pay_run_id = ?", (run_id,))
    conn.execute("UPDATE timesheet_entries SET pay_run_id = NULL WHERE pay_run_id = ?", (run_id,))
    for line in lines:
        conn.execute(
            "INSERT INTO pay_run_lines (pay_run_id, person_id, production_id, rate_kind,"
            " entries, straight_minutes, overtime_minutes, billed_minutes, gross_cents)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                run_id,
                line["person_id"],
                line["production_id"],
                line["rate_kind"],
                line["entries"],
                line["straight_minutes"],
                line["overtime_minutes"],
                line["billed_minutes"],
                line["gross_cents"],
            ),
        )
    for entry in entries:
        conn.execute(
            "UPDATE timesheet_entries SET pay_run_id = ? WHERE id = ?",
            (run_id, int(entry["id"])),
        )


def create_run(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    period_start: str,
    period_end: str,
    tax_bp: int = 0,
    pension_bp: int = 0,
    union_bp: int = 0,
) -> dict[str, Any]:
    """Create a draft pay run sweeping approved unpaid entries."""
    run_code = clean_code(code, "run code")
    start = parse_date(period_start, "period_start")
    end = parse_date(period_end, "period_end")
    if end < start:
        raise ValidationError("period_end is before period_start", code="bad_date_range")
    for field, bp in (("tax", tax_bp), ("pension", pension_bp), ("union", union_bp)):
        bounded_int(bp, field, minimum=0, maximum=10_000)
    if tax_bp + pension_bp + union_bp > 10_000:
        raise ValidationError("deductions exceed 100% of gross", code="deductions_too_high")
    with mutate(conn):
        entries = _sweep(conn, start.isoformat(), end.isoformat(), None)
        if not entries:
            raise ConflictError("no approved unpaid entries in that period", code="no_entries")
        lines = _compute_lines(conn, entries)
        clash = conn.execute("SELECT id FROM pay_runs WHERE code = ?", (run_code,)).fetchone()
        if clash is not None:
            raise ConflictError(f"pay run {run_code} already exists", code="run_exists")
        cursor = conn.execute(
            "INSERT INTO pay_runs (code, period_start, period_end, tax_bp, pension_bp,"
            " union_bp) VALUES (?, ?, ?, ?, ?, ?)",
            (run_code, start.isoformat(), end.isoformat(), tax_bp, pension_bp, union_bp),
        )
        run_id = int(cursor.lastrowid or 0)
        _store_lines(conn, run_id, entries, lines)
        audit.record(
            conn,
            actor,
            "payroll.run_create",
            "pay_run",
            run_id,
            {"code": run_code, "entries": len(entries)},
        )
    return _run_view(conn, run_id)


def refresh_run(conn: sqlite3.Connection, actor: str, code: str) -> dict[str, Any]:
    """Re-sweep a draft run's period, picking up newly approved time."""
    with mutate(conn):
        run = get_run(conn, code)
        if run["status"] != "draft":
            raise StateError(
                f"pay run {code} is {run['status']}; refresh needs draft", code="run_not_draft"
            )
        entries = _sweep(conn, str(run["period_start"]), str(run["period_end"]), int(run["id"]))
        if not entries:
            raise ConflictError("no approved entries left in that period", code="no_entries")
        lines = _compute_lines(conn, entries)
        _store_lines(conn, int(run["id"]), entries, lines)
        audit.record(
            conn,
            actor,
            "payroll.run_refresh",
            "pay_run",
            int(run["id"]),
            {"entries": len(entries)},
        )
    return _run_view(conn, int(run["id"]))


def set_run_status(
    conn: sqlite3.Connection,
    actor: str,
    code: str,
    status: str,
    *,
    pay_date: str | None = None,
) -> dict[str, Any]:
    """Approve, pay or cancel a run; cancelling releases its entries."""
    _choice(status, RUN_STATUSES, "status")
    with mutate(conn):
        run = get_run(conn, code)
        allowed: dict[str, tuple[str, ...]] = {
            "draft": ("approved", "cancelled"),
            "approved": ("paid",),
            "paid": (),
            "cancelled": (),
        }
        if status not in allowed[str(run["status"])]:
            raise StateError(
                f"pay run {code} is {run['status']}; cannot become {status}",
                code="bad_transition",
            )
        paid_on = parse_date(pay_date, "pay_date").isoformat() if pay_date else None
        if status == "paid" and paid_on is None:
            paid_on = str(run["period_end"])
        conn.execute(
            "UPDATE pay_runs SET status = ?, pay_date = COALESCE(?, pay_date) WHERE id = ?",
            (status, paid_on if status == "paid" else None, int(run["id"])),
        )
        if status == "cancelled":
            conn.execute(
                "UPDATE timesheet_entries SET pay_run_id = NULL WHERE pay_run_id = ?",
                (int(run["id"]),),
            )
            conn.execute("DELETE FROM pay_run_lines WHERE pay_run_id = ?", (int(run["id"]),))
        audit.record(
            conn,
            actor,
            "payroll.run_status",
            "pay_run",
            int(run["id"]),
            {"from": run["status"], "to": status},
        )
    return _run_view(conn, int(run["id"]))


def list_runs(conn: sqlite3.Connection, *, status: str | None = None) -> list[dict[str, Any]]:
    """List pay runs in period order."""
    params: list[Any] = []
    where = ""
    if status is not None:
        where = "WHERE status = ?"
        params.append(_choice(status, RUN_STATUSES, "status"))
    rows = conn.execute(
        f"SELECT id FROM pay_runs {where} ORDER BY period_start, code", params
    ).fetchall()
    return [_run_view(conn, int(row["id"])) for row in rows]


def run_lines(conn: sqlite3.Connection, code: str) -> list[dict[str, Any]]:
    """A run's gross lines per person and production."""
    run = get_run(conn, code)
    rows = conn.execute(
        "SELECT l.*, p.code AS person_code, p.name AS person_name,"
        " pr.code AS production_code FROM pay_run_lines l"
        " JOIN people p ON p.id = l.person_id"
        " LEFT JOIN productions pr ON pr.id = l.production_id"
        " WHERE l.pay_run_id = ? ORDER BY p.name, pr.code",
        (int(run["id"]),),
    ).fetchall()
    return rows_list(rows)


def payslip(conn: sqlite3.Connection, code: str, person_code: str) -> dict[str, Any]:
    """One person's payslip: lines, gross, each deduction, net, entries."""
    run = get_run(conn, code)
    person = people.get_person(conn, person_code)
    lines = [line for line in run_lines(conn, code) if line["person_code"] == person["code"]]
    if not lines:
        raise NotFoundError(f"{person['code']} has no pay in run {code}", code="payslip_not_found")
    gross = sum(int(line["gross_cents"]) for line in lines)
    tax = apply_bp(gross, int(run["tax_bp"]))
    pension = apply_bp(gross, int(run["pension_bp"]))
    union = apply_bp(gross, int(run["union_bp"]))
    entries = list_entries(conn, person_code=str(person["code"]))
    entries = [e for e in entries if e["pay_run_id"] == run["id"]]
    return {
        "run_code": run["code"],
        "run_status": run["status"],
        "period_start": run["period_start"],
        "period_end": run["period_end"],
        "pay_date": run["pay_date"],
        "person_code": person["code"],
        "person_name": person["name"],
        "lines": lines,
        "entries": entries,
        "gross_cents": gross,
        "tax_cents": tax,
        "pension_cents": pension,
        "union_cents": union,
        "deductions_cents": tax + pension + union,
        "net_cents": gross - tax - pension - union,
    }


# ------------------------------------------------------------------ reports


def production_totals(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """Gross payroll cost per production for one run."""
    run = get_run(conn, code)
    rows = conn.execute(
        "SELECT pr.code AS production_code, SUM(l.gross_cents) AS gross_cents,"
        " SUM(l.entries) AS entries, SUM(l.billed_minutes) AS billed_minutes,"
        " SUM(l.overtime_minutes) AS overtime_minutes,"
        " COUNT(DISTINCT l.person_id) AS people"
        " FROM pay_run_lines l LEFT JOIN productions pr ON pr.id = l.production_id"
        " WHERE l.pay_run_id = ? GROUP BY pr.code ORDER BY gross_cents DESC",
        (int(run["id"]),),
    ).fetchall()
    productions_list = rows_list(rows)
    return {
        "run_code": run["code"],
        "productions": productions_list,
        "gross_cents": sum(int(p["gross_cents"]) for p in productions_list),
    }


def unpaid_report(conn: sqlite3.Connection) -> dict[str, Any]:
    """Approved entries no pay run has claimed, per person."""
    rows = conn.execute(
        "SELECT p.code AS person_code, p.name AS person_name, COUNT(*) AS entries,"
        " SUM(e.minutes) AS minutes, MIN(e.work_date) AS earliest,"
        " MAX(e.work_date) AS latest"
        " FROM timesheet_entries e JOIN people p ON p.id = e.person_id"
        " WHERE e.status = 'approved' AND e.pay_run_id IS NULL"
        " GROUP BY p.code, p.name ORDER BY earliest, p.code"
    ).fetchall()
    people_list = rows_list(rows)
    return {
        "people": people_list,
        "entries": sum(int(p["entries"]) for p in people_list),
        "minutes": sum(int(p["minutes"]) for p in people_list),
    }
