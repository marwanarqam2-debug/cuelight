"""Grants and funding agreements: applications to closure.

The grant-funded side of the house, distinct from ``giving`` (donors,
pledges and sponsorships, where the money is a gift) and from
``finance`` (budgets and invoices): here money arrives under a funding
agreement with conditions, and it can be taken back.

A **funder** (arts council, local authority, trust, foundation,
corporate, lottery) runs **programmes** with an opening date, a
deadline, minimum and maximum awards, a minimum assessment score and
a **match-funding** rate in basis points: the share of the *total*
project cost the house must find from elsewhere. An **application**
asks for a grant against a total project cost with match pledged;
eligibility is arithmetic, checked exactly in integer cents -- the
required match is the ceiling of the match share of the total, the
request must sit inside the programme band and must not exceed the
total less the required match, and request plus pledged match must
not over-fund the project. Submission is gated on the programme
being open and the deadline; assessment scores the application and
only a score at or above the programme minimum, with a fund
recommendation, can be **awarded**, never above the amount requested.

An **award** is offered, accepted by its accept-by date, then active.
Its match requirement is rescaled to the amount actually awarded:
the smallest match whose share of grant-plus-match reaches the
programme rate. **Conditions** (precedent, subsequent, reporting,
financial) must be met or waived; a breached condition suspends the
award. **Tranches** split the award exactly -- by percentage points
summing to 10000 basis points, allocated by largest remainder so
the cents sum to the award, or by explicit amounts. A tranche is
claimed, then paid, only when its **milestone** is achieved, every
precedent condition is met, no reporting obligation is overdue,
verified evidenced **spend** covers the grant money already paid
plus this tranche, and verified **match** (cash, plus in-kind capped
at half the match requirement) covers the same proportion of the
match requirement as the drawdown reaches of the award. Spend and
match are verified by a different actor than the submitter.

**Reporting obligations** fall due through the award; an overdue
report blocks further drawdown until submitted and accepted.
**Variations** (amount, dates, scope, match rate) are requested and
decided one at a time; an approved amount variation never drops the
award below money already claimed or paid, and reschedules only the
unclaimed tranches. **Clawback** demands repayment of paid money --
underspend, breach, ineligible spend -- repaid in instalments,
waived or written off, never more in total than was paid less what
has already been settled. **Closure** needs the final report
accepted, every tranche paid or cancelled, clawback settled, and
any unspent paid money accounted for by clawback. Reports: the
application pipeline, the award portfolio, obligations falling due,
and a per-funder summary. Money is integer USD cents throughout.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from datetime import date, timedelta
from typing import Any

from cuelight import audit, productions, records
from cuelight.db import mutate, row_dict, rows_list
from cuelight.errors import (
    ConflictError,
    NotFoundError,
    StateError,
    ValidationError,
    require_not_none,
)
from cuelight.validation import (
    bounded_cents,
    bounded_int,
    clean_code,
    clean_email,
    clean_text,
    parse_date,
)
from cuelight.validation import choice as _choice

FUNDER_KINDS = (
    "arts_council",
    "local_authority",
    "trust",
    "foundation",
    "corporate",
    "lottery",
    "other",
)
FUNDER_STATUSES = ("active", "suspended", "closed")
PROGRAMME_KINDS = (
    "project",
    "core",
    "capital",
    "touring",
    "education",
    "access",
    "other",
)
PROGRAMME_STATUSES = ("draft", "open", "closed", "cancelled")
APPLICATION_STATUSES = (
    "draft",
    "submitted",
    "under_assessment",
    "shortlisted",
    "awarded",
    "rejected",
    "withdrawn",
)
RECOMMENDATIONS = ("fund", "reserve", "reject")
AWARD_STATUSES = (
    "offered",
    "accepted",
    "active",
    "suspended",
    "completed",
    "closed",
    "terminated",
    "declined",
)
CONDITION_KINDS = ("precedent", "subsequent", "reporting", "financial", "other")
CONDITION_STATUSES = ("pending", "met", "waived", "breached")
MILESTONE_STATUSES = ("pending", "achieved", "missed", "waived")
TRANCHE_STATUSES = ("scheduled", "claimed", "paid", "withheld", "cancelled")
SPEND_CATEGORIES = (
    "artistic",
    "production",
    "staffing",
    "access",
    "marketing",
    "capital",
    "overhead",
    "other",
)
EVIDENCE_STATUSES = ("submitted", "verified", "rejected")
MATCH_KINDS = ("cash", "in_kind")
MATCH_STATUSES = ("pledged", "received", "verified", "rejected")
REPORT_KINDS = ("interim", "final", "financial", "audience", "evaluation", "other")
REPORT_STATUSES = ("pending", "submitted", "accepted", "returned")
VARIATION_KINDS = ("amount", "dates", "scope", "match_rate")
VARIATION_STATUSES = ("requested", "approved", "rejected")
CLAWBACK_REASONS = ("underspend", "breach", "ineligible_spend", "duplicate_funding", "other")
CLAWBACK_STATUSES = ("demanded", "part_paid", "paid", "waived", "written_off")
MAX_MONEY_CENTS = 10_000_000_000
MAX_MATCH_BP = 9_000
IN_KIND_CAP_BP = 5_000
MAX_AWARD_DAYS = 3_653


# Explicit allowlists for the SQL identifiers this
# module interpolates (see cuelight.records).
_CODE_TABLES = frozenset(
    {
        "grant_applications",
        "grant_awards",
        "grant_clawbacks",
        "grant_funders",
        "grant_match_contributions",
        "grant_programmes",
        "grant_reports",
        "grant_spend",
    }
)
_LIST_FROM = frozenset(
    {
        "grant_applications",
        (
            "grant_awards w JOIN grant_applications a ON a.id = w.application_id "
            "JOIN grant_programmes p ON p.id = a.programme_id"
        ),
        "grant_clawbacks",
        "grant_conditions",
        "grant_funders",
        "grant_match_contributions",
        "grant_milestones",
        "grant_programmes",
        "grant_reports",
        "grant_spend",
        "grant_tranches",
        "grant_variations",
    }
)
_LIST_ORDERS = frozenset(
    {
        "code",
        "deadline_on, code",
        "due_on, id",
        "pledged_on, id",
        "requested_on, id",
        "sequence",
        "spent_on, id",
        "w.awarded_on, w.code",
    }
)
_LIST_ID_COLUMNS = frozenset({"id", "w.id"})


def _list(
    conn: sqlite3.Connection,
    from_sql: str,
    clauses: list[str],
    params: list[Any],
    order: str,
    view: Callable[[int], dict[str, Any]],
    id_column: str = "id",
) -> list[dict[str, Any]]:
    """List through a view; identifiers allowlisted in records."""
    return records.list_views(
        conn,
        from_sql,
        clauses,
        params,
        order,
        view,
        allowed_from=_LIST_FROM,
        allowed_orders=_LIST_ORDERS,
        id_column=id_column,
        allowed_id_columns=_LIST_ID_COLUMNS,
    )


def _ceil_share(amount_cents: int, bp: int) -> int:
    """Ceiling of a basis-point share of an amount, in cents."""
    return -(-amount_cents * bp // 10_000)


def required_match_for_total(total_cents: int, match_bp: int) -> int:
    """Match the house must find when the total project cost is known."""
    return _ceil_share(total_cents, match_bp)


def required_match_for_grant(grant_cents: int, match_bp: int) -> int:
    """Smallest match whose share of grant-plus-match reaches ``match_bp``.

    Solves ``match / (grant + match) >= bp / 10000`` exactly:
    ``match >= grant * bp / (10000 - bp)``, rounded up.
    """
    if match_bp == 0:
        return 0
    numerator = grant_cents * match_bp
    denominator = 10_000 - match_bp
    return -(-numerator // denominator)


def allocate_bp(amount_cents: int, shares_bp: tuple[int, ...]) -> list[int]:
    """Split cents by basis-point shares, largest remainder first.

    The parts always sum exactly to ``amount_cents``; ties in the
    remainder go to the earliest share.
    """
    floors = [amount_cents * share // 10_000 for share in shares_bp]
    remainders = [amount_cents * share % 10_000 for share in shares_bp]
    leftover = amount_cents - sum(floors)
    order = sorted(range(len(shares_bp)), key=lambda i: (-remainders[i], i))
    for index in order[:leftover]:
        floors[index] += 1
    return floors


def _by_code(
    conn: sqlite3.Connection, table: str, code: str, label: str, field: str
) -> dict[str, Any]:
    """Fetch by code from an allowlisted table (see records)."""
    return records.by_code(conn, table, code, label, allowed=_CODE_TABLES, field=field)


def _check_unique(conn: sqlite3.Connection, table: str, code: str, label: str) -> None:
    """Refuse a duplicate code in an allowlisted table."""
    records.check_unique(conn, table, code, label, allowed=_CODE_TABLES)


def _transition_day(current: str | None, on: str, field: str = "on") -> date:
    day = parse_date(on, field)
    if current and day.isoformat() < current:
        raise ValidationError(f"{field} cannot precede {current}", code="bad_range")
    return day


# ------------------------------------------------------------------- funders


def _funder_view(conn: sqlite3.Connection, funder_id: int) -> dict[str, Any]:
    row = conn.execute("SELECT * FROM grant_funders WHERE id = ?", (funder_id,)).fetchone()
    view = row_dict(row)
    if view is None:
        raise NotFoundError(f"funder #{funder_id} does not exist", code="funder_not_found")
    counts = conn.execute(
        "SELECT (SELECT COUNT(*) FROM grant_programmes WHERE funder_id = ?) AS programmes,"
        " (SELECT COUNT(*) FROM grant_applications a"
        "   JOIN grant_programmes p ON p.id = a.programme_id"
        "   WHERE p.funder_id = ?) AS applications,"
        " (SELECT COUNT(*) FROM grant_awards w"
        "   JOIN grant_applications a ON a.id = w.application_id"
        "   JOIN grant_programmes p ON p.id = a.programme_id"
        "   WHERE p.funder_id = ?) AS awards",
        (funder_id, funder_id, funder_id),
    ).fetchone()
    view.update({k: int(counts[k]) for k in ("programmes", "applications", "awards")})
    return view


def get_funder(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """Fetch one funder by code, with programme/application/award counts."""
    return _funder_view(
        conn, int(_by_code(conn, "grant_funders", code, "funder", "funder code")["id"])
    )


def create_funder(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    name: str,
    kind: str,
    contact_name: str = "",
    contact_email: str = "",
    notes: str = "",
) -> dict[str, Any]:
    """Register a funder."""
    funder_code = clean_code(code, "funder code")
    kind = _choice(kind, FUNDER_KINDS, "kind")
    email = clean_email(contact_email) if contact_email else ""
    with mutate(conn):
        _check_unique(conn, "grant_funders", funder_code, "funder")
        cursor = conn.execute(
            "INSERT INTO grant_funders (code, name, kind, contact_name, contact_email, notes)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            (
                funder_code,
                clean_text(name, "name", max_length=160),
                kind,
                clean_text(contact_name, "contact_name", max_length=120, allow_empty=True),
                email,
                clean_text(notes, "notes", max_length=1000, allow_empty=True),
            ),
        )
        funder_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "grant.funder_create",
            "grant_funder",
            funder_id,
            {"code": funder_code, "kind": kind},
        )
    return _funder_view(conn, funder_id)


def list_funders(
    conn: sqlite3.Connection,
    *,
    kind: str | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    """List funders, optionally by kind or status."""
    clauses: list[str] = []
    params: list[Any] = []
    if kind is not None:
        clauses.append("kind = ?")
        params.append(_choice(kind, FUNDER_KINDS, "kind"))
    if status is not None:
        clauses.append("status = ?")
        params.append(_choice(status, FUNDER_STATUSES, "status"))
    return _list(conn, "grant_funders", clauses, params, "code", lambda i: _funder_view(conn, i))


def set_funder_status(
    conn: sqlite3.Connection, actor: str, code: str, status: str, *, on: str, note: str = ""
) -> dict[str, Any]:
    """Suspend, reactivate or close a funder.

    A funder with open programmes cannot be closed; suspension blocks
    new programmes and submissions but leaves live awards untouched.
    """
    funder = get_funder(conn, code)
    status = _choice(status, FUNDER_STATUSES, "status")
    day = parse_date(on, "on")
    if status == funder["status"]:
        raise StateError(f"{funder['code']} is already {status}", code="bad_transition")
    if funder["status"] == "closed":
        raise StateError(f"{funder['code']} is closed and cannot reopen", code="bad_transition")
    if status == "closed":
        open_programmes = conn.execute(
            "SELECT COUNT(*) AS n FROM grant_programmes WHERE funder_id = ? AND status = 'open'",
            (funder["id"],),
        ).fetchone()["n"]
        if int(open_programmes):
            raise StateError(
                f"{funder['code']} still has {open_programmes} open programme(s)",
                code="funder_has_open_programmes",
            )
        if not note.strip():
            raise ValidationError("closing a funder needs a note", code="note_required")
    with mutate(conn):
        conn.execute(
            "UPDATE grant_funders SET status = ?, status_on = ?, status_note = ? WHERE id = ?",
            (
                status,
                day.isoformat(),
                clean_text(note, "note", max_length=500, allow_empty=True),
                funder["id"],
            ),
        )
        audit.record(
            conn,
            actor,
            "grant.funder_status",
            "grant_funder",
            int(funder["id"]),
            {"code": funder["code"], "status": status},
        )
    return _funder_view(conn, int(funder["id"]))


# ---------------------------------------------------------------- programmes


def _programme_view(conn: sqlite3.Connection, programme_id: int) -> dict[str, Any]:
    row = conn.execute(
        "SELECT p.*, f.code AS funder_code, f.name AS funder_name, f.status AS funder_status"
        " FROM grant_programmes p JOIN grant_funders f ON f.id = p.funder_id WHERE p.id = ?",
        (programme_id,),
    ).fetchone()
    view = row_dict(row)
    if view is None:
        raise NotFoundError(f"programme #{programme_id} does not exist", code="programme_not_found")
    stats = conn.execute(
        "SELECT COUNT(*) AS applications,"
        " COALESCE(SUM(status = 'awarded'), 0) AS awarded,"
        " COALESCE(SUM(CASE WHEN status IN ('submitted', 'under_assessment', 'shortlisted')"
        "   THEN requested_cents END), 0) AS live_requested_cents"
        " FROM grant_applications WHERE programme_id = ?",
        (programme_id,),
    ).fetchone()
    view.update({k: int(stats[k]) for k in ("applications", "awarded", "live_requested_cents")})
    return view


def get_programme(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """Fetch one programme by code."""
    row = _by_code(conn, "grant_programmes", code, "programme", "programme code")
    return _programme_view(conn, int(row["id"]))


def create_programme(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    funder_code: str,
    title: str,
    kind: str,
    opens_on: str,
    deadline_on: str,
    min_award_cents: int,
    max_award_cents: int,
    match_bp: int = 0,
    min_score: int = 60,
    decision_on: str | None = None,
    eligibility: str = "",
    notes: str = "",
) -> dict[str, Any]:
    """Draft a funding programme under an active funder."""
    programme_code = clean_code(code, "programme code")
    kind = _choice(kind, PROGRAMME_KINDS, "kind")
    funder = get_funder(conn, funder_code)
    if funder["status"] != "active":
        raise StateError(
            f"funder {funder['code']} is {funder['status']}; programmes need an active funder",
            code="funder_not_active",
        )
    opens = parse_date(opens_on, "opens_on")
    deadline = parse_date(deadline_on, "deadline_on")
    if deadline < opens:
        raise ValidationError("deadline_on cannot precede opens_on", code="bad_range")
    decision = parse_date(decision_on, "decision_on") if decision_on else None
    if decision is not None and decision <= deadline:
        raise ValidationError("decision_on must fall after the deadline", code="bad_range")
    minimum = bounded_cents(min_award_cents, "min_award_cents", minimum=1, maximum=MAX_MONEY_CENTS)
    maximum = bounded_cents(max_award_cents, "max_award_cents", minimum=1, maximum=MAX_MONEY_CENTS)
    if maximum < minimum:
        raise ValidationError("max_award_cents cannot be below min_award_cents", code="bad_range")
    match = bounded_int(match_bp, "match_bp", minimum=0, maximum=MAX_MATCH_BP)
    score = bounded_int(min_score, "min_score", minimum=0, maximum=100)
    with mutate(conn):
        _check_unique(conn, "grant_programmes", programme_code, "programme")
        cursor = conn.execute(
            "INSERT INTO grant_programmes (code, funder_id, title, kind, opens_on, deadline_on,"
            " decision_on, min_award_cents, max_award_cents, match_bp, min_score, eligibility,"
            " notes) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                programme_code,
                funder["id"],
                clean_text(title, "title", max_length=200),
                kind,
                opens.isoformat(),
                deadline.isoformat(),
                decision.isoformat() if decision else None,
                minimum,
                maximum,
                match,
                score,
                clean_text(eligibility, "eligibility", max_length=2000, allow_empty=True),
                clean_text(notes, "notes", max_length=1000, allow_empty=True),
            ),
        )
        programme_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "grant.programme_create",
            "grant_programme",
            programme_id,
            {"code": programme_code, "funder": funder["code"], "kind": kind},
        )
    return _programme_view(conn, programme_id)


def list_programmes(
    conn: sqlite3.Connection,
    *,
    funder_code: str | None = None,
    kind: str | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    """List programmes, optionally by funder, kind or status."""
    clauses: list[str] = []
    params: list[Any] = []
    if funder_code is not None:
        clauses.append("funder_id = ?")
        params.append(get_funder(conn, funder_code)["id"])
    if kind is not None:
        clauses.append("kind = ?")
        params.append(_choice(kind, PROGRAMME_KINDS, "kind"))
    if status is not None:
        clauses.append("status = ?")
        params.append(_choice(status, PROGRAMME_STATUSES, "status"))
    return _list(
        conn,
        "grant_programmes",
        clauses,
        params,
        "deadline_on, code",
        lambda i: _programme_view(conn, i),
    )


def set_programme_status(
    conn: sqlite3.Connection, actor: str, code: str, status: str, *, on: str, note: str = ""
) -> dict[str, Any]:
    """Open, close or cancel a programme.

    Opening needs an active funder and a deadline not yet passed;
    cancelling withdraws every live application in the same
    transaction; a closed programme can be reopened only while its
    deadline is still ahead.
    """
    programme = get_programme(conn, code)
    status = _choice(status, PROGRAMME_STATUSES, "status")
    day = parse_date(on, "on")
    current = str(programme["status"])
    allowed = {
        "draft": ("open", "cancelled"),
        "open": ("closed", "cancelled"),
        "closed": ("open", "cancelled"),
        "cancelled": (),
    }
    if status not in allowed[current]:
        raise StateError(
            f"{programme['code']} is {current}; it cannot become {status}",
            code="bad_transition",
        )
    if status == "open":
        if programme["funder_status"] != "active":
            raise StateError(
                f"funder {programme['funder_code']} is {programme['funder_status']}",
                code="funder_not_active",
            )
        if day.isoformat() > programme["deadline_on"]:
            raise StateError(
                f"the deadline {programme['deadline_on']} has passed", code="deadline_passed"
            )
        if day.isoformat() < programme["opens_on"]:
            raise StateError(f"the programme opens on {programme['opens_on']}", code="not_yet_open")
    withdrawn = 0
    with mutate(conn):
        if status == "cancelled":
            cursor = conn.execute(
                "UPDATE grant_applications SET status = 'withdrawn', decided_on = ?,"
                " decision_note = ? WHERE programme_id = ?"
                " AND status IN ('draft', 'submitted', 'under_assessment', 'shortlisted')",
                (day.isoformat(), "programme cancelled", programme["id"]),
            )
            withdrawn = int(cursor.rowcount)
        conn.execute(
            "UPDATE grant_programmes SET status = ?, status_on = ?, status_note = ? WHERE id = ?",
            (
                status,
                day.isoformat(),
                clean_text(note, "note", max_length=500, allow_empty=True),
                programme["id"],
            ),
        )
        audit.record(
            conn,
            actor,
            "grant.programme_status",
            "grant_programme",
            int(programme["id"]),
            {"code": programme["code"], "status": status, "withdrawn": withdrawn},
        )
    view = _programme_view(conn, int(programme["id"]))
    view["withdrawn_applications"] = withdrawn
    return view


# --------------------------------------------------------------- applications


def _application_view(conn: sqlite3.Connection, application_id: int) -> dict[str, Any]:
    row = conn.execute(
        "SELECT a.*, p.code AS programme_code, p.title AS programme_title,"
        " p.match_bp AS match_bp, p.min_award_cents AS min_award_cents,"
        " p.max_award_cents AS max_award_cents, p.deadline_on AS deadline_on,"
        " p.min_score AS min_score, p.status AS programme_status,"
        " f.code AS funder_code, prod.code AS production_code,"
        " w.code AS award_code, w.awarded_cents AS awarded_cents"
        " FROM grant_applications a"
        " JOIN grant_programmes p ON p.id = a.programme_id"
        " JOIN grant_funders f ON f.id = p.funder_id"
        " LEFT JOIN productions prod ON prod.id = a.production_id"
        " LEFT JOIN grant_awards w ON w.id = (SELECT MAX(id) FROM grant_awards"
        "   WHERE application_id = a.id)"
        " WHERE a.id = ?",
        (application_id,),
    ).fetchone()
    view = row_dict(row)
    if view is None:
        raise NotFoundError(
            f"application #{application_id} does not exist", code="application_not_found"
        )
    required = required_match_for_total(int(view["total_project_cents"]), int(view["match_bp"]))
    view["required_match_cents"] = required
    view["match_shortfall_cents"] = max(required - int(view["match_pledged_cents"]), 0)
    view["unfunded_cents"] = (
        int(view["total_project_cents"])
        - int(view["requested_cents"])
        - int(view["match_pledged_cents"])
    )
    return view


def get_application(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """Fetch one application by code, with its match arithmetic."""
    row = _by_code(conn, "grant_applications", code, "application", "application code")
    return _application_view(conn, int(row["id"]))


def eligibility_reasons(application: dict[str, Any], on: date) -> list[str]:
    """Every reason an application may not be submitted on ``on``."""
    reasons: list[str] = []
    if application["programme_status"] != "open":
        reasons.append(f"programme is {application['programme_status']}, not open")
    if on.isoformat() > application["deadline_on"]:
        reasons.append(f"deadline {application['deadline_on']} has passed")
    requested = int(application["requested_cents"])
    if requested < int(application["min_award_cents"]):
        reasons.append("request is below the programme minimum award")
    if requested > int(application["max_award_cents"]):
        reasons.append("request exceeds the programme maximum award")
    if int(application["match_shortfall_cents"]) > 0:
        reasons.append("pledged match is below the required match")
    if int(application["unfunded_cents"]) < 0:
        reasons.append("request plus pledged match over-funds the project")
    max_grant = int(application["total_project_cents"]) - int(application["required_match_cents"])
    if requested > max_grant:
        reasons.append("request exceeds the grant share of the total project cost")
    return reasons


def check_eligibility(conn: sqlite3.Connection, code: str, *, on: str) -> dict[str, Any]:
    """Answer whether an application could be submitted on a date."""
    application = get_application(conn, code)
    day = parse_date(on, "on")
    reasons = eligibility_reasons(application, day)
    return {
        "application_code": application["code"],
        "programme_code": application["programme_code"],
        "on": day.isoformat(),
        "eligible": not reasons and application["status"] == "draft",
        "reasons": reasons
        + ([] if application["status"] == "draft" else [f"application is {application['status']}"]),
        "required_match_cents": application["required_match_cents"],
        "match_shortfall_cents": application["match_shortfall_cents"],
        "unfunded_cents": application["unfunded_cents"],
    }


def create_application(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    programme_code: str,
    title: str,
    requested_cents: int,
    total_project_cents: int,
    match_pledged_cents: int = 0,
    production_code: str | None = None,
    summary: str = "",
    notes: str = "",
) -> dict[str, Any]:
    """Draft an application; eligibility is enforced at submission."""
    application_code = clean_code(code, "application code")
    programme = get_programme(conn, programme_code)
    if programme["status"] in ("closed", "cancelled"):
        raise StateError(
            f"programme {programme['code']} is {programme['status']}",
            code="programme_not_open",
        )
    production = productions.get_production(conn, production_code) if production_code else None
    requested = bounded_cents(
        requested_cents, "requested_cents", minimum=1, maximum=MAX_MONEY_CENTS
    )
    total = bounded_cents(
        total_project_cents, "total_project_cents", minimum=1, maximum=MAX_MONEY_CENTS
    )
    pledged = bounded_cents(match_pledged_cents, "match_pledged_cents", maximum=MAX_MONEY_CENTS)
    if requested > total:
        raise ValidationError(
            "requested_cents cannot exceed the total project cost", code="bad_amount"
        )
    with mutate(conn):
        _check_unique(conn, "grant_applications", application_code, "application")
        cursor = conn.execute(
            "INSERT INTO grant_applications (code, programme_id, production_id, title,"
            " requested_cents, total_project_cents, match_pledged_cents, summary, notes)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                application_code,
                programme["id"],
                int(production["id"]) if production else None,
                clean_text(title, "title", max_length=200),
                requested,
                total,
                pledged,
                clean_text(summary, "summary", max_length=2000, allow_empty=True),
                clean_text(notes, "notes", max_length=1000, allow_empty=True),
            ),
        )
        application_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "grant.application_create",
            "grant_application",
            application_id,
            {
                "code": application_code,
                "programme": programme["code"],
                "requested_cents": requested,
            },
        )
    return _application_view(conn, application_id)


def list_applications(
    conn: sqlite3.Connection,
    *,
    programme_code: str | None = None,
    status: str | None = None,
    production_code: str | None = None,
) -> list[dict[str, Any]]:
    """List applications, optionally by programme, status or production."""
    clauses: list[str] = []
    params: list[Any] = []
    if programme_code is not None:
        clauses.append("programme_id = ?")
        params.append(get_programme(conn, programme_code)["id"])
    if status is not None:
        clauses.append("status = ?")
        params.append(_choice(status, APPLICATION_STATUSES, "status"))
    if production_code is not None:
        clauses.append("production_id = ?")
        params.append(productions.get_production(conn, production_code)["id"])
    return _list(
        conn, "grant_applications", clauses, params, "code", lambda i: _application_view(conn, i)
    )


def update_application(
    conn: sqlite3.Connection,
    actor: str,
    code: str,
    *,
    requested_cents: int | None = None,
    total_project_cents: int | None = None,
    match_pledged_cents: int | None = None,
    title: str | None = None,
    summary: str | None = None,
) -> dict[str, Any]:
    """Revise a draft application's figures; submitted drafts are frozen."""
    application = get_application(conn, code)
    if application["status"] != "draft":
        raise StateError(
            f"{application['code']} is {application['status']}; only drafts can be revised",
            code="bad_transition",
        )
    requested = (
        bounded_cents(requested_cents, "requested_cents", minimum=1, maximum=MAX_MONEY_CENTS)
        if requested_cents is not None
        else int(application["requested_cents"])
    )
    total = (
        bounded_cents(
            total_project_cents, "total_project_cents", minimum=1, maximum=MAX_MONEY_CENTS
        )
        if total_project_cents is not None
        else int(application["total_project_cents"])
    )
    pledged = (
        bounded_cents(match_pledged_cents, "match_pledged_cents", maximum=MAX_MONEY_CENTS)
        if match_pledged_cents is not None
        else int(application["match_pledged_cents"])
    )
    if requested > total:
        raise ValidationError(
            "requested_cents cannot exceed the total project cost", code="bad_amount"
        )
    with mutate(conn):
        conn.execute(
            "UPDATE grant_applications SET requested_cents = ?, total_project_cents = ?,"
            " match_pledged_cents = ?, title = ?, summary = ? WHERE id = ?",
            (
                requested,
                total,
                pledged,
                clean_text(title, "title", max_length=200)
                if title is not None
                else application["title"],
                clean_text(summary, "summary", max_length=2000, allow_empty=True)
                if summary is not None
                else application["summary"],
                application["id"],
            ),
        )
        audit.record(
            conn,
            actor,
            "grant.application_update",
            "grant_application",
            int(application["id"]),
            {"code": application["code"]},
        )
    return _application_view(conn, int(application["id"]))


