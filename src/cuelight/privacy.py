"""Privacy and data-protection governance for patron personal data.

Distinct from ``patron`` (service cases), ``marketing`` (campaigns) and
``access`` (accessibility services): here the question is whether the
house may hold, use, share and keep personal data at all, and what it
must do when a person asks, objects, or something goes wrong.

The register side is **processing activities** (purpose, lawful basis,
data categories, retention) worked by **data processors** under a
signed data-processing agreement (DPA); a processor cannot go active
without one, and a transfer abroad needs a mechanism (adequacy,
standard clauses or a derogation). An activity processing
special-category data, or at large scale, cannot activate without an
approved **data protection impact assessment** (DPIA) whose author is
not its approver and whose approval has not aged past its review
date; an activity on the consent basis must name the consent purpose
it relies on. Retention is arithmetic, not vibes: a record created on
a date falls due for disposal that date plus the activity's retention
months, clamped to the end of a shorter month.

The person side is **consents** (one live grant per person and
purpose; refreshing supersedes, withdrawing keeps the history),
**suppression entries** (an opt-out, complaint, deceased or legal
entry beats any consent, however fresh), and **subject requests**
(access, erasure, rectification, portability, restriction,
objection) answered within thirty days of receipt, extendable once
by sixty days if the extension is recorded before the due date with
a reason. Identity must be verified before a request is fulfilled,
erasure is blocked by an active **legal hold** or a recorded
retention obligation, and a fee may only be charged for a manifestly
unfounded or repeat request. **Disposal reviews** record what
happened to records that fell due; deleting or anonymising under a
legal hold is refused, retaining needs a reason and a next review
within twelve months. **Data breaches** run on a seventy-two-hour
regulator clock from discovery: lateness is computed, not asserted,
subjects must be told before a high-risk breach closes, and no
breach closes without containment, a root cause and lessons.

Reports: the activity register with every gate currently failing,
overdue subject requests, the breach clock, consent summary by
purpose (granted, withdrawn, stale, suppressed), the processor and
DPA horizon, and retention/disposal falling due. Money (the rare
request fee) is integer USD cents.
"""

from __future__ import annotations

import calendar
import re
import sqlite3
from collections.abc import Callable
from datetime import date, datetime, timedelta
from typing import Any

from cuelight import audit, people, records
from cuelight.db import mutate, row_dict
from cuelight.errors import ConflictError, NotFoundError, StateError, ValidationError
from cuelight.validation import (
    bounded_int,
    clean_code,
    clean_email,
    clean_text,
    format_datetime,
    parse_date,
    parse_datetime,
)
from cuelight.validation import choice as _choice

PROCESSOR_STATUSES = ("prospect", "active", "suspended", "retired")
DPA_STATUSES = ("none", "sent", "signed", "expired")
TRANSFER_MECHANISMS = ("none", "adequacy", "scc", "derogation")
# Processing in these countries needs no transfer mechanism; anywhere
# else a mechanism must be recorded before the processor goes active.
DOMESTIC_COUNTRIES = ("GB",)
LAWFUL_BASES = (
    "consent",
    "contract",
    "legal_obligation",
    "vital_interests",
    "public_task",
    "legitimate_interests",
)
DATA_CATEGORIES = (
    "identity",
    "contact",
    "financial",
    "ticketing",
    "health",
    "accessibility",
    "image",
    "behavioural",
    "employment",
    "other",
)
ACTIVITY_STATUSES = ("draft", "active", "retired")
DPIA_STATUSES = ("draft", "submitted", "approved", "rejected")
RISK_LEVELS = ("low", "medium", "high")
CONSENT_PURPOSES = (
    "marketing_email",
    "marketing_sms",
    "marketing_post",
    "photo_use",
    "research",
)
CONSENT_STATUSES = ("granted", "withdrawn", "superseded")
# Which suppression channel guards each consent purpose, if any.
PURPOSE_CHANNELS: dict[str, str | None] = {
    "marketing_email": "email",
    "marketing_sms": "sms",
    "marketing_post": "post",
    "photo_use": None,
    "research": None,
}
SUPPRESSION_CHANNELS = ("email", "sms", "post")
SUPPRESSION_REASONS = ("opt_out", "complaint", "deceased", "gone_away", "legal")
# Entries recorded for these reasons can never be lifted by hand.
UNLIFTABLE_REASONS = ("deceased", "legal")
REQUEST_KINDS = (
    "access",
    "erasure",
    "rectification",
    "portability",
    "restriction",
    "objection",
)
REQUEST_STATUSES = (
    "received",
    "verifying",
    "in_progress",
    "fulfilled",
    "refused",
    "withdrawn",
)
OPEN_REQUEST_STATUSES = ("received", "verifying", "in_progress")
HOLD_STATUSES = ("active", "released")
DISPOSAL_ACTIONS = ("deleted", "anonymised", "retained_with_reason")
BREACH_KINDS = ("confidentiality", "integrity", "availability")
BREACH_STATUSES = ("open", "contained", "notified", "closed")

REQUEST_DUE_DAYS = 30
REQUEST_EXTENSION_DAYS = 60
BREACH_REGULATOR_HOURS = 72
CONSENT_STALE_MONTHS = 24
DPIA_REVIEW_MONTHS = 12
PROCESSOR_REVIEW_MONTHS = 12
MAX_MONEY_CENTS = 10_000_000_000
_COUNTRY_RE = re.compile(r"^[A-Z]{2}$")
_PHONE_RE = re.compile(r"^\+?\d{7,15}$")


def add_months(day: date, months: int) -> date:
    """Add calendar months, clamping the day to a shorter month's end."""
    total = day.year * 12 + (day.month - 1) + months
    year, month = divmod(total, 12)
    month += 1
    last = calendar.monthrange(year, month)[1]
    return date(year, month, min(day.day, last))


def retention_due_on(created_on: str, retention_months: int) -> str:
    """When a record created on a date falls due under a retention rule."""
    months = bounded_int(retention_months, "retention_months", minimum=1, maximum=1200)
    return add_months(parse_date(created_on, "created_on"), months).isoformat()


def consent_stale_on(captured_on: str) -> str:
    """The date a consent grant goes stale and needs refreshing."""
    return add_months(parse_date(captured_on, "captured_on"), CONSENT_STALE_MONTHS).isoformat()


def breach_deadline(discovered_at: str) -> str:
    """The regulator deadline: seventy-two hours after discovery."""
    discovered = parse_datetime(discovered_at, "discovered_at")
    return format_datetime(discovered + timedelta(hours=BREACH_REGULATOR_HOURS))


def normalise_suppression_value(channel: str, value: str) -> str:
    """Normalise a suppression value so matching cannot be dodged.

    Emails lower-case, phone numbers keep only digits and a leading
    ``+``, postal values collapse case and whitespace.
    """
    _choice(channel, SUPPRESSION_CHANNELS, "channel")
    if channel == "email":
        return clean_email(value, "value")
    if channel == "sms":
        compact = re.sub(r"[\s\-()]+", "", value.strip())
        if not _PHONE_RE.match(compact):
            raise ValidationError(
                "value must be a phone number of 7-15 digits, optional leading +",
                code="bad_phone",
            )
        return compact
    text = " ".join(value.strip().lower().split())
    if not text:
        raise ValidationError("value must not be empty", code="empty_field")
    if len(text) > 200:
        raise ValidationError("value must be at most 200 characters", code="field_too_long")
    return text


# Explicit allowlists for the SQL identifiers this
# module interpolates (see cuelight.records).
_CODE_TABLES = frozenset(
    {
        "data_breaches",
        "data_processors",
        "disposal_reviews",
        "legal_holds",
        "privacy_dpias",
        "processing_activities",
        "subject_requests",
    }
)
_LIST_FROM = frozenset(
    {
        "data_breaches",
        "data_processors",
        "disposal_reviews",
        "legal_holds",
        "privacy_consents",
        "privacy_dpias",
        "processing_activities",
        "subject_requests",
        "suppression_entries",
    }
)
_LIST_ORDERS = frozenset(
    {
        "channel, value, added_on",
        "code",
        "due_on, code",
        "person_id, purpose, captured_on, id",
        "placed_on, code",
        "regulator_deadline_at, code",
        "reviewed_on, code",
    }
)
_LIST_ID_COLUMNS = frozenset({"id"})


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


def _by_code(
    conn: sqlite3.Connection, table: str, code: str, label: str, field: str
) -> dict[str, Any]:
    """Fetch by code from an allowlisted table (see records)."""
    return records.by_code(conn, table, code, label, allowed=_CODE_TABLES, field=field)


def _check_unique(conn: sqlite3.Connection, table: str, code: str, label: str) -> None:
    """Refuse a duplicate code in an allowlisted table."""
    records.check_unique(conn, table, code, label, allowed=_CODE_TABLES)


def _country(value: str) -> str:
    country = value.strip().upper()
    if not _COUNTRY_RE.match(country):
        raise ValidationError(
            "country must be a two-letter code such as GB, DE or US", code="bad_country"
        )
    return country


def _categories(value: str) -> str:
    parts = [part.strip() for part in value.split(",") if part.strip()]
    if not parts:
        raise ValidationError("data_categories must name at least one category", code="empty_field")
    for part in parts:
        _choice(part, DATA_CATEGORIES, "data_categories")
    if len(set(parts)) != len(parts):
        raise ValidationError("data_categories must not repeat a category", code="duplicate")
    return ",".join(parts)


# ---------------------------------------------------------------- processors


def _processor_view(conn: sqlite3.Connection, processor_id: int) -> dict[str, Any]:
    row = conn.execute("SELECT * FROM data_processors WHERE id = ?", (processor_id,)).fetchone()
    view = row_dict(row)
    if view is None:
        raise NotFoundError(f"processor #{processor_id} does not exist", code="processor_not_found")
    counts = conn.execute(
        "SELECT COALESCE(SUM(status = 'active'), 0) AS active,"
        " COUNT(*) AS total FROM processing_activities WHERE processor_id = ?",
        (processor_id,),
    ).fetchone()
    view["activities"] = int(counts["total"])
    view["activities_active"] = int(counts["active"])
    view["transfer_required"] = view["country"] not in DOMESTIC_COUNTRIES
    return view


