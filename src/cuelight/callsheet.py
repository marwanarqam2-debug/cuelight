"""Call sheets and working rules: calls, turnaround, meals, overtime.

The ``show`` module holds the call sheet for one performance night and
``rehearsals`` schedules rehearsal rooms. This module is the **working
time** layer across a whole production day: the **call sheet** stage
management publishes for a date, the individual **calls** on it
(rehearsal, performance, fitting, travel, tech), the **working rules**
profile each person's terms point at, and the arithmetic those rules
demand -- turnaround, meal penalties and overtime -- in exact integer
cents.

House rules, enforced rather than merely recorded:

* a call sheet walks ``draft -> issued`` and may be cancelled from
  either state with a reason. Calls may only be added, struck or
  re-timed (by striking and re-adding) while the sheet is a draft.
  Issuing demands at least one live call, re-checks every person's
  overlaps and turnaround, and creates a pending acknowledgement for
  every person called. **Amending** an issued sheet returns it to
  draft at the next revision; re-issuing creates fresh pending
  acknowledgements for that revision, and the previous revision's
  acknowledgements stay on record. A person acknowledges only a sheet
  they are actually called on, at its current revision;
* a person is never double-booked: a new call overlapping any live
  call of theirs, on any sheet, is refused naming the clash;
* **turnaround**: between the last call ending on one calendar date
  and the first call starting on a later date there must be at least
  the rule's rest (eleven hours by default). Same-day split calls
  (matinee/evening) are not turnaround. A breach is refused unless a
  written waiver reason is supplied, in which case the call is
  recorded and the breach is flagged as waived in every report.
  Tightening a rule afterwards can create unwaived breaches; the
  turnaround report finds them rather than hiding them;
* **meal breaks**: work is split into stretches by qualifying breaks
  (a recorded break, or a gap between calls, of at least the rule's
  meal-break length, thirty minutes by default). A shorter break or
  gap does not reset the clock. Each stretch longer than the rule's
  meal-after limit (five hours by default) accrues a penalty of the
  rule's amount per started half hour beyond the limit;
* **overtime**: worked minutes are call minutes less recorded meal
  breaks. Daily overtime is the excess over the contracted day,
  weekly overtime the excess over the contracted week, and the
  payable overtime is the greater of the two -- the same hour is
  never paid twice. Straight and overtime pay are computed from the
  person's hourly rate in cents, overtime at the rule's multiplier
  in basis points (15000 = time-and-a-half), each component rounded
  half up to the cent, with meal penalties added on top.

Terms bind a person (optionally for one production) to a rule profile
and an hourly rate for a date window; overlapping live terms for the
same person and production scope are refused. A person with no terms
covering a week still appears in the weekly summary, flagged, with
minutes counted and no money invented for them.

Reports cover one day's call sheet (with acknowledgement state,
contract cover and that day's meal penalties), turnaround breaches in
a window, the per-person weekly hours/overtime summary, and a digest
of unacknowledged issued sheets, upcoming turnaround breaches and
recent meal penalties.
"""

from __future__ import annotations

import sqlite3
from datetime import date, datetime, timedelta
from itertools import pairwise
from typing import Any

from cuelight import audit, people, productions, records
from cuelight.db import mutate
from cuelight.errors import ConflictError, NotFoundError, StateError, ValidationError
from cuelight.validation import (
    bounded_cents,
    bounded_int,
    choice,
    clean_code,
    clean_text,
    format_datetime,
    parse_date,
    parse_datetime,
    require_actor,
    round_half_up,
)

CALL_KINDS = ("rehearsal", "performance", "fitting", "travel", "tech", "other")
SHEET_STATUSES = ("draft", "issued", "cancelled")
CALL_STATUSES = ("scheduled", "completed", "cancelled", "no_show")
LIVE_CALL_STATUSES = ("scheduled", "completed")
RULE_STATUSES = ("active", "retired")
TERM_STATUSES = ("active", "ended")
ACK_STATUSES = ("pending", "acknowledged")
DEFAULT_TURNAROUND_MINUTES = 660
DEFAULT_MEAL_AFTER_MINUTES = 300
DEFAULT_MEAL_BREAK_MINUTES = 30
DEFAULT_MEAL_PENALTY_CENTS = 2500
DEFAULT_DAILY_MINUTES = 480
DEFAULT_WEEKLY_MINUTES = 2400
DEFAULT_OVERTIME_BP = 15000
PENALTY_INTERVAL_MINUTES = 30
MAX_CALL_MINUTES = 20 * 60


def _minutes_between(start: datetime, end: datetime) -> int:
    return int((end - start).total_seconds()) // 60


def pay_cents(hourly_rate_cents: int, minutes: int, multiplier_bp: int = 10000) -> int:
    """Pay for ``minutes`` at an hourly rate and multiplier, in cents.

    Rounded half up to the cent: ninety minutes at $20.00 an hour at
    time-and-a-half is exactly 4500 cents.
    """
    return round_half_up(hourly_rate_cents * minutes * multiplier_bp, 60 * 10000)


# ----------------------------------------------------------------- fetchers


def _rule_record(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT * FROM working_rules WHERE code = ?", (clean_code(code, "rule code"),)
    ).fetchone()
    if row is None:
        raise NotFoundError(f"working rule {code} not found", code="working_rule_not_found")
    return dict(row)


def _term_record(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT t.*, p.code AS person_code, p.name AS person_name,"
        " pr.code AS production_code, r.code AS rule_code"
        " FROM call_terms t JOIN people p ON p.id = t.person_id"
        " LEFT JOIN productions pr ON pr.id = t.production_id"
        " JOIN working_rules r ON r.id = t.rule_id WHERE t.code = ?",
        (clean_code(code, "term code"),),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"call term {code} not found", code="call_term_not_found")
    return dict(row)


def _sheet_record(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT s.*, pr.code AS production_code, pr.title AS production_title,"
        " pr.status AS production_status FROM call_sheets s"
        " JOIN productions pr ON pr.id = s.production_id WHERE s.code = ?",
        (clean_code(code, "sheet code"),),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"call sheet {code} not found", code="call_sheet_not_found")
    return dict(row)


def _call_record(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT c.*, s.code AS sheet_code, s.sheet_date, s.status AS sheet_status,"
        " s.revision AS sheet_revision, pr.code AS production_code,"
        " p.code AS person_code, p.name AS person_name"
        " FROM production_calls c JOIN call_sheets s ON s.id = c.sheet_id"
        " JOIN productions pr ON pr.id = s.production_id"
        " JOIN people p ON p.id = c.person_id WHERE c.code = ?",
        (clean_code(code, "call code"),),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"call {code} not found", code="call_not_found")
    return dict(row)


def _live_calls(
    conn: sqlite3.Connection,
    person_id: int,
    *,
    exclude_call_id: int | None = None,
) -> list[dict[str, Any]]:
    """One person's live calls on non-cancelled sheets, in order."""
    rows = conn.execute(
        "SELECT c.*, s.code AS sheet_code, s.sheet_date"
        " FROM production_calls c JOIN call_sheets s ON s.id = c.sheet_id"
        " WHERE c.person_id = ? AND c.status IN ('scheduled', 'completed')"
        " AND s.status <> 'cancelled' ORDER BY c.starts_at, c.code",
        (person_id,),
    ).fetchall()
    calls = [dict(row) for row in rows]
    if exclude_call_id is not None:
        calls = [call for call in calls if int(call["id"]) != exclude_call_id]
    return calls


