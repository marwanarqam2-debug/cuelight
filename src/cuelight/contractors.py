"""Contractors and permit-to-work: companies, compliance, permits.

The ``maintenance`` module records who services the plant and the
``safety`` module holds the venue's own risk assessments. This module
is the estates gate for **external companies working on site**: the
**contractor companies** approved to come through the stage door,
their **compliance documents** (insurance, risk assessments, method
statements, licences), their named **workers** with competency cards
and site inductions, and the **permits to work** that authorise a
specific job in a specific area for a specific window.

Rules are enforced, not merely recorded:

* a company walks ``approved -> suspended -> approved`` or to
  ``removed`` (final, and refused while live permits remain);
  suspension blocks new permits, naming workers and signing in, and
  flags the company's live permits in the digest;
* every company must hold current public-liability and
  employer's-liability insurance, a risk assessment and a method
  statement, and electrical, confined-space and working-at-height
  permits additionally demand a licence/accreditation document.
  Adding a document of a kind supersedes the previous current one of
  that kind (renewal never deletes history). Insurance below the
  house minimum cover blocks permit issue as surely as a lapse;
* a worker may only be named on a permit when their company is
  approved, they are active, their site induction (twelve months by
  default) covers the whole permit window, and -- for hot works,
  height, electrical and confined-space work -- they hold a
  competency card covering the window too;
* a permit walks ``draft -> issued -> active -> completed``, with
  ``cancelled`` and ``expired`` (window passed while merely issued)
  branches. Issue re-checks everything at the moment of issue:
  company approved, required documents covering the whole window at
  adequate cover, every named worker still eligible, no named worker
  already committed to an overlapping live permit, and no
  incompatible live permit overlapping the same area. Same-kind
  overlap in one area is refused except for ``general`` permits,
  which may run side by side; the incompatibility matrix additionally
  keeps hot works away from confined spaces, electrical work and
  work at height, confined spaces away from electrical work, and
  work at height away from general work underneath it;
* hot works carry a fire watch of at least thirty minutes: the
  permit cannot complete until that watch has elapsed after the last
  worker actually signed out. Sign-in/out is per named worker,
  no-shows are recorded, and completion demands everybody accounted
  for (signed out or no-show).

Reports cover document and induction expiries, a permit board for a
moment (area conflicts re-checked), per-company compliance, and a
digest flagging expiring documents, suspended companies with live
permits, issued permits nobody signed into, and overdue active work.
"""

from __future__ import annotations

import sqlite3
from datetime import date, datetime, timedelta
from typing import Any

from cuelight import audit
from cuelight.db import mutate
from cuelight.errors import ConflictError, NotFoundError, StateError, ValidationError
from cuelight.validation import (
    bounded_cents,
    bounded_int,
    choice,
    clean_code,
    clean_email,
    clean_text,
    format_datetime,
    parse_date,
    parse_datetime,
    require_actor,
)

TRADES = (
    "electrical",
    "mechanical",
    "building",
    "rigging",
    "scenic",
    "cleaning",
    "catering",
    "security",
    "other",
)
COMPANY_STATUSES = ("approved", "suspended", "removed")
COMPANY_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "approved": ("suspended", "removed"),
    "suspended": ("approved", "removed"),
    "removed": (),
}
DOCUMENT_KINDS = (
    "public_liability_insurance",
    "employers_liability",
    "risk_assessment",
    "method_statement",
    "licence",
)
INSURANCE_KINDS = ("public_liability_insurance", "employers_liability")
# Documents every approved company must hold, whatever the job.
REQUIRED_DOCUMENT_KINDS = (
    "public_liability_insurance",
    "employers_liability",
    "risk_assessment",
    "method_statement",
)
# House minimum cover, integer USD cents: $1m public liability,
# $500k employer's liability. A current policy under the floor is
# treated at permit issue exactly like a lapsed one.
MINIMUM_COVER_CENTS = {
    "public_liability_insurance": 100_000_000,
    "employers_liability": 50_000_000,
}
WORKER_STATUSES = ("active", "suspended", "left")
WORKER_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "active": ("suspended", "left"),
    "suspended": ("active", "left"),
    "left": (),
}
PERMIT_KINDS = ("hot_works", "working_at_height", "electrical", "confined_space", "general")
PERMIT_STATUSES = ("draft", "issued", "active", "completed", "cancelled", "expired")
LIVE_PERMIT_STATUSES = ("issued", "active")
# Permit kinds whose work additionally demands a licence document
# from the company and a competency card from every named worker.
LICENCE_PERMIT_KINDS = ("working_at_height", "electrical", "confined_space")
CARD_PERMIT_KINDS = ("hot_works", "working_at_height", "electrical", "confined_space")
# Kinds that must state their isolations / precautions before a
# permit can even be drafted.
ISOLATION_PERMIT_KINDS = ("electrical", "confined_space")
PRECAUTION_PERMIT_KINDS = ("hot_works", "working_at_height", "confined_space")
# Unordered kind pairs that may never overlap in one area.
INCOMPATIBLE_PAIRS = frozenset(
    {
        frozenset(("hot_works", "confined_space")),
        frozenset(("hot_works", "electrical")),
        frozenset(("hot_works", "working_at_height")),
        frozenset(("confined_space", "electrical")),
        frozenset(("working_at_height", "general")),
    }
)
INDUCTION_MONTHS = 12
MIN_FIRE_WATCH_MINUTES = 30
MAX_PERMIT_DAYS = 7
SIGN_IN_EARLY_MINUTES = 30


def kinds_incompatible(first: str, second: str) -> bool:
    """Whether two permit kinds may not overlap in one area.

    Same-kind overlap is refused for every kind except ``general``
    (several general jobs may share an area); the matrix pairs are
    refused in either order.
    """
    if first == second:
        return first != "general"
    return frozenset((first, second)) in INCOMPATIBLE_PAIRS


def required_document_kinds(permit_kind: str) -> tuple[str, ...]:
    """Document kinds a company must hold for one permit kind."""
    if permit_kind in LICENCE_PERMIT_KINDS:
        return (*REQUIRED_DOCUMENT_KINDS, "licence")
    return REQUIRED_DOCUMENT_KINDS


def add_months(day: date, months: int) -> date:
    """The same day-of-month ``months`` later, clamped to month end."""
    total = day.year * 12 + (day.month - 1) + months
    year, month = divmod(total, 12)
    month += 1
    next_month = date(year + 1, 1, 1) if month == 12 else date(year, month + 1, 1)
    last_day = (next_month - timedelta(days=1)).day
    return date(year, month, min(day.day, last_day))


# ----------------------------------------------------------------- fetchers


def _company_record(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT * FROM contractor_companies WHERE code = ?",
        (clean_code(code, "company code"),),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"contractor company {code} not found", code="contractor_not_found")
    return dict(row)


def _document_record(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT d.*, c.code AS company_code, c.name AS company_name,"
        " c.status AS company_status FROM contractor_documents d"
        " JOIN contractor_companies c ON c.id = d.company_id WHERE d.code = ?",
        (clean_code(code, "document code"),),
    ).fetchone()
    if row is None:
        raise NotFoundError(
            f"contractor document {code} not found", code="contractor_document_not_found"
        )
    return dict(row)