def submit_application(
    conn: sqlite3.Connection, actor: str, code: str, *, on: str
) -> dict[str, Any]:
    """Submit a draft, gated on every eligibility rule."""
    application = get_application(conn, code)
    if application["status"] != "draft":
        raise StateError(
            f"{application['code']} is {application['status']}; only drafts can be submitted",
            code="bad_transition",
        )
    day = parse_date(on, "on")
    reasons = eligibility_reasons(application, day)
    if reasons:
        raise StateError(
            f"{application['code']} is not eligible: {'; '.join(reasons)}",
            code="not_eligible",
        )
    with mutate(conn):
        conn.execute(
            "UPDATE grant_applications SET status = 'submitted', submitted_on = ?,"
            " submitted_by = ? WHERE id = ?",
            (day.isoformat(), actor, application["id"]),
        )
        audit.record(
            conn,
            actor,
            "grant.application_submit",
            "grant_application",
            int(application["id"]),
            {"code": application["code"]},
        )
    return _application_view(conn, int(application["id"]))


def withdraw_application(
    conn: sqlite3.Connection, actor: str, code: str, *, on: str, note: str = ""
) -> dict[str, Any]:
    """Withdraw a live application (never an awarded one)."""
    application = get_application(conn, code)
    if application["status"] not in ("draft", "submitted", "under_assessment", "shortlisted"):
        raise StateError(
            f"{application['code']} is {application['status']} and cannot be withdrawn",
            code="bad_transition",
        )
    day = _transition_day(application["submitted_on"], on)
    with mutate(conn):
        conn.execute(
            "UPDATE grant_applications SET status = 'withdrawn', decided_on = ?,"
            " decision_note = ? WHERE id = ?",
            (
                day.isoformat(),
                clean_text(note, "note", max_length=500, allow_empty=True),
                application["id"],
            ),
        )
        audit.record(
            conn,
            actor,
            "grant.application_withdraw",
            "grant_application",
            int(application["id"]),
            {"code": application["code"]},
        )
    return _application_view(conn, int(application["id"]))