def get_processor(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """Fetch one data processor by code."""
    row = _by_code(conn, "data_processors", code, "processor", "processor code")
    return _processor_view(conn, int(row["id"]))


def create_processor(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    vendor: str,
    service: str,
    country: str = "GB",
    transfer_mechanism: str = "none",
    sub_processors: int = 0,
    notes: str = "",
) -> dict[str, Any]:
    """Record a prospective processor; it starts inactive, DPA unsigned."""
    processor_code = clean_code(code, "processor code")
    home = _country(country)
    mechanism = _choice(transfer_mechanism, TRANSFER_MECHANISMS, "transfer_mechanism")
    if home in DOMESTIC_COUNTRIES and mechanism != "none":
        raise ValidationError(
            "a domestic processor needs no transfer mechanism", code="bad_transfer"
        )
    subs = bounded_int(sub_processors, "sub_processors", minimum=0, maximum=10000)
    with mutate(conn):
        _check_unique(conn, "data_processors", processor_code, "processor")
        cursor = conn.execute(
            "INSERT INTO data_processors (code, vendor, service, country,"
            " transfer_mechanism, sub_processors, notes) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                processor_code,
                clean_text(vendor, "vendor", max_length=160),
                clean_text(service, "service", max_length=200),
                home,
                mechanism,
                subs,
                clean_text(notes, "notes", max_length=1000, allow_empty=True),
            ),
        )
        processor_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "privacy.processor_create",
            "data_processor",
            processor_id,
            {"code": processor_code, "country": home},
        )
    return _processor_view(conn, processor_id)


def list_processors(conn: sqlite3.Connection, *, status: str | None = None) -> list[dict[str, Any]]:
    """List data processors, optionally by status."""
    clauses: list[str] = []
    params: list[Any] = []
    if status is not None:
        clauses.append("status = ?")
        params.append(_choice(status, PROCESSOR_STATUSES, "status"))
    return _list(
        conn, "data_processors", clauses, params, "code", lambda i: _processor_view(conn, i)
    )


def set_dpa(
    conn: sqlite3.Connection,
    actor: str,
    code: str,
    dpa_status: str,
    *,
    on: str,
    expires_on: str | None = None,
    review_due_on: str | None = None,
) -> dict[str, Any]:
    """Move a processor's DPA through none, sent, signed and expired.

    Signing needs an expiry after the signing date and sets the next
    review twelve months out unless one is given. Expiring a signed
    DPA under an active processor suspends the processor in the same
    step: processing without a DPA is not a state the register keeps.
    """
    processor = get_processor(conn, code)
    target = _choice(dpa_status, DPA_STATUSES, "dpa_status")
    day = parse_date(on, "on")
    current = str(processor["dpa_status"])
    allowed = {
        "none": ("sent", "signed"),
        "sent": ("signed", "none"),
        "signed": ("expired", "signed"),
        "expired": ("sent", "signed"),
    }
    if target not in allowed[current]:
        raise StateError(
            f"{processor['code']} DPA is {current}; it cannot become {target}",
            code="bad_transition",
        )
    if processor["status"] == "retired":
        raise StateError(f"{processor['code']} is retired", code="bad_transition")
    sent_on = processor["dpa_sent_on"]
    signed_on = processor["dpa_signed_on"]
    expires = processor["dpa_expires_on"]
    review_due = processor["review_due_on"]
    status = str(processor["status"])
    if target == "sent":
        sent_on, signed_on, expires = day.isoformat(), None, None
    elif target == "none":
        sent_on = None
    elif target == "signed":
        if expires_on is None:
            raise ValidationError("signing a DPA needs expires_on", code="bad_dpa")
        expiry = parse_date(expires_on, "expires_on")
        if expiry <= day:
            raise ValidationError("expires_on must follow the signing date", code="bad_range")
        signed_on, expires = day.isoformat(), expiry.isoformat()
        if review_due_on is not None:
            review = parse_date(review_due_on, "review_due_on")
            if review <= day:
                raise ValidationError("review_due_on must follow signing", code="bad_range")
            review_due = review.isoformat()
        else:
            review_due = add_months(day, PROCESSOR_REVIEW_MONTHS).isoformat()
    elif target == "expired" and status == "active":
        status = "suspended"
    with mutate(conn):
        conn.execute(
            "UPDATE data_processors SET dpa_status = ?, dpa_sent_on = ?,"
            " dpa_signed_on = ?, dpa_expires_on = ?, review_due_on = ?,"
            " status = ? WHERE id = ?",
            (target, sent_on, signed_on, expires, review_due, status, processor["id"]),
        )
        audit.record(
            conn,
            actor,
            "privacy.dpa_status",
            "data_processor",
            int(processor["id"]),
            {"code": processor["code"], "dpa_status": target, "status": status},
        )
    return _processor_view(conn, int(processor["id"]))


def set_processor_status(
    conn: sqlite3.Connection,
    actor: str,
    code: str,
    status: str,
    *,
    on: str,
    note: str = "",
    transfer_mechanism: str | None = None,
) -> dict[str, Any]:
    """Activate, suspend or retire a processor.

    Activation is the gate: a signed DPA that has not expired by the
    activation date, and a transfer mechanism when processing happens
    outside the domestic list.
    """
    processor = get_processor(conn, code)
    target = _choice(status, PROCESSOR_STATUSES, "status")
    day = parse_date(on, "on")
    current = str(processor["status"])
    allowed = {
        "prospect": ("active", "retired"),
        "active": ("suspended", "retired"),
        "suspended": ("active", "retired"),
        "retired": (),
    }
    if target not in allowed[current]:
        raise StateError(
            f"{processor['code']} is {current}; it cannot become {target}",
            code="bad_transition",
        )
    mechanism = str(processor["transfer_mechanism"])
    if transfer_mechanism is not None:
        mechanism = _choice(transfer_mechanism, TRANSFER_MECHANISMS, "transfer_mechanism")
    if target == "active":
        if processor["dpa_status"] != "signed":
            raise StateError(
                f"{processor['code']} cannot go active without a signed DPA"
                f" (DPA is {processor['dpa_status']})",
                code="dpa_required",
            )
        if str(processor["dpa_expires_on"]) < day.isoformat():
            raise StateError(
                f"{processor['code']} DPA expired on {processor['dpa_expires_on']}",
                code="dpa_expired",
            )
        if processor["country"] not in DOMESTIC_COUNTRIES and mechanism == "none":
            raise StateError(
                f"{processor['code']} processes in {processor['country']};"
                " a transfer mechanism is required",
                code="transfer_required",
            )
    if target in ("suspended", "retired") and not note.strip():
        raise ValidationError(f"{target} needs a note", code="note_required")
    with mutate(conn):
        conn.execute(
            "UPDATE data_processors SET status = ?, transfer_mechanism = ?,"
            " status_on = ?, status_note = ? WHERE id = ?",
            (
                target,
                mechanism,
                day.isoformat(),
                clean_text(note, "note", max_length=500, allow_empty=True),
                processor["id"],
            ),
        )
        audit.record(
            conn,
            actor,
            "privacy.processor_status",
            "data_processor",
            int(processor["id"]),
            {"code": processor["code"], "status": target},
        )
    return _processor_view(conn, int(processor["id"]))


def review_processor(
    conn: sqlite3.Connection, actor: str, code: str, *, on: str, note: str = ""
) -> dict[str, Any]:
    """Record a processor review; the next falls due twelve months on."""
    processor = get_processor(conn, code)
    if processor["status"] not in ("active", "suspended"):
        raise StateError(
            f"{processor['code']} is {processor['status']}; only a live processor is reviewed",
            code="bad_transition",
        )
    day = parse_date(on, "on")
    if processor["last_reviewed_on"] and day.isoformat() < str(processor["last_reviewed_on"]):
        raise ValidationError("review cannot precede the last review", code="bad_range")
    review_due = add_months(day, PROCESSOR_REVIEW_MONTHS).isoformat()
    with mutate(conn):
        conn.execute(
            "UPDATE data_processors SET last_reviewed_on = ?, review_due_on = ? WHERE id = ?",
            (day.isoformat(), review_due, processor["id"]),
        )
        audit.record(
            conn,
            actor,
            "privacy.processor_review",
            "data_processor",
            int(processor["id"]),
            {"code": processor["code"], "review_due_on": review_due, "note": note.strip()},
        )
    return _processor_view(conn, int(processor["id"]))


# ---------------------------------------------------------------- activities


def _activity_view(conn: sqlite3.Connection, activity_id: int) -> dict[str, Any]:
    row = conn.execute(
        "SELECT a.*, p.code AS processor_code, p.status AS processor_status,"
        " p.dpa_status AS processor_dpa_status, p.dpa_expires_on AS processor_dpa_expires_on"
        " FROM processing_activities a"
        " LEFT JOIN data_processors p ON p.id = a.processor_id WHERE a.id = ?",
        (activity_id,),
    ).fetchone()
    view = row_dict(row)
    if view is None:
        raise NotFoundError(f"activity #{activity_id} does not exist", code="activity_not_found")
    view["categories"] = [c for c in str(view["data_categories"]).split(",") if c]
    view["special_category"] = bool(view["special_category"])
    view["large_scale"] = bool(view["large_scale"])
    view["needs_dpia"] = bool(view["special_category"] or view["large_scale"])
    dpia = conn.execute(
        "SELECT code, status, review_due_on FROM privacy_dpias"
        " WHERE activity_id = ? ORDER BY id DESC LIMIT 1",
        (activity_id,),
    ).fetchone()
    view["latest_dpia_code"] = dpia["code"] if dpia else None
    view["latest_dpia_status"] = dpia["status"] if dpia else None
    view["dpia_review_due_on"] = dpia["review_due_on"] if dpia else None
    holds = conn.execute(
        "SELECT COUNT(*) AS n FROM legal_holds WHERE activity_id = ? AND status = 'active'",
        (activity_id,),
    ).fetchone()
    view["active_legal_holds"] = int(holds["n"])
    return view