def _terms_for(
    conn: sqlite3.Connection,
    person_id: int,
    on: date,
    production_id: int | None = None,
) -> dict[str, Any] | None:
    """The live terms covering a date, production-specific first."""
    rows = conn.execute(
        "SELECT t.*, r.code AS rule_code, r.turnaround_minutes,"
        " r.meal_after_minutes, r.meal_break_minutes, r.meal_penalty_cents,"
        " r.daily_contracted_minutes, r.weekly_contracted_minutes,"
        " r.overtime_multiplier_bp FROM call_terms t"
        " JOIN working_rules r ON r.id = t.rule_id"
        " WHERE t.person_id = ? AND t.status = 'active'"
        " AND t.starts_on <= ? AND t.ends_on >= ?"
        " ORDER BY (t.production_id IS NULL), t.starts_on DESC, t.code",
        (person_id, on.isoformat(), on.isoformat()),
    ).fetchall()
    terms = [dict(row) for row in rows]
    if production_id is not None:
        for term in terms:
            if term["production_id"] == production_id:
                return term
    for term in terms:
        if term["production_id"] is None:
            return term
    return terms[0] if terms else None


def _rule_for_person(
    conn: sqlite3.Connection, person_id: int, on: date, production_id: int | None = None
) -> dict[str, Any]:
    """Rule numbers for a person on a date, defaults when no terms."""
    terms = _terms_for(conn, person_id, on, production_id)
    if terms is not None:
        return terms
    return {
        "turnaround_minutes": DEFAULT_TURNAROUND_MINUTES,
        "meal_after_minutes": DEFAULT_MEAL_AFTER_MINUTES,
        "meal_break_minutes": DEFAULT_MEAL_BREAK_MINUTES,
        "meal_penalty_cents": DEFAULT_MEAL_PENALTY_CENTS,
        "daily_contracted_minutes": DEFAULT_DAILY_MINUTES,
        "weekly_contracted_minutes": DEFAULT_WEEKLY_MINUTES,
        "overtime_multiplier_bp": DEFAULT_OVERTIME_BP,
        "hourly_rate_cents": None,
    }


# -------------------------------------------------------------------- rules


def _validate_rule_numbers(values: dict[str, int]) -> None:
    bounded_int(values["turnaround_minutes"], "turnaround_minutes", minimum=0, maximum=2880)
    bounded_int(values["meal_after_minutes"], "meal_after_minutes", minimum=60, maximum=960)
    bounded_int(values["meal_break_minutes"], "meal_break_minutes", minimum=5, maximum=240)
    bounded_cents(values["meal_penalty_cents"], "meal_penalty_cents")
    bounded_int(
        values["daily_contracted_minutes"], "daily_contracted_minutes", minimum=60, maximum=1440
    )
    bounded_int(
        values["weekly_contracted_minutes"],
        "weekly_contracted_minutes",
        minimum=60,
        maximum=10080,
    )
    bounded_int(
        values["overtime_multiplier_bp"],
        "overtime_multiplier_bp",
        minimum=10000,
        maximum=40000,
    )
    if values["weekly_contracted_minutes"] < values["daily_contracted_minutes"]:
        raise ValidationError(
            "weekly_contracted_minutes must cover at least one contracted day",
            code="bad_working_rule",
        )


def add_rule(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    name: str,
    turnaround_minutes: int = DEFAULT_TURNAROUND_MINUTES,
    meal_after_minutes: int = DEFAULT_MEAL_AFTER_MINUTES,
    meal_break_minutes: int = DEFAULT_MEAL_BREAK_MINUTES,
    meal_penalty_cents: int = DEFAULT_MEAL_PENALTY_CENTS,
    daily_contracted_minutes: int = DEFAULT_DAILY_MINUTES,
    weekly_contracted_minutes: int = DEFAULT_WEEKLY_MINUTES,
    overtime_multiplier_bp: int = DEFAULT_OVERTIME_BP,
    notes: str = "",
) -> dict[str, Any]:
    """Create one working-rules profile (a union agreement, house rule)."""
    actor = require_actor(actor)
    rule_code = clean_code(code, "rule code")
    numbers = {
        "turnaround_minutes": turnaround_minutes,
        "meal_after_minutes": meal_after_minutes,
        "meal_break_minutes": meal_break_minutes,
        "meal_penalty_cents": meal_penalty_cents,
        "daily_contracted_minutes": daily_contracted_minutes,
        "weekly_contracted_minutes": weekly_contracted_minutes,
        "overtime_multiplier_bp": overtime_multiplier_bp,
    }
    _validate_rule_numbers(numbers)
    with mutate(conn):
        if conn.execute("SELECT id FROM working_rules WHERE code = ?", (rule_code,)).fetchone():
            raise ConflictError(f"working rule {rule_code} already exists", code="rule_exists")
        cursor = conn.execute(
            "INSERT INTO working_rules (code, name, turnaround_minutes,"
            " meal_after_minutes, meal_break_minutes, meal_penalty_cents,"
            " daily_contracted_minutes, weekly_contracted_minutes,"
            " overtime_multiplier_bp, notes) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                rule_code,
                clean_text(name, "name"),
                turnaround_minutes,
                meal_after_minutes,
                meal_break_minutes,
                meal_penalty_cents,
                daily_contracted_minutes,
                weekly_contracted_minutes,
                overtime_multiplier_bp,
                clean_text(notes, "notes", max_length=1000, allow_empty=True),
            ),
        )
        audit.record(
            conn,
            actor,
            "callsheet.rule_add",
            "working_rule",
            int(cursor.lastrowid or 0),
            {"code": rule_code},
        )
    return get_rule(conn, rule_code)