def assess_application(
    conn: sqlite3.Connection,
    actor: str,
    code: str,
    *,
    on: str,
    assessor: str,
    score: int,
    recommendation: str,
    note: str = "",
) -> dict[str, Any]:
    """Score a submitted application and record the recommendation.

    A fund recommendation at or above the programme minimum score
    shortlists the application; anything else stays under assessment
    until it is rejected or re-scored.
    """
    application = get_application(conn, code)
    if application["status"] not in ("submitted", "under_assessment", "shortlisted"):
        raise StateError(
            f"{application['code']} is {application['status']} and cannot be assessed",
            code="bad_transition",
        )
    day = _transition_day(application["submitted_on"], on)
    score = bounded_int(score, "score", minimum=0, maximum=100)
    recommendation = _choice(recommendation, RECOMMENDATIONS, "recommendation")
    shortlisted = recommendation == "fund" and score >= int(application["min_score"])
    status = "shortlisted" if shortlisted else "under_assessment"
    with mutate(conn):
        conn.execute(
            "UPDATE grant_applications SET status = ?, assessor = ?, score = ?,"
            " recommendation = ?, assessed_on = ?, assessment_note = ? WHERE id = ?",
            (
                status,
                clean_text(assessor, "assessor", max_length=120),
                score,
                recommendation,
                day.isoformat(),
                clean_text(note, "note", max_length=1000, allow_empty=True),
                application["id"],
            ),
        )
        audit.record(
            conn,
            actor,
            "grant.application_assess",
            "grant_application",
            int(application["id"]),
            {"code": application["code"], "score": score, "recommendation": recommendation},
        )
    return _application_view(conn, int(application["id"]))


def reject_application(
    conn: sqlite3.Connection, actor: str, code: str, *, on: str, note: str
) -> dict[str, Any]:
    """Reject a submitted or assessed application, with a reason."""
    application = get_application(conn, code)
    if application["status"] not in ("submitted", "under_assessment", "shortlisted"):
        raise StateError(
            f"{application['code']} is {application['status']} and cannot be rejected",
            code="bad_transition",
        )
    day = _transition_day(application["submitted_on"], on)
    with mutate(conn):
        conn.execute(
            "UPDATE grant_applications SET status = 'rejected', decided_on = ?,"
            " decision_note = ? WHERE id = ?",
            (day.isoformat(), clean_text(note, "note", max_length=1000), application["id"]),
        )
        audit.record(
            conn,
            actor,
            "grant.application_reject",
            "grant_application",
            int(application["id"]),
            {"code": application["code"]},
        )
    return _application_view(conn, int(application["id"]))


# --------------------------------------------------------------------- awards


def _award_sums(conn: sqlite3.Connection, award_id: int) -> dict[str, int]:
    tranche = conn.execute(
        "SELECT COALESCE(SUM(CASE WHEN status = 'paid' THEN amount_cents END), 0) AS paid,"
        " COALESCE(SUM(CASE WHEN status = 'claimed' THEN amount_cents END), 0) AS claimed,"
        " COALESCE(SUM(CASE WHEN status = 'scheduled' THEN amount_cents END), 0) AS scheduled,"
        " COALESCE(SUM(CASE WHEN status = 'withheld' THEN amount_cents END), 0) AS withheld,"
        " COALESCE(SUM(CASE WHEN status = 'cancelled' THEN amount_cents END), 0) AS cancelled,"
        " COUNT(*) AS tranches"
        " FROM grant_tranches WHERE award_id = ?",
        (award_id,),
    ).fetchone()
    spend = conn.execute(
        "SELECT COALESCE(SUM(CASE WHEN status = 'verified' THEN amount_cents END), 0)"
        " AS verified, COALESCE(SUM(CASE WHEN status = 'submitted' THEN amount_cents END), 0)"
        " AS submitted FROM grant_spend WHERE award_id = ?",
        (award_id,),
    ).fetchone()
    match = conn.execute(
        "SELECT COALESCE(SUM(CASE WHEN status = 'verified' AND kind = 'cash'"
        "   THEN amount_cents END), 0) AS cash,"
        " COALESCE(SUM(CASE WHEN status = 'verified' AND kind = 'in_kind'"
        "   THEN amount_cents END), 0) AS in_kind,"
        " COALESCE(SUM(CASE WHEN status IN ('pledged', 'received') THEN amount_cents END), 0)"
        " AS pending FROM grant_match_contributions WHERE award_id = ?",
        (award_id,),
    ).fetchone()
    claw = conn.execute(
        "SELECT COALESCE(SUM(amount_cents), 0) AS demanded_total,"
        " COALESCE(SUM(CASE WHEN status IN ('paid', 'waived', 'written_off')"
        "   THEN amount_cents END), 0) AS settled_total,"
        " COALESCE(SUM(CASE WHEN status IN ('demanded', 'part_paid')"
        "   THEN amount_cents - COALESCE((SELECT SUM(amount_cents)"
        "     FROM grant_clawback_payments WHERE clawback_id = grant_clawbacks.id), 0)"
        "   END), 0) AS outstanding"
        " FROM grant_clawbacks WHERE award_id = ?",
        (award_id,),
    ).fetchone()
    repaid = conn.execute(
        "SELECT COALESCE(SUM(p.amount_cents), 0) AS total FROM grant_clawback_payments p"
        " JOIN grant_clawbacks c ON c.id = p.clawback_id WHERE c.award_id = ?",
        (award_id,),
    ).fetchone()
    return {
        "paid_cents": int(tranche["paid"]),
        "claimed_cents": int(tranche["claimed"]),
        "scheduled_cents": int(tranche["scheduled"]),
        "withheld_cents": int(tranche["withheld"]),
        "cancelled_tranche_cents": int(tranche["cancelled"]),
        "tranche_count": int(tranche["tranches"]),
        "verified_spend_cents": int(spend["verified"]),
        "submitted_spend_cents": int(spend["submitted"]),
        "verified_cash_match_cents": int(match["cash"]),
        "verified_in_kind_match_cents": int(match["in_kind"]),
        "pending_match_cents": int(match["pending"]),
        "clawback_demanded_cents": int(claw["demanded_total"]),
        "clawback_settled_cents": int(claw["settled_total"]),
        "clawback_repaid_cents": int(repaid["total"]),
        "clawback_outstanding_cents": int(claw["outstanding"]),
    }


def _counted_match(award: dict[str, Any], sums: dict[str, int]) -> int:
    """Verified match that counts: cash plus in-kind up to its cap."""
    cap = _ceil_share(int(award["match_required_cents"]), IN_KIND_CAP_BP)
    return sums["verified_cash_match_cents"] + min(sums["verified_in_kind_match_cents"], cap)


def _award_view(conn: sqlite3.Connection, award_id: int) -> dict[str, Any]:
    row = conn.execute(
        "SELECT w.*, a.code AS application_code, a.requested_cents AS requested_cents,"
        " a.total_project_cents AS total_project_cents,"
        " p.code AS programme_code, p.match_bp AS programme_match_bp,"
        " f.code AS funder_code, prod.code AS production_code"
        " FROM grant_awards w"
        " JOIN grant_applications a ON a.id = w.application_id"
        " JOIN grant_programmes p ON p.id = a.programme_id"
        " JOIN grant_funders f ON f.id = p.funder_id"
        " LEFT JOIN productions prod ON prod.id = a.production_id"
        " WHERE w.id = ?",
        (award_id,),
    ).fetchone()
    view = row_dict(row)
    if view is None:
        raise NotFoundError(f"award #{award_id} does not exist", code="award_not_found")
    sums = _award_sums(conn, award_id)
    view.update(sums)
    counted = _counted_match(view, sums)
    view["counted_match_cents"] = counted
    view["match_shortfall_cents"] = max(int(view["match_required_cents"]) - counted, 0)
    view["unpaid_cents"] = int(view["awarded_cents"]) - sums["paid_cents"]
    view["unspent_paid_cents"] = max(sums["paid_cents"] - sums["verified_spend_cents"], 0)
    conditions = conn.execute(
        "SELECT COALESCE(SUM(status = 'pending'), 0) AS pending,"
        " COALESCE(SUM(status = 'pending' AND kind = 'precedent'), 0) AS precedent_pending,"
        " COALESCE(SUM(status = 'breached'), 0) AS breached"
        " FROM grant_conditions WHERE award_id = ?",
        (award_id,),
    ).fetchone()
    view["conditions_pending"] = int(conditions["pending"])
    view["precedent_conditions_pending"] = int(conditions["precedent_pending"])
    view["conditions_breached"] = int(conditions["breached"])
    reports = conn.execute(
        "SELECT COALESCE(SUM(status IN ('pending', 'returned')), 0) AS outstanding,"
        " COALESCE(SUM(status = 'accepted'), 0) AS accepted,"
        " COALESCE(SUM(kind = 'final' AND status = 'accepted'), 0) AS final_accepted"
        " FROM grant_reports WHERE award_id = ?",
        (award_id,),
    ).fetchone()
    view["reports_outstanding"] = int(reports["outstanding"])
    view["reports_accepted"] = int(reports["accepted"])
    view["final_report_accepted"] = bool(reports["final_accepted"])
    return view