def get_activity(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """Fetch one processing activity by code."""
    row = _by_code(conn, "processing_activities", code, "activity", "activity code")
    return _activity_view(conn, int(row["id"]))


def create_activity(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    name: str,
    purpose: str,
    lawful_basis: str,
    data_categories: str,
    retention_months: int,
    owner: str,
    special_category: bool = False,
    large_scale: bool = False,
    processor_code: str | None = None,
    consent_purpose: str | None = None,
    notes: str = "",
) -> dict[str, Any]:
    """Draft a processing activity; activation applies the gates."""
    activity_code = clean_code(code, "activity code")
    basis = _choice(lawful_basis, LAWFUL_BASES, "lawful_basis")
    categories = _categories(data_categories)
    retention = bounded_int(retention_months, "retention_months", minimum=1, maximum=1200)
    purpose_of_consent: str | None = None
    if basis == "consent":
        if consent_purpose is None:
            raise ValidationError(
                "a consent-basis activity must name its consent purpose",
                code="consent_purpose_required",
            )
        purpose_of_consent = _choice(consent_purpose, CONSENT_PURPOSES, "consent_purpose")
    elif consent_purpose is not None:
        raise ValidationError(
            "only a consent-basis activity names a consent purpose", code="bad_basis"
        )
    processor = get_processor(conn, processor_code) if processor_code else None
    with mutate(conn):
        _check_unique(conn, "processing_activities", activity_code, "activity")
        cursor = conn.execute(
            "INSERT INTO processing_activities (code, name, purpose, lawful_basis,"
            " data_categories, special_category, large_scale, retention_months,"
            " owner, processor_id, consent_purpose, notes)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                activity_code,
                clean_text(name, "name", max_length=160),
                clean_text(purpose, "purpose", max_length=500),
                basis,
                categories,
                int(special_category),
                int(large_scale),
                retention,
                clean_text(owner, "owner", max_length=120),
                int(processor["id"]) if processor else None,
                purpose_of_consent,
                clean_text(notes, "notes", max_length=1000, allow_empty=True),
            ),
        )
        activity_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "privacy.activity_create",
            "processing_activity",
            activity_id,
            {"code": activity_code, "lawful_basis": basis},
        )
    return _activity_view(conn, activity_id)


def list_activities(
    conn: sqlite3.Connection,
    *,
    status: str | None = None,
    lawful_basis: str | None = None,
) -> list[dict[str, Any]]:
    """List processing activities, optionally filtered."""
    clauses: list[str] = []
    params: list[Any] = []
    if status is not None:
        clauses.append("status = ?")
        params.append(_choice(status, ACTIVITY_STATUSES, "status"))
    if lawful_basis is not None:
        clauses.append("lawful_basis = ?")
        params.append(_choice(lawful_basis, LAWFUL_BASES, "lawful_basis"))
    return _list(
        conn, "processing_activities", clauses, params, "code", lambda i: _activity_view(conn, i)
    )


def link_processor(
    conn: sqlite3.Connection, actor: str, code: str, processor_code: str | None
) -> dict[str, Any]:
    """Point a draft activity at a processor (or clear the link).

    An active activity's processor is part of its approved shape, so
    re-pointing one means retiring and re-drafting, not a quiet edit.
    """
    activity = get_activity(conn, code)
    if activity["status"] != "draft":
        raise StateError(
            f"{activity['code']} is {activity['status']}; only a draft changes processor",
            code="bad_transition",
        )
    processor = get_processor(conn, processor_code) if processor_code else None
    with mutate(conn):
        conn.execute(
            "UPDATE processing_activities SET processor_id = ? WHERE id = ?",
            (int(processor["id"]) if processor else None, activity["id"]),
        )
        audit.record(
            conn,
            actor,
            "privacy.activity_processor",
            "processing_activity",
            int(activity["id"]),
            {"code": activity["code"], "processor": processor["code"] if processor else None},
        )
    return _activity_view(conn, int(activity["id"]))


def activity_gate_failures(
    conn: sqlite3.Connection, activity: dict[str, Any], *, on: str
) -> list[str]:
    """Every reason an activity may not (or may no longer) run, on a date.

    The same list gates activation and fills the register report, so
    an approval ageing past its review date, or a DPA expiring under
    a live activity, shows up as a failing gate rather than silence.
    """
    day = parse_date(on, "on").isoformat()
    failures: list[str] = []
    if activity["lawful_basis"] == "consent" and not activity["consent_purpose"]:
        failures.append("consent basis without a registered consent purpose")
    if activity["processor_id"] is not None:
        if activity["processor_status"] != "active":
            failures.append(
                f"processor {activity['processor_code']} is {activity['processor_status']}"
            )
        elif activity["processor_dpa_status"] != "signed":
            failures.append(
                f"processor {activity['processor_code']} DPA is"
                f" {activity['processor_dpa_status']}"
            )
        elif str(activity["processor_dpa_expires_on"]) < day:
            failures.append(
                f"processor {activity['processor_code']} DPA expired"
                f" {activity['processor_dpa_expires_on']}"
            )
    if activity["needs_dpia"]:
        approved = conn.execute(
            "SELECT code, review_due_on FROM privacy_dpias"
            " WHERE activity_id = ? AND status = 'approved'"
            " ORDER BY review_due_on DESC LIMIT 1",
            (activity["id"],),
        ).fetchone()
        if approved is None:
            failures.append("special-category or large-scale processing without an approved DPIA")
        elif str(approved["review_due_on"]) < day:
            failures.append(
                f"DPIA {approved['code']} approval review fell due {approved['review_due_on']}"
            )
    return failures


def check_activity(conn: sqlite3.Connection, code: str, *, on: str) -> dict[str, Any]:
    """Answer whether an activity's gates pass on a date, and why not."""
    activity = get_activity(conn, code)
    failures = activity_gate_failures(conn, activity, on=on)
    return {
        "activity_code": activity["code"],
        "status": activity["status"],
        "on": parse_date(on, "on").isoformat(),
        "ready": not failures,
        "reasons": failures,
    }


def activate_activity(
    conn: sqlite3.Connection, actor: str, code: str, *, on: str
) -> dict[str, Any]:
    """Activate a draft activity once every gate passes."""
    activity = get_activity(conn, code)
    if activity["status"] != "draft":
        raise StateError(
            f"{activity['code']} is {activity['status']}; only a draft activates",
            code="bad_transition",
        )
    day = parse_date(on, "on")
    failures = activity_gate_failures(conn, activity, on=on)
    if failures:
        raise StateError(
            f"{activity['code']} cannot activate: {'; '.join(failures)}", code="gate_failed"
        )
    with mutate(conn):
        conn.execute(
            "UPDATE processing_activities SET status = 'active', activated_on = ? WHERE id = ?",
            (day.isoformat(), activity["id"]),
        )
        audit.record(
            conn,
            actor,
            "privacy.activity_activate",
            "processing_activity",
            int(activity["id"]),
            {"code": activity["code"]},
        )
    return _activity_view(conn, int(activity["id"]))


def retire_activity(
    conn: sqlite3.Connection, actor: str, code: str, *, on: str, note: str = ""
) -> dict[str, Any]:
    """Retire an activity; its retention and disposal duties remain."""
    activity = get_activity(conn, code)
    if activity["status"] == "retired":
        raise StateError(f"{activity['code']} is already retired", code="bad_transition")
    day = parse_date(on, "on")
    if activity["activated_on"] and day.isoformat() < str(activity["activated_on"]):
        raise ValidationError("retirement cannot precede activation", code="bad_range")
    with mutate(conn):
        conn.execute(
            "UPDATE processing_activities SET status = 'retired', retired_on = ?,"
            " status_note = ? WHERE id = ?",
            (
                day.isoformat(),
                clean_text(note, "note", max_length=500, allow_empty=True),
                activity["id"],
            ),
        )
        audit.record(
            conn,
            actor,
            "privacy.activity_retire",
            "processing_activity",
            int(activity["id"]),
            {"code": activity["code"]},
        )
    return _activity_view(conn, int(activity["id"]))


def record_retention_due(conn: sqlite3.Connection, code: str, *, created_on: str) -> dict[str, Any]:
    """When a record under an activity falls due for disposal review."""
    activity = get_activity(conn, code)
    return {
        "activity_code": activity["code"],
        "created_on": parse_date(created_on, "created_on").isoformat(),
        "retention_months": int(activity["retention_months"]),
        "due_on": retention_due_on(created_on, int(activity["retention_months"])),
    }


# --------------------------------------------------------------------- DPIAs


def _dpia_view(conn: sqlite3.Connection, dpia_id: int) -> dict[str, Any]:
    row = conn.execute(
        "SELECT d.*, a.code AS activity_code FROM privacy_dpias d"
        " JOIN processing_activities a ON a.id = d.activity_id WHERE d.id = ?",
        (dpia_id,),
    ).fetchone()
    view = row_dict(row)
    if view is None:
        raise NotFoundError(f"DPIA #{dpia_id} does not exist", code="dpia_not_found")
    return view


def get_dpia(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """Fetch one DPIA by code."""
    row = _by_code(conn, "privacy_dpias", code, "dpia", "DPIA code")
    return _dpia_view(conn, int(row["id"]))


def create_dpia(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    activity_code: str,
    author: str | None = None,
    risk_level: str = "medium",
    mitigations: str = "",
) -> dict[str, Any]:
    """Draft a DPIA for an activity; the author defaults to the actor."""
    dpia_code = clean_code(code, "DPIA code")
    activity = get_activity(conn, activity_code)
    if activity["status"] == "retired":
        raise StateError(
            f"{activity['code']} is retired; a DPIA assesses live processing",
            code="bad_transition",
        )
    risk = _choice(risk_level, RISK_LEVELS, "risk_level")
    writer = clean_text(author if author is not None else actor, "author", max_length=120)
    with mutate(conn):
        _check_unique(conn, "privacy_dpias", dpia_code, "dpia")
        cursor = conn.execute(
            "INSERT INTO privacy_dpias (code, activity_id, author, risk_level, mitigations)"
            " VALUES (?, ?, ?, ?, ?)",
            (
                dpia_code,
                activity["id"],
                writer,
                risk,
                clean_text(mitigations, "mitigations", max_length=2000, allow_empty=True),
            ),
        )
        dpia_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "privacy.dpia_create",
            "privacy_dpia",
            dpia_id,
            {"code": dpia_code, "activity": activity["code"], "author": writer},
        )
    return _dpia_view(conn, dpia_id)