def _worker_record(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT w.*, c.code AS company_code, c.name AS company_name,"
        " c.status AS company_status FROM contractor_workers w"
        " JOIN contractor_companies c ON c.id = w.company_id WHERE w.code = ?",
        (clean_code(code, "worker code"),),
    ).fetchone()
    if row is None:
        raise NotFoundError(
            f"contractor worker {code} not found", code="contractor_worker_not_found"
        )
    return dict(row)


def _permit_record(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT p.*, c.code AS company_code, c.name AS company_name,"
        " c.status AS company_status FROM contractor_permits p"
        " JOIN contractor_companies c ON c.id = p.company_id WHERE p.code = ?",
        (clean_code(code, "permit code"),),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"permit {code} not found", code="contractor_permit_not_found")
    return dict(row)


def _permit_workers(conn: sqlite3.Connection, permit_id: int) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT pw.*, w.code AS worker_code, w.name AS worker_name,"
        " w.role AS worker_role, w.status AS worker_status"
        " FROM contractor_permit_workers pw"
        " JOIN contractor_workers w ON w.id = pw.worker_id"
        " WHERE pw.permit_id = ? ORDER BY w.name, w.code",
        (permit_id,),
    ).fetchall()
    return [dict(row) for row in rows]


def _current_documents(conn: sqlite3.Connection, company_id: int) -> dict[str, dict[str, Any]]:
    rows = conn.execute(
        "SELECT * FROM contractor_documents WHERE company_id = ? AND status = 'current'"
        " ORDER BY kind",
        (company_id,),
    ).fetchall()
    return {str(row["kind"]): dict(row) for row in rows}


def _overlaps(item: dict[str, Any], starts: datetime, ends: datetime) -> bool:
    return str(item["starts_at"]) < format_datetime(ends) and format_datetime(starts) < str(
        item["ends_at"]
    )


def _live_permits(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT p.*, c.code AS company_code FROM contractor_permits p"
        " JOIN contractor_companies c ON c.id = p.company_id"
        " WHERE p.status IN ('issued', 'active') ORDER BY p.starts_at, p.code"
    ).fetchall()
    return [dict(row) for row in rows]


# ---------------------------------------------------------------- companies


def add_company(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    name: str,
    trade: str,
    contact_name: str = "",
    contact_email: str = "",
    contact_phone: str = "",
    notes: str = "",
) -> dict[str, Any]:
    """Approve one contractor company onto the site list."""
    actor = require_actor(actor)
    company_code = clean_code(code, "company code")
    choice(trade, TRADES, "trade")
    clean_name = clean_text(name, "name")
    email = clean_email(contact_email, "contact_email") if contact_email.strip() else ""
    with mutate(conn):
        if conn.execute(
            "SELECT id FROM contractor_companies WHERE code = ?", (company_code,)
        ).fetchone():
            raise ConflictError(
                f"contractor company {company_code} already exists", code="contractor_exists"
            )
        clash = conn.execute(
            "SELECT code FROM contractor_companies WHERE lower(name) = lower(?)"
            " AND status <> 'removed'",
            (clean_name,),
        ).fetchone()
        if clash is not None:
            raise ConflictError(
                f"{clean_name} is already recorded as {clash['code']}",
                code="contractor_name_exists",
            )
        cursor = conn.execute(
            "INSERT INTO contractor_companies (code, name, trade, contact_name,"
            " contact_email, contact_phone, notes) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                company_code,
                clean_name,
                trade,
                clean_text(contact_name, "contact_name", max_length=120, allow_empty=True),
                email,
                clean_text(contact_phone, "contact_phone", max_length=60, allow_empty=True),
                clean_text(notes, "notes", max_length=1000, allow_empty=True),
            ),
        )
        audit.record(
            conn,
            actor,
            "contractor.company_add",
            "contractor_company",
            int(cursor.lastrowid or 0),
            {"code": company_code, "trade": trade},
        )
    return get_company(conn, company_code)


def get_company(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """One company with worker, document and permit counts."""
    company = _company_record(conn, code)
    row = conn.execute(
        "SELECT"
        " (SELECT COUNT(*) FROM contractor_workers WHERE company_id = ?)"
        "   AS workers,"
        " (SELECT COUNT(*) FROM contractor_workers"
        "   WHERE company_id = ? AND status = 'active') AS active_workers,"
        " (SELECT COUNT(*) FROM contractor_documents"
        "   WHERE company_id = ? AND status = 'current') AS current_documents,"
        " (SELECT COUNT(*) FROM contractor_permits WHERE company_id = ?)"
        "   AS permits,"
        " (SELECT COUNT(*) FROM contractor_permits"
        "   WHERE company_id = ? AND status IN ('issued', 'active'))"
        "   AS live_permits",
        (company["id"],) * 5,
    ).fetchone()
    for key in ("workers", "active_workers", "current_documents", "permits", "live_permits"):
        company[key] = int(row[key])
    return company


def list_companies(
    conn: sqlite3.Connection,
    *,
    status: str | None = None,
    trade: str | None = None,
) -> list[dict[str, Any]]:
    """Companies by name, optionally filtered."""
    if status is not None:
        choice(status, COMPANY_STATUSES, "status")
    if trade is not None:
        choice(trade, TRADES, "trade")
    clauses: list[str] = []
    params: list[Any] = []
    if status is not None:
        clauses.append("status = ?")
        params.append(status)
    if trade is not None:
        clauses.append("trade = ?")
        params.append(trade)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"SELECT code FROM contractor_companies {where} ORDER BY name, code", params
    ).fetchall()
    return [get_company(conn, str(row["code"])) for row in rows]


def set_company_status(
    conn: sqlite3.Connection, actor: str, code: str, status: str
) -> dict[str, Any]:
    """Suspend, reinstate or remove a company.

    Removal is final and refused while live permits remain --
    suspend instead, which flags them. Suspension itself is allowed
    with live permits: work already authorised is flagged in the
    digest and nobody further may sign in under it.
    """
    actor = require_actor(actor)
    choice(status, COMPANY_STATUSES, "status")
    with mutate(conn):
        company = _company_record(conn, code)
        if status not in COMPANY_TRANSITIONS[str(company["status"])]:
            raise StateError(
                f"contractor company {company['code']} is {company['status']}"
                f" and cannot become {status}",
                code="bad_contractor_transition",
            )
        if status == "removed":
            live = conn.execute(
                "SELECT code FROM contractor_permits WHERE company_id = ?"
                " AND status IN ('issued', 'active') ORDER BY starts_at LIMIT 1",
                (company["id"],),
            ).fetchone()
            if live is not None:
                raise StateError(
                    f"company {company['code']} still holds live permit"
                    f" {live['code']}; suspend it or close the permit first",
                    code="contractor_has_live_permits",
                )
        conn.execute(
            "UPDATE contractor_companies SET status = ? WHERE id = ?", (status, company["id"])
        )
        audit.record(
            conn,
            actor,
            "contractor.company_status",
            "contractor_company",
            int(company["id"]),
            {"code": company["code"], "to": status},
        )
    return get_company(conn, code)


# ---------------------------------------------------------------- documents