def get_award(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """Fetch one award by code, with drawdown/match/clawback totals."""
    row = _by_code(conn, "grant_awards", code, "award", "award code")
    return _award_view(conn, int(row["id"]))


def award_application(
    conn: sqlite3.Connection,
    actor: str,
    application_code: str,
    *,
    code: str,
    awarded_cents: int,
    awarded_on: str,
    starts_on: str,
    ends_on: str,
    accept_by_on: str,
    conditions: str = "",
    notes: str = "",
) -> dict[str, Any]:
    """Offer an award on a shortlisted application.

    The amount may be less than requested but never more, and never
    below the programme minimum; the match requirement rescales to
    the amount actually awarded.
    """
    application = get_application(conn, application_code)
    if application["status"] != "shortlisted":
        raise StateError(
            f"{application['code']} is {application['status']}; only shortlisted"
            " applications can be awarded",
            code="bad_transition",
        )
    award_code = clean_code(code, "award code")
    awarded = bounded_cents(awarded_cents, "awarded_cents", minimum=1, maximum=MAX_MONEY_CENTS)
    if awarded > int(application["requested_cents"]):
        raise ValidationError("awarded_cents cannot exceed the amount requested", code="bad_amount")
    if awarded < int(application["min_award_cents"]):
        raise ValidationError(
            "awarded_cents is below the programme minimum award", code="bad_amount"
        )
    awarded_day = _transition_day(application["assessed_on"], awarded_on, "awarded_on")
    starts = parse_date(starts_on, "starts_on")
    ends = parse_date(ends_on, "ends_on")
    if ends < starts:
        raise ValidationError("ends_on cannot precede starts_on", code="bad_range")
    if (ends - starts).days + 1 > MAX_AWARD_DAYS:
        raise ValidationError("an award may not run beyond ten years", code="bad_range")
    accept_by = parse_date(accept_by_on, "accept_by_on")
    if accept_by < awarded_day:
        raise ValidationError("accept_by_on cannot precede awarded_on", code="bad_range")
    match_required = required_match_for_grant(awarded, int(application["match_bp"]))
    live = conn.execute(
        "SELECT code FROM grant_awards WHERE application_id = ? AND status <> 'declined'",
        (application["id"],),
    ).fetchone()
    if live is not None:
        raise ConflictError(
            f"{application['code']} already has award {live['code']}", code="award_exists"
        )
    with mutate(conn):
        _check_unique(conn, "grant_awards", award_code, "award")
        cursor = conn.execute(
            "INSERT INTO grant_awards (code, application_id, awarded_cents, original_cents,"
            " match_required_cents, match_bp, awarded_on, accept_by_on, starts_on, ends_on,"
            " conditions_text, notes) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                award_code,
                application["id"],
                awarded,
                awarded,
                match_required,
                int(application["match_bp"]),
                awarded_day.isoformat(),
                accept_by.isoformat(),
                starts.isoformat(),
                ends.isoformat(),
                clean_text(conditions, "conditions", max_length=2000, allow_empty=True),
                clean_text(notes, "notes", max_length=1000, allow_empty=True),
            ),
        )
        award_id = int(cursor.lastrowid or 0)
        conn.execute(
            "UPDATE grant_applications SET status = 'awarded', decided_on = ? WHERE id = ?",
            (awarded_day.isoformat(), application["id"]),
        )
        audit.record(
            conn,
            actor,
            "grant.award_offer",
            "grant_award",
            award_id,
            {
                "code": award_code,
                "application": application["code"],
                "awarded_cents": awarded,
                "match_required_cents": match_required,
            },
        )
    return _award_view(conn, award_id)


def list_awards(
    conn: sqlite3.Connection,
    *,
    status: str | None = None,
    funder_code: str | None = None,
    programme_code: str | None = None,
) -> list[dict[str, Any]]:
    """List awards, optionally by status, funder or programme."""
    clauses: list[str] = []
    params: list[Any] = []
    if status is not None:
        clauses.append("w.status = ?")
        params.append(_choice(status, AWARD_STATUSES, "status"))
    if programme_code is not None:
        clauses.append("a.programme_id = ?")
        params.append(get_programme(conn, programme_code)["id"])
    if funder_code is not None:
        clauses.append("p.funder_id = ?")
        params.append(get_funder(conn, funder_code)["id"])
    return _list(
        conn,
        "grant_awards w JOIN grant_applications a ON a.id = w.application_id"
        " JOIN grant_programmes p ON p.id = a.programme_id",
        clauses,
        params,
        "w.awarded_on, w.code",
        lambda i: _award_view(conn, i),
        id_column="w.id",
    )


def accept_award(conn: sqlite3.Connection, actor: str, code: str, *, on: str) -> dict[str, Any]:
    """Accept an offered award by its accept-by date; it goes active."""
    award = get_award(conn, code)
    if award["status"] != "offered":
        raise StateError(
            f"{award['code']} is {award['status']}; only an offer can be accepted",
            code="bad_transition",
        )
    day = _transition_day(award["awarded_on"], on)
    if day.isoformat() > award["accept_by_on"]:
        raise StateError(f"the offer lapsed on {award['accept_by_on']}", code="offer_lapsed")
    with mutate(conn):
        conn.execute(
            "UPDATE grant_awards SET status = 'active', accepted_on = ?, status_on = ?"
            " WHERE id = ?",
            (day.isoformat(), day.isoformat(), award["id"]),
        )
        audit.record(
            conn,
            actor,
            "grant.award_accept",
            "grant_award",
            int(award["id"]),
            {"code": award["code"]},
        )
    return _award_view(conn, int(award["id"]))


def decline_award(
    conn: sqlite3.Connection, actor: str, code: str, *, on: str, note: str
) -> dict[str, Any]:
    """Decline an offered award; the application returns to shortlisted."""
    award = get_award(conn, code)
    if award["status"] != "offered":
        raise StateError(
            f"{award['code']} is {award['status']}; only an offer can be declined",
            code="bad_transition",
        )
    day = _transition_day(award["awarded_on"], on)
    with mutate(conn):
        conn.execute(
            "UPDATE grant_awards SET status = 'declined', status_on = ?, status_note = ?"
            " WHERE id = ?",
            (day.isoformat(), clean_text(note, "note", max_length=500), award["id"]),
        )
        conn.execute(
            "UPDATE grant_applications SET status = 'shortlisted', decided_on = NULL"
            " WHERE id = ?",
            (award["application_id"],),
        )
        audit.record(
            conn,
            actor,
            "grant.award_decline",
            "grant_award",
            int(award["id"]),
            {"code": award["code"]},
        )
    return _award_view(conn, int(award["id"]))


def set_award_status(
    conn: sqlite3.Connection, actor: str, code: str, status: str, *, on: str, note: str = ""
) -> dict[str, Any]:
    """Suspend, reinstate, complete or terminate an active award.

    Completion needs every tranche paid or cancelled and no report
    outstanding; termination cancels unclaimed tranches and leaves
    clawback to settle the paid money. Closure is separate.
    """
    award = get_award(conn, code)
    status = _choice(status, ("suspended", "active", "completed", "terminated"), "status")
    day = _transition_day(award["accepted_on"] or award["awarded_on"], on)
    current = str(award["status"])
    allowed = {
        "active": ("suspended", "completed", "terminated"),
        "suspended": ("active", "terminated"),
        "completed": ("terminated",),
    }
    if status not in allowed.get(current, ()):
        raise StateError(
            f"{award['code']} is {current}; it cannot become {status}", code="bad_transition"
        )
    if status == "completed":
        if (
            int(award["scheduled_cents"])
            or int(award["claimed_cents"])
            or int(award["withheld_cents"])
        ):
            raise StateError(
                "tranches are still scheduled, claimed or withheld",
                code="tranches_outstanding",
            )
        if int(award["reports_outstanding"]):
            raise StateError("reports are still outstanding", code="reports_outstanding")
    if status in ("suspended", "terminated") and not note.strip():
        raise ValidationError(f"{status} needs a note", code="note_required")
    with mutate(conn):
        if status == "terminated":
            conn.execute(
                "UPDATE grant_tranches SET status = 'cancelled'"
                " WHERE award_id = ? AND status IN ('scheduled', 'withheld')",
                (award["id"],),
            )
        conn.execute(
            "UPDATE grant_awards SET status = ?, status_on = ?, status_note = ? WHERE id = ?",
            (
                status,
                day.isoformat(),
                clean_text(note, "note", max_length=500, allow_empty=True),
                award["id"],
            ),
        )
        audit.record(
            conn,
            actor,
            "grant.award_status",
            "grant_award",
            int(award["id"]),
            {"code": award["code"], "status": status},
        )
    return _award_view(conn, int(award["id"]))


def _require_live_award(award: dict[str, Any], what: str) -> None:
    if award["status"] not in ("active", "suspended", "completed"):
        raise StateError(
            f"{award['code']} is {award['status']}; {what} needs a live award",
            code="award_not_live",
        )


# ----------------------------------------------------------------- conditions


def _condition_view(conn: sqlite3.Connection, condition_id: int) -> dict[str, Any]:
    row = conn.execute(
        "SELECT c.*, w.code AS award_code FROM grant_conditions c"
        " JOIN grant_awards w ON w.id = c.award_id WHERE c.id = ?",
        (condition_id,),
    ).fetchone()
    view = row_dict(row)
    if view is None:
        raise NotFoundError(f"condition #{condition_id} does not exist", code="condition_not_found")
    return view


def add_condition(
    conn: sqlite3.Connection,
    actor: str,
    award_code: str,
    *,
    title: str,
    kind: str,
    due_on: str,
    notes: str = "",
) -> dict[str, Any]:
    """Attach a condition to an offered or live award."""
    award = get_award(conn, award_code)
    if award["status"] in ("closed", "terminated", "declined"):
        raise StateError(f"{award['code']} is {award['status']}", code="award_not_live")
    kind = _choice(kind, CONDITION_KINDS, "kind")
    due = parse_date(due_on, "due_on")
    with mutate(conn):
        cursor = conn.execute(
            "INSERT INTO grant_conditions (award_id, title, kind, due_on, notes)"
            " VALUES (?, ?, ?, ?, ?)",
            (
                award["id"],
                clean_text(title, "title", max_length=200),
                kind,
                due.isoformat(),
                clean_text(notes, "notes", max_length=1000, allow_empty=True),
            ),
        )
        condition_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "grant.condition_add",
            "grant_condition",
            condition_id,
            {"award": award["code"], "kind": kind},
        )
    return _condition_view(conn, condition_id)


def decide_condition(
    conn: sqlite3.Connection,
    actor: str,
    condition_id: int,
    *,
    outcome: str,
    on: str,
    evidence: str = "",
) -> dict[str, Any]:
    """Mark a condition met, waived or breached.

    Meeting a condition needs evidence; a breach suspends a live
    award in the same transaction.
    """
    condition = _condition_view(conn, condition_id)
    outcome = _choice(outcome, ("met", "waived", "breached"), "outcome")
    if condition["status"] != "pending":
        raise StateError(
            f"condition #{condition_id} is already {condition['status']}",
            code="bad_transition",
        )
    day = parse_date(on, "on")
    if outcome == "met" and not evidence.strip():
        raise ValidationError("meeting a condition needs evidence", code="evidence_required")
    award = _award_view(conn, int(condition["award_id"]))
    with mutate(conn):
        conn.execute(
            "UPDATE grant_conditions SET status = ?, decided_on = ?, decided_by = ?,"
            " evidence = ? WHERE id = ?",
            (
                outcome,
                day.isoformat(),
                actor,
                clean_text(evidence, "evidence", max_length=1000, allow_empty=True),
                condition_id,
            ),
        )
        if outcome == "breached" and award["status"] == "active":
            conn.execute(
                "UPDATE grant_awards SET status = 'suspended', status_on = ?,"
                " status_note = ? WHERE id = ?",
                (day.isoformat(), f"condition breached: {condition['title']}", award["id"]),
            )
        audit.record(
            conn,
            actor,
            "grant.condition_decide",
            "grant_condition",
            condition_id,
            {"award": award["code"], "outcome": outcome},
        )
    return _condition_view(conn, condition_id)


def list_conditions(
    conn: sqlite3.Connection,
    award_code: str,
    *,
    status: str | None = None,
) -> list[dict[str, Any]]:
    """List an award's conditions, optionally by status."""
    award = get_award(conn, award_code)
    clauses = ["award_id = ?"]
    params: list[Any] = [award["id"]]
    if status is not None:
        clauses.append("status = ?")
        params.append(_choice(status, CONDITION_STATUSES, "status"))
    return _list(
        conn, "grant_conditions", clauses, params, "due_on, id", lambda i: _condition_view(conn, i)
    )


# ----------------------------------------------------------------- milestones