def list_dpias(
    conn: sqlite3.Connection,
    *,
    activity_code: str | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    """List DPIAs, optionally for one activity or by status."""
    clauses: list[str] = []
    params: list[Any] = []
    if activity_code is not None:
        clauses.append("activity_id = ?")
        params.append(int(get_activity(conn, activity_code)["id"]))
    if status is not None:
        clauses.append("status = ?")
        params.append(_choice(status, DPIA_STATUSES, "status"))
    return _list(conn, "privacy_dpias", clauses, params, "code", lambda i: _dpia_view(conn, i))


def submit_dpia(
    conn: sqlite3.Connection,
    actor: str,
    code: str,
    *,
    on: str,
    mitigations: str | None = None,
) -> dict[str, Any]:
    """Submit a draft DPIA; mitigations must be on the record by then."""
    dpia = get_dpia(conn, code)
    if dpia["status"] != "draft":
        raise StateError(
            f"{dpia['code']} is {dpia['status']}; only a draft submits", code="bad_transition"
        )
    day = parse_date(on, "on")
    text = str(dpia["mitigations"])
    if mitigations is not None:
        text = clean_text(mitigations, "mitigations", max_length=2000, allow_empty=True)
    if not text:
        raise ValidationError(
            "a DPIA submits with its mitigations recorded", code="mitigations_required"
        )
    with mutate(conn):
        conn.execute(
            "UPDATE privacy_dpias SET status = 'submitted', submitted_on = ?,"
            " mitigations = ? WHERE id = ?",
            (day.isoformat(), text, dpia["id"]),
        )
        audit.record(
            conn,
            actor,
            "privacy.dpia_submit",
            "privacy_dpia",
            int(dpia["id"]),
            {"code": dpia["code"]},
        )
    return _dpia_view(conn, int(dpia["id"]))


def decide_dpia(
    conn: sqlite3.Connection,
    actor: str,
    code: str,
    *,
    outcome: str,
    on: str,
    note: str = "",
) -> dict[str, Any]:
    """Approve or reject a submitted DPIA.

    The approver is the actor and must not be the author: nobody
    marks their own assessment. Approval sets the review date twelve
    months out; rejection needs its reasons on the record.
    """
    dpia = get_dpia(conn, code)
    target = _choice(outcome, ("approved", "rejected"), "outcome")
    if dpia["status"] != "submitted":
        raise StateError(
            f"{dpia['code']} is {dpia['status']}; only a submitted DPIA is decided",
            code="bad_transition",
        )
    day = parse_date(on, "on")
    if day.isoformat() < str(dpia["submitted_on"]):
        raise ValidationError("decision cannot precede submission", code="bad_range")
    if actor.strip().casefold() == str(dpia["author"]).strip().casefold():
        raise StateError(
            f"{dpia['code']} author {dpia['author']} cannot decide their own DPIA",
            code="separation_of_duties",
        )
    if target == "rejected" and not note.strip():
        raise ValidationError("rejection needs a note", code="note_required")
    review_due = add_months(day, DPIA_REVIEW_MONTHS).isoformat() if target == "approved" else None
    with mutate(conn):
        conn.execute(
            "UPDATE privacy_dpias SET status = ?, decided_on = ?, approver = ?,"
            " decision_note = ?, review_due_on = ? WHERE id = ?",
            (
                target,
                day.isoformat(),
                actor,
                clean_text(note, "note", max_length=1000, allow_empty=True),
                review_due,
                dpia["id"],
            ),
        )
        audit.record(
            conn,
            actor,
            "privacy.dpia_decide",
            "privacy_dpia",
            int(dpia["id"]),
            {"code": dpia["code"], "outcome": target, "review_due_on": review_due},
        )
    return _dpia_view(conn, int(dpia["id"]))


# ------------------------------------------------------- consents/suppression


def _consent_view(conn: sqlite3.Connection, consent_id: int) -> dict[str, Any]:
    row = conn.execute(
        "SELECT c.*, p.code AS person_code, p.name AS person_name"
        " FROM privacy_consents c JOIN people p ON p.id = c.person_id WHERE c.id = ?",
        (consent_id,),
    ).fetchone()
    view = row_dict(row)
    if view is None:
        raise NotFoundError(f"consent #{consent_id} does not exist", code="consent_not_found")
    view["stale_on"] = consent_stale_on(str(view["captured_on"]))
    return view


def grant_consent(
    conn: sqlite3.Connection,
    actor: str,
    *,
    person_code: str,
    purpose: str,
    source: str,
    captured_on: str,
) -> dict[str, Any]:
    """Record (or refresh) a person's consent for one purpose.

    One live grant per person and purpose: refreshing supersedes the
    old row rather than editing it, and re-granting after a
    withdrawal starts a new row, so the full history stays readable.
    """
    person = people.get_person(conn, person_code)
    chosen = _choice(purpose, CONSENT_PURPOSES, "purpose")
    day = parse_date(captured_on, "captured_on")
    origin = clean_text(source, "source", max_length=120)
    with mutate(conn):
        live = conn.execute(
            "SELECT id, captured_on FROM privacy_consents"
            " WHERE person_id = ? AND purpose = ? AND status = 'granted'",
            (person["id"], chosen),
        ).fetchone()
        if live is not None:
            if day.isoformat() < str(live["captured_on"]):
                raise ValidationError("a refresh cannot predate the live grant", code="bad_range")
            conn.execute(
                "UPDATE privacy_consents SET status = 'superseded' WHERE id = ?",
                (live["id"],),
            )
        cursor = conn.execute(
            "INSERT INTO privacy_consents (person_id, purpose, status, source, captured_on)"
            " VALUES (?, ?, 'granted', ?, ?)",
            (person["id"], chosen, origin, day.isoformat()),
        )
        consent_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "privacy.consent_grant",
            "privacy_consent",
            consent_id,
            {"person": person["code"], "purpose": chosen, "source": origin},
        )
    return _consent_view(conn, consent_id)


def withdraw_consent(
    conn: sqlite3.Connection,
    actor: str,
    *,
    person_code: str,
    purpose: str,
    on: str,
    note: str = "",
) -> dict[str, Any]:
    """Withdraw the live grant for a person and purpose."""
    person = people.get_person(conn, person_code)
    chosen = _choice(purpose, CONSENT_PURPOSES, "purpose")
    day = parse_date(on, "on")
    live = conn.execute(
        "SELECT id, captured_on FROM privacy_consents"
        " WHERE person_id = ? AND purpose = ? AND status = 'granted'",
        (person["id"], chosen),
    ).fetchone()
    if live is None:
        raise StateError(
            f"{person['code']} has no live {chosen} consent to withdraw",
            code="no_live_consent",
        )
    if day.isoformat() < str(live["captured_on"]):
        raise ValidationError("withdrawal cannot precede capture", code="bad_range")
    with mutate(conn):
        conn.execute(
            "UPDATE privacy_consents SET status = 'withdrawn', withdrawn_on = ?,"
            " withdrawal_note = ? WHERE id = ?",
            (
                day.isoformat(),
                clean_text(note, "note", max_length=500, allow_empty=True),
                live["id"],
            ),
        )
        audit.record(
            conn,
            actor,
            "privacy.consent_withdraw",
            "privacy_consent",
            int(live["id"]),
            {"person": person["code"], "purpose": chosen},
        )
    return _consent_view(conn, int(live["id"]))


def list_consents(
    conn: sqlite3.Connection,
    *,
    person_code: str | None = None,
    purpose: str | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    """List consent rows, newest capture first within each person."""
    clauses: list[str] = []
    params: list[Any] = []
    if person_code is not None:
        clauses.append("person_id = ?")
        params.append(int(people.get_person(conn, person_code)["id"]))
    if purpose is not None:
        clauses.append("purpose = ?")
        params.append(_choice(purpose, CONSENT_PURPOSES, "purpose"))
    if status is not None:
        clauses.append("status = ?")
        params.append(_choice(status, CONSENT_STATUSES, "status"))
    return _list(
        conn,
        "privacy_consents",
        clauses,
        params,
        "person_id, purpose, captured_on, id",
        lambda i: _consent_view(conn, i),
    )


def _suppression_view(conn: sqlite3.Connection, entry_id: int) -> dict[str, Any]:
    row = conn.execute("SELECT * FROM suppression_entries WHERE id = ?", (entry_id,)).fetchone()
    view = row_dict(row)
    if view is None:
        raise NotFoundError(
            f"suppression entry #{entry_id} does not exist", code="suppression_not_found"
        )
    return view


def add_suppression(
    conn: sqlite3.Connection,
    actor: str,
    *,
    channel: str,
    value: str,
    reason: str,
    added_on: str,
    notes: str = "",
) -> dict[str, Any]:
    """Suppress a contact value on a channel; duplicates are a conflict."""
    chosen_channel = _choice(channel, SUPPRESSION_CHANNELS, "channel")
    chosen_reason = _choice(reason, SUPPRESSION_REASONS, "reason")
    normalised = normalise_suppression_value(chosen_channel, value)
    day = parse_date(added_on, "added_on")
    with mutate(conn):
        existing = conn.execute(
            "SELECT id FROM suppression_entries"
            " WHERE channel = ? AND value = ? AND status = 'active'",
            (chosen_channel, normalised),
        ).fetchone()
        if existing is not None:
            raise ConflictError(
                f"{normalised} is already suppressed on {chosen_channel}",
                code="suppression_exists",
            )
        cursor = conn.execute(
            "INSERT INTO suppression_entries (channel, value, reason, added_on, notes)"
            " VALUES (?, ?, ?, ?, ?)",
            (
                chosen_channel,
                normalised,
                chosen_reason,
                day.isoformat(),
                clean_text(notes, "notes", max_length=500, allow_empty=True),
            ),
        )
        entry_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "privacy.suppression_add",
            "suppression_entry",
            entry_id,
            {"channel": chosen_channel, "value": normalised, "reason": chosen_reason},
        )
    return _suppression_view(conn, entry_id)


def lift_suppression(
    conn: sqlite3.Connection,
    actor: str,
    *,
    channel: str,
    value: str,
    on: str,
    note: str,
) -> dict[str, Any]:
    """Lift a suppression entry, with reasons; deceased/legal never lift."""
    chosen_channel = _choice(channel, SUPPRESSION_CHANNELS, "channel")
    normalised = normalise_suppression_value(chosen_channel, value)
    day = parse_date(on, "on")
    entry = conn.execute(
        "SELECT * FROM suppression_entries"
        " WHERE channel = ? AND value = ? AND status = 'active'",
        (chosen_channel, normalised),
    ).fetchone()
    if entry is None:
        raise NotFoundError(
            f"no active suppression for {normalised} on {chosen_channel}",
            code="suppression_not_found",
        )
    if entry["reason"] in UNLIFTABLE_REASONS:
        raise StateError(
            f"a {entry['reason']} suppression cannot be lifted", code="suppression_unliftable"
        )
    if day.isoformat() < str(entry["added_on"]):
        raise ValidationError("lifting cannot precede the entry", code="bad_range")
    with mutate(conn):
        conn.execute(
            "UPDATE suppression_entries SET status = 'lifted', lifted_on = ?,"
            " lift_note = ? WHERE id = ?",
            (day.isoformat(), clean_text(note, "note", max_length=500), entry["id"]),
        )
        audit.record(
            conn,
            actor,
            "privacy.suppression_lift",
            "suppression_entry",
            int(entry["id"]),
            {"channel": chosen_channel, "value": normalised},
        )
    return _suppression_view(conn, int(entry["id"]))