def get_rule(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """One rule profile with the terms pointing at it counted."""
    rule = _rule_record(conn, code)
    row = conn.execute(
        "SELECT COUNT(*) AS terms,"
        " SUM(status = 'active') AS active_terms FROM call_terms WHERE rule_id = ?",
        (rule["id"],),
    ).fetchone()
    rule["terms"] = int(row["terms"])
    rule["active_terms"] = int(row["active_terms"] or 0)
    return rule


def list_rules(conn: sqlite3.Connection, *, status: str | None = None) -> list[dict[str, Any]]:
    """Rule profiles by name, optionally filtered."""
    if status is not None:
        choice(status, RULE_STATUSES, "status")
    where = "WHERE status = ?" if status is not None else ""
    params: list[Any] = [status] if status is not None else []
    rows = conn.execute(
        f"SELECT code FROM working_rules {where} ORDER BY name, code", params
    ).fetchall()
    return [get_rule(conn, str(row["code"])) for row in rows]


def amend_rule(
    conn: sqlite3.Connection,
    actor: str,
    code: str,
    *,
    turnaround_minutes: int | None = None,
    meal_after_minutes: int | None = None,
    meal_break_minutes: int | None = None,
    meal_penalty_cents: int | None = None,
    daily_contracted_minutes: int | None = None,
    weekly_contracted_minutes: int | None = None,
    overtime_multiplier_bp: int | None = None,
) -> dict[str, Any]:
    """Change rule numbers in place (a renegotiated agreement).

    Existing calls are not rewritten: if tightening the turnaround
    creates breaches, the turnaround report flags them unwaived.
    """
    actor = require_actor(actor)
    with mutate(conn):
        rule = _rule_record(conn, code)
        if rule["status"] == "retired":
            raise StateError(f"working rule {rule['code']} is retired", code="rule_retired")
        updates = {
            "turnaround_minutes": turnaround_minutes,
            "meal_after_minutes": meal_after_minutes,
            "meal_break_minutes": meal_break_minutes,
            "meal_penalty_cents": meal_penalty_cents,
            "daily_contracted_minutes": daily_contracted_minutes,
            "weekly_contracted_minutes": weekly_contracted_minutes,
            "overtime_multiplier_bp": overtime_multiplier_bp,
        }
        given = {key: value for key, value in updates.items() if value is not None}
        if not given:
            raise ValidationError("nothing to amend: pass at least one number", code="no_change")
        merged = {key: int(given.get(key, rule[key])) for key in updates}
        _validate_rule_numbers(merged)
        assignments = records.assignments_sql(
            given,
            frozenset(
                {
                    "daily_contracted_minutes",
                    "meal_after_minutes",
                    "meal_break_minutes",
                    "meal_penalty_cents",
                    "overtime_multiplier_bp",
                    "turnaround_minutes",
                    "weekly_contracted_minutes",
                }
            ),
        )
        conn.execute(
            f"UPDATE working_rules SET {assignments} WHERE id = ?",
            (*given.values(), rule["id"]),
        )
        audit.record(
            conn,
            actor,
            "callsheet.rule_amend",
            "working_rule",
            int(rule["id"]),
            {"code": rule["code"], **given},
        )
    return get_rule(conn, code)


def retire_rule(conn: sqlite3.Connection, actor: str, code: str) -> dict[str, Any]:
    """Retire a profile; refused while live terms still point at it."""
    actor = require_actor(actor)
    with mutate(conn):
        rule = _rule_record(conn, code)
        if rule["status"] == "retired":
            raise StateError(f"working rule {rule['code']} is already retired", code="no_change")
        live = conn.execute(
            "SELECT code FROM call_terms WHERE rule_id = ? AND status = 'active'"
            " ORDER BY code LIMIT 1",
            (rule["id"],),
        ).fetchone()
        if live is not None:
            raise StateError(
                f"working rule {rule['code']} still governs live term {live['code']}",
                code="rule_in_use",
            )
        conn.execute("UPDATE working_rules SET status = 'retired' WHERE id = ?", (rule["id"],))
        audit.record(
            conn,
            actor,
            "callsheet.rule_retire",
            "working_rule",
            int(rule["id"]),
            {"code": rule["code"]},
        )
    return get_rule(conn, code)


# -------------------------------------------------------------------- terms


def add_term(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    person_code: str,
    rule_code: str,
    hourly_rate_cents: int,
    starts_on: str,
    ends_on: str,
    production_code: str | None = None,
    notes: str = "",
) -> dict[str, Any]:
    """Bind a person to a rule profile and hourly rate for a window.

    A production-specific term and a house-wide term may overlap (the
    production one wins for that production); two live terms of the
    same scope for one person may not overlap.
    """
    actor = require_actor(actor)
    term_code = clean_code(code, "term code")
    bounded_cents(hourly_rate_cents, "hourly_rate_cents", maximum=10_000_000)
    start = parse_date(starts_on, "starts_on")
    end = parse_date(ends_on, "ends_on")
    if end < start:
        raise ValidationError("ends_on must not precede starts_on", code="bad_term_dates")
    with mutate(conn):
        person = people.get_person(conn, person_code)
        if person["status"] != "active":
            raise StateError(f"person {person['code']} is inactive", code="person_inactive")
        rule = _rule_record(conn, rule_code)
        if rule["status"] != "active":
            raise StateError(f"working rule {rule['code']} is retired", code="rule_retired")
        production_id: int | None = None
        if production_code is not None:
            production = productions.get_production(conn, production_code)
            if production["status"] in productions.FROZEN:
                raise StateError(
                    f"production {production['code']} is {production['status']}",
                    code="production_frozen",
                )
            production_id = int(production["id"])
        if conn.execute("SELECT id FROM call_terms WHERE code = ?", (term_code,)).fetchone():
            raise ConflictError(f"call term {term_code} already exists", code="call_term_exists")
        if production_id is None:
            clash = conn.execute(
                "SELECT code FROM call_terms WHERE person_id = ?"
                " AND production_id IS NULL AND status = 'active'"
                " AND starts_on <= ? AND ends_on >= ? ORDER BY code LIMIT 1",
                (person["id"], end.isoformat(), start.isoformat()),
            ).fetchone()
        else:
            clash = conn.execute(
                "SELECT code FROM call_terms WHERE person_id = ?"
                " AND production_id = ? AND status = 'active'"
                " AND starts_on <= ? AND ends_on >= ? ORDER BY code LIMIT 1",
                (person["id"], production_id, end.isoformat(), start.isoformat()),
            ).fetchone()
        if clash is not None:
            raise ConflictError(
                f"{person['code']} already has live term {clash['code']} of the"
                " same scope covering that window",
                code="call_term_overlap",
            )
        cursor = conn.execute(
            "INSERT INTO call_terms (code, person_id, production_id, rule_id,"
            " hourly_rate_cents, starts_on, ends_on, notes)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                term_code,
                person["id"],
                production_id,
                rule["id"],
                hourly_rate_cents,
                start.isoformat(),
                end.isoformat(),
                clean_text(notes, "notes", max_length=1000, allow_empty=True),
            ),
        )
        audit.record(
            conn,
            actor,
            "callsheet.term_add",
            "call_term",
            int(cursor.lastrowid or 0),
            {"code": term_code, "person": person["code"], "rule": rule["code"]},
        )
    return get_term(conn, term_code)