def _milestone_view(conn: sqlite3.Connection, milestone_id: int) -> dict[str, Any]:
    row = conn.execute(
        "SELECT m.*, w.code AS award_code FROM grant_milestones m"
        " JOIN grant_awards w ON w.id = m.award_id WHERE m.id = ?",
        (milestone_id,),
    ).fetchone()
    view = row_dict(row)
    if view is None:
        raise NotFoundError(f"milestone #{milestone_id} does not exist", code="milestone_not_found")
    return view


def add_milestone(
    conn: sqlite3.Connection,
    actor: str,
    award_code: str,
    *,
    code: str,
    title: str,
    due_on: str,
    notes: str = "",
) -> dict[str, Any]:
    """Add a delivery milestone to an award (codes unique per award)."""
    award = get_award(conn, award_code)
    if award["status"] in ("closed", "terminated", "declined"):
        raise StateError(f"{award['code']} is {award['status']}", code="award_not_live")
    milestone_code = clean_code(code, "milestone code")
    due = parse_date(due_on, "due_on")
    with mutate(conn):
        if conn.execute(
            "SELECT id FROM grant_milestones WHERE award_id = ? AND code = ?",
            (award["id"], milestone_code),
        ).fetchone():
            raise ConflictError(
                f"milestone {milestone_code} already exists on {award['code']}",
                code="milestone_exists",
            )
        cursor = conn.execute(
            "INSERT INTO grant_milestones (award_id, code, title, due_on, notes)"
            " VALUES (?, ?, ?, ?, ?)",
            (
                award["id"],
                milestone_code,
                clean_text(title, "title", max_length=200),
                due.isoformat(),
                clean_text(notes, "notes", max_length=1000, allow_empty=True),
            ),
        )
        milestone_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "grant.milestone_add",
            "grant_milestone",
            milestone_id,
            {"award": award["code"], "code": milestone_code},
        )
    return _milestone_view(conn, milestone_id)


def decide_milestone(
    conn: sqlite3.Connection,
    actor: str,
    milestone_id: int,
    *,
    outcome: str,
    on: str,
    evidence: str = "",
) -> dict[str, Any]:
    """Mark a milestone achieved, missed or waived (evidence to achieve)."""
    milestone = _milestone_view(conn, milestone_id)
    outcome = _choice(outcome, ("achieved", "missed", "waived"), "outcome")
    if milestone["status"] != "pending":
        raise StateError(
            f"milestone {milestone['code']} is already {milestone['status']}",
            code="bad_transition",
        )
    day = parse_date(on, "on")
    if outcome == "achieved" and not evidence.strip():
        raise ValidationError("achieving a milestone needs evidence", code="evidence_required")
    with mutate(conn):
        conn.execute(
            "UPDATE grant_milestones SET status = ?, decided_on = ?, decided_by = ?,"
            " evidence = ? WHERE id = ?",
            (
                outcome,
                day.isoformat(),
                actor,
                clean_text(evidence, "evidence", max_length=1000, allow_empty=True),
                milestone_id,
            ),
        )
        audit.record(
            conn,
            actor,
            "grant.milestone_decide",
            "grant_milestone",
            milestone_id,
            {"award": milestone["award_code"], "outcome": outcome},
        )
    return _milestone_view(conn, milestone_id)


def list_milestones(
    conn: sqlite3.Connection,
    award_code: str,
    *,
    status: str | None = None,
) -> list[dict[str, Any]]:
    """List an award's milestones, optionally by status."""
    award = get_award(conn, award_code)
    clauses = ["award_id = ?"]
    params: list[Any] = [award["id"]]
    if status is not None:
        clauses.append("status = ?")
        params.append(_choice(status, MILESTONE_STATUSES, "status"))
    return _list(
        conn, "grant_milestones", clauses, params, "due_on, id", lambda i: _milestone_view(conn, i)
    )


# ------------------------------------------------------------------- tranches


def _tranche_view(conn: sqlite3.Connection, tranche_id: int) -> dict[str, Any]:
    row = conn.execute(
        "SELECT t.*, w.code AS award_code, m.code AS milestone_code,"
        " m.status AS milestone_status"
        " FROM grant_tranches t JOIN grant_awards w ON w.id = t.award_id"
        " LEFT JOIN grant_milestones m ON m.id = t.milestone_id WHERE t.id = ?",
        (tranche_id,),
    ).fetchone()
    view = row_dict(row)
    if view is None:
        raise NotFoundError(f"tranche #{tranche_id} does not exist", code="tranche_not_found")
    return view


def schedule_tranches(
    conn: sqlite3.Connection,
    actor: str,
    award_code: str,
    *,
    shares_bp: tuple[int, ...] | None = None,
    amounts_cents: tuple[int, ...] | None = None,
    labels: tuple[str, ...] = (),
    milestone_codes: tuple[str | None, ...] = (),
) -> list[dict[str, Any]]:
    """Split an award into drawdown tranches, exactly once.

    Either percentage shares summing to 10000 basis points (allocated
    by largest remainder) or explicit amounts summing to the award.
    Each tranche may hang on a milestone of the same award.
    """
    award = get_award(conn, award_code)
    if award["status"] not in ("offered", "active"):
        raise StateError(
            f"{award['code']} is {award['status']}; tranches are scheduled on an"
            " offered or active award",
            code="bad_transition",
        )
    if int(award["tranche_count"]):
        raise ConflictError(
            f"{award['code']} already has a tranche schedule", code="tranches_scheduled"
        )
    if (shares_bp is None) == (amounts_cents is None):
        raise ValidationError(
            "give shares_bp or amounts_cents, not both and not neither", code="bad_schedule"
        )
    if shares_bp is not None:
        if not 1 <= len(shares_bp) <= 24:
            raise ValidationError("a schedule holds 1 to 24 tranches", code="bad_schedule")
        for share in shares_bp:
            bounded_int(share, "share_bp", minimum=1, maximum=10_000)
        if sum(shares_bp) != 10_000:
            raise ValidationError(
                f"shares must sum to 10000 basis points, not {sum(shares_bp)}",
                code="bad_schedule",
            )
        amounts = allocate_bp(int(award["awarded_cents"]), shares_bp)
        shares: tuple[int | None, ...] = shares_bp
    else:
        amounts_cents = require_not_none(amounts_cents, "amounts_cents")
        if not 1 <= len(amounts_cents) <= 24:
            raise ValidationError("a schedule holds 1 to 24 tranches", code="bad_schedule")
        amounts = [
            bounded_cents(a, "amount_cents", minimum=1, maximum=MAX_MONEY_CENTS)
            for a in amounts_cents
        ]
        if sum(amounts) != int(award["awarded_cents"]):
            raise ValidationError(
                "tranche amounts must sum exactly to the award", code="bad_schedule"
            )
        shares = tuple(None for _ in amounts)
    if labels and len(labels) != len(amounts):
        raise ValidationError("labels must match the tranche count", code="bad_schedule")
    if milestone_codes and len(milestone_codes) != len(amounts):
        raise ValidationError("milestone_codes must match the tranche count", code="bad_schedule")
    milestone_ids: list[int | None] = []
    for code in milestone_codes:
        if code is None:
            milestone_ids.append(None)
            continue
        row = conn.execute(
            "SELECT id FROM grant_milestones WHERE award_id = ? AND code = ?",
            (award["id"], clean_code(code, "milestone code")),
        ).fetchone()
        if row is None:
            raise NotFoundError(
                f"milestone {code} does not exist on {award['code']}",
                code="milestone_not_found",
            )
        milestone_ids.append(int(row["id"]))
    while len(milestone_ids) < len(amounts):
        milestone_ids.append(None)
    ids: list[int] = []
    with mutate(conn):
        for index, amount in enumerate(amounts):
            label = labels[index] if labels else f"Tranche {index + 1}"
            cursor = conn.execute(
                "INSERT INTO grant_tranches (award_id, sequence, label, amount_cents,"
                " share_bp, milestone_id) VALUES (?, ?, ?, ?, ?, ?)",
                (
                    award["id"],
                    index + 1,
                    clean_text(label, "label", max_length=120),
                    amount,
                    shares[index],
                    milestone_ids[index],
                ),
            )
            ids.append(int(cursor.lastrowid or 0))
        audit.record(
            conn,
            actor,
            "grant.tranches_schedule",
            "grant_award",
            int(award["id"]),
            {"code": award["code"], "tranches": len(amounts), "amounts_cents": amounts},
        )
    return [_tranche_view(conn, tranche_id) for tranche_id in ids]


def list_tranches(
    conn: sqlite3.Connection,
    award_code: str,
    *,
    status: str | None = None,
) -> list[dict[str, Any]]:
    """List an award's tranches in sequence order."""
    award = get_award(conn, award_code)
    clauses = ["award_id = ?"]
    params: list[Any] = [award["id"]]
    if status is not None:
        clauses.append("status = ?")
        params.append(_choice(status, TRANCHE_STATUSES, "status"))
    return _list(
        conn, "grant_tranches", clauses, params, "sequence", lambda i: _tranche_view(conn, i)
    )


def _overdue_reports(conn: sqlite3.Connection, award_id: int, on: date) -> int:
    row = conn.execute(
        "SELECT COUNT(*) AS n FROM grant_reports WHERE award_id = ?"
        " AND status IN ('pending', 'returned') AND due_on < ?",
        (award_id, on.isoformat()),
    ).fetchone()
    return int(row["n"])


def drawdown_reasons(
    conn: sqlite3.Connection, award: dict[str, Any], tranche: dict[str, Any], on: date
) -> list[str]:
    """Every reason a tranche may not be claimed on ``on``."""
    reasons: list[str] = []
    if award["status"] != "active":
        reasons.append(f"award is {award['status']}, not active")
    if tranche["status"] != "scheduled":
        reasons.append(f"tranche is {tranche['status']}, not scheduled")
    earlier = conn.execute(
        "SELECT COUNT(*) AS n FROM grant_tranches WHERE award_id = ? AND sequence < ?"
        " AND status IN ('scheduled', 'claimed', 'withheld')",
        (award["id"], tranche["sequence"]),
    ).fetchone()["n"]
    if int(earlier):
        reasons.append("an earlier tranche is still unpaid")
    if tranche["milestone_id"] is not None and tranche["milestone_status"] not in (
        "achieved",
        "waived",
    ):
        reasons.append(f"milestone {tranche['milestone_code']} is not achieved")
    if int(award["precedent_conditions_pending"]):
        reasons.append("precedent conditions are still pending")
    if int(award["conditions_breached"]):
        reasons.append("a condition stands breached")
    overdue = _overdue_reports(conn, int(award["id"]), on)
    if overdue:
        reasons.append(f"{overdue} reporting obligation(s) are overdue")
    cumulative = int(award["paid_cents"]) + int(tranche["amount_cents"])
    if int(award["verified_spend_cents"]) < cumulative:
        reasons.append("verified evidenced spend does not cover the drawdown")
    # Match must keep pace: the same proportion of the match
    # requirement as this drawdown reaches of the award, rounded up.
    required_now = -(
        -int(award["match_required_cents"]) * cumulative // int(award["awarded_cents"])
    )
    if int(award["counted_match_cents"]) < required_now:
        reasons.append("verified match does not keep pace with the drawdown")
    if on.isoformat() > award["ends_on"]:
        reasons.append("the award period has ended")
    return reasons


def claim_tranche(
    conn: sqlite3.Connection, actor: str, tranche_id: int, *, on: str
) -> dict[str, Any]:
    """Claim a tranche, gated on milestone, conditions, reports,
    evidenced spend and match keeping pace."""
    tranche = _tranche_view(conn, tranche_id)
    award = _award_view(conn, int(tranche["award_id"]))
    day = parse_date(on, "on")
    reasons = drawdown_reasons(conn, award, tranche, day)
    if reasons:
        raise StateError(
            f"tranche {tranche['sequence']} cannot be claimed: {'; '.join(reasons)}",
            code="drawdown_blocked",
        )
    with mutate(conn):
        conn.execute(
            "UPDATE grant_tranches SET status = 'claimed', claimed_on = ?, claimed_by = ?"
            " WHERE id = ?",
            (day.isoformat(), actor, tranche_id),
        )
        audit.record(
            conn,
            actor,
            "grant.tranche_claim",
            "grant_tranche",
            tranche_id,
            {
                "award": award["code"],
                "sequence": tranche["sequence"],
                "amount_cents": tranche["amount_cents"],
            },
        )
    return _tranche_view(conn, tranche_id)


def pay_tranche(
    conn: sqlite3.Connection,
    actor: str,
    tranche_id: int,
    *,
    on: str,
    reference: str = "",
) -> dict[str, Any]:
    """Pay a claimed tranche (the funder's money landing)."""
    tranche = _tranche_view(conn, tranche_id)
    if tranche["status"] != "claimed":
        raise StateError(
            f"tranche {tranche['sequence']} is {tranche['status']}; only claimed"
            " tranches can be paid",
            code="bad_transition",
        )
    award = _award_view(conn, int(tranche["award_id"]))
    if award["status"] == "suspended":
        raise StateError(f"{award['code']} is suspended", code="award_suspended")
    day = _transition_day(tranche["claimed_on"], on)
    with mutate(conn):
        conn.execute(
            "UPDATE grant_tranches SET status = 'paid', paid_on = ?, payment_reference = ?"
            " WHERE id = ?",
            (
                day.isoformat(),
                clean_text(reference, "reference", max_length=80, allow_empty=True),
                tranche_id,
            ),
        )
        audit.record(
            conn,
            actor,
            "grant.tranche_pay",
            "grant_tranche",
            tranche_id,
            {"award": award["code"], "sequence": tranche["sequence"]},
        )
    return _tranche_view(conn, tranche_id)