def list_suppression(
    conn: sqlite3.Connection,
    *,
    channel: str | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    """List suppression entries, optionally by channel or status."""
    clauses: list[str] = []
    params: list[Any] = []
    if channel is not None:
        clauses.append("channel = ?")
        params.append(_choice(channel, SUPPRESSION_CHANNELS, "channel"))
    if status is not None:
        clauses.append("status = ?")
        params.append(_choice(status, ("active", "lifted"), "status"))
    return _list(
        conn,
        "suppression_entries",
        clauses,
        params,
        "channel, value, added_on",
        lambda i: _suppression_view(conn, i),
    )


def check_suppression(conn: sqlite3.Connection, *, channel: str, value: str) -> dict[str, Any]:
    """Is a contact value actively suppressed on a channel?"""
    chosen_channel = _choice(channel, SUPPRESSION_CHANNELS, "channel")
    normalised = normalise_suppression_value(chosen_channel, value)
    row = conn.execute(
        "SELECT * FROM suppression_entries"
        " WHERE channel = ? AND value = ? AND status = 'active'",
        (chosen_channel, normalised),
    ).fetchone()
    return {
        "channel": chosen_channel,
        "value": normalised,
        "suppressed": row is not None,
        "reason": row["reason"] if row is not None else None,
        "added_on": row["added_on"] if row is not None else None,
    }


def can_contact(
    conn: sqlite3.Connection,
    person_code: str,
    purpose: str,
    *,
    on: str,
    value: str | None = None,
) -> dict[str, Any]:
    """May the house contact a person for a consent purpose on a date?

    Suppression wins over consent, however fresh the grant; a grant
    older than twenty-four months is stale and needs refreshing; no
    grant, or a withdrawn one, is a no. ``value`` overrides the
    contact value checked against the suppression list (the person's
    email or phone is used by default).
    """
    person = people.get_person(conn, person_code)
    chosen = _choice(purpose, CONSENT_PURPOSES, "purpose")
    day = parse_date(on, "on")
    channel = PURPOSE_CHANNELS[chosen]
    reasons: list[str] = []
    suppressed = False
    suppression_reason: str | None = None
    checked_value: str | None = None
    if channel is not None:
        raw = value
        if raw is None:
            raw = str(person["email"]) if channel == "email" else str(person["phone"])
        if raw:
            checked = check_suppression(conn, channel=channel, value=raw)
            checked_value = str(checked["value"])
            suppressed = bool(checked["suppressed"])
            suppression_reason = checked["reason"]
            if suppressed:
                reasons.append(f"suppressed on {channel} ({suppression_reason})")
        elif channel in ("email", "sms"):
            reasons.append(f"no {channel} contact value on record")
    latest = conn.execute(
        "SELECT * FROM privacy_consents WHERE person_id = ? AND purpose = ?"
        " AND status IN ('granted', 'withdrawn') ORDER BY captured_on DESC, id DESC LIMIT 1",
        (person["id"], chosen),
    ).fetchone()
    consent_status = str(latest["status"]) if latest is not None else "none"
    captured_on = str(latest["captured_on"]) if latest is not None else None
    stale = False
    if latest is None:
        reasons.append(f"no {chosen} consent on record")
    elif consent_status == "withdrawn":
        reasons.append(f"{chosen} consent withdrawn on {latest['withdrawn_on']}")
    else:
        stale = day.isoformat() >= consent_stale_on(str(captured_on))
        if stale:
            reasons.append(
                f"{chosen} consent captured {captured_on} is stale"
                f" (refresh due {consent_stale_on(str(captured_on))})"
            )
    return {
        "person_code": person["code"],
        "purpose": chosen,
        "channel": channel,
        "value": checked_value,
        "on": day.isoformat(),
        "allowed": not reasons,
        "reasons": reasons,
        "consent_status": consent_status,
        "captured_on": captured_on,
        "stale": stale,
        "needs_refresh": stale,
        "suppressed": suppressed,
        "suppression_reason": suppression_reason,
    }


# ----------------------------------------------------------- subject requests


def _request_view(conn: sqlite3.Connection, request_id: int) -> dict[str, Any]:
    row = conn.execute(
        "SELECT r.*, p.code AS person_code, p.name AS person_name"
        " FROM subject_requests r JOIN people p ON p.id = r.person_id WHERE r.id = ?",
        (request_id,),
    ).fetchone()
    view = row_dict(row)
    if view is None:
        raise NotFoundError(f"request #{request_id} does not exist", code="request_not_found")
    view["extended"] = view["extended_on"] is not None
    view["fee_waived"] = bool(view["fee_waived"])
    view["fee_outstanding_cents"] = (
        0 if view["fee_waived"] or view["fee_paid_on"] else int(view["fee_cents"])
    )
    holds = conn.execute(
        "SELECT COUNT(*) AS n FROM legal_holds WHERE person_id = ? AND status = 'active'",
        (view["person_id"],),
    ).fetchone()
    view["active_legal_holds"] = int(holds["n"])
    return view


def get_request(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """Fetch one subject request by code."""
    row = _by_code(conn, "subject_requests", code, "request", "request code")
    return _request_view(conn, int(row["id"]))


def create_request(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    person_code: str,
    kind: str,
    received_on: str,
    hold_reason: str = "",
    notes: str = "",
) -> dict[str, Any]:
    """Log a subject request; it falls due thirty days after receipt.

    ``hold_reason`` records a retention obligation (an open contract,
    an unexpired order) that will block erasure until it is cleared
    by fulfilling or refusing with grounds; legal holds are separate.
    """
    request_code = clean_code(code, "request code")
    person = people.get_person(conn, person_code)
    chosen = _choice(kind, REQUEST_KINDS, "kind")
    received = parse_date(received_on, "received_on")
    due = received + timedelta(days=REQUEST_DUE_DAYS)
    with mutate(conn):
        _check_unique(conn, "subject_requests", request_code, "request")
        cursor = conn.execute(
            "INSERT INTO subject_requests (code, person_id, kind, received_on,"
            " due_on, hold_reason, notes) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                request_code,
                person["id"],
                chosen,
                received.isoformat(),
                due.isoformat(),
                clean_text(hold_reason, "hold_reason", max_length=500, allow_empty=True),
                clean_text(notes, "notes", max_length=1000, allow_empty=True),
            ),
        )
        request_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "privacy.request_create",
            "subject_request",
            request_id,
            {
                "code": request_code,
                "person": person["code"],
                "kind": chosen,
                "due_on": due.isoformat(),
            },
        )
    return _request_view(conn, request_id)