def get_term(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """One term with person, production and rule resolved."""
    return _term_record(conn, code)


def list_terms(
    conn: sqlite3.Connection,
    *,
    person_code: str | None = None,
    production_code: str | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    """Terms in window order, optionally filtered."""
    if status is not None:
        choice(status, TERM_STATUSES, "status")
    clauses: list[str] = []
    params: list[Any] = []
    if person_code is not None:
        clauses.append("t.person_id = ?")
        params.append(people.get_person(conn, person_code)["id"])
    if production_code is not None:
        clauses.append("t.production_id = ?")
        params.append(productions.get_production(conn, production_code)["id"])
    if status is not None:
        clauses.append("t.status = ?")
        params.append(status)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"SELECT t.code FROM call_terms t {where} ORDER BY t.starts_on, t.code", params
    ).fetchall()
    return [get_term(conn, str(row["code"])) for row in rows]


def end_term(conn: sqlite3.Connection, actor: str, code: str) -> dict[str, Any]:
    """End a term early; its window stops governing from now on."""
    actor = require_actor(actor)
    with mutate(conn):
        term = _term_record(conn, code)
        if term["status"] == "ended":
            raise StateError(f"call term {term['code']} has already ended", code="no_change")
        conn.execute("UPDATE call_terms SET status = 'ended' WHERE id = ?", (term["id"],))
        audit.record(
            conn,
            actor,
            "callsheet.term_end",
            "call_term",
            int(term["id"]),
            {"code": term["code"]},
        )
    return get_term(conn, code)


# ------------------------------------------------------------------- sheets


def add_sheet(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    production_code: str,
    sheet_date: str,
    title: str = "",
    notes: str = "",
) -> dict[str, Any]:
    """Draft one production day's call sheet.

    One live sheet per production per date: a second sheet for the
    same day is an amendment of the first, not a rival document.
    """
    actor = require_actor(actor)
    sheet_code = clean_code(code, "sheet code")
    day = parse_date(sheet_date, "sheet_date")
    with mutate(conn):
        production = productions.get_production(conn, production_code)
        if production["status"] in productions.FROZEN:
            raise StateError(
                f"production {production['code']} is {production['status']}",
                code="production_frozen",
            )
        if conn.execute("SELECT id FROM call_sheets WHERE code = ?", (sheet_code,)).fetchone():
            raise ConflictError(f"call sheet {sheet_code} already exists", code="call_sheet_exists")
        clash = conn.execute(
            "SELECT code FROM call_sheets WHERE production_id = ? AND sheet_date = ?"
            " AND status <> 'cancelled' ORDER BY code LIMIT 1",
            (production["id"], day.isoformat()),
        ).fetchone()
        if clash is not None:
            raise ConflictError(
                f"{production['code']} already has live sheet {clash['code']}"
                f" for {day.isoformat()}; amend that sheet instead",
                code="call_sheet_day_exists",
            )
        cursor = conn.execute(
            "INSERT INTO call_sheets (code, production_id, sheet_date, title, notes)"
            " VALUES (?, ?, ?, ?, ?)",
            (
                sheet_code,
                production["id"],
                day.isoformat(),
                clean_text(title, "title", max_length=200, allow_empty=True),
                clean_text(notes, "notes", max_length=1000, allow_empty=True),
            ),
        )
        audit.record(
            conn,
            actor,
            "callsheet.sheet_add",
            "call_sheet",
            int(cursor.lastrowid or 0),
            {"code": sheet_code, "production": production["code"], "date": day.isoformat()},
        )
    return get_sheet(conn, sheet_code)


def _sheet_calls(conn: sqlite3.Connection, sheet_id: int) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT c.*, p.code AS person_code, p.name AS person_name"
        " FROM production_calls c JOIN people p ON p.id = c.person_id"
        " WHERE c.sheet_id = ? ORDER BY c.starts_at, p.name, c.code",
        (sheet_id,),
    ).fetchall()
    calls = []
    for row in rows:
        call = dict(row)
        call["minutes"] = _minutes_between(
            parse_datetime(str(call["starts_at"])), parse_datetime(str(call["ends_at"]))
        )
        call["worked_minutes"] = call["minutes"] - int(call["meal_break_minutes"])
        calls.append(call)
    return calls


def _sheet_acks(conn: sqlite3.Connection, sheet_id: int, revision: int) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT a.*, p.code AS person_code, p.name AS person_name"
        " FROM call_acknowledgements a JOIN people p ON p.id = a.person_id"
        " WHERE a.sheet_id = ? AND a.revision = ? ORDER BY p.name, p.code",
        (sheet_id, revision),
    ).fetchall()
    return [dict(row) for row in rows]


def get_sheet(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """One sheet with its calls and current-revision acknowledgements."""
    sheet = _sheet_record(conn, code)
    sheet["calls"] = _sheet_calls(conn, int(sheet["id"]))
    sheet["acknowledgements"] = _sheet_acks(conn, int(sheet["id"]), int(sheet["revision"]))
    live = [call for call in sheet["calls"] if call["status"] in LIVE_CALL_STATUSES]
    sheet["live_calls"] = len(live)
    sheet["people_called"] = len({int(call["person_id"]) for call in live})
    sheet["pending_acknowledgements"] = sum(
        1 for ack in sheet["acknowledgements"] if ack["status"] == "pending"
    )
    return sheet


def list_sheets(
    conn: sqlite3.Connection,
    *,
    production_code: str | None = None,
    status: str | None = None,
    from_on: str | None = None,
    to_on: str | None = None,
) -> list[dict[str, Any]]:
    """Sheets in date order, optionally filtered."""
    if status is not None:
        choice(status, SHEET_STATUSES, "status")
    clauses: list[str] = []
    params: list[Any] = []
    if production_code is not None:
        clauses.append("production_id = ?")
        params.append(productions.get_production(conn, production_code)["id"])
    if status is not None:
        clauses.append("status = ?")
        params.append(status)
    if from_on is not None:
        clauses.append("sheet_date >= ?")
        params.append(parse_date(from_on, "from_on").isoformat())
    if to_on is not None:
        clauses.append("sheet_date <= ?")
        params.append(parse_date(to_on, "to_on").isoformat())
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"SELECT code FROM call_sheets {where} ORDER BY sheet_date, code", params
    ).fetchall()
    return [get_sheet(conn, str(row["code"])) for row in rows]


# ------------------------------------------------------- conflict checking


def _check_overlap(
    calls: list[dict[str, Any]], starts: datetime, ends: datetime, person_code: str
) -> None:
    for call in calls:
        if str(call["starts_at"]) < format_datetime(ends) and format_datetime(starts) < str(
            call["ends_at"]
        ):
            raise ConflictError(
                f"{person_code} is already called on {call['code']}"
                f" ({call['kind']} {call['starts_at']} to {call['ends_at']}"
                f" on sheet {call['sheet_code']})",
                code="call_overlap",
            )