def set_tranche_status(
    conn: sqlite3.Connection,
    actor: str,
    tranche_id: int,
    status: str,
    *,
    on: str,
    note: str = "",
) -> dict[str, Any]:
    """Withhold a scheduled tranche, release it, or cancel it."""
    tranche = _tranche_view(conn, tranche_id)
    status = _choice(status, ("withheld", "scheduled", "cancelled"), "status")
    allowed = {
        "scheduled": ("withheld", "cancelled"),
        "withheld": ("scheduled", "cancelled"),
    }
    if status not in allowed.get(str(tranche["status"]), ()):
        raise StateError(
            f"tranche {tranche['sequence']} is {tranche['status']} and cannot" f" become {status}",
            code="bad_transition",
        )
    if status in ("withheld", "cancelled") and not note.strip():
        raise ValidationError(f"{status} needs a note", code="note_required")
    day = parse_date(on, "on")
    with mutate(conn):
        conn.execute(
            "UPDATE grant_tranches SET status = ?, status_on = ?, status_note = ?" " WHERE id = ?",
            (
                status,
                day.isoformat(),
                clean_text(note, "note", max_length=500, allow_empty=True),
                tranche_id,
            ),
        )
        audit.record(
            conn,
            actor,
            "grant.tranche_status",
            "grant_tranche",
            tranche_id,
            {"award": tranche["award_code"], "status": status},
        )
    return _tranche_view(conn, tranche_id)


# --------------------------------------------------------- spend and match


def _spend_view(conn: sqlite3.Connection, spend_id: int) -> dict[str, Any]:
    row = conn.execute(
        "SELECT s.*, w.code AS award_code FROM grant_spend s"
        " JOIN grant_awards w ON w.id = s.award_id WHERE s.id = ?",
        (spend_id,),
    ).fetchone()
    view = row_dict(row)
    if view is None:
        raise NotFoundError(f"spend #{spend_id} does not exist", code="spend_not_found")
    return view


def record_spend(
    conn: sqlite3.Connection,
    actor: str,
    award_code: str,
    *,
    code: str,
    spent_on: str,
    amount_cents: int,
    category: str,
    description: str = "",
    evidence_reference: str = "",
) -> dict[str, Any]:
    """Record evidenced spend against an award, inside its period."""
    award = get_award(conn, award_code)
    _require_live_award(award, "spend")
    spend_code = clean_code(code, "spend code")
    category = _choice(category, SPEND_CATEGORIES, "category")
    spent = parse_date(spent_on, "spent_on")
    if not award["starts_on"] <= spent.isoformat() <= award["ends_on"]:
        raise ValidationError(
            "spent_on falls outside the award period", code="outside_award_period"
        )
    amount = bounded_cents(amount_cents, "amount_cents", minimum=1, maximum=MAX_MONEY_CENTS)
    if amount > 2_500_000 and not evidence_reference.strip():
        raise ValidationError(
            "spend above $25,000 needs an evidence reference", code="evidence_required"
        )
    with mutate(conn):
        _check_unique(conn, "grant_spend", spend_code, "spend")
        cursor = conn.execute(
            "INSERT INTO grant_spend (code, award_id, spent_on, amount_cents, category,"
            " description, evidence_reference, submitted_by)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                spend_code,
                award["id"],
                spent.isoformat(),
                amount,
                category,
                clean_text(description, "description", max_length=500, allow_empty=True),
                clean_text(
                    evidence_reference, "evidence_reference", max_length=120, allow_empty=True
                ),
                actor,
            ),
        )
        spend_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "grant.spend_record",
            "grant_spend",
            spend_id,
            {"award": award["code"], "code": spend_code, "amount_cents": amount},
        )
    return _spend_view(conn, spend_id)


def decide_spend(
    conn: sqlite3.Connection,
    actor: str,
    code: str,
    *,
    outcome: str,
    on: str,
    note: str = "",
) -> dict[str, Any]:
    """Verify or reject spend; never by its own submitter."""
    row = _by_code(conn, "grant_spend", code, "spend", "spend code")
    spend = _spend_view(conn, int(row["id"]))
    outcome = _choice(outcome, ("verified", "rejected"), "outcome")
    if spend["status"] != "submitted":
        raise StateError(f"{spend['code']} is already {spend['status']}", code="bad_transition")
    if actor == spend["submitted_by"]:
        raise StateError("spend cannot be verified by its submitter", code="same_actor")
    day = _transition_day(spend["spent_on"], on)
    if outcome == "rejected" and not note.strip():
        raise ValidationError("rejecting spend needs a note", code="note_required")
    with mutate(conn):
        conn.execute(
            "UPDATE grant_spend SET status = ?, decided_on = ?, decided_by = ?,"
            " decision_note = ? WHERE id = ?",
            (
                outcome,
                day.isoformat(),
                actor,
                clean_text(note, "note", max_length=500, allow_empty=True),
                spend["id"],
            ),
        )
        audit.record(
            conn,
            actor,
            "grant.spend_decide",
            "grant_spend",
            int(spend["id"]),
            {"award": spend["award_code"], "outcome": outcome},
        )
    return _spend_view(conn, int(spend["id"]))


def list_spend(
    conn: sqlite3.Connection,
    award_code: str,
    *,
    status: str | None = None,
    category: str | None = None,
) -> list[dict[str, Any]]:
    """List an award's evidenced spend."""
    award = get_award(conn, award_code)
    clauses = ["award_id = ?"]
    params: list[Any] = [award["id"]]
    if status is not None:
        clauses.append("status = ?")
        params.append(_choice(status, EVIDENCE_STATUSES, "status"))
    if category is not None:
        clauses.append("category = ?")
        params.append(_choice(category, SPEND_CATEGORIES, "category"))
    return _list(
        conn, "grant_spend", clauses, params, "spent_on, id", lambda i: _spend_view(conn, i)
    )


def _match_view(conn: sqlite3.Connection, match_id: int) -> dict[str, Any]:
    row = conn.execute(
        "SELECT m.*, w.code AS award_code FROM grant_match_contributions m"
        " JOIN grant_awards w ON w.id = m.award_id WHERE m.id = ?",
        (match_id,),
    ).fetchone()
    view = row_dict(row)
    if view is None:
        raise NotFoundError(f"match #{match_id} does not exist", code="match_not_found")
    return view


def record_match(
    conn: sqlite3.Connection,
    actor: str,
    award_code: str,
    *,
    code: str,
    source: str,
    kind: str,
    amount_cents: int,
    pledged_on: str,
    notes: str = "",
) -> dict[str, Any]:
    """Pledge a match contribution (cash or in-kind) to an award."""
    award = get_award(conn, award_code)
    _require_live_award(award, "match")
    match_code = clean_code(code, "match code")
    kind = _choice(kind, MATCH_KINDS, "kind")
    amount = bounded_cents(amount_cents, "amount_cents", minimum=1, maximum=MAX_MONEY_CENTS)
    pledged = parse_date(pledged_on, "pledged_on")
    with mutate(conn):
        _check_unique(conn, "grant_match_contributions", match_code, "match")
        cursor = conn.execute(
            "INSERT INTO grant_match_contributions (code, award_id, source, kind,"
            " amount_cents, pledged_on, submitted_by, notes)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                match_code,
                award["id"],
                clean_text(source, "source", max_length=160),
                kind,
                amount,
                pledged.isoformat(),
                actor,
                clean_text(notes, "notes", max_length=1000, allow_empty=True),
            ),
        )
        match_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "grant.match_record",
            "grant_match",
            match_id,
            {"award": award["code"], "code": match_code, "kind": kind, "amount_cents": amount},
        )
    return _match_view(conn, match_id)


def advance_match(
    conn: sqlite3.Connection,
    actor: str,
    code: str,
    *,
    outcome: str,
    on: str,
    note: str = "",
) -> dict[str, Any]:
    """Receive, verify or reject a match contribution.

    Pledged -> received -> verified; verification is never by the
    submitter, and rejection needs a note.
    """
    row = _by_code(conn, "grant_match_contributions", code, "match", "match code")
    match = _match_view(conn, int(row["id"]))
    outcome = _choice(outcome, ("received", "verified", "rejected"), "outcome")
    allowed = {
        "pledged": ("received", "rejected"),
        "received": ("verified", "rejected"),
    }
    if outcome not in allowed.get(str(match["status"]), ()):
        raise StateError(
            f"{match['code']} is {match['status']} and cannot become {outcome}",
            code="bad_transition",
        )
    if outcome == "verified" and actor == match["submitted_by"]:
        raise StateError("match cannot be verified by its submitter", code="same_actor")
    if outcome == "rejected" and not note.strip():
        raise ValidationError("rejecting match needs a note", code="note_required")
    day = _transition_day(match["pledged_on"], on)
    column = records.require_identifier(
        {"received": "received_on", "verified": "verified_on", "rejected": "decided_on"}[outcome],
        frozenset({"decided_on", "received_on", "verified_on"}),
        "column",
    )
    with mutate(conn):
        conn.execute(
            f"UPDATE grant_match_contributions SET status = ?, {column} = ?,"
            " decided_by = ?, decision_note = ? WHERE id = ?",
            (
                outcome,
                day.isoformat(),
                actor,
                clean_text(note, "note", max_length=500, allow_empty=True),
                match["id"],
            ),
        )
        audit.record(
            conn,
            actor,
            "grant.match_advance",
            "grant_match",
            int(match["id"]),
            {"award": match["award_code"], "outcome": outcome},
        )
    return _match_view(conn, int(match["id"]))


def list_match(
    conn: sqlite3.Connection,
    award_code: str,
    *,
    status: str | None = None,
    kind: str | None = None,
) -> list[dict[str, Any]]:
    """List an award's match contributions."""
    award = get_award(conn, award_code)
    clauses = ["award_id = ?"]
    params: list[Any] = [award["id"]]
    if status is not None:
        clauses.append("status = ?")
        params.append(_choice(status, MATCH_STATUSES, "status"))
    if kind is not None:
        clauses.append("kind = ?")
        params.append(_choice(kind, MATCH_KINDS, "kind"))
    return _list(
        conn,
        "grant_match_contributions",
        clauses,
        params,
        "pledged_on, id",
        lambda i: _match_view(conn, i),
    )


# -------------------------------------------------------------------- reports


def _report_view(conn: sqlite3.Connection, report_id: int) -> dict[str, Any]:
    row = conn.execute(
        "SELECT r.*, w.code AS award_code FROM grant_reports r"
        " JOIN grant_awards w ON w.id = r.award_id WHERE r.id = ?",
        (report_id,),
    ).fetchone()
    view = row_dict(row)
    if view is None:
        raise NotFoundError(f"report #{report_id} does not exist", code="report_not_found")
    return view


def schedule_report(
    conn: sqlite3.Connection,
    actor: str,
    award_code: str,
    *,
    code: str,
    kind: str,
    due_on: str,
    period_starts_on: str | None = None,
    period_ends_on: str | None = None,
    notes: str = "",
) -> dict[str, Any]:
    """Schedule a reporting obligation on an award."""
    award = get_award(conn, award_code)
    if award["status"] in ("closed", "terminated", "declined"):
        raise StateError(f"{award['code']} is {award['status']}", code="award_not_live")
    report_code = clean_code(code, "report code")
    kind = _choice(kind, REPORT_KINDS, "kind")
    due = parse_date(due_on, "due_on")
    starts = parse_date(period_starts_on, "period_starts_on") if period_starts_on else None
    ends = parse_date(period_ends_on, "period_ends_on") if period_ends_on else None
    if starts and ends and ends < starts:
        raise ValidationError("period_ends_on cannot precede period_starts_on", code="bad_range")
    if ends and due < ends:
        raise ValidationError("due_on cannot precede the period end", code="bad_range")
    with mutate(conn):
        _check_unique(conn, "grant_reports", report_code, "report")
        cursor = conn.execute(
            "INSERT INTO grant_reports (code, award_id, kind, due_on, period_starts_on,"
            " period_ends_on, notes) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                report_code,
                award["id"],
                kind,
                due.isoformat(),
                starts.isoformat() if starts else None,
                ends.isoformat() if ends else None,
                clean_text(notes, "notes", max_length=1000, allow_empty=True),
            ),
        )
        report_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "grant.report_schedule",
            "grant_report",
            report_id,
            {"award": award["code"], "code": report_code, "kind": kind},
        )
    return _report_view(conn, report_id)