def add_document(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    company_code: str,
    kind: str,
    reference: str,
    valid_from_on: str,
    valid_to_on: str,
    coverage_cents: int = 0,
    notes: str = "",
) -> dict[str, Any]:
    """Record a compliance document, superseding the current one.

    Renewal is the same operation: the previous current document of
    the kind is marked superseded, never deleted, and its code comes
    back as ``superseded_code``.
    """
    actor = require_actor(actor)
    document_code = clean_code(code, "document code")
    choice(kind, DOCUMENT_KINDS, "kind")
    bounded_cents(coverage_cents, "coverage_cents", maximum=10_000_000_000)
    if kind in INSURANCE_KINDS and coverage_cents <= 0:
        raise ValidationError(f"{kind} must state its coverage amount", code="coverage_required")
    if kind not in INSURANCE_KINDS and coverage_cents != 0:
        raise ValidationError(
            f"{kind} carries no coverage amount; only insurance kinds do",
            code="coverage_not_applicable",
        )
    start = parse_date(valid_from_on, "valid_from_on")
    end = parse_date(valid_to_on, "valid_to_on")
    if end < start:
        raise ValidationError(
            "valid_to_on must not precede valid_from_on", code="bad_document_dates"
        )
    with mutate(conn):
        company = _company_record(conn, company_code)
        if company["status"] == "removed":
            raise StateError(
                f"company {company['code']} is removed; no new documents",
                code="contractor_removed",
            )
        superseded_code: str | None = None
        if conn.execute(
            "SELECT id FROM contractor_documents WHERE code = ?", (document_code,)
        ).fetchone():
            raise ConflictError(
                f"contractor document {document_code} already exists",
                code="contractor_document_exists",
            )
        previous = conn.execute(
            "SELECT id, code FROM contractor_documents WHERE company_id = ?"
            " AND kind = ? AND status = 'current'",
            (company["id"], kind),
        ).fetchone()
        if previous is not None:
            superseded_code = str(previous["code"])
            conn.execute(
                "UPDATE contractor_documents SET status = 'superseded' WHERE id = ?",
                (previous["id"],),
            )
        cursor = conn.execute(
            "INSERT INTO contractor_documents (code, company_id, kind, reference,"
            " valid_from_on, valid_to_on, coverage_cents, notes)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                document_code,
                company["id"],
                kind,
                clean_text(reference, "reference", max_length=128),
                start.isoformat(),
                end.isoformat(),
                coverage_cents,
                clean_text(notes, "notes", max_length=1000, allow_empty=True),
            ),
        )
        audit.record(
            conn,
            actor,
            "contractor.document_add",
            "contractor_document",
            int(cursor.lastrowid or 0),
            {
                "code": document_code,
                "company": company["code"],
                "kind": kind,
                "superseded": superseded_code,
            },
        )
    document = get_document(conn, document_code)
    document["superseded_code"] = superseded_code
    return document


def get_document(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """One compliance document with its company resolved."""
    document = _document_record(conn, code)
    minimum = MINIMUM_COVER_CENTS.get(str(document["kind"]))
    document["minimum_cover_cents"] = minimum
    document["meets_minimum_cover"] = minimum is None or int(document["coverage_cents"]) >= minimum
    return document


def list_documents(
    conn: sqlite3.Connection,
    *,
    company_code: str | None = None,
    kind: str | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    """Documents in expiry order, optionally filtered."""
    if kind is not None:
        choice(kind, DOCUMENT_KINDS, "kind")
    if status is not None:
        choice(status, ("current", "superseded"), "status")
    clauses: list[str] = []
    params: list[Any] = []
    if company_code is not None:
        clauses.append("company_id = ?")
        params.append(_company_record(conn, company_code)["id"])
    if kind is not None:
        clauses.append("kind = ?")
        params.append(kind)
    if status is not None:
        clauses.append("status = ?")
        params.append(status)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"SELECT code FROM contractor_documents {where} ORDER BY valid_to_on, code", params
    ).fetchall()
    return [get_document(conn, str(row["code"])) for row in rows]


# ------------------------------------------------------------------ workers


def _induction_window(induction_on: str, months: int) -> tuple[date, date]:
    start = parse_date(induction_on, "induction_on")
    bounded_int(months, "induction_months", minimum=1, maximum=36)
    return start, add_months(start, months)


def add_worker(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    company_code: str,
    name: str,
    role: str = "",
    card_number: str = "",
    card_expires_on: str | None = None,
    induction_on: str | None = None,
    induction_months: int = INDUCTION_MONTHS,
) -> dict[str, Any]:
    """Register one named worker of a company.

    A competency card is a number and an expiry together, or neither.
    An induction date given here runs for ``induction_months``
    (twelve by default); a worker with no induction yet simply
    cannot be named on a permit until inducted.
    """
    actor = require_actor(actor)
    worker_code = clean_code(code, "worker code")
    clean_name = clean_text(name, "name", max_length=120)
    clean_card = clean_text(card_number, "card_number", max_length=64, allow_empty=True)
    if bool(clean_card) != bool(card_expires_on):
        raise ValidationError(
            "a competency card needs both a number and an expiry date",
            code="bad_card",
        )
    card_expiry = (
        parse_date(card_expires_on, "card_expires_on").isoformat() if card_expires_on else None
    )
    induction: tuple[str, str] | tuple[None, None] = (None, None)
    if induction_on is not None:
        start, expiry = _induction_window(induction_on, induction_months)
        induction = (start.isoformat(), expiry.isoformat())
    with mutate(conn):
        company = _company_record(conn, company_code)
        if company["status"] == "removed":
            raise StateError(
                f"company {company['code']} is removed; no new workers", code="contractor_removed"
            )
        if conn.execute(
            "SELECT id FROM contractor_workers WHERE code = ?", (worker_code,)
        ).fetchone():
            raise ConflictError(
                f"contractor worker {worker_code} already exists",
                code="contractor_worker_exists",
            )
        if clean_card:
            clash = conn.execute(
                "SELECT code FROM contractor_workers WHERE card_number = ?" " AND status <> 'left'",
                (clean_card,),
            ).fetchone()
            if clash is not None:
                raise ConflictError(
                    f"card {clean_card} is already registered to {clash['code']}",
                    code="contractor_card_exists",
                )
        cursor = conn.execute(
            "INSERT INTO contractor_workers (code, company_id, name, role,"
            " card_number, card_expires_on, induction_on, induction_expires_on)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                worker_code,
                company["id"],
                clean_name,
                clean_text(role, "role", max_length=120, allow_empty=True),
                clean_card,
                card_expiry,
                induction[0],
                induction[1],
            ),
        )
        audit.record(
            conn,
            actor,
            "contractor.worker_add",
            "contractor_worker",
            int(cursor.lastrowid or 0),
            {"code": worker_code, "company": company["code"]},
        )
    return get_worker(conn, worker_code)