def turnaround_breaches(
    conn: sqlite3.Connection,
    person_id: int,
    calls: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Rest breaches between consecutive working dates in ``calls``.

    For each pair of consecutive calendar dates the person works, the
    gap from the last call ending on the earlier date to the first
    call starting on the later date is compared with the turnaround
    in force on the later date. A breach is waived when the first
    call of the later date carries a waiver reason.
    """
    by_date: dict[date, list[dict[str, Any]]] = {}
    for call in calls:
        by_date.setdefault(parse_datetime(str(call["starts_at"])).date(), []).append(call)
    breaches: list[dict[str, Any]] = []
    dates = sorted(by_date)
    for earlier, later in pairwise(dates):
        last = max(by_date[earlier], key=lambda call: str(call["ends_at"]))
        first = min(by_date[later], key=lambda call: str(call["starts_at"]))
        rest = _minutes_between(
            parse_datetime(str(last["ends_at"])), parse_datetime(str(first["starts_at"]))
        )
        required = int(_rule_for_person(conn, person_id, later)["turnaround_minutes"])
        if rest < required:
            breaches.append(
                {
                    "person_id": person_id,
                    "from_date": earlier.isoformat(),
                    "to_date": later.isoformat(),
                    "last_call_code": last["code"],
                    "first_call_code": first["code"],
                    "rest_minutes": rest,
                    "required_minutes": required,
                    "shortfall_minutes": required - rest,
                    "waived": bool(str(first.get("turnaround_waiver_reason") or "")),
                    "waiver_reason": first.get("turnaround_waiver_reason") or "",
                }
            )
    return breaches


def _check_turnaround(
    conn: sqlite3.Connection,
    person: dict[str, Any],
    existing: list[dict[str, Any]],
    candidate: dict[str, Any],
) -> None:
    """Refuse a candidate call that breaches turnaround unwaived."""
    breaches = turnaround_breaches(conn, int(person["id"]), [*existing, candidate])
    for breach in breaches:
        if breach["waived"]:
            continue
        if candidate["code"] in (breach["last_call_code"], breach["first_call_code"]):
            raise ConflictError(
                f"{person['code']} would get {breach['rest_minutes']} minutes'"
                f" rest before {breach['to_date']}, under the"
                f" {breach['required_minutes']}-minute turnaround"
                f" (short {breach['shortfall_minutes']}); pass a waiver"
                " reason to record it anyway",
                code="turnaround_breach",
            )


# -------------------------------------------------------------------- calls


def add_call(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    sheet_code: str,
    person_code: str,
    kind: str,
    starts_at: str,
    ends_at: str,
    location: str = "",
    turnaround_waiver_reason: str = "",
    notes: str = "",
) -> dict[str, Any]:
    """Call one person on a draft sheet.

    The call must start on the sheet's date (it may run past
    midnight), the person must be active, double-booking is refused,
    and an unwaived turnaround breach is refused.
    """
    actor = require_actor(actor)
    call_code = clean_code(code, "call code")
    choice(kind, CALL_KINDS, "kind")
    starts = parse_datetime(starts_at, "starts_at")
    ends = parse_datetime(ends_at, "ends_at")
    if ends <= starts:
        raise ValidationError("ends_at must be after starts_at", code="bad_call_times")
    if _minutes_between(starts, ends) > MAX_CALL_MINUTES:
        raise ValidationError(
            f"a single call may not exceed {MAX_CALL_MINUTES // 60} hours",
            code="call_too_long",
        )
    with mutate(conn):
        sheet = _sheet_record(conn, sheet_code)
        if sheet["status"] != "draft":
            raise StateError(
                f"call sheet {sheet['code']} is {sheet['status']}; amend it before"
                " changing its calls",
                code="sheet_not_draft",
            )
        if starts.date().isoformat() != str(sheet["sheet_date"]):
            raise ValidationError(
                f"a call on sheet {sheet['code']} must start on {sheet['sheet_date']}",
                code="call_off_sheet_date",
            )
        person = people.get_person(conn, person_code)
        if person["status"] != "active":
            raise StateError(f"person {person['code']} is inactive", code="person_inactive")
        waiver = clean_text(
            turnaround_waiver_reason, "turnaround_waiver_reason", max_length=500, allow_empty=True
        )
        if conn.execute("SELECT id FROM production_calls WHERE code = ?", (call_code,)).fetchone():
            raise ConflictError(f"call {call_code} already exists", code="call_exists")
        existing = _live_calls(conn, int(person["id"]))
        _check_overlap(existing, starts, ends, str(person["code"]))
        candidate = {
            "code": call_code,
            "starts_at": format_datetime(starts),
            "ends_at": format_datetime(ends),
            "turnaround_waiver_reason": waiver,
        }
        _check_turnaround(conn, person, existing, candidate)
        cursor = conn.execute(
            "INSERT INTO production_calls (code, sheet_id, person_id, kind,"
            " starts_at, ends_at, location, turnaround_waiver_reason, notes)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                call_code,
                sheet["id"],
                person["id"],
                kind,
                format_datetime(starts),
                format_datetime(ends),
                clean_text(location, "location", max_length=200, allow_empty=True),
                waiver,
                clean_text(notes, "notes", max_length=1000, allow_empty=True),
            ),
        )
        audit.record(
            conn,
            actor,
            "callsheet.call_add",
            "production_call",
            int(cursor.lastrowid or 0),
            {"code": call_code, "sheet": sheet["code"], "person": person["code"], "kind": kind},
        )
    return get_call(conn, call_code)


def get_call(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """One call with sheet, production and person resolved."""
    call = _call_record(conn, code)
    call["minutes"] = _minutes_between(
        parse_datetime(str(call["starts_at"])), parse_datetime(str(call["ends_at"]))
    )
    call["worked_minutes"] = call["minutes"] - int(call["meal_break_minutes"])
    return call


def list_calls(
    conn: sqlite3.Connection,
    *,
    sheet_code: str | None = None,
    person_code: str | None = None,
    kind: str | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    """Calls in start order, optionally filtered."""
    if kind is not None:
        choice(kind, CALL_KINDS, "kind")
    if status is not None:
        choice(status, CALL_STATUSES, "status")
    clauses: list[str] = []
    params: list[Any] = []
    if sheet_code is not None:
        clauses.append("c.sheet_id = ?")
        params.append(_sheet_record(conn, sheet_code)["id"])
    if person_code is not None:
        clauses.append("c.person_id = ?")
        params.append(people.get_person(conn, person_code)["id"])
    if kind is not None:
        clauses.append("c.kind = ?")
        params.append(kind)
    if status is not None:
        clauses.append("c.status = ?")
        params.append(status)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"SELECT c.code FROM production_calls c {where} ORDER BY c.starts_at, c.code", params
    ).fetchall()
    return [get_call(conn, str(row["code"])) for row in rows]


def record_meal_break(
    conn: sqlite3.Connection,
    actor: str,
    code: str,
    *,
    break_starts_at: str,
    break_minutes: int,
) -> dict[str, Any]:
    """Record the meal break actually taken inside one call.

    The break must sit inside the call. Recording a break on a
    cancelled or no-show call is refused; a short break is recorded
    honestly and simply fails to reset the meal clock.
    """
    actor = require_actor(actor)
    bounded_int(break_minutes, "break_minutes", minimum=1, maximum=480)
    break_start = parse_datetime(break_starts_at, "break_starts_at")
    with mutate(conn):
        call = _call_record(conn, code)
        if call["status"] not in LIVE_CALL_STATUSES:
            raise StateError(
                f"call {call['code']} is {call['status']}; no meal break to record",
                code="call_not_live",
            )
        starts = parse_datetime(str(call["starts_at"]))
        ends = parse_datetime(str(call["ends_at"]))
        if break_start < starts or break_start + timedelta(minutes=break_minutes) > ends:
            raise ValidationError("the meal break must sit inside the call", code="bad_meal_break")
        conn.execute(
            "UPDATE production_calls SET meal_break_minutes = ?,"
            " meal_break_starts_at = ? WHERE id = ?",
            (break_minutes, format_datetime(break_start), call["id"]),
        )
        audit.record(
            conn,
            actor,
            "callsheet.meal_break",
            "production_call",
            int(call["id"]),
            {"code": call["code"], "break_minutes": break_minutes},
        )
    return get_call(conn, code)


def set_call_status(
    conn: sqlite3.Connection,
    actor: str,
    code: str,
    status: str,
    *,
    reason: str = "",
) -> dict[str, Any]:
    """Complete, cancel (with reason) or no-show one scheduled call.

    Cancelling a call on an issued sheet is refused -- amend the
    sheet so the company sees the change as a new revision.
    Completing and no-shows are day-of facts and are allowed on
    issued sheets.
    """
    actor = require_actor(actor)
    choice(status, ("completed", "cancelled", "no_show"), "status")
    with mutate(conn):
        call = _call_record(conn, code)
        if call["status"] != "scheduled":
            raise StateError(
                f"call {call['code']} is {call['status']} and cannot become {status}",
                code="bad_call_transition",
            )
        clean_reason = clean_text(reason, "reason", max_length=500, allow_empty=True)
        if status == "cancelled":
            if not clean_reason:
                raise ValidationError("cancelling a call needs a reason", code="reason_required")
            if call["sheet_status"] == "issued":
                raise StateError(
                    f"sheet {call['sheet_code']} is issued; amend it to strike"
                    f" call {call['code']}",
                    code="sheet_issued",
                )
            if call["sheet_status"] == "cancelled":
                raise StateError(f"sheet {call['sheet_code']} is cancelled", code="sheet_cancelled")
        conn.execute(
            "UPDATE production_calls SET status = ?, cancel_reason = ? WHERE id = ?",
            (status, clean_reason if status == "cancelled" else "", call["id"]),
        )
        audit.record(
            conn,
            actor,
            "callsheet.call_status",
            "production_call",
            int(call["id"]),
            {"code": call["code"], "to": status},
        )
    return get_call(conn, code)


# ------------------------------------------------- issue / amend / ack


def issue_sheet(conn: sqlite3.Connection, actor: str, code: str, *, at: str) -> dict[str, Any]:
    """Issue a draft sheet: re-check everyone, open acknowledgements.

    Overlaps and unwaived turnaround breaches are re-checked at the
    moment of issue, because other sheets may have been drafted
    since this one. Every person with a live call gets a pending
    acknowledgement for the sheet's current revision.
    """
    actor = require_actor(actor)
    issued_at = parse_datetime(at, "at")
    with mutate(conn):
        sheet = _sheet_record(conn, code)
        if sheet["status"] != "draft":
            raise StateError(
                f"call sheet {sheet['code']} is {sheet['status']} and cannot be issued",
                code="bad_sheet_transition",
            )
        calls = [
            call
            for call in _sheet_calls(conn, int(sheet["id"]))
            if call["status"] in LIVE_CALL_STATUSES
        ]
        if not calls:
            raise StateError(
                f"call sheet {sheet['code']} has no live calls to issue",
                code="sheet_empty",
            )
        people_ids = sorted({int(call["person_id"]) for call in calls})
        for person_id in people_ids:
            person_calls = _live_calls(conn, person_id)
            ordered = sorted(person_calls, key=lambda call: str(call["starts_at"]))
            for first, second in pairwise(ordered):
                if str(second["starts_at"]) < str(first["ends_at"]):
                    raise ConflictError(
                        f"call {second['code']} overlaps {first['code']};"
                        " the sheet cannot issue",
                        code="call_overlap",
                    )
            for breach in turnaround_breaches(conn, person_id, person_calls):
                if not breach["waived"]:
                    raise ConflictError(
                        f"turnaround breach before {breach['to_date']}:"
                        f" {breach['rest_minutes']} of {breach['required_minutes']}"
                        " minutes' rest; the sheet cannot issue",
                        code="turnaround_breach",
                    )
        conn.execute(
            "UPDATE call_sheets SET status = 'issued', issued_at = ? WHERE id = ?",
            (format_datetime(issued_at), sheet["id"]),
        )
        for person_id in people_ids:
            conn.execute(
                "INSERT OR IGNORE INTO call_acknowledgements"
                " (sheet_id, person_id, revision) VALUES (?, ?, ?)",
                (sheet["id"], person_id, sheet["revision"]),
            )
        audit.record(
            conn,
            actor,
            "callsheet.sheet_issue",
            "call_sheet",
            int(sheet["id"]),
            {"code": sheet["code"], "revision": sheet["revision"], "people": len(people_ids)},
        )
    return get_sheet(conn, code)


def amend_sheet(conn: sqlite3.Connection, actor: str, code: str) -> dict[str, Any]:
    """Return an issued sheet to draft at the next revision.

    The previous revision's acknowledgements remain on record;
    re-issuing opens fresh pending ones, so nobody is treated as
    having acknowledged a sheet they have not seen.
    """
    actor = require_actor(actor)
    with mutate(conn):
        sheet = _sheet_record(conn, code)
        if sheet["status"] != "issued":
            raise StateError(
                f"call sheet {sheet['code']} is {sheet['status']}; only an issued"
                " sheet can be amended",
                code="bad_sheet_transition",
            )
        conn.execute(
            "UPDATE call_sheets SET status = 'draft', revision = revision + 1,"
            " issued_at = NULL WHERE id = ?",
            (sheet["id"],),
        )
        audit.record(
            conn,
            actor,
            "callsheet.sheet_amend",
            "call_sheet",
            int(sheet["id"]),
            {"code": sheet["code"], "revision": int(sheet["revision"]) + 1},
        )
    return get_sheet(conn, code)


def cancel_sheet(conn: sqlite3.Connection, actor: str, code: str, *, reason: str) -> dict[str, Any]:
    """Cancel a draft or issued sheet, with a reason on record."""
    actor = require_actor(actor)
    clean_reason = clean_text(reason, "reason", max_length=500)
    with mutate(conn):
        sheet = _sheet_record(conn, code)
        if sheet["status"] == "cancelled":
            raise StateError(f"call sheet {sheet['code']} is already cancelled", code="no_change")
        conn.execute(
            "UPDATE call_sheets SET status = 'cancelled', cancel_reason = ? WHERE id = ?",
            (clean_reason, sheet["id"]),
        )
        audit.record(
            conn,
            actor,
            "callsheet.sheet_cancel",
            "call_sheet",
            int(sheet["id"]),
            {"code": sheet["code"], "reason": clean_reason},
        )
    return get_sheet(conn, code)


def acknowledge(
    conn: sqlite3.Connection,
    actor: str,
    sheet_code: str,
    person_code: str,
    *,
    at: str,
) -> dict[str, Any]:
    """Record one person's acknowledgement of the issued revision."""
    actor = require_actor(actor)
    acknowledged_at = parse_datetime(at, "at")
    with mutate(conn):
        sheet = _sheet_record(conn, sheet_code)
        if sheet["status"] != "issued":
            raise StateError(
                f"call sheet {sheet['code']} is {sheet['status']}; there is no"
                " issued revision to acknowledge",
                code="sheet_not_issued",
            )
        person = people.get_person(conn, person_code)
        row = conn.execute(
            "SELECT * FROM call_acknowledgements WHERE sheet_id = ? AND person_id = ?"
            " AND revision = ?",
            (sheet["id"], person["id"], sheet["revision"]),
        ).fetchone()
        if row is None:
            raise StateError(
                f"{person['code']} is not called on sheet {sheet['code']}"
                f" revision {sheet['revision']}",
                code="not_called_on_sheet",
            )
        if row["status"] == "acknowledged":
            raise StateError(
                f"{person['code']} has already acknowledged sheet {sheet['code']}"
                f" revision {sheet['revision']}",
                code="already_acknowledged",
            )
        conn.execute(
            "UPDATE call_acknowledgements SET status = 'acknowledged',"
            " acknowledged_at = ? WHERE id = ?",
            (format_datetime(acknowledged_at), row["id"]),
        )
        audit.record(
            conn,
            actor,
            "callsheet.acknowledge",
            "call_sheet",
            int(sheet["id"]),
            {"code": sheet["code"], "person": person["code"], "revision": sheet["revision"]},
        )
    return get_sheet(conn, sheet_code)