def submit_report(conn: sqlite3.Connection, actor: str, code: str, *, on: str) -> dict[str, Any]:
    """Submit a pending or returned report (late is recorded, not barred)."""
    row = _by_code(conn, "grant_reports", code, "report", "report code")
    report = _report_view(conn, int(row["id"]))
    if report["status"] not in ("pending", "returned"):
        raise StateError(
            f"{report['code']} is {report['status']} and cannot be submitted",
            code="bad_transition",
        )
    day = parse_date(on, "on")
    late_days = max((day - parse_date(str(report["due_on"]), "due_on")).days, 0)
    with mutate(conn):
        conn.execute(
            "UPDATE grant_reports SET status = 'submitted', submitted_on = ?,"
            " submitted_by = ?, late_days = ?, decided_on = NULL,"
            " decided_by = '', decision_note = '' WHERE id = ?",
            (day.isoformat(), actor, late_days, report["id"]),
        )
        audit.record(
            conn,
            actor,
            "grant.report_submit",
            "grant_report",
            int(report["id"]),
            {"award": report["award_code"], "late_days": late_days},
        )
    view = _report_view(conn, int(report["id"]))
    view["late_days"] = late_days
    return view


def decide_report(
    conn: sqlite3.Connection,
    actor: str,
    code: str,
    *,
    outcome: str,
    on: str,
    note: str = "",
) -> dict[str, Any]:
    """Accept or return a submitted report, never by its submitter."""
    row = _by_code(conn, "grant_reports", code, "report", "report code")
    report = _report_view(conn, int(row["id"]))
    outcome = _choice(outcome, ("accepted", "returned"), "outcome")
    if report["status"] != "submitted":
        raise StateError(
            f"{report['code']} is {report['status']}; only submitted reports are decided",
            code="bad_transition",
        )
    if actor == report["submitted_by"]:
        raise StateError("a report cannot be decided by its submitter", code="same_actor")
    if outcome == "returned" and not note.strip():
        raise ValidationError("returning a report needs a note", code="note_required")
    day = _transition_day(report["submitted_on"], on)
    with mutate(conn):
        conn.execute(
            "UPDATE grant_reports SET status = ?, decided_on = ?, decided_by = ?,"
            " decision_note = ? WHERE id = ?",
            (
                outcome,
                day.isoformat(),
                actor,
                clean_text(note, "note", max_length=500, allow_empty=True),
                report["id"],
            ),
        )
        audit.record(
            conn,
            actor,
            "grant.report_decide",
            "grant_report",
            int(report["id"]),
            {"award": report["award_code"], "outcome": outcome},
        )
    return _report_view(conn, int(report["id"]))


def list_reports(
    conn: sqlite3.Connection,
    award_code: str | None = None,
    *,
    status: str | None = None,
    kind: str | None = None,
    overdue_on: str | None = None,
) -> list[dict[str, Any]]:
    """List reporting obligations, optionally only those overdue on a date."""
    clauses: list[str] = []
    params: list[Any] = []
    if award_code is not None:
        clauses.append("award_id = ?")
        params.append(get_award(conn, award_code)["id"])
    if status is not None:
        clauses.append("status = ?")
        params.append(_choice(status, REPORT_STATUSES, "status"))
    if kind is not None:
        clauses.append("kind = ?")
        params.append(_choice(kind, REPORT_KINDS, "kind"))
    if overdue_on is not None:
        clauses.append("status IN ('pending', 'returned') AND due_on < ?")
        params.append(parse_date(overdue_on, "overdue_on").isoformat())
    return _list(
        conn, "grant_reports", clauses, params, "due_on, id", lambda i: _report_view(conn, i)
    )


# ----------------------------------------------------------------- variations


def _variation_view(conn: sqlite3.Connection, variation_id: int) -> dict[str, Any]:
    row = conn.execute(
        "SELECT v.*, w.code AS award_code FROM grant_variations v"
        " JOIN grant_awards w ON w.id = v.award_id WHERE v.id = ?",
        (variation_id,),
    ).fetchone()
    view = row_dict(row)
    if view is None:
        raise NotFoundError(f"variation #{variation_id} does not exist", code="variation_not_found")
    return view


def request_variation(
    conn: sqlite3.Connection,
    actor: str,
    award_code: str,
    *,
    kind: str,
    on: str,
    reason: str,
    new_amount_cents: int | None = None,
    new_ends_on: str | None = None,
    new_match_bp: int | None = None,
    scope_note: str = "",
) -> dict[str, Any]:
    """Request a variation; only one may be pending per award."""
    award = get_award(conn, award_code)
    _require_live_award(award, "a variation")
    kind = _choice(kind, VARIATION_KINDS, "kind")
    day = parse_date(on, "on")
    amount: int | None = None
    ends: date | None = None
    match_bp: int | None = None
    if kind == "amount":
        if new_amount_cents is None:
            raise ValidationError(
                "an amount variation needs new_amount_cents", code="bad_variation"
            )
        amount = bounded_cents(
            new_amount_cents, "new_amount_cents", minimum=1, maximum=MAX_MONEY_CENTS
        )
        if amount == int(award["awarded_cents"]):
            raise ValidationError("the amount is unchanged", code="bad_variation")
    elif kind == "dates":
        if new_ends_on is None:
            raise ValidationError("a dates variation needs new_ends_on", code="bad_variation")
        ends = parse_date(new_ends_on, "new_ends_on")
        if ends.isoformat() <= award["ends_on"]:
            raise ValidationError("new_ends_on must extend the award period", code="bad_variation")
    elif kind == "match_rate":
        if new_match_bp is None:
            raise ValidationError("a match variation needs new_match_bp", code="bad_variation")
        match_bp = bounded_int(new_match_bp, "new_match_bp", minimum=0, maximum=MAX_MATCH_BP)
        if match_bp == int(award["match_bp"]):
            raise ValidationError("the match rate is unchanged", code="bad_variation")
    else:
        if not scope_note.strip():
            raise ValidationError("a scope variation needs a scope note", code="bad_variation")
    pending = conn.execute(
        "SELECT COUNT(*) AS n FROM grant_variations WHERE award_id = ?" " AND status = 'requested'",
        (award["id"],),
    ).fetchone()["n"]
    if int(pending):
        raise ConflictError(
            f"{award['code']} already has a variation awaiting decision",
            code="variation_pending",
        )
    with mutate(conn):
        cursor = conn.execute(
            "INSERT INTO grant_variations (award_id, kind, requested_on, requested_by,"
            " reason, old_amount_cents, new_amount_cents, old_ends_on, new_ends_on,"
            " old_match_bp, new_match_bp, scope_note)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                award["id"],
                kind,
                day.isoformat(),
                actor,
                clean_text(reason, "reason", max_length=1000),
                int(award["awarded_cents"]),
                amount,
                award["ends_on"],
                ends.isoformat() if ends else None,
                int(award["match_bp"]),
                match_bp,
                clean_text(scope_note, "scope_note", max_length=2000, allow_empty=True),
            ),
        )
        variation_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "grant.variation_request",
            "grant_variation",
            variation_id,
            {"award": award["code"], "kind": kind},
        )
    return _variation_view(conn, variation_id)


def decide_variation(
    conn: sqlite3.Connection,
    actor: str,
    variation_id: int,
    *,
    outcome: str,
    on: str,
    note: str = "",
) -> dict[str, Any]:
    """Approve or reject a variation, applying it atomically.

    An amount change rescales the unclaimed tranches so the schedule
    still sums to the award (the last unclaimed tranche absorbs the
    difference, and may not fall to zero or below); the match
    requirement is recomputed from the new amount or rate.
    """
    variation = _variation_view(conn, variation_id)
    outcome = _choice(outcome, ("approved", "rejected"), "outcome")
    if variation["status"] != "requested":
        raise StateError(
            f"variation #{variation_id} is already {variation['status']}",
            code="bad_transition",
        )
    if actor == variation["requested_by"]:
        raise StateError("a variation cannot be decided by its requester", code="same_actor")
    if outcome == "rejected" and not note.strip():
        raise ValidationError("rejecting a variation needs a note", code="note_required")
    day = _transition_day(variation["requested_on"], on)
    award = _award_view(conn, int(variation["award_id"]))
    with mutate(conn):
        if outcome == "approved":
            if variation["kind"] == "amount":
                new_amount = int(variation["new_amount_cents"])
                committed = int(award["paid_cents"]) + int(award["claimed_cents"])
                if new_amount < committed:
                    raise StateError(
                        "the new amount is below money already claimed or paid",
                        code="variation_below_committed",
                    )
                unclaimed = conn.execute(
                    "SELECT id, amount_cents FROM grant_tranches WHERE award_id = ?"
                    " AND status IN ('scheduled', 'withheld') ORDER BY sequence",
                    (award["id"],),
                ).fetchall()
                delta = new_amount - int(award["awarded_cents"])
                if delta and not unclaimed:
                    raise StateError(
                        "no unclaimed tranche can absorb the change",
                        code="variation_no_tranche",
                    )
                if delta:
                    last = unclaimed[-1]
                    adjusted = int(last["amount_cents"]) + delta
                    if adjusted < 1:
                        raise StateError(
                            "the last unclaimed tranche would fall to zero or below",
                            code="variation_no_tranche",
                        )
                    conn.execute(
                        "UPDATE grant_tranches SET amount_cents = ?, share_bp = NULL"
                        " WHERE id = ?",
                        (adjusted, last["id"]),
                    )
                conn.execute(
                    "UPDATE grant_awards SET awarded_cents = ?, match_required_cents = ?"
                    " WHERE id = ?",
                    (
                        new_amount,
                        required_match_for_grant(new_amount, int(award["match_bp"])),
                        award["id"],
                    ),
                )
            elif variation["kind"] == "dates":
                conn.execute(
                    "UPDATE grant_awards SET ends_on = ? WHERE id = ?",
                    (variation["new_ends_on"], award["id"]),
                )
            elif variation["kind"] == "match_rate":
                new_bp = int(variation["new_match_bp"])
                conn.execute(
                    "UPDATE grant_awards SET match_bp = ?, match_required_cents = ?"
                    " WHERE id = ?",
                    (
                        new_bp,
                        required_match_for_grant(int(award["awarded_cents"]), new_bp),
                        award["id"],
                    ),
                )
            else:
                conn.execute(
                    "UPDATE grant_awards SET conditions_text = CASE WHEN conditions_text = ''"
                    " THEN ? ELSE conditions_text || ' | ' || ? END WHERE id = ?",
                    (variation["scope_note"], variation["scope_note"], award["id"]),
                )
        conn.execute(
            "UPDATE grant_variations SET status = ?, decided_on = ?, decided_by = ?,"
            " decision_note = ? WHERE id = ?",
            (
                outcome,
                day.isoformat(),
                actor,
                clean_text(note, "note", max_length=500, allow_empty=True),
                variation_id,
            ),
        )
        audit.record(
            conn,
            actor,
            "grant.variation_decide",
            "grant_variation",
            variation_id,
            {"award": award["code"], "outcome": outcome},
        )
    return _variation_view(conn, variation_id)


def list_variations(
    conn: sqlite3.Connection,
    award_code: str,
    *,
    status: str | None = None,
) -> list[dict[str, Any]]:
    """List an award's variations."""
    award = get_award(conn, award_code)
    clauses = ["award_id = ?"]
    params: list[Any] = [award["id"]]
    if status is not None:
        clauses.append("status = ?")
        params.append(_choice(status, VARIATION_STATUSES, "status"))
    return _list(
        conn,
        "grant_variations",
        clauses,
        params,
        "requested_on, id",
        lambda i: _variation_view(conn, i),
    )


# ------------------------------------------------------------------- clawback


def _clawback_view(conn: sqlite3.Connection, clawback_id: int) -> dict[str, Any]:
    row = conn.execute(
        "SELECT c.*, w.code AS award_code,"
        " COALESCE((SELECT SUM(amount_cents) FROM grant_clawback_payments"
        "   WHERE clawback_id = c.id), 0) AS repaid_cents"
        " FROM grant_clawbacks c JOIN grant_awards w ON w.id = c.award_id WHERE c.id = ?",
        (clawback_id,),
    ).fetchone()
    view = row_dict(row)
    if view is None:
        raise NotFoundError(f"clawback #{clawback_id} does not exist", code="clawback_not_found")
    view["repaid_cents"] = int(view["repaid_cents"])
    view["outstanding_cents"] = (
        int(view["amount_cents"]) - view["repaid_cents"]
        if view["status"] in ("demanded", "part_paid")
        else 0
    )
    return view