def list_requests(
    conn: sqlite3.Connection,
    *,
    person_code: str | None = None,
    kind: str | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    """List subject requests, soonest due first."""
    clauses: list[str] = []
    params: list[Any] = []
    if person_code is not None:
        clauses.append("person_id = ?")
        params.append(int(people.get_person(conn, person_code)["id"]))
    if kind is not None:
        clauses.append("kind = ?")
        params.append(_choice(kind, REQUEST_KINDS, "kind"))
    if status is not None:
        clauses.append("status = ?")
        params.append(_choice(status, REQUEST_STATUSES, "status"))
    return _list(
        conn,
        "subject_requests",
        clauses,
        params,
        "due_on, code",
        lambda i: _request_view(conn, i),
    )


def _open_request(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    request = get_request(conn, code)
    if request["status"] not in OPEN_REQUEST_STATUSES:
        raise StateError(
            f"{request['code']} is {request['status']}; it no longer moves",
            code="bad_transition",
        )
    return request


def verify_request_identity(
    conn: sqlite3.Connection, actor: str, code: str, *, on: str, method: str
) -> dict[str, Any]:
    """Verify the requester's identity; nothing is disclosed before this."""
    request = _open_request(conn, code)
    if request["identity_verified_on"]:
        raise StateError(
            f"{request['code']} identity was verified on {request['identity_verified_on']}",
            code="already_verified",
        )
    day = parse_date(on, "on")
    if day.isoformat() < str(request["received_on"]):
        raise ValidationError("verification cannot precede receipt", code="bad_range")
    with mutate(conn):
        conn.execute(
            "UPDATE subject_requests SET status = 'verifying', identity_verified_on = ?,"
            " identity_method = ? WHERE id = ?",
            (day.isoformat(), clean_text(method, "method", max_length=120), request["id"]),
        )
        audit.record(
            conn,
            actor,
            "privacy.request_verify",
            "subject_request",
            int(request["id"]),
            {"code": request["code"], "method": method.strip()},
        )
    return _request_view(conn, int(request["id"]))


def start_request(conn: sqlite3.Connection, actor: str, code: str, *, on: str) -> dict[str, Any]:
    """Start work on a request whose identity is verified."""
    request = _open_request(conn, code)
    if not request["identity_verified_on"]:
        raise StateError(
            f"{request['code']} identity is not verified yet", code="identity_required"
        )
    if request["status"] == "in_progress":
        raise StateError(f"{request['code']} is already in progress", code="bad_transition")
    day = parse_date(on, "on")
    if day.isoformat() < str(request["identity_verified_on"]):
        raise ValidationError("work cannot start before verification", code="bad_range")
    with mutate(conn):
        conn.execute(
            "UPDATE subject_requests SET status = 'in_progress' WHERE id = ?", (request["id"],)
        )
        audit.record(
            conn,
            actor,
            "privacy.request_start",
            "subject_request",
            int(request["id"]),
            {"code": request["code"]},
        )
    return _request_view(conn, int(request["id"]))


def extend_request(
    conn: sqlite3.Connection, actor: str, code: str, *, on: str, reason: str
) -> dict[str, Any]:
    """Extend a request once, by sixty days, before its due date.

    The extension runs from the original due date, not from whenever
    someone remembered, and it is recorded with its reason or not
    at all. A second extension, or one after the due date, is refused.
    """
    request = _open_request(conn, code)
    day = parse_date(on, "on")
    if request["extended_on"]:
        raise StateError(
            f"{request['code']} was already extended on {request['extended_on']}",
            code="already_extended",
        )
    if day.isoformat() > str(request["due_on"]):
        raise StateError(
            f"{request['code']} fell due {request['due_on']}; too late to extend",
            code="extension_too_late",
        )
    if day.isoformat() < str(request["received_on"]):
        raise ValidationError("extension cannot precede receipt", code="bad_range")
    new_due = parse_date(str(request["due_on"]), "due_on") + timedelta(days=REQUEST_EXTENSION_DAYS)
    with mutate(conn):
        conn.execute(
            "UPDATE subject_requests SET extended_on = ?, extension_reason = ?,"
            " due_on = ? WHERE id = ?",
            (
                day.isoformat(),
                clean_text(reason, "reason", max_length=500),
                new_due.isoformat(),
                request["id"],
            ),
        )
        audit.record(
            conn,
            actor,
            "privacy.request_extend",
            "subject_request",
            int(request["id"]),
            {"code": request["code"], "due_on": new_due.isoformat()},
        )
    return _request_view(conn, int(request["id"]))


def set_request_fee(
    conn: sqlite3.Connection,
    actor: str,
    code: str,
    *,
    fee_cents: int,
    manifestly_unfounded: bool = False,
    waived: bool = False,
) -> dict[str, Any]:
    """Charge (or waive) the fee for a manifestly unfounded repeat request.

    Ordinary requests are free: a positive fee without the
    manifestly-unfounded-or-repeat flag is refused outright.
    """
    request = _open_request(conn, code)
    fee = bounded_int(fee_cents, "fee_cents", minimum=0, maximum=MAX_MONEY_CENTS)
    if fee > 0 and not manifestly_unfounded:
        raise ValidationError(
            "a fee may only be charged for a manifestly unfounded or repeat request",
            code="fee_not_allowed",
        )
    with mutate(conn):
        conn.execute(
            "UPDATE subject_requests SET fee_cents = ?, fee_waived = ? WHERE id = ?",
            (fee, int(waived), request["id"]),
        )
        audit.record(
            conn,
            actor,
            "privacy.request_fee",
            "subject_request",
            int(request["id"]),
            {"code": request["code"], "fee_cents": fee, "waived": waived},
        )
    return _request_view(conn, int(request["id"]))


def pay_request_fee(conn: sqlite3.Connection, actor: str, code: str, *, on: str) -> dict[str, Any]:
    """Record payment of a charged request fee."""
    request = _open_request(conn, code)
    if int(request["fee_outstanding_cents"]) <= 0:
        raise StateError(f"{request['code']} has no fee outstanding", code="no_fee_due")
    day = parse_date(on, "on")
    if day.isoformat() < str(request["received_on"]):
        raise ValidationError("payment cannot precede receipt", code="bad_range")
    with mutate(conn):
        conn.execute(
            "UPDATE subject_requests SET fee_paid_on = ? WHERE id = ?",
            (day.isoformat(), request["id"]),
        )
        audit.record(
            conn,
            actor,
            "privacy.request_fee_paid",
            "subject_request",
            int(request["id"]),
            {"code": request["code"]},
        )
    return _request_view(conn, int(request["id"]))


def fulfil_request(
    conn: sqlite3.Connection,
    actor: str,
    code: str,
    *,
    on: str,
    response_summary: str,
    records_affected: int = 0,
) -> dict[str, Any]:
    """Fulfil a request, recording what was done and to how many records.

    Gates: identity verified, work started, any charged fee settled,
    and for erasure no active legal hold on the person and no
    recorded retention obligation standing in the way.
    """
    request = _open_request(conn, code)
    day = parse_date(on, "on")
    if not request["identity_verified_on"]:
        raise StateError(
            f"{request['code']} identity is not verified yet", code="identity_required"
        )
    if request["status"] != "in_progress":
        raise StateError(
            f"{request['code']} is {request['status']}; start it before fulfilling",
            code="bad_transition",
        )
    if day.isoformat() < str(request["received_on"]):
        raise ValidationError("fulfilment cannot precede receipt", code="bad_range")
    if int(request["fee_outstanding_cents"]) > 0:
        raise StateError(
            f"{request['code']} fee is outstanding; settle or waive it first",
            code="fee_outstanding",
        )
    if request["kind"] == "erasure":
        if int(request["active_legal_holds"]) > 0:
            raise StateError(
                f"{request['code']} erasure is blocked by an active legal hold",
                code="legal_hold",
            )
        if request["hold_reason"]:
            raise StateError(
                f"{request['code']} erasure is blocked: {request['hold_reason']}",
                code="retention_obligation",
            )
    affected = bounded_int(records_affected, "records_affected", minimum=0, maximum=100_000_000)
    summary = clean_text(response_summary, "response_summary", max_length=2000)
    with mutate(conn):
        conn.execute(
            "UPDATE subject_requests SET status = 'fulfilled', closed_on = ?,"
            " response_summary = ?, records_affected = ? WHERE id = ?",
            (day.isoformat(), summary, affected, request["id"]),
        )
        audit.record(
            conn,
            actor,
            "privacy.request_fulfil",
            "subject_request",
            int(request["id"]),
            {
                "code": request["code"],
                "records_affected": affected,
                "late": day.isoformat() > str(request["due_on"]),
            },
        )
    return _request_view(conn, int(request["id"]))


def refuse_request(
    conn: sqlite3.Connection, actor: str, code: str, *, on: str, grounds: str
) -> dict[str, Any]:
    """Refuse a request, with the grounds on the record."""
    request = _open_request(conn, code)
    day = parse_date(on, "on")
    if day.isoformat() < str(request["received_on"]):
        raise ValidationError("refusal cannot precede receipt", code="bad_range")
    with mutate(conn):
        conn.execute(
            "UPDATE subject_requests SET status = 'refused', closed_on = ?,"
            " refusal_grounds = ? WHERE id = ?",
            (day.isoformat(), clean_text(grounds, "grounds", max_length=2000), request["id"]),
        )
        audit.record(
            conn,
            actor,
            "privacy.request_refuse",
            "subject_request",
            int(request["id"]),
            {"code": request["code"]},
        )
    return _request_view(conn, int(request["id"]))


def withdraw_request(
    conn: sqlite3.Connection, actor: str, code: str, *, on: str, note: str = ""
) -> dict[str, Any]:
    """Record the requester withdrawing their request."""
    request = _open_request(conn, code)
    day = parse_date(on, "on")
    if day.isoformat() < str(request["received_on"]):
        raise ValidationError("withdrawal cannot precede receipt", code="bad_range")
    with mutate(conn):
        conn.execute(
            "UPDATE subject_requests SET status = 'withdrawn', closed_on = ? WHERE id = ?",
            (day.isoformat(), request["id"]),
        )
        audit.record(
            conn,
            actor,
            "privacy.request_withdraw",
            "subject_request",
            int(request["id"]),
            {"code": request["code"], "note": note.strip()},
        )
    return _request_view(conn, int(request["id"]))


# ---------------------------------------------------- legal holds / disposal


def _hold_view(conn: sqlite3.Connection, hold_id: int) -> dict[str, Any]:
    row = conn.execute(
        "SELECT h.*, p.code AS person_code, a.code AS activity_code"
        " FROM legal_holds h"
        " LEFT JOIN people p ON p.id = h.person_id"
        " LEFT JOIN processing_activities a ON a.id = h.activity_id WHERE h.id = ?",
        (hold_id,),
    ).fetchone()
    view = row_dict(row)
    if view is None:
        raise NotFoundError(f"legal hold #{hold_id} does not exist", code="hold_not_found")
    return view


def get_hold(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """Fetch one legal hold by code."""
    row = _by_code(conn, "legal_holds", code, "hold", "hold code")
    return _hold_view(conn, int(row["id"]))


def place_hold(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    reason: str,
    placed_on: str,
    person_code: str | None = None,
    activity_code: str | None = None,
) -> dict[str, Any]:
    """Place a legal hold on a person or an activity, never both.

    A person hold blocks erasure fulfilment; an activity hold blocks
    disposal by deletion or anonymisation.
    """
    hold_code = clean_code(code, "hold code")
    if (person_code is None) == (activity_code is None):
        raise ValidationError(
            "a legal hold scopes to exactly one of person or activity", code="bad_scope"
        )
    person = people.get_person(conn, person_code) if person_code else None
    activity = get_activity(conn, activity_code) if activity_code else None
    day = parse_date(placed_on, "placed_on")
    with mutate(conn):
        _check_unique(conn, "legal_holds", hold_code, "hold")
        cursor = conn.execute(
            "INSERT INTO legal_holds (code, person_id, activity_id, reason,"
            " placed_on, placed_by) VALUES (?, ?, ?, ?, ?, ?)",
            (
                hold_code,
                int(person["id"]) if person else None,
                int(activity["id"]) if activity else None,
                clean_text(reason, "reason", max_length=1000),
                day.isoformat(),
                actor,
            ),
        )
        hold_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "privacy.hold_place",
            "legal_hold",
            hold_id,
            {
                "code": hold_code,
                "person": person["code"] if person else None,
                "activity": activity["code"] if activity else None,
            },
        )
    return _hold_view(conn, hold_id)


def release_hold(
    conn: sqlite3.Connection, actor: str, code: str, *, on: str, note: str
) -> dict[str, Any]:
    """Release a legal hold, with the reason it no longer applies."""
    hold = get_hold(conn, code)
    if hold["status"] != "active":
        raise StateError(f"{hold['code']} is already released", code="bad_transition")
    day = parse_date(on, "on")
    if day.isoformat() < str(hold["placed_on"]):
        raise ValidationError("release cannot precede placement", code="bad_range")
    with mutate(conn):
        conn.execute(
            "UPDATE legal_holds SET status = 'released', released_on = ?,"
            " release_note = ? WHERE id = ?",
            (day.isoformat(), clean_text(note, "note", max_length=1000), hold["id"]),
        )
        audit.record(
            conn,
            actor,
            "privacy.hold_release",
            "legal_hold",
            int(hold["id"]),
            {"code": hold["code"]},
        )
    return _hold_view(conn, int(hold["id"]))


def list_holds(conn: sqlite3.Connection, *, status: str | None = None) -> list[dict[str, Any]]:
    """List legal holds, optionally by status."""
    clauses: list[str] = []
    params: list[Any] = []
    if status is not None:
        clauses.append("status = ?")
        params.append(_choice(status, HOLD_STATUSES, "status"))
    return _list(
        conn, "legal_holds", clauses, params, "placed_on, code", lambda i: _hold_view(conn, i)
    )


def _disposal_view(conn: sqlite3.Connection, review_id: int) -> dict[str, Any]:
    row = conn.execute(
        "SELECT d.*, a.code AS activity_code FROM disposal_reviews d"
        " JOIN processing_activities a ON a.id = d.activity_id WHERE d.id = ?",
        (review_id,),
    ).fetchone()
    view = row_dict(row)
    if view is None:
        raise NotFoundError(
            f"disposal review #{review_id} does not exist", code="disposal_not_found"
        )
    return view


def record_disposal_review(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    activity_code: str,
    period_label: str,
    records_due: int,
    reviewed_on: str,
    action: str,
    reason: str = "",
    next_review_on: str | None = None,
    notes: str = "",
) -> dict[str, Any]:
    """Record a disposal review for records that fell due.

    Deleting or anonymising under an active legal hold on the
    activity is refused; retaining under a hold is the honest action
    and, like any retention, needs a reason and a next review no
    more than twelve months out. One review per activity and period.
    """
    review_code = clean_code(code, "disposal code")
    activity = get_activity(conn, activity_code)
    chosen = _choice(action, DISPOSAL_ACTIONS, "action")
    day = parse_date(reviewed_on, "reviewed_on")
    due_count = bounded_int(records_due, "records_due", minimum=0, maximum=100_000_000)
    label = clean_text(period_label, "period_label", max_length=60)
    next_review: str | None = None
    if next_review_on is not None:
        upcoming = parse_date(next_review_on, "next_review_on")
        if upcoming <= day:
            raise ValidationError("next_review_on must follow the review", code="bad_range")
        if upcoming > add_months(day, 12):
            raise ValidationError(
                "next_review_on must be within twelve months of the review",
                code="bad_range",
            )
        next_review = upcoming.isoformat()
    if chosen == "retained_with_reason":
        if not reason.strip():
            raise ValidationError("retaining records needs a reason", code="reason_required")
        if next_review is None:
            raise ValidationError(
                "retaining records needs a next_review_on", code="next_review_required"
            )
    if chosen in ("deleted", "anonymised") and int(activity["active_legal_holds"]) > 0:
        raise StateError(
            f"{activity['code']} is under an active legal hold; disposal is blocked",
            code="legal_hold",
        )
    with mutate(conn):
        _check_unique(conn, "disposal_reviews", review_code, "disposal")
        clash = conn.execute(
            "SELECT code FROM disposal_reviews WHERE activity_id = ? AND period_label = ?",
            (activity["id"], label),
        ).fetchone()
        if clash is not None:
            raise ConflictError(
                f"{activity['code']} period {label} was already reviewed ({clash['code']})",
                code="disposal_exists",
            )
        cursor = conn.execute(
            "INSERT INTO disposal_reviews (code, activity_id, period_label,"
            " records_due, reviewed_on, reviewer, action, reason, next_review_on, notes)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                review_code,
                activity["id"],
                label,
                due_count,
                day.isoformat(),
                actor,
                chosen,
                clean_text(reason, "reason", max_length=1000, allow_empty=True),
                next_review,
                clean_text(notes, "notes", max_length=1000, allow_empty=True),
            ),
        )
        review_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "privacy.disposal_review",
            "disposal_review",
            review_id,
            {
                "code": review_code,
                "activity": activity["code"],
                "action": chosen,
                "records_due": due_count,
            },
        )
    return _disposal_view(conn, review_id)