# --------------------------------------------------------- meal arithmetic


def meal_penalty_for_day(
    calls: list[dict[str, Any]],
    *,
    meal_after_minutes: int,
    meal_break_minutes: int,
    meal_penalty_cents: int,
) -> dict[str, Any]:
    """Meal penalty for one person's calls on one date.

    Work segments are the calls split by their recorded breaks. A
    break or inter-call gap of at least ``meal_break_minutes`` resets
    the continuous-work clock; anything shorter does not, and the
    clock runs through it. Each continuous stretch beyond
    ``meal_after_minutes`` accrues ``meal_penalty_cents`` per started
    half hour of excess.
    """
    segments: list[tuple[datetime, datetime]] = []
    for call in sorted(calls, key=lambda item: str(item["starts_at"])):
        starts = parse_datetime(str(call["starts_at"]))
        ends = parse_datetime(str(call["ends_at"]))
        break_minutes = int(call.get("meal_break_minutes") or 0)
        if break_minutes and call.get("meal_break_starts_at"):
            break_start = parse_datetime(str(call["meal_break_starts_at"]))
            break_end = break_start + timedelta(minutes=break_minutes)
            if break_start > starts:
                segments.append((starts, break_start))
            if break_end < ends:
                segments.append((break_end, ends))
        else:
            segments.append((starts, ends))
    stretches: list[int] = []
    stretch_start: datetime | None = None
    stretch_end: datetime | None = None
    for seg_start, seg_end in segments:
        if stretch_start is None or stretch_end is None:
            stretch_start, stretch_end = seg_start, seg_end
            continue
        gap = _minutes_between(stretch_end, seg_start)
        if gap >= meal_break_minutes:
            stretches.append(_minutes_between(stretch_start, stretch_end))
            stretch_start, stretch_end = seg_start, seg_end
        else:
            stretch_end = max(stretch_end, seg_end)
    if stretch_start is not None and stretch_end is not None:
        stretches.append(_minutes_between(stretch_start, stretch_end))
    intervals = 0
    for stretch in stretches:
        excess = stretch - meal_after_minutes
        if excess > 0:
            intervals += (excess + PENALTY_INTERVAL_MINUTES - 1) // PENALTY_INTERVAL_MINUTES
    return {
        "stretches_minutes": stretches,
        "longest_stretch_minutes": max(stretches, default=0),
        "penalty_intervals": intervals,
        "meal_penalty_cents": intervals * meal_penalty_cents,
    }