def demand_clawback(
    conn: sqlite3.Connection,
    actor: str,
    award_code: str,
    *,
    code: str,
    amount_cents: int,
    reason: str,
    demanded_on: str,
    due_on: str,
    notes: str = "",
) -> dict[str, Any]:
    """Demand repayment of paid grant money.

    Total clawback across an award never exceeds money paid; a demand
    suspends an active award until it is settled.
    """
    award = get_award(conn, award_code)
    if award["status"] in ("offered", "declined", "closed"):
        raise StateError(
            f"{award['code']} is {award['status']}; clawback needs paid money",
            code="bad_transition",
        )
    clawback_code = clean_code(code, "clawback code")
    reason = _choice(reason, CLAWBACK_REASONS, "reason")
    amount = bounded_cents(amount_cents, "amount_cents", minimum=1, maximum=MAX_MONEY_CENTS)
    headroom = int(award["paid_cents"]) - int(award["clawback_demanded_cents"])
    if amount > headroom:
        raise ValidationError(
            f"clawback exceeds paid money not already demanded ({headroom} cents)",
            code="clawback_exceeds_paid",
        )
    demanded = parse_date(demanded_on, "demanded_on")
    due = parse_date(due_on, "due_on")
    if due < demanded:
        raise ValidationError("due_on cannot precede demanded_on", code="bad_range")
    with mutate(conn):
        _check_unique(conn, "grant_clawbacks", clawback_code, "clawback")
        cursor = conn.execute(
            "INSERT INTO grant_clawbacks (code, award_id, amount_cents, reason, demanded_on,"
            " due_on, demanded_by, notes) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                clawback_code,
                award["id"],
                amount,
                reason,
                demanded.isoformat(),
                due.isoformat(),
                actor,
                clean_text(notes, "notes", max_length=1000, allow_empty=True),
            ),
        )
        clawback_id = int(cursor.lastrowid or 0)
        if award["status"] == "active":
            conn.execute(
                "UPDATE grant_awards SET status = 'suspended', status_on = ?,"
                " status_note = ? WHERE id = ?",
                (demanded.isoformat(), f"clawback {clawback_code} demanded", award["id"]),
            )
        audit.record(
            conn,
            actor,
            "grant.clawback_demand",
            "grant_clawback",
            clawback_id,
            {
                "award": award["code"],
                "code": clawback_code,
                "amount_cents": amount,
                "reason": reason,
            },
        )
    return _clawback_view(conn, clawback_id)


def repay_clawback(
    conn: sqlite3.Connection,
    actor: str,
    code: str,
    *,
    amount_cents: int,
    paid_on: str,
    reference: str = "",
) -> dict[str, Any]:
    """Repay part or all of a clawback demand, never beyond it."""
    row = _by_code(conn, "grant_clawbacks", code, "clawback", "clawback code")
    clawback = _clawback_view(conn, int(row["id"]))
    if clawback["status"] not in ("demanded", "part_paid"):
        raise StateError(
            f"{clawback['code']} is {clawback['status']} and cannot be repaid",
            code="bad_transition",
        )
    amount = bounded_cents(amount_cents, "amount_cents", minimum=1, maximum=MAX_MONEY_CENTS)
    if amount > int(clawback["outstanding_cents"]):
        raise ValidationError("repayment exceeds the outstanding clawback", code="overpayment")
    day = _transition_day(clawback["demanded_on"], paid_on, "paid_on")
    settled = amount == int(clawback["outstanding_cents"])
    with mutate(conn):
        conn.execute(
            "INSERT INTO grant_clawback_payments (clawback_id, amount_cents, paid_on,"
            " reference, recorded_by) VALUES (?, ?, ?, ?, ?)",
            (
                clawback["id"],
                amount,
                day.isoformat(),
                clean_text(reference, "reference", max_length=80, allow_empty=True),
                actor,
            ),
        )
        conn.execute(
            "UPDATE grant_clawbacks SET status = ?, settled_on = ? WHERE id = ?",
            (
                "paid" if settled else "part_paid",
                day.isoformat() if settled else None,
                clawback["id"],
            ),
        )
        audit.record(
            conn,
            actor,
            "grant.clawback_repay",
            "grant_clawback",
            int(clawback["id"]),
            {"award": clawback["award_code"], "amount_cents": amount},
        )
    return _clawback_view(conn, int(clawback["id"]))


def settle_clawback(
    conn: sqlite3.Connection,
    actor: str,
    code: str,
    *,
    outcome: str,
    on: str,
    note: str,
) -> dict[str, Any]:
    """Waive or write off the outstanding balance of a clawback."""
    row = _by_code(conn, "grant_clawbacks", code, "clawback", "clawback code")
    clawback = _clawback_view(conn, int(row["id"]))
    outcome = _choice(outcome, ("waived", "written_off"), "outcome")
    if clawback["status"] not in ("demanded", "part_paid"):
        raise StateError(
            f"{clawback['code']} is already {clawback['status']}", code="bad_transition"
        )
    day = _transition_day(clawback["demanded_on"], on)
    with mutate(conn):
        conn.execute(
            "UPDATE grant_clawbacks SET status = ?, settled_on = ?, decision_note = ?"
            " WHERE id = ?",
            (outcome, day.isoformat(), clean_text(note, "note", max_length=500), clawback["id"]),
        )
        audit.record(
            conn,
            actor,
            "grant.clawback_settle",
            "grant_clawback",
            int(clawback["id"]),
            {"award": clawback["award_code"], "outcome": outcome},
        )
    return _clawback_view(conn, int(clawback["id"]))


def list_clawbacks(
    conn: sqlite3.Connection,
    award_code: str | None = None,
    *,
    status: str | None = None,
    overdue_on: str | None = None,
) -> list[dict[str, Any]]:
    """List clawback demands, optionally only those overdue on a date."""
    clauses: list[str] = []
    params: list[Any] = []
    if award_code is not None:
        clauses.append("award_id = ?")
        params.append(get_award(conn, award_code)["id"])
    if status is not None:
        clauses.append("status = ?")
        params.append(_choice(status, CLAWBACK_STATUSES, "status"))
    if overdue_on is not None:
        clauses.append("status IN ('demanded', 'part_paid') AND due_on < ?")
        params.append(parse_date(overdue_on, "overdue_on").isoformat())
    return _list(
        conn, "grant_clawbacks", clauses, params, "due_on, id", lambda i: _clawback_view(conn, i)
    )


# -------------------------------------------------------------------- closure


def close_award(
    conn: sqlite3.Connection, actor: str, code: str, *, on: str, note: str = ""
) -> dict[str, Any]:
    """Close a completed or terminated award for good.

    Needs the final report accepted (unless terminated with none
    scheduled), no tranche or report outstanding, clawback settled,
    and unspent paid money covered by clawback repaid or waived.
    """
    award = get_award(conn, code)
    if award["status"] not in ("completed", "terminated"):
        raise StateError(
            f"{award['code']} is {award['status']}; only completed or terminated" " awards close",
            code="bad_transition",
        )
    day = _transition_day(award["status_on"] or award["awarded_on"], on)
    reasons: list[str] = []
    if int(award["scheduled_cents"]) or int(award["claimed_cents"]) or int(award["withheld_cents"]):
        reasons.append("tranches are still outstanding")
    if int(award["reports_outstanding"]):
        reasons.append("reports are still outstanding")
    final_scheduled = conn.execute(
        "SELECT COUNT(*) AS n FROM grant_reports WHERE award_id = ? AND kind = 'final'",
        (award["id"],),
    ).fetchone()["n"]
    if int(final_scheduled) and not award["final_report_accepted"]:
        reasons.append("the final report is not accepted")
    if award["status"] == "completed" and not award["final_report_accepted"]:
        reasons.append("a completed award needs an accepted final report")
    if int(award["clawback_outstanding_cents"]):
        reasons.append("clawback is still outstanding")
    unspent = int(award["unspent_paid_cents"])
    # Cover is everything demanded that is no longer outstanding:
    # repaid instalments plus waived or written-off balances.
    covered = int(award["clawback_demanded_cents"]) - int(award["clawback_outstanding_cents"])
    if unspent > covered:
        reasons.append(f"unspent paid money ({unspent} cents) is not covered by clawback")
    if reasons:
        raise StateError(
            f"{award['code']} cannot close: {'; '.join(reasons)}", code="closure_blocked"
        )
    with mutate(conn):
        conn.execute(
            "UPDATE grant_awards SET status = 'closed', closed_on = ?, status_on = ?,"
            " status_note = ? WHERE id = ?",
            (
                day.isoformat(),
                day.isoformat(),
                clean_text(note, "note", max_length=500, allow_empty=True),
                award["id"],
            ),
        )
        audit.record(
            conn,
            actor,
            "grant.award_close",
            "grant_award",
            int(award["id"]),
            {"code": award["code"], "unspent_paid_cents": unspent},
        )
    return _award_view(conn, int(award["id"]))


# -------------------------------------------------------------------- reports


def pipeline_report(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    """Applications by programme and status, with requested totals."""
    rows = conn.execute(
        "SELECT p.code AS programme_code, f.code AS funder_code, a.status AS status,"
        " COUNT(*) AS applications, SUM(a.requested_cents) AS requested_cents,"
        " AVG(a.score) AS average_score"
        " FROM grant_applications a JOIN grant_programmes p ON p.id = a.programme_id"
        " JOIN grant_funders f ON f.id = p.funder_id"
        " GROUP BY p.code, f.code, a.status ORDER BY p.code, a.status"
    ).fetchall()
    result = rows_list(rows)
    for entry in result:
        entry["applications"] = int(entry["applications"])
        entry["requested_cents"] = int(entry["requested_cents"])
        entry["average_score"] = (
            round(float(entry["average_score"]), 1) if entry["average_score"] is not None else None
        )
    return result


def portfolio_report(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    """Every live award with drawdown, spend, match and clawback totals."""
    awards = list_awards(conn)
    return [
        {
            "award_code": a["code"],
            "funder_code": a["funder_code"],
            "programme_code": a["programme_code"],
            "production_code": a["production_code"],
            "status": a["status"],
            "awarded_cents": a["awarded_cents"],
            "paid_cents": a["paid_cents"],
            "claimed_cents": a["claimed_cents"],
            "verified_spend_cents": a["verified_spend_cents"],
            "match_required_cents": a["match_required_cents"],
            "counted_match_cents": a["counted_match_cents"],
            "match_shortfall_cents": a["match_shortfall_cents"],
            "clawback_outstanding_cents": a["clawback_outstanding_cents"],
            "ends_on": a["ends_on"],
        }
        for a in awards
        if a["status"] not in ("declined",)
    ]


def obligations_report(
    conn: sqlite3.Connection, *, on: str, within_days: int = 90
) -> list[dict[str, Any]]:
    """Conditions, milestones, reports and clawbacks due or overdue."""
    day = parse_date(on, "on")
    horizon = day + timedelta(days=bounded_int(within_days, "within_days", minimum=0, maximum=3650))
    entries: list[dict[str, Any]] = []

    def add(kind: str, award_code: str, label: str, due: str) -> None:
        due_day = parse_date(due, "due_on")
        entries.append(
            {
                "kind": kind,
                "award_code": award_code,
                "label": label,
                "due_on": due,
                "days_until_due": (due_day - day).days,
                "overdue": due_day < day,
            }
        )

    for row in conn.execute(
        "SELECT w.code AS award_code, c.title AS label, c.due_on AS due_on"
        " FROM grant_conditions c JOIN grant_awards w ON w.id = c.award_id"
        " WHERE c.status = 'pending' AND c.due_on <= ?"
        " AND w.status IN ('offered', 'active', 'suspended')",
        (horizon.isoformat(),),
    ).fetchall():
        add("condition", row["award_code"], row["label"], row["due_on"])
    for row in conn.execute(
        "SELECT w.code AS award_code, m.title AS label, m.due_on AS due_on"
        " FROM grant_milestones m JOIN grant_awards w ON w.id = m.award_id"
        " WHERE m.status = 'pending' AND m.due_on <= ?"
        " AND w.status IN ('offered', 'active', 'suspended')",
        (horizon.isoformat(),),
    ).fetchall():
        add("milestone", row["award_code"], row["label"], row["due_on"])
    for row in conn.execute(
        "SELECT w.code AS award_code, r.code AS label, r.due_on AS due_on"
        " FROM grant_reports r JOIN grant_awards w ON w.id = r.award_id"
        " WHERE r.status IN ('pending', 'returned') AND r.due_on <= ?"
        " AND w.status IN ('active', 'suspended', 'completed')",
        (horizon.isoformat(),),
    ).fetchall():
        add("report", row["award_code"], row["label"], row["due_on"])
    for row in conn.execute(
        "SELECT w.code AS award_code, c.code AS label, c.due_on AS due_on"
        " FROM grant_clawbacks c JOIN grant_awards w ON w.id = c.award_id"
        " WHERE c.status IN ('demanded', 'part_paid') AND c.due_on <= ?",
        (horizon.isoformat(),),
    ).fetchall():
        add("clawback", row["award_code"], row["label"], row["due_on"])
    entries.sort(key=lambda e: (str(e["due_on"]), str(e["kind"]), str(e["award_code"])))
    return entries


def funder_summary(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    """Per-funder totals: programmes, applications, awards, money."""
    result: list[dict[str, Any]] = []
    for funder in list_funders(conn):
        awards = [
            a
            for a in list_awards(conn, funder_code=str(funder["code"]))
            if a["status"] != "declined"
        ]
        result.append(
            {
                "funder_code": funder["code"],
                "name": funder["name"],
                "kind": funder["kind"],
                "status": funder["status"],
                "programmes": funder["programmes"],
                "applications": funder["applications"],
                "awards": len(awards),
                "awarded_cents": sum(int(a["awarded_cents"]) for a in awards),
                "paid_cents": sum(int(a["paid_cents"]) for a in awards),
                "clawback_outstanding_cents": sum(
                    int(a["clawback_outstanding_cents"]) for a in awards
                ),
            }
        )
    return result