def list_disposal_reviews(
    conn: sqlite3.Connection, *, activity_code: str | None = None
) -> list[dict[str, Any]]:
    """List disposal reviews, optionally for one activity."""
    clauses: list[str] = []
    params: list[Any] = []
    if activity_code is not None:
        clauses.append("activity_id = ?")
        params.append(int(get_activity(conn, activity_code)["id"]))
    return _list(
        conn,
        "disposal_reviews",
        clauses,
        params,
        "reviewed_on, code",
        lambda i: _disposal_view(conn, i),
    )


# ------------------------------------------------------------------- breaches


def _breach_view(conn: sqlite3.Connection, breach_id: int) -> dict[str, Any]:
    row = conn.execute("SELECT * FROM data_breaches WHERE id = ?", (breach_id,)).fetchone()
    view = row_dict(row)
    if view is None:
        raise NotFoundError(f"breach #{breach_id} does not exist", code="breach_not_found")
    view["special_category"] = bool(view["special_category"])
    notified = view["notified_regulator_at"]
    view["regulator_late"] = (
        bool(str(notified) > str(view["regulator_deadline_at"])) if notified else None
    )
    if notified:
        delta = parse_datetime(str(notified), "notified") - parse_datetime(
            str(view["discovered_at"]), "discovered"
        )
        view["regulator_notified_after_minutes"] = int(delta.total_seconds() // 60)
    else:
        view["regulator_notified_after_minutes"] = None
    view["subjects_notified"] = view["subjects_notified_on"] is not None
    return view


def get_breach(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """Fetch one data breach by code."""
    row = _by_code(conn, "data_breaches", code, "breach", "breach code")
    return _breach_view(conn, int(row["id"]))


def create_breach(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    summary: str,
    discovered_at: str,
    kind: str,
    affected_count: int = 0,
    special_category: bool = False,
    risk: str = "medium",
    notes: str = "",
) -> dict[str, Any]:
    """Open a breach record; the seventy-two-hour clock starts now."""
    breach_code = clean_code(code, "breach code")
    chosen_kind = _choice(kind, BREACH_KINDS, "kind")
    chosen_risk = _choice(risk, RISK_LEVELS, "risk")
    discovered = parse_datetime(discovered_at, "discovered_at")
    affected = bounded_int(affected_count, "affected_count", minimum=0, maximum=100_000_000)
    deadline = discovered + timedelta(hours=BREACH_REGULATOR_HOURS)
    with mutate(conn):
        _check_unique(conn, "data_breaches", breach_code, "breach")
        cursor = conn.execute(
            "INSERT INTO data_breaches (code, summary, discovered_at, kind,"
            " affected_count, special_category, risk, regulator_deadline_at, notes)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                breach_code,
                clean_text(summary, "summary", max_length=1000),
                format_datetime(discovered),
                chosen_kind,
                affected,
                int(special_category),
                chosen_risk,
                format_datetime(deadline),
                clean_text(notes, "notes", max_length=1000, allow_empty=True),
            ),
        )
        breach_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "privacy.breach_create",
            "data_breach",
            breach_id,
            {
                "code": breach_code,
                "kind": chosen_kind,
                "risk": chosen_risk,
                "regulator_deadline_at": format_datetime(deadline),
            },
        )
    return _breach_view(conn, breach_id)


def list_breaches(conn: sqlite3.Connection, *, status: str | None = None) -> list[dict[str, Any]]:
    """List breaches, earliest regulator deadline first."""
    clauses: list[str] = []
    params: list[Any] = []
    if status is not None:
        clauses.append("status = ?")
        params.append(_choice(status, BREACH_STATUSES, "status"))
    return _list(
        conn,
        "data_breaches",
        clauses,
        params,
        "regulator_deadline_at, code",
        lambda i: _breach_view(conn, i),
    )