def _calls_by_person_date(
    conn: sqlite3.Connection, from_on: date, to_on: date
) -> dict[tuple[int, date], list[dict[str, Any]]]:
    rows = conn.execute(
        "SELECT c.*, s.code AS sheet_code, s.sheet_date, s.production_id,"
        " p.code AS person_code, p.name AS person_name"
        " FROM production_calls c JOIN call_sheets s ON s.id = c.sheet_id"
        " JOIN people p ON p.id = c.person_id"
        " WHERE c.status IN ('scheduled', 'completed') AND s.status <> 'cancelled'"
        " AND substr(c.starts_at, 1, 10) BETWEEN ? AND ?"
        " ORDER BY c.person_id, c.starts_at, c.code",
        (from_on.isoformat(), to_on.isoformat()),
    ).fetchall()
    grouped: dict[tuple[int, date], list[dict[str, Any]]] = {}
    for row in rows:
        call = dict(row)
        day = parse_datetime(str(call["starts_at"])).date()
        grouped.setdefault((int(call["person_id"]), day), []).append(call)
    return grouped


# ------------------------------------------------------------------ reports


def day_report(
    conn: sqlite3.Connection,
    *,
    on: str,
    production_code: str | None = None,
) -> dict[str, Any]:
    """One day's call sheet across productions (or one production).

    Each called person carries their calls, acknowledgement state on
    the sheet that called them, whether a signed/active contract
    covers them for that production that day, worked minutes and the
    day's meal penalty under their own rule.
    """
    day = parse_date(on, "on")
    production_id: int | None = None
    if production_code is not None:
        production_id = int(productions.get_production(conn, production_code)["id"])
    clauses = ["s.sheet_date = ?", "s.status <> 'cancelled'"]
    params: list[Any] = [day.isoformat()]
    if production_id is not None:
        clauses.append("s.production_id = ?")
        params.append(production_id)
    rows = conn.execute(
        "SELECT s.code FROM call_sheets s WHERE " + " AND ".join(clauses) + " ORDER BY s.code",
        params,
    ).fetchall()
    sheets = [get_sheet(conn, str(row["code"])) for row in rows]
    people_rows: dict[int, dict[str, Any]] = {}
    for sheet in sheets:
        ack_by_person = {int(ack["person_id"]): ack["status"] for ack in sheet["acknowledgements"]}
        for call in sheet["calls"]:
            if call["status"] not in LIVE_CALL_STATUSES:
                continue
            person_id = int(call["person_id"])
            entry = people_rows.setdefault(
                person_id,
                {
                    "person_id": person_id,
                    "person_code": call["person_code"],
                    "person_name": call["person_name"],
                    "calls": [],
                    "worked_minutes": 0,
                    "acknowledgement": ack_by_person.get(person_id, "not_issued"),
                    "contracted": False,
                },
            )
            entry["calls"].append(
                {
                    "code": call["code"],
                    "sheet_code": sheet["code"],
                    "production_code": sheet["production_code"],
                    "kind": call["kind"],
                    "starts_at": call["starts_at"],
                    "ends_at": call["ends_at"],
                    "location": call["location"],
                    "status": call["status"],
                    "meal_break_minutes": call["meal_break_minutes"],
                    "worked_minutes": call["worked_minutes"],
                }
            )
            entry["worked_minutes"] += int(call["worked_minutes"])
            contract = conn.execute(
                "SELECT id FROM contracts WHERE person_id = ? AND production_id = ?"
                " AND status IN ('signed', 'active') AND starts_on <= ? AND ends_on >= ?"
                " LIMIT 1",
                (person_id, sheet["production_id"], day.isoformat(), day.isoformat()),
            ).fetchone()
            if contract is not None:
                entry["contracted"] = True
    grouped = _calls_by_person_date(conn, day, day)
    for person_id, entry in people_rows.items():
        rule = _rule_for_person(conn, person_id, day, production_id)
        penalty = meal_penalty_for_day(
            grouped.get((person_id, day), []),
            meal_after_minutes=int(rule["meal_after_minutes"]),
            meal_break_minutes=int(rule["meal_break_minutes"]),
            meal_penalty_cents=int(rule["meal_penalty_cents"]),
        )
        entry["meal_penalty_cents"] = penalty["meal_penalty_cents"]
        entry["longest_stretch_minutes"] = penalty["longest_stretch_minutes"]
        entry["calls"].sort(key=lambda call: str(call["starts_at"]))
    ordered = sorted(people_rows.values(), key=lambda entry: str(entry["person_name"]))
    return {
        "date": day.isoformat(),
        "production_code": production_code.upper() if production_code else None,
        "sheets": [
            {
                "code": sheet["code"],
                "production_code": sheet["production_code"],
                "status": sheet["status"],
                "revision": sheet["revision"],
                "live_calls": sheet["live_calls"],
                "pending_acknowledgements": sheet["pending_acknowledgements"],
            }
            for sheet in sheets
        ],
        "people": ordered,
        "people_called": len(ordered),
        "total_worked_minutes": sum(int(entry["worked_minutes"]) for entry in ordered),
        "total_meal_penalty_cents": sum(int(entry["meal_penalty_cents"]) for entry in ordered),
        "unacknowledged": sum(1 for entry in ordered if entry["acknowledgement"] == "pending"),
        "uncontracted": sum(1 for entry in ordered if not entry["contracted"]),
    }