def get_worker(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """One worker with permit load resolved."""
    worker = _worker_record(conn, code)
    row = conn.execute(
        "SELECT COUNT(*) AS permits FROM contractor_permit_workers WHERE worker_id = ?",
        (worker["id"],),
    ).fetchone()
    worker["permits"] = int(row["permits"])
    worker["inducted"] = worker["induction_on"] is not None
    return worker


def list_workers(
    conn: sqlite3.Connection,
    *,
    company_code: str | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    """Workers by name, optionally filtered."""
    if status is not None:
        choice(status, WORKER_STATUSES, "status")
    clauses: list[str] = []
    params: list[Any] = []
    if company_code is not None:
        clauses.append("company_id = ?")
        params.append(_company_record(conn, company_code)["id"])
    if status is not None:
        clauses.append("status = ?")
        params.append(status)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"SELECT code FROM contractor_workers {where} ORDER BY name, code", params
    ).fetchall()
    return [get_worker(conn, str(row["code"])) for row in rows]


def set_worker_status(
    conn: sqlite3.Connection, actor: str, code: str, status: str
) -> dict[str, Any]:
    """Suspend, reinstate or record a worker as having left."""
    actor = require_actor(actor)
    choice(status, WORKER_STATUSES, "status")
    with mutate(conn):
        worker = _worker_record(conn, code)
        if status not in WORKER_TRANSITIONS[str(worker["status"])]:
            raise StateError(
                f"worker {worker['code']} is {worker['status']} and cannot become {status}",
                code="bad_contractor_worker_transition",
            )
        if status != "active":
            on_site = conn.execute(
                "SELECT p.code FROM contractor_permit_workers pw"
                " JOIN contractor_permits p ON p.id = pw.permit_id"
                " WHERE pw.worker_id = ? AND pw.attendance = 'signed_in' LIMIT 1",
                (worker["id"],),
            ).fetchone()
            if on_site is not None:
                raise StateError(
                    f"worker {worker['code']} is signed in on permit"
                    f" {on_site['code']}; sign them out first",
                    code="contractor_worker_on_site",
                )
        conn.execute(
            "UPDATE contractor_workers SET status = ? WHERE id = ?", (status, worker["id"])
        )
        audit.record(
            conn,
            actor,
            "contractor.worker_status",
            "contractor_worker",
            int(worker["id"]),
            {"code": worker["code"], "to": status},
        )
    return get_worker(conn, code)


def record_induction(
    conn: sqlite3.Connection,
    actor: str,
    code: str,
    *,
    induction_on: str,
    induction_months: int = INDUCTION_MONTHS,
) -> dict[str, Any]:
    """Record (or renew) a worker's site induction."""
    actor = require_actor(actor)
    start, expiry = _induction_window(induction_on, induction_months)
    with mutate(conn):
        worker = _worker_record(conn, code)
        if worker["status"] == "left":
            raise StateError(f"worker {worker['code']} has left", code="contractor_worker_left")
        conn.execute(
            "UPDATE contractor_workers SET induction_on = ?, induction_expires_on = ?"
            " WHERE id = ?",
            (start.isoformat(), expiry.isoformat(), worker["id"]),
        )
        audit.record(
            conn,
            actor,
            "contractor.worker_induction",
            "contractor_worker",
            int(worker["id"]),
            {"code": worker["code"], "induction_on": start.isoformat()},
        )
    return get_worker(conn, code)


def set_worker_card(
    conn: sqlite3.Connection,
    actor: str,
    code: str,
    *,
    card_number: str,
    card_expires_on: str,
) -> dict[str, Any]:
    """Record or replace a worker's competency card."""
    actor = require_actor(actor)
    clean_card = clean_text(card_number, "card_number", max_length=64)
    expiry = parse_date(card_expires_on, "card_expires_on")
    with mutate(conn):
        worker = _worker_record(conn, code)
        if worker["status"] == "left":
            raise StateError(f"worker {worker['code']} has left", code="contractor_worker_left")
        clash = conn.execute(
            "SELECT code FROM contractor_workers WHERE card_number = ? AND id <> ?"
            " AND status <> 'left'",
            (clean_card, worker["id"]),
        ).fetchone()
        if clash is not None:
            raise ConflictError(
                f"card {clean_card} is already registered to {clash['code']}",
                code="contractor_card_exists",
            )
        conn.execute(
            "UPDATE contractor_workers SET card_number = ?, card_expires_on = ? WHERE id = ?",
            (clean_card, expiry.isoformat(), worker["id"]),
        )
        audit.record(
            conn,
            actor,
            "contractor.worker_card",
            "contractor_worker",
            int(worker["id"]),
            {"code": worker["code"], "card_expires_on": expiry.isoformat()},
        )
    return get_worker(conn, code)


# ------------------------------------------------------------- eligibility


def _check_documents_cover(
    conn: sqlite3.Connection,
    company: dict[str, Any],
    permit_kind: str,
    starts: datetime,
    ends: datetime,
) -> None:
    """Refuse unless required documents cover the whole window."""
    documents = _current_documents(conn, int(company["id"]))
    for kind in required_document_kinds(permit_kind):
        document = documents.get(kind)
        if document is None:
            raise StateError(
                f"company {company['code']} holds no current {kind};" " the permit cannot issue",
                code="contractor_document_missing",
            )
        if not (
            str(document["valid_from_on"]) <= starts.date().isoformat()
            and ends.date().isoformat() <= str(document["valid_to_on"])
        ):
            raise StateError(
                f"company {company['code']}'s {kind} ({document['code']}) covers"
                f" {document['valid_from_on']} to {document['valid_to_on']}, not"
                f" {starts.date().isoformat()} to {ends.date().isoformat()}",
                code="contractor_document_not_covering",
            )
        minimum = MINIMUM_COVER_CENTS.get(kind)
        if minimum is not None and int(document["coverage_cents"]) < minimum:
            raise StateError(
                f"company {company['code']}'s {kind} cover is below the house"
                " minimum; the permit cannot issue",
                code="contractor_underinsured",
            )


def _check_worker_eligible(
    worker: dict[str, Any], permit_kind: str, starts: datetime, ends: datetime
) -> None:
    """Refuse a worker who may not work this permit window."""
    if worker["company_status"] != "approved":
        raise StateError(
            f"company {worker['company_code']} is {worker['company_status']};"
            " its workers cannot be named or work",
            code="contractor_not_approved",
        )
    if worker["status"] != "active":
        raise StateError(
            f"worker {worker['code']} is {worker['status']}",
            code="contractor_worker_not_active",
        )
    if worker["induction_on"] is None:
        raise StateError(
            f"worker {worker['code']} ({worker['name']}) has had no site induction",
            code="contractor_worker_not_inducted",
        )
    if not (
        str(worker["induction_on"]) <= starts.date().isoformat()
        and ends.date().isoformat() <= str(worker["induction_expires_on"])
    ):
        raise StateError(
            f"worker {worker['code']}'s induction runs"
            f" {worker['induction_on']} to {worker['induction_expires_on']}, not"
            f" covering {starts.date().isoformat()} to {ends.date().isoformat()}",
            code="contractor_induction_expired",
        )
    if permit_kind in CARD_PERMIT_KINDS and not worker["card_number"]:
        raise StateError(
            f"{permit_kind} work demands a competency card;" f" worker {worker['code']} holds none",
            code="contractor_card_required",
        )
    if worker["card_number"] and ends.date().isoformat() > str(worker["card_expires_on"]):
        raise StateError(
            f"worker {worker['code']}'s competency card expires"
            f" {worker['card_expires_on']}, before the permit ends"
            f" {ends.date().isoformat()}",
            code="contractor_card_expired",
        )


# ------------------------------------------------------------------ permits


def add_permit(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    company_code: str,
    area: str,
    kind: str,
    description: str,
    starts_at: str,
    ends_at: str,
    isolations: str = "",
    precautions: str = "",
    fire_watch_minutes: int = 0,
) -> dict[str, Any]:
    """Draft a permit to work for one area and window.

    Drafting already demands an approved company and, for the kinds
    that need them, written isolations and precautions; hot works
    state a fire watch of at least thirty minutes and other kinds
    carry none. Issue is where compliance is finally judged.
    """
    actor = require_actor(actor)
    permit_code = clean_code(code, "permit code")
    choice(kind, PERMIT_KINDS, "kind")
    starts = parse_datetime(starts_at, "starts_at")
    ends = parse_datetime(ends_at, "ends_at")
    if ends <= starts:
        raise ValidationError("ends_at must be after starts_at", code="bad_permit_times")
    if ends - starts > timedelta(days=MAX_PERMIT_DAYS):
        raise ValidationError(
            f"a permit spans at most {MAX_PERMIT_DAYS} days; raise one per shift pattern",
            code="bad_permit_times",
        )
    bounded_int(fire_watch_minutes, "fire_watch_minutes", minimum=0, maximum=480)
    if kind == "hot_works" and fire_watch_minutes < MIN_FIRE_WATCH_MINUTES:
        raise ValidationError(
            f"hot works demand a fire watch of at least {MIN_FIRE_WATCH_MINUTES} minutes",
            code="fire_watch_required",
        )
    if kind != "hot_works" and fire_watch_minutes != 0:
        raise ValidationError("only hot works carry a fire watch", code="fire_watch_not_applicable")
    clean_isolations = clean_text(isolations, "isolations", max_length=1000, allow_empty=True)
    clean_precautions = clean_text(precautions, "precautions", max_length=1000, allow_empty=True)
    if kind in ISOLATION_PERMIT_KINDS and not clean_isolations:
        raise ValidationError(
            f"{kind} permits must state their isolations", code="isolations_required"
        )
    if kind in PRECAUTION_PERMIT_KINDS and not clean_precautions:
        raise ValidationError(
            f"{kind} permits must state their precautions", code="precautions_required"
        )
    with mutate(conn):
        company = _company_record(conn, company_code)
        if company["status"] != "approved":
            raise StateError(
                f"company {company['code']} is {company['status']}; no new permits",
                code="contractor_not_approved",
            )
        if conn.execute(
            "SELECT id FROM contractor_permits WHERE code = ?", (permit_code,)
        ).fetchone():
            raise ConflictError(
                f"permit {permit_code} already exists", code="contractor_permit_exists"
            )
        cursor = conn.execute(
            "INSERT INTO contractor_permits (code, company_id, area, kind,"
            " description, starts_at, ends_at, isolations, precautions,"
            " fire_watch_minutes) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                permit_code,
                company["id"],
                clean_text(area, "area", max_length=120),
                kind,
                clean_text(description, "description", max_length=1000),
                format_datetime(starts),
                format_datetime(ends),
                clean_isolations,
                clean_precautions,
                fire_watch_minutes,
            ),
        )
        audit.record(
            conn,
            actor,
            "contractor.permit_add",
            "contractor_permit",
            int(cursor.lastrowid or 0),
            {"code": permit_code, "company": company["code"], "kind": kind},
        )
    return get_permit(conn, permit_code)