def _open_breach(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    breach = get_breach(conn, code)
    if breach["status"] == "closed":
        raise StateError(f"{breach['code']} is closed; it no longer moves", code="bad_transition")
    return breach


def _breach_moment(breach: dict[str, Any], at: str, field: str) -> datetime:
    moment = parse_datetime(at, field)
    if moment < parse_datetime(str(breach["discovered_at"]), "discovered_at"):
        raise ValidationError(f"{field} cannot precede discovery", code="bad_range")
    return moment


def contain_breach(conn: sqlite3.Connection, actor: str, code: str, *, at: str) -> dict[str, Any]:
    """Record containment; containment after notification keeps that status."""
    breach = _open_breach(conn, code)
    if breach["contained_at"]:
        raise StateError(
            f"{breach['code']} was contained at {breach['contained_at']}",
            code="already_contained",
        )
    moment = _breach_moment(breach, at, "at")
    status = "notified" if breach["notified_regulator_at"] else "contained"
    with mutate(conn):
        conn.execute(
            "UPDATE data_breaches SET contained_at = ?, status = ? WHERE id = ?",
            (format_datetime(moment), status, breach["id"]),
        )
        audit.record(
            conn,
            actor,
            "privacy.breach_contain",
            "data_breach",
            int(breach["id"]),
            {"code": breach["code"]},
        )
    return _breach_view(conn, int(breach["id"]))


def notify_regulator(
    conn: sqlite3.Connection, actor: str, code: str, *, at: str, reference: str = ""
) -> dict[str, Any]:
    """Record regulator notification; lateness against 72 hours is computed."""
    breach = _open_breach(conn, code)
    if breach["notified_regulator_at"]:
        raise StateError(
            f"{breach['code']} regulator was notified at {breach['notified_regulator_at']}",
            code="already_notified",
        )
    moment = _breach_moment(breach, at, "at")
    with mutate(conn):
        conn.execute(
            "UPDATE data_breaches SET notified_regulator_at = ?,"
            " regulator_reference = ?, status = 'notified' WHERE id = ?",
            (
                format_datetime(moment),
                clean_text(reference, "reference", max_length=120, allow_empty=True),
                breach["id"],
            ),
        )
        audit.record(
            conn,
            actor,
            "privacy.breach_notify_regulator",
            "data_breach",
            int(breach["id"]),
            {
                "code": breach["code"],
                "late": format_datetime(moment) > str(breach["regulator_deadline_at"]),
            },
        )
    return _breach_view(conn, int(breach["id"]))


def notify_subjects(conn: sqlite3.Connection, actor: str, code: str, *, on: str) -> dict[str, Any]:
    """Record that affected people were told about the breach."""
    breach = _open_breach(conn, code)
    if breach["subjects_notified_on"]:
        raise StateError(
            f"{breach['code']} subjects were notified on {breach['subjects_notified_on']}",
            code="already_notified",
        )
    day = parse_date(on, "on")
    discovered_day = str(breach["discovered_at"])[:10]
    if day.isoformat() < discovered_day:
        raise ValidationError("subject notification cannot precede discovery", code="bad_range")
    with mutate(conn):
        conn.execute(
            "UPDATE data_breaches SET subjects_notified_on = ? WHERE id = ?",
            (day.isoformat(), breach["id"]),
        )
        audit.record(
            conn,
            actor,
            "privacy.breach_notify_subjects",
            "data_breach",
            int(breach["id"]),
            {"code": breach["code"]},
        )
    return _breach_view(conn, int(breach["id"]))


def close_breach(
    conn: sqlite3.Connection,
    actor: str,
    code: str,
    *,
    at: str,
    root_cause: str,
    lessons: str,
) -> dict[str, Any]:
    """Close a breach once it is contained and accounted for.

    Medium- and high-risk breaches must have notified the regulator;
    high-risk breaches must also have told the affected people. A
    low-risk breach may close on containment alone, with the root
    cause and lessons recorded either way.
    """
    breach = _open_breach(conn, code)
    moment = _breach_moment(breach, at, "at")
    if not breach["contained_at"]:
        raise StateError(f"{breach['code']} is not contained yet", code="not_contained")
    if breach["risk"] in ("medium", "high") and not breach["notified_regulator_at"]:
        raise StateError(
            f"{breach['code']} is {breach['risk']} risk; the regulator must be notified",
            code="regulator_not_notified",
        )
    if breach["risk"] == "high" and not breach["subjects_notified_on"]:
        raise StateError(
            f"{breach['code']} is high risk; affected people must be told before closing",
            code="subjects_not_notified",
        )
    cause = clean_text(root_cause, "root_cause", max_length=2000)
    learned = clean_text(lessons, "lessons", max_length=2000)
    with mutate(conn):
        conn.execute(
            "UPDATE data_breaches SET status = 'closed', closed_at = ?,"
            " root_cause = ?, lessons = ? WHERE id = ?",
            (format_datetime(moment), cause, learned, breach["id"]),
        )
        audit.record(
            conn,
            actor,
            "privacy.breach_close",
            "data_breach",
            int(breach["id"]),
            {"code": breach["code"], "regulator_late": breach["regulator_late"]},
        )
    return _breach_view(conn, int(breach["id"]))


# -------------------------------------------------------------------- reports


def activity_register(conn: sqlite3.Connection, *, on: str) -> list[dict[str, Any]]:
    """The record of processing: every activity with its failing gates."""
    day = parse_date(on, "on").isoformat()
    rows: list[dict[str, Any]] = []
    for activity in list_activities(conn):
        failures = activity_gate_failures(conn, activity, on=day)
        rows.append(
            {
                "activity_code": activity["code"],
                "name": activity["name"],
                "status": activity["status"],
                "lawful_basis": activity["lawful_basis"],
                "consent_purpose": activity["consent_purpose"],
                "owner": activity["owner"],
                "processor_code": activity["processor_code"],
                "retention_months": int(activity["retention_months"]),
                "special_category": activity["special_category"],
                "large_scale": activity["large_scale"],
                "latest_dpia_status": activity["latest_dpia_status"],
                "dpia_review_due_on": activity["dpia_review_due_on"],
                "active_legal_holds": activity["active_legal_holds"],
                "gates_failing": failures,
                "gates_ok": not failures,
            }
        )
    return rows


def overdue_requests(conn: sqlite3.Connection, *, on: str) -> list[dict[str, Any]]:
    """Open subject requests past their due date, most overdue first."""
    day = parse_date(on, "on")
    rows: list[dict[str, Any]] = []
    for request in list_requests(conn):
        if request["status"] not in OPEN_REQUEST_STATUSES:
            continue
        due = parse_date(str(request["due_on"]), "due_on")
        if due >= day:
            continue
        rows.append(
            {
                "request_code": request["code"],
                "person_code": request["person_code"],
                "kind": request["kind"],
                "status": request["status"],
                "received_on": request["received_on"],
                "due_on": request["due_on"],
                "extended": request["extended"],
                "days_late": (day - due).days,
                "identity_verified": request["identity_verified_on"] is not None,
            }
        )
    rows.sort(key=lambda row: (-int(row["days_late"]), str(row["request_code"])))
    return rows


def breach_clock(conn: sqlite3.Connection, *, now: str) -> list[dict[str, Any]]:
    """Open breaches against the seventy-two-hour regulator clock."""
    moment = parse_datetime(now, "now")
    rows: list[dict[str, Any]] = []
    for breach in list_breaches(conn):
        if breach["status"] == "closed":
            continue
        deadline = parse_datetime(str(breach["regulator_deadline_at"]), "deadline")
        minutes_left = int((deadline - moment).total_seconds() // 60)
        rows.append(
            {
                "breach_code": breach["code"],
                "status": breach["status"],
                "kind": breach["kind"],
                "risk": breach["risk"],
                "discovered_at": breach["discovered_at"],
                "regulator_deadline_at": breach["regulator_deadline_at"],
                "notified_regulator_at": breach["notified_regulator_at"],
                "regulator_late": breach["regulator_late"],
                "minutes_left": minutes_left,
                "hours_left": round(minutes_left / 60, 2),
                "overdue": breach["notified_regulator_at"] is None and minutes_left < 0,
                "contained": breach["contained_at"] is not None,
                "subjects_notified": breach["subjects_notified"],
            }
        )
    rows.sort(key=lambda row: int(row["minutes_left"]))
    return rows


def consent_summary(conn: sqlite3.Connection, *, on: str) -> list[dict[str, Any]]:
    """Consent counts by purpose: granted, withdrawn, stale, suppressed.

    Stale counts live grants past the twenty-four-month refresh
    point; suppressed counts live grants whose contact value is on
    the suppression list, so a purpose can look consented and still
    be unusable, which is exactly what this report exists to show.
    """
    day = parse_date(on, "on").isoformat()
    rows: list[dict[str, Any]] = []
    for purpose in CONSENT_PURPOSES:
        counts = conn.execute(
            "SELECT COALESCE(SUM(status = 'granted'), 0) AS granted,"
            " COALESCE(SUM(status = 'withdrawn'), 0) AS withdrawn,"
            " COALESCE(SUM(status = 'superseded'), 0) AS superseded"
            " FROM privacy_consents WHERE purpose = ?",
            (purpose,),
        ).fetchone()
        live = conn.execute(
            "SELECT c.captured_on, p.email, p.phone FROM privacy_consents c"
            " JOIN people p ON p.id = c.person_id"
            " WHERE c.purpose = ? AND c.status = 'granted'",
            (purpose,),
        ).fetchall()
        channel = PURPOSE_CHANNELS[purpose]
        stale = 0
        suppressed = 0
        contactable = 0
        for row in live:
            is_stale = consent_stale_on(str(row["captured_on"])) <= day
            is_suppressed = False
            if channel in ("email", "sms"):
                raw = str(row["email"]) if channel == "email" else str(row["phone"])
                is_suppressed = bool(
                    raw and check_suppression(conn, channel=channel, value=raw)["suppressed"]
                )
            stale += int(is_stale)
            suppressed += int(is_suppressed)
            contactable += int(not is_stale and not is_suppressed)
        rows.append(
            {
                "purpose": purpose,
                "channel": channel,
                "granted": int(counts["granted"]),
                "withdrawn": int(counts["withdrawn"]),
                "superseded": int(counts["superseded"]),
                "stale": stale,
                "suppressed": suppressed,
                "contactable": contactable,
            }
        )
    return rows


def processor_horizon(
    conn: sqlite3.Connection, *, on: str, within_days: int = 90
) -> list[dict[str, Any]]:
    """DPA expiries and processor reviews falling due in the window."""
    day = parse_date(on, "on")
    horizon = day + timedelta(days=bounded_int(within_days, "within_days", minimum=0, maximum=3650))
    rows: list[dict[str, Any]] = []
    for processor in list_processors(conn):
        if processor["status"] == "retired":
            continue
        for kind, field in (("dpa_expiry", "dpa_expires_on"), ("review", "review_due_on")):
            value = processor[field]
            if not value:
                continue
            due = parse_date(str(value), field)
            if due > horizon:
                continue
            rows.append(
                {
                    "kind": kind,
                    "processor_code": processor["code"],
                    "vendor": processor["vendor"],
                    "status": processor["status"],
                    "dpa_status": processor["dpa_status"],
                    "due_on": due.isoformat(),
                    "days_until_due": (due - day).days,
                    "overdue": due < day,
                }
            )
    rows.sort(key=lambda row: (str(row["due_on"]), str(row["processor_code"]), str(row["kind"])))
    return rows


def retention_due(conn: sqlite3.Connection, *, on: str) -> list[dict[str, Any]]:
    """Activities whose disposal review is due or has never happened.

    An active or retired activity with no disposal review at all is
    due; otherwise the latest review's next-review date decides.
    Retired activities stay on this list: retiring processing does
    not retire the duty to dispose of what it collected.
    """
    day = parse_date(on, "on")
    rows: list[dict[str, Any]] = []
    for activity in list_activities(conn):
        if activity["status"] == "draft":
            continue
        latest = conn.execute(
            "SELECT reviewed_on, action, next_review_on, records_due"
            " FROM disposal_reviews WHERE activity_id = ?"
            " ORDER BY reviewed_on DESC, id DESC LIMIT 1",
            (activity["id"],),
        ).fetchone()
        if latest is None:
            rows.append(
                {
                    "activity_code": activity["code"],
                    "status": activity["status"],
                    "retention_months": int(activity["retention_months"]),
                    "last_reviewed_on": None,
                    "last_action": None,
                    "next_review_on": None,
                    "never_reviewed": True,
                    "days_overdue": 0,
                    "active_legal_holds": activity["active_legal_holds"],
                }
            )
            continue
        next_review = latest["next_review_on"]
        if next_review is None or str(next_review) > day.isoformat():
            continue
        rows.append(
            {
                "activity_code": activity["code"],
                "status": activity["status"],
                "retention_months": int(activity["retention_months"]),
                "last_reviewed_on": latest["reviewed_on"],
                "last_action": latest["action"],
                "next_review_on": next_review,
                "never_reviewed": False,
                "days_overdue": (day - parse_date(str(next_review), "next_review_on")).days,
                "active_legal_holds": activity["active_legal_holds"],
            }
        )
    rows.sort(key=lambda row: (not bool(row["never_reviewed"]), -int(row["days_overdue"])))
    return rows