def turnaround_report(conn: sqlite3.Connection, *, from_on: str, to_on: str) -> dict[str, Any]:
    """Turnaround breaches whose later date falls in the window."""
    start = parse_date(from_on, "from_on")
    end = parse_date(to_on, "to_on")
    if end < start:
        raise ValidationError("to_on must not precede from_on", code="bad_window")
    rows = conn.execute(
        "SELECT DISTINCT person_id FROM production_calls c"
        " JOIN call_sheets s ON s.id = c.sheet_id"
        " WHERE c.status IN ('scheduled', 'completed') AND s.status <> 'cancelled'"
    ).fetchall()
    breaches: list[dict[str, Any]] = []
    for row in rows:
        person_id = int(row["person_id"])
        for breach in turnaround_breaches(conn, person_id, _live_calls(conn, person_id)):
            if start.isoformat() <= str(breach["to_date"]) <= end.isoformat():
                person = conn.execute(
                    "SELECT code, name FROM people WHERE id = ?", (person_id,)
                ).fetchone()
                breach["person_code"] = person["code"]
                breach["person_name"] = person["name"]
                breaches.append(breach)
    breaches.sort(key=lambda breach: (str(breach["to_date"]), str(breach["person_name"])))
    return {
        "from_on": start.isoformat(),
        "to_on": end.isoformat(),
        "breaches": breaches,
        "breach_count": len(breaches),
        "waived_count": sum(1 for breach in breaches if breach["waived"]),
        "unwaived_count": sum(1 for breach in breaches if not breach["waived"]),
    }


def weekly_summary(
    conn: sqlite3.Connection,
    *,
    week_start: str,
    person_code: str | None = None,
) -> dict[str, Any]:
    """Per-person hours, overtime and meal penalties for one week.

    ``week_start`` is normalised back to its Monday. Payable overtime
    is the greater of summed daily overtime and weekly excess, so an
    hour is never paid twice. People without terms covering the week
    are flagged and carry minutes but no invented money.
    """
    anchor = parse_date(week_start, "week_start")
    monday = anchor - timedelta(days=anchor.weekday())
    sunday = monday + timedelta(days=6)
    grouped = _calls_by_person_date(conn, monday, sunday)
    person_ids = sorted({person_id for person_id, _day in grouped})
    if person_code is not None:
        wanted = int(people.get_person(conn, person_code)["id"])
        person_ids = [person_id for person_id in person_ids if person_id == wanted]
    summaries: list[dict[str, Any]] = []
    for person_id in person_ids:
        person = conn.execute("SELECT code, name FROM people WHERE id = ?", (person_id,)).fetchone()
        terms = _terms_for(conn, person_id, monday) or _terms_for(conn, person_id, sunday)
        rule = _rule_for_person(conn, person_id, monday)
        days: list[dict[str, Any]] = []
        total_minutes = 0
        daily_overtime = 0
        meal_penalty = 0
        for offset in range(7):
            day = monday + timedelta(days=offset)
            calls = grouped.get((person_id, day), [])
            if not calls:
                continue
            worked = sum(
                _minutes_between(
                    parse_datetime(str(call["starts_at"])),
                    parse_datetime(str(call["ends_at"])),
                )
                - int(call["meal_break_minutes"])
                for call in calls
            )
            penalty = meal_penalty_for_day(
                calls,
                meal_after_minutes=int(rule["meal_after_minutes"]),
                meal_break_minutes=int(rule["meal_break_minutes"]),
                meal_penalty_cents=int(rule["meal_penalty_cents"]),
            )
            day_overtime = max(0, worked - int(rule["daily_contracted_minutes"]))
            days.append(
                {
                    "date": day.isoformat(),
                    "calls": len(calls),
                    "worked_minutes": worked,
                    "overtime_minutes": day_overtime,
                    "meal_penalty_cents": penalty["meal_penalty_cents"],
                }
            )
            total_minutes += worked
            daily_overtime += day_overtime
            meal_penalty += int(penalty["meal_penalty_cents"])
        weekly_excess = max(0, total_minutes - int(rule["weekly_contracted_minutes"]))
        overtime_minutes = max(daily_overtime, weekly_excess)
        straight_minutes = total_minutes - overtime_minutes
        rate = terms["hourly_rate_cents"] if terms is not None else None
        straight_cents = pay_cents(int(rate), straight_minutes) if rate is not None else None
        overtime_cents = (
            pay_cents(int(rate), overtime_minutes, int(rule["overtime_multiplier_bp"]))
            if rate is not None
            else None
        )
        total_cents = (
            int(straight_cents or 0) + int(overtime_cents or 0) + meal_penalty
            if rate is not None
            else None
        )
        summaries.append(
            {
                "person_id": person_id,
                "person_code": person["code"],
                "person_name": person["name"],
                "has_terms": terms is not None,
                "term_code": terms["code"] if terms is not None else None,
                "rule_code": terms["rule_code"] if terms is not None else None,
                "hourly_rate_cents": rate,
                "days_worked": len(days),
                "days": days,
                "worked_minutes": total_minutes,
                "straight_minutes": straight_minutes,
                "daily_overtime_minutes": daily_overtime,
                "weekly_excess_minutes": weekly_excess,
                "overtime_minutes": overtime_minutes,
                "straight_cents": straight_cents,
                "overtime_cents": overtime_cents,
                "meal_penalty_cents": meal_penalty,
                "total_cents": total_cents,
            }
        )
    summaries.sort(key=lambda entry: str(entry["person_name"]))
    return {
        "week_start": monday.isoformat(),
        "week_end": sunday.isoformat(),
        "people": summaries,
        "total_worked_minutes": sum(int(entry["worked_minutes"]) for entry in summaries),
        "total_overtime_minutes": sum(int(entry["overtime_minutes"]) for entry in summaries),
        "total_meal_penalty_cents": sum(int(entry["meal_penalty_cents"]) for entry in summaries),
        "total_pay_cents": sum(
            int(entry["total_cents"]) for entry in summaries if entry["total_cents"] is not None
        ),
        "people_without_terms": sum(1 for entry in summaries if not entry["has_terms"]),
    }


def digest(conn: sqlite3.Connection, *, at: str) -> dict[str, Any]:
    """Unacknowledged sheets, upcoming breaches, recent penalties."""
    moment = parse_datetime(at, "at")
    today = moment.date()
    rows = conn.execute(
        "SELECT s.code, s.sheet_date, s.revision, pr.code AS production_code,"
        " COUNT(a.id) AS pending FROM call_sheets s"
        " JOIN productions pr ON pr.id = s.production_id"
        " JOIN call_acknowledgements a ON a.sheet_id = s.id"
        " AND a.revision = s.revision AND a.status = 'pending'"
        " WHERE s.status = 'issued' AND s.sheet_date >= ?"
        " GROUP BY s.id ORDER BY s.sheet_date, s.code",
        (today.isoformat(),),
    ).fetchall()
    unacknowledged = [dict(row) for row in rows]
    upcoming = turnaround_report(
        conn,
        from_on=today.isoformat(),
        to_on=(today + timedelta(days=7)).isoformat(),
    )
    recent = weekly_summary(conn, week_start=(today - timedelta(days=7)).isoformat())
    return {
        "at": format_datetime(moment),
        "unacknowledged_sheets": unacknowledged,
        "pending_acknowledgements": sum(int(row["pending"]) for row in unacknowledged),
        "upcoming_turnaround_breaches": upcoming["breaches"],
        "upcoming_breach_count": upcoming["breach_count"],
        "upcoming_unwaived_count": upcoming["unwaived_count"],
        "recent_meal_penalty_cents": recent["total_meal_penalty_cents"],
        "draft_sheets_next_7_days": int(
            conn.execute(
                "SELECT COUNT(*) AS n FROM call_sheets WHERE status = 'draft'"
                " AND sheet_date BETWEEN ? AND ?",
                (today.isoformat(), (today + timedelta(days=7)).isoformat()),
            ).fetchone()["n"]
        ),
    }