def get_permit(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """One permit with its named workers and attendance counts."""
    permit = _permit_record(conn, code)
    workers = _permit_workers(conn, int(permit["id"]))
    permit["workers"] = workers
    permit["worker_codes"] = [str(item["worker_code"]) for item in workers]
    for attendance in ("named", "signed_in", "signed_out", "no_show"):
        permit[f"{attendance}_count"] = sum(
            1 for item in workers if item["attendance"] == attendance
        )
    starts = parse_datetime(str(permit["starts_at"]), "starts_at")
    ends = parse_datetime(str(permit["ends_at"]), "ends_at")
    permit["minutes"] = int((ends - starts).total_seconds()) // 60
    permit["early_finish"] = bool(
        permit["actual_ends_at"] and str(permit["actual_ends_at"]) < str(permit["ends_at"])
    )
    permit["overrun_minutes"] = 0
    if permit["actual_ends_at"]:
        actual = parse_datetime(str(permit["actual_ends_at"]), "actual_ends_at")
        permit["overrun_minutes"] = max(0, int((actual - ends).total_seconds()) // 60)
    return permit


def list_permits(
    conn: sqlite3.Connection,
    *,
    company_code: str | None = None,
    status: str | None = None,
    kind: str | None = None,
    area: str | None = None,
) -> list[dict[str, Any]]:
    """Permits in window order, optionally filtered."""
    if status is not None:
        choice(status, PERMIT_STATUSES, "status")
    if kind is not None:
        choice(kind, PERMIT_KINDS, "kind")
    clauses: list[str] = []
    params: list[Any] = []
    if company_code is not None:
        clauses.append("company_id = ?")
        params.append(_company_record(conn, company_code)["id"])
    if status is not None:
        clauses.append("status = ?")
        params.append(status)
    if kind is not None:
        clauses.append("kind = ?")
        params.append(kind)
    if area is not None:
        clauses.append("lower(area) = lower(?)")
        params.append(clean_text(area, "area", max_length=120))
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"SELECT code FROM contractor_permits {where} ORDER BY starts_at, code", params
    ).fetchall()
    return [get_permit(conn, str(row["code"])) for row in rows]


def _draft_permit(conn: sqlite3.Connection, code: str, verb: str) -> dict[str, Any]:
    permit = _permit_record(conn, code)
    if permit["status"] != "draft":
        raise StateError(
            f"permit {permit['code']} is {permit['status']}; workers are {verb}"
            " only while it is a draft",
            code="bad_contractor_permit_transition",
        )
    return permit


def add_permit_worker(
    conn: sqlite3.Connection, actor: str, permit_code: str, worker_code: str
) -> dict[str, Any]:
    """Name one of the company's workers on a draft permit."""
    actor = require_actor(actor)
    with mutate(conn):
        permit = _draft_permit(conn, permit_code, "named")
        worker = _worker_record(conn, worker_code)
        if int(worker["company_id"]) != int(permit["company_id"]):
            raise ConflictError(
                f"worker {worker['code']} belongs to {worker['company_code']},"
                f" not {permit['company_code']}",
                code="contractor_worker_company_mismatch",
            )
        starts = parse_datetime(str(permit["starts_at"]), "starts_at")
        ends = parse_datetime(str(permit["ends_at"]), "ends_at")
        _check_worker_eligible(worker, str(permit["kind"]), starts, ends)
        clash = conn.execute(
            "SELECT id FROM contractor_permit_workers WHERE permit_id = ? AND worker_id = ?",
            (permit["id"], worker["id"]),
        ).fetchone()
        if clash is not None:
            raise ConflictError(
                f"worker {worker['code']} is already named on permit {permit['code']}",
                code="contractor_worker_named",
            )
        cursor = conn.execute(
            "INSERT INTO contractor_permit_workers (permit_id, worker_id) VALUES (?, ?)",
            (permit["id"], worker["id"]),
        )
        audit.record(
            conn,
            actor,
            "contractor.permit_worker_add",
            "contractor_permit",
            int(permit["id"]),
            {"code": permit["code"], "worker": worker["code"], "row": int(cursor.lastrowid or 0)},
        )
    return get_permit(conn, permit_code)


def remove_permit_worker(
    conn: sqlite3.Connection, actor: str, permit_code: str, worker_code: str
) -> dict[str, Any]:
    """Strike a named worker from a draft permit."""
    actor = require_actor(actor)
    with mutate(conn):
        permit = _draft_permit(conn, permit_code, "struck")
        worker = _worker_record(conn, worker_code)
        cursor = conn.execute(
            "DELETE FROM contractor_permit_workers WHERE permit_id = ? AND worker_id = ?",
            (permit["id"], worker["id"]),
        )
        if cursor.rowcount == 0:
            raise NotFoundError(
                f"worker {worker['code']} is not named on permit {permit['code']}",
                code="contractor_worker_not_named",
            )
        audit.record(
            conn,
            actor,
            "contractor.permit_worker_remove",
            "contractor_permit",
            int(permit["id"]),
            {"code": permit["code"], "worker": worker["code"]},
        )
    return get_permit(conn, permit_code)


def issue_permit(conn: sqlite3.Connection, actor: str, code: str, *, at: str) -> dict[str, Any]:
    """Issue a draft permit, judging every compliance rule now."""
    actor = require_actor(actor)
    moment = parse_datetime(at, "at")
    with mutate(conn):
        permit = _permit_record(conn, code)
        if permit["status"] != "draft":
            raise StateError(
                f"permit {permit['code']} is {permit['status']} and cannot be issued",
                code="bad_contractor_permit_transition",
            )
        starts = parse_datetime(str(permit["starts_at"]), "starts_at")
        ends = parse_datetime(str(permit["ends_at"]), "ends_at")
        if moment >= ends:
            raise ValidationError(
                "a permit cannot issue once its window has ended", code="bad_issue_time"
            )
        company = _company_record(conn, str(permit["company_code"]))
        if company["status"] != "approved":
            raise StateError(
                f"company {company['code']} is {company['status']}; the permit cannot issue",
                code="contractor_not_approved",
            )
        named = _permit_workers(conn, int(permit["id"]))
        if not named:
            raise StateError(
                f"permit {permit['code']} names no workers; name at least one before issue",
                code="contractor_permit_no_workers",
            )
        _check_documents_cover(conn, company, str(permit["kind"]), starts, ends)
        for entry in named:
            worker = _worker_record(conn, str(entry["worker_code"]))
            _check_worker_eligible(worker, str(permit["kind"]), starts, ends)
        for other in _live_permits(conn):
            if not _overlaps(other, starts, ends):
                continue
            if str(other["area"]).lower() == str(permit["area"]).lower() and kinds_incompatible(
                str(permit["kind"]), str(other["kind"])
            ):
                raise ConflictError(
                    f"{permit['kind']} permit {permit['code']} clashes with live"
                    f" {other['kind']} permit {other['code']} in {permit['area']}"
                    f" ({other['starts_at']} to {other['ends_at']})",
                    code="contractor_permit_area_conflict",
                )
            other_workers = {
                int(item["worker_id"]) for item in _permit_workers(conn, int(other["id"]))
            }
            shared = [entry for entry in named if int(entry["worker_id"]) in other_workers]
            if shared:
                raise ConflictError(
                    f"worker {shared[0]['worker_code']} is already named on live"
                    f" permit {other['code']} at that time",
                    code="contractor_worker_overlap",
                )
        conn.execute(
            "UPDATE contractor_permits SET status = 'issued', issued_at = ?,"
            " issued_by = ? WHERE id = ?",
            (format_datetime(moment), actor, permit["id"]),
        )
        audit.record(
            conn,
            actor,
            "contractor.permit_issue",
            "contractor_permit",
            int(permit["id"]),
            {"code": permit["code"], "at": format_datetime(moment)},
        )
    return get_permit(conn, code)


def _attendance_row(
    conn: sqlite3.Connection, permit: dict[str, Any], worker_code: str
) -> dict[str, Any]:
    worker = _worker_record(conn, worker_code)
    row = conn.execute(
        "SELECT pw.*, w.code AS worker_code FROM contractor_permit_workers pw"
        " JOIN contractor_workers w ON w.id = pw.worker_id"
        " WHERE pw.permit_id = ? AND pw.worker_id = ?",
        (permit["id"], worker["id"]),
    ).fetchone()
    if row is None:
        raise NotFoundError(
            f"worker {worker['code']} is not named on permit {permit['code']}",
            code="contractor_worker_not_named",
        )
    return dict(row)


def sign_in(
    conn: sqlite3.Connection, actor: str, permit_code: str, worker_code: str, *, at: str
) -> dict[str, Any]:
    """Sign a named worker in; the first sign-in activates the permit."""
    actor = require_actor(actor)
    moment = parse_datetime(at, "at")
    with mutate(conn):
        permit = _permit_record(conn, permit_code)
        if permit["status"] not in LIVE_PERMIT_STATUSES:
            raise StateError(
                f"permit {permit['code']} is {permit['status']}; nobody signs in under it",
                code="bad_contractor_permit_transition",
            )
        if permit["company_status"] != "approved":
            raise StateError(
                f"company {permit['company_code']} is {permit['company_status']};"
                " its workers may not sign in",
                code="contractor_not_approved",
            )
        entry = _attendance_row(conn, permit, worker_code)
        if entry["attendance"] != "named":
            raise StateError(
                f"worker {entry['worker_code']} is {entry['attendance']} on"
                f" permit {permit['code']}",
                code="bad_contractor_attendance",
            )
        worker = _worker_record(conn, worker_code)
        if worker["status"] != "active":
            raise StateError(
                f"worker {worker['code']} is {worker['status']}",
                code="contractor_worker_not_active",
            )
        starts = parse_datetime(str(permit["starts_at"]), "starts_at")
        ends = parse_datetime(str(permit["ends_at"]), "ends_at")
        if moment < starts - timedelta(minutes=SIGN_IN_EARLY_MINUTES) or moment >= ends:
            raise ValidationError(
                f"sign-in must fall inside the permit window {permit['starts_at']}"
                f" to {permit['ends_at']} (up to {SIGN_IN_EARLY_MINUTES} minutes early)",
                code="bad_sign_in_time",
            )
        conn.execute(
            "UPDATE contractor_permit_workers SET attendance = 'signed_in',"
            " signed_in_at = ? WHERE id = ?",
            (format_datetime(moment), entry["id"]),
        )
        if permit["status"] == "issued":
            conn.execute(
                "UPDATE contractor_permits SET status = 'active' WHERE id = ?", (permit["id"],)
            )
        audit.record(
            conn,
            actor,
            "contractor.permit_sign_in",
            "contractor_permit",
            int(permit["id"]),
            {"code": permit["code"], "worker": entry["worker_code"], "at": format_datetime(moment)},
        )
    return get_permit(conn, permit_code)


def sign_out(
    conn: sqlite3.Connection, actor: str, permit_code: str, worker_code: str, *, at: str
) -> dict[str, Any]:
    """Sign a worker out; running past the window end is recorded."""
    actor = require_actor(actor)
    moment = parse_datetime(at, "at")
    with mutate(conn):
        permit = _permit_record(conn, permit_code)
        if permit["status"] != "active":
            raise StateError(
                f"permit {permit['code']} is {permit['status']}; nobody is signed in under it",
                code="bad_contractor_permit_transition",
            )
        entry = _attendance_row(conn, permit, worker_code)
        if entry["attendance"] != "signed_in":
            raise StateError(
                f"worker {entry['worker_code']} is {entry['attendance']} on"
                f" permit {permit['code']}, not signed in",
                code="bad_contractor_attendance",
            )
        if moment <= parse_datetime(str(entry["signed_in_at"]), "signed_in_at"):
            raise ValidationError("sign-out must follow sign-in", code="bad_sign_out_time")
        conn.execute(
            "UPDATE contractor_permit_workers SET attendance = 'signed_out',"
            " signed_out_at = ? WHERE id = ?",
            (format_datetime(moment), entry["id"]),
        )
        audit.record(
            conn,
            actor,
            "contractor.permit_sign_out",
            "contractor_permit",
            int(permit["id"]),
            {"code": permit["code"], "worker": entry["worker_code"], "at": format_datetime(moment)},
        )
    return get_permit(conn, permit_code)


def mark_no_show(
    conn: sqlite3.Connection, actor: str, permit_code: str, worker_code: str, *, at: str
) -> dict[str, Any]:
    """Record that a named worker never arrived for the permit."""
    actor = require_actor(actor)
    moment = parse_datetime(at, "at")
    with mutate(conn):
        permit = _permit_record(conn, permit_code)
        if permit["status"] not in LIVE_PERMIT_STATUSES:
            raise StateError(
                f"permit {permit['code']} is {permit['status']}; no-shows belong to live permits",
                code="bad_contractor_permit_transition",
            )
        entry = _attendance_row(conn, permit, worker_code)
        if entry["attendance"] != "named":
            raise StateError(
                f"worker {entry['worker_code']} is {entry['attendance']} on"
                f" permit {permit['code']}, not awaiting arrival",
                code="bad_contractor_attendance",
            )
        if moment < parse_datetime(str(permit["starts_at"]), "starts_at"):
            raise ValidationError(
                "a no-show is marked once the permit window has started", code="bad_no_show_time"
            )
        conn.execute(
            "UPDATE contractor_permit_workers SET attendance = 'no_show' WHERE id = ?",
            (entry["id"],),
        )
        audit.record(
            conn,
            actor,
            "contractor.permit_no_show",
            "contractor_permit",
            int(permit["id"]),
            {"code": permit["code"], "worker": entry["worker_code"], "at": format_datetime(moment)},
        )
    return get_permit(conn, permit_code)


def complete_permit(conn: sqlite3.Connection, actor: str, code: str, *, at: str) -> dict[str, Any]:
    """Complete a permit once everybody is accounted for.

    Completion demands every named worker signed out or no-show, and
    for hot works the fire watch must have elapsed after the last
    actual sign-out -- the watch, not the paperwork, sets the time.
    An issued permit whose workers all no-showed completes from
    ``issued`` with the completion moment as its actual end.
    """
    actor = require_actor(actor)
    moment = parse_datetime(at, "at")
    with mutate(conn):
        permit = _permit_record(conn, code)
        if permit["status"] not in LIVE_PERMIT_STATUSES:
            raise StateError(
                f"permit {permit['code']} is {permit['status']} and cannot complete",
                code="bad_contractor_permit_transition",
            )
        workers = _permit_workers(conn, int(permit["id"]))
        outstanding = [item for item in workers if item["attendance"] in ("named", "signed_in")]
        if outstanding:
            names = ", ".join(
                f"{item['worker_code']} ({item['attendance']})" for item in outstanding
            )
            raise StateError(
                f"permit {permit['code']} cannot complete; still unaccounted: {names}",
                code="contractor_permit_workers_outstanding",
            )
        sign_outs = [str(item["signed_out_at"]) for item in workers if item["signed_out_at"]]
        actual_end = max(sign_outs) if sign_outs else format_datetime(moment)
        if format_datetime(moment) < actual_end:
            raise ValidationError(
                "completion cannot precede the last sign-out", code="bad_completion_time"
            )
        if permit["kind"] == "hot_works" and sign_outs:
            watch_until = parse_datetime(actual_end, "actual_ends_at") + timedelta(
                minutes=int(permit["fire_watch_minutes"])
            )
            if moment < watch_until:
                raise StateError(
                    f"hot-works fire watch runs until {format_datetime(watch_until)}"
                    f" ({permit['fire_watch_minutes']} minutes after the last sign-out"
                    f" at {actual_end}); the permit cannot complete before then",
                    code="fire_watch_not_elapsed",
                )
        conn.execute(
            "UPDATE contractor_permits SET status = 'completed', completed_at = ?,"
            " actual_ends_at = ? WHERE id = ?",
            (format_datetime(moment), actual_end, permit["id"]),
        )
        audit.record(
            conn,
            actor,
            "contractor.permit_complete",
            "contractor_permit",
            int(permit["id"]),
            {"code": permit["code"], "at": format_datetime(moment), "actual_ends_at": actual_end},
        )
    return get_permit(conn, code)


def cancel_permit(
    conn: sqlite3.Connection, actor: str, code: str, *, reason: str = ""
) -> dict[str, Any]:
    """Cancel a draft or issued permit (active only once emptied)."""
    actor = require_actor(actor)
    clean_reason = clean_text(reason, "reason", max_length=500, allow_empty=True)
    with mutate(conn):
        permit = _permit_record(conn, code)
        if permit["status"] not in ("draft", "issued", "active"):
            raise StateError(
                f"permit {permit['code']} is {permit['status']} and cannot be cancelled",
                code="bad_contractor_permit_transition",
            )
        if permit["status"] == "active":
            on_site = [
                item
                for item in _permit_workers(conn, int(permit["id"]))
                if item["attendance"] == "signed_in"
            ]
            if on_site:
                names = ", ".join(str(item["worker_code"]) for item in on_site)
                raise StateError(
                    f"permit {permit['code']} still has workers signed in ({names});"
                    " sign them out before cancelling",
                    code="contractor_permit_workers_on_site",
                )
        conn.execute(
            "UPDATE contractor_permits SET status = 'cancelled', cancel_reason = ?" " WHERE id = ?",
            (clean_reason, permit["id"]),
        )
        audit.record(
            conn,
            actor,
            "contractor.permit_cancel",
            "contractor_permit",
            int(permit["id"]),
            {"code": permit["code"], "reason": clean_reason},
        )
    return get_permit(conn, code)


def expire_permit(conn: sqlite3.Connection, actor: str, code: str, *, at: str) -> dict[str, Any]:
    """Expire an issued permit whose window passed unused."""
    actor = require_actor(actor)
    moment = parse_datetime(at, "at")
    with mutate(conn):
        permit = _permit_record(conn, code)
        if permit["status"] != "issued":
            raise StateError(
                f"permit {permit['code']} is {permit['status']}; only an issued,"
                " never-activated permit expires",
                code="bad_contractor_permit_transition",
            )
        if moment <= parse_datetime(str(permit["ends_at"]), "ends_at"):
            raise ValidationError(
                "a permit expires only once its window has passed", code="bad_expiry_time"
            )
        conn.execute(
            "UPDATE contractor_permits SET status = 'expired' WHERE id = ?", (permit["id"],)
        )
        audit.record(
            conn,
            actor,
            "contractor.permit_expire",
            "contractor_permit",
            int(permit["id"]),
            {"code": permit["code"], "at": format_datetime(moment)},
        )
    return get_permit(conn, code)


# ------------------------------------------------------------------ reports


def _document_state(document: dict[str, Any] | None, on: date) -> str:
    if document is None:
        return "missing"
    if on.isoformat() < str(document["valid_from_on"]):
        return "not_yet_valid"
    if on.isoformat() > str(document["valid_to_on"]):
        return "expired"
    minimum = MINIMUM_COVER_CENTS.get(str(document["kind"]))
    if minimum is not None and int(document["coverage_cents"]) < minimum:
        return "underinsured"
    return "valid"


def _company_compliance(
    conn: sqlite3.Connection, company: dict[str, Any], on: date
) -> dict[str, Any]:
    documents = _current_documents(conn, int(company["id"]))
    states = {kind: _document_state(documents.get(kind), on) for kind in REQUIRED_DOCUMENT_KINDS}
    workers = [item for item in list_workers(conn, company_code=str(company["code"]))]
    active = [item for item in workers if item["status"] == "active"]
    inducted = [
        item
        for item in active
        if item["induction_on"]
        and str(item["induction_on"]) <= on.isoformat() <= str(item["induction_expires_on"])
    ]
    card_expired = [
        item
        for item in active
        if item["card_number"] and on.isoformat() > str(item["card_expires_on"])
    ]
    permits = list_permits(conn, company_code=str(company["code"]))
    return {
        "company_code": company["code"],
        "company_name": company["name"],
        "trade": company["trade"],
        "status": company["status"],
        "document_states": states,
        "valid_kinds": [kind for kind, state in states.items() if state == "valid"],
        "missing_kinds": [kind for kind, state in states.items() if state == "missing"],
        "expired_kinds": [kind for kind, state in states.items() if state == "expired"],
        "underinsured_kinds": [kind for kind, state in states.items() if state == "underinsured"],
        "licence_state": _document_state(documents.get("licence"), on),
        "workers": len(workers),
        "active_workers": len(active),
        "inducted_workers": len(inducted),
        "card_expired_workers": len(card_expired),
        "permits": len(permits),
        "live_permits": sum(1 for item in permits if item["status"] in LIVE_PERMIT_STATUSES),
        "completed_permits": sum(1 for item in permits if item["status"] == "completed"),
        "compliant": all(state == "valid" for state in states.values()),
    }


def compliance_report(conn: sqlite3.Connection, *, as_of: str) -> dict[str, Any]:
    """Per-company document, worker and permit compliance."""
    on = parse_date(as_of, "as_of")
    companies = [
        _company_compliance(conn, company, on)
        for company in list_companies(conn)
        if company["status"] != "removed"
    ]
    noncompliant = [
        item for item in companies if item["status"] == "approved" and not item["compliant"]
    ]
    return {
        "as_of": on.isoformat(),
        "companies": companies,
        "company_count": len(companies),
        "compliant_count": sum(1 for item in companies if item["compliant"]),
        "noncompliant_approved": len(noncompliant),
    }


def expiry_report(conn: sqlite3.Connection, *, as_of: str, within_days: int = 30) -> dict[str, Any]:
    """Current documents and inductions expiring inside a window."""
    on = parse_date(as_of, "as_of")
    bounded_int(within_days, "within_days", minimum=0, maximum=365)
    horizon = on + timedelta(days=within_days)
    documents = []
    for document in list_documents(conn, status="current"):
        if document["company_status"] == "removed":
            continue
        expires = parse_date(str(document["valid_to_on"]), "valid_to_on")
        if expires <= horizon:
            item = dict(document)
            item["days_left"] = (expires - on).days
            item["expired"] = expires < on
            documents.append(item)
    inductions = []
    for worker in list_workers(conn, status="active"):
        if worker["company_status"] == "removed":
            continue
        if worker["induction_expires_on"] is None:
            item = dict(worker)
            item["days_left"] = None
            item["expired"] = True
            inductions.append(item)
            continue
        expires = parse_date(str(worker["induction_expires_on"]), "induction_expires_on")
        if expires <= horizon:
            item = dict(worker)
            item["days_left"] = (expires - on).days
            item["expired"] = expires < on
            inductions.append(item)
    return {
        "as_of": on.isoformat(),
        "within_days": within_days,
        "documents": documents,
        "document_count": len(documents),
        "expired_documents": sum(1 for item in documents if item["expired"]),
        "inductions": inductions,
        "induction_count": len(inductions),
    }


def permit_board(conn: sqlite3.Connection, *, at: str) -> dict[str, Any]:
    """The day's permits at a moment, area conflicts re-checked."""
    moment = parse_datetime(at, "at")
    day_start = datetime(moment.year, moment.month, moment.day)
    day_end = day_start + timedelta(days=1)
    rows = []
    for permit in list_permits(conn):
        if permit["status"] not in ("issued", "active", "completed"):
            continue
        if not _overlaps(permit, day_start, day_end):
            continue
        entry = dict(permit)
        entry["live_now"] = permit["status"] in LIVE_PERMIT_STATUSES and str(
            permit["starts_at"]
        ) <= format_datetime(moment) < str(permit["ends_at"])
        entry["overdue"] = permit["status"] == "active" and str(
            permit["ends_at"]
        ) < format_datetime(moment)
        entry["never_signed_in"] = permit["status"] == "issued" and str(
            permit["starts_at"]
        ) < format_datetime(moment)
        rows.append(entry)
    live = [item for item in rows if item["status"] in LIVE_PERMIT_STATUSES]
    conflicts = 0
    for entry in rows:
        entry["conflicts_with"] = []
    for index, first in enumerate(live):
        for second in live[index + 1 :]:
            if str(first["area"]).lower() != str(second["area"]).lower():
                continue
            if not _overlaps(
                first,
                parse_datetime(str(second["starts_at"]), "starts_at"),
                parse_datetime(str(second["ends_at"]), "ends_at"),
            ):
                continue
            if kinds_incompatible(str(first["kind"]), str(second["kind"])):
                conflicts += 1
                first["conflicts_with"].append(second["code"])
                second["conflicts_with"].append(first["code"])
    return {
        "at": format_datetime(moment),
        "on": moment.date().isoformat(),
        "permits": rows,
        "permit_count": len(rows),
        "live_now": sum(1 for item in rows if item["live_now"]),
        "workers_on_site": sum(int(item["signed_in_count"]) for item in rows),
        "overdue": sum(1 for item in rows if item["overdue"]),
        "never_signed_in": sum(1 for item in rows if item["never_signed_in"]),
        "area_conflicts": conflicts,
    }


def digest(conn: sqlite3.Connection, *, at: str) -> dict[str, Any]:
    """One-screen contractor position needing attention."""
    moment = parse_datetime(at, "at")
    expiries = expiry_report(conn, as_of=moment.date().isoformat(), within_days=30)
    compliance = compliance_report(conn, as_of=moment.date().isoformat())
    live = _live_permits(conn)
    suspended_live = [
        item
        for item in live
        if _company_record(conn, str(item["company_code"]))["status"] != "approved"
    ]
    never_signed = [
        item
        for item in live
        if item["status"] == "issued" and str(item["starts_at"]) < format_datetime(moment)
    ]
    overdue = [
        item
        for item in live
        if item["status"] == "active" and str(item["ends_at"]) < format_datetime(moment)
    ]
    on_site = conn.execute(
        "SELECT COUNT(*) AS n FROM contractor_permit_workers WHERE attendance = 'signed_in'"
    ).fetchone()["n"]
    attention = (
        int(expiries["document_count"])
        + int(expiries["induction_count"])
        + len(suspended_live)
        + len(never_signed)
        + len(overdue)
        + int(compliance["noncompliant_approved"])
    )
    return {
        "at": format_datetime(moment),
        "approved_companies": len(list_companies(conn, status="approved")),
        "suspended_companies": len(list_companies(conn, status="suspended")),
        "live_permits": len(live),
        "workers_on_site": int(on_site),
        "expiring_documents": int(expiries["document_count"]),
        "expired_documents": int(expiries["expired_documents"]),
        "induction_attention": int(expiries["induction_count"]),
        "noncompliant_approved": int(compliance["noncompliant_approved"]),
        "suspended_live_permits": len(suspended_live),
        "never_signed_in": len(never_signed),
        "overdue_active": len(overdue),
        "attention_count": attention,
    }
