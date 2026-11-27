"""Literary management: new writing, commissions, drafts and options.

The literary department's pipeline, from an unsolicited script landing
on the desk to a production being green-lit:

* A **writer** is a person on the company roster (``people``) carrying
  the ``writer`` discipline, registered here with an optional pen name.
  Contact and agent details stay on the person record; this module
  never duplicates them.
* A **submission** is an unsolicited (or solicited) script:
  ``received -> in_reading -> shortlisted / rejected / optioned``
  (``withdrawn`` by the writer from any live state). Reader reports
  score 1-10 with a recommendation; shortlisting needs reports from
  two *different* readers, and a writer cannot report on their own
  script. Rejection needs a reason category. Each submission carries
  a turnaround target in days; the overdue report lists scripts still
  undecided past it.
* A **commission** contracts a writer for a fee (integer USD cents)
  split over four milestones -- signing, first draft, second draft,
  final -- whose percentages (basis points) must sum to 100%. Amounts
  are allocated exactly: the first three milestones round half up and
  the final milestone takes the remainder, so the split always sums
  to the fee to the cent. Draft milestones need a delivered draft
  before they can be accepted, acceptance is a separation-of-duties
  step the writer's editor (and the writer) cannot perform, and each
  milestone is paid exactly once against a payment reference. Paying
  the final outstanding milestone completes the commission.
  Cancelling records a kill fee: a percentage of the *unpaid* balance,
  itself payable once; unpaid milestones are waived.
* **Drafts** are numbered deliveries against a commission, optionally
  tied to a draft milestone (one draft per milestone), with page and
  word counts and lateness measured against the milestone deadline
  (or an explicit deadline for interim drafts). Dramaturg/reader
  notes carry a verdict.
* **Workshops and readings** develop a draft: they cannot be
  scheduled before the draft exists (nor before it was submitted),
  and completing one records an outcome -- proceed, revise, abandon.
* An **option** buys exclusive time on a shortlisted submission or a
  commissioned play: an option fee, a period in calendar months and
  an expiry. Renewing (before expiry) extends the expiry for a
  further fee and is ledgered. Exercising links a real production
  and must happen on or before expiry; lapsing a submission option
  returns the script to the shortlist.

Money is integer USD cents throughout; percentages are basis points.
Reports: the submission pipeline (counts by status, median turnaround
of decided scripts), overdue submissions and deliveries, commission
money (committed / paid / outstanding / kill fees), options expiring
within a window, and a writer's full history.
"""

from __future__ import annotations

import calendar
import sqlite3
from collections.abc import Callable
from datetime import date, timedelta
from typing import Any

from cuelight import audit, people, productions
from cuelight.db import mutate, rows_list
from cuelight.errors import ConflictError, NotFoundError, StateError, ValidationError
from cuelight.validation import (
    apply_bp,
    bounded_int,
    clean_code,
    clean_text,
    parse_date,
)
from cuelight.validation import choice as _choice

WRITER_STATUSES = ("active", "inactive")
SUBMISSION_STATUSES = (
    "received",
    "in_reading",
    "shortlisted",
    "rejected",
    "optioned",
    "withdrawn",
)
SUBMISSION_LIVE = ("received", "in_reading", "shortlisted")
REJECTION_CATEGORIES = (
    "not_for_us",
    "cast_size",
    "budget",
    "similar_work",
    "quality",
    "rights",
    "timing",
    "other",
)
RECOMMENDATIONS = ("reject", "consider", "shortlist")
COMMISSION_STATUSES = ("active", "completed", "cancelled")
MILESTONE_KINDS = ("signing", "first_draft", "second_draft", "final")
DRAFT_MILESTONE_KINDS = ("first_draft", "second_draft", "final")
MILESTONE_STATUSES = ("pending", "delivered", "accepted", "paid", "waived")
NOTE_VERDICTS = ("accept", "revise", "reject")
READING_KINDS = ("workshop", "reading")
READING_STATUSES = ("scheduled", "completed", "cancelled")
READING_OUTCOMES = ("proceed", "revise", "abandon")
OPTION_STATUSES = ("active", "exercised", "lapsed")
DEFAULT_TURNAROUND_DAYS = 90
MAX_FEE_CENTS = 100_000_000


def _add_months(start: date, months: int) -> date:
    """Add calendar months, clamping the day to the target month."""
    total = start.year * 12 + (start.month - 1) + months
    year, month = divmod(total, 12)
    month += 1
    day = min(start.day, calendar.monthrange(year, month)[1])
    return date(year, month, day)


def _same_name(a: str, b: str) -> bool:
    return " ".join(a.split()).casefold() == " ".join(b.split()).casefold()


# ------------------------------------------------------------------ writers


def _writer_row(conn: sqlite3.Connection, person_code: str) -> dict[str, Any]:
    person = people.get_person(conn, person_code)
    row = conn.execute(
        "SELECT w.*, p.code AS person_code, p.name AS person_name,"
        " p.email AS person_email, p.agent_name, p.agent_email,"
        " p.status AS person_status FROM literary_writers w"
        " JOIN people p ON p.id = w.person_id WHERE w.person_id = ?",
        (person["id"],),
    ).fetchone()
    if row is None:
        raise NotFoundError(
            f"writer {person_code} is not registered with the literary department",
            code="writer_not_found",
        )
    view = dict(row)
    view["display_name"] = view["pen_name"] or view["person_name"]
    return view


def _writer_by_id(conn: sqlite3.Connection, writer_id: int) -> dict[str, Any]:
    row = conn.execute(
        "SELECT p.code AS person_code FROM literary_writers w"
        " JOIN people p ON p.id = w.person_id WHERE w.id = ?",
        (writer_id,),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"writer {writer_id} not found", code="writer_not_found")
    return _writer_row(conn, str(row["person_code"]))


def add_writer(
    conn: sqlite3.Connection,
    actor: str,
    person_code: str,
    *,
    pen_name: str = "",
    notes: str = "",
) -> dict[str, Any]:
    """Register a roster person (writer discipline) as a literary writer."""
    with mutate(conn):
        person = people.get_person(conn, person_code)
        if "writer" not in person["disciplines"]:
            raise ValidationError(
                f"person {person['code']} does not carry the writer discipline",
                code="not_a_writer",
            )
        if person["status"] != "active":
            raise StateError(f"person {person['code']} is inactive", code="person_inactive")
        if conn.execute(
            "SELECT id FROM literary_writers WHERE person_id = ?", (person["id"],)
        ).fetchone():
            raise ConflictError(f"writer {person['code']} already exists", code="writer_exists")
        cursor = conn.execute(
            "INSERT INTO literary_writers (person_id, pen_name, notes) VALUES (?, ?, ?)",
            (
                person["id"],
                clean_text(pen_name, "pen_name", max_length=120, allow_empty=True),
                clean_text(notes, "notes", max_length=1000, allow_empty=True),
            ),
        )
        audit.record(
            conn,
            actor,
            "literary.writer_add",
            "literary_writer",
            int(cursor.lastrowid or 0),
            {"person_code": person["code"]},
        )
    return get_writer(conn, person_code)


def get_writer(conn: sqlite3.Connection, person_code: str) -> dict[str, Any]:
    """One writer with live pipeline counts."""
    view = _writer_row(conn, person_code)
    counts = conn.execute(
        "SELECT"
        " (SELECT COUNT(*) FROM literary_submissions s WHERE s.writer_id = w.id)"
        "   AS submissions,"
        " (SELECT COUNT(*) FROM literary_commissions c WHERE c.writer_id = w.id"
        "   AND c.status = 'active') AS active_commissions,"
        " (SELECT COUNT(*) FROM literary_options o WHERE o.writer_id = w.id"
        "   AND o.status = 'active') AS active_options"
        " FROM literary_writers w WHERE w.id = ?",
        (view["id"],),
    ).fetchone()
    view.update(dict(counts))
    return view


def list_writers(conn: sqlite3.Connection, *, status: str | None = None) -> list[dict[str, Any]]:
    """Writers, optionally filtered by status."""
    if status is not None:
        _choice(status, WRITER_STATUSES, "status")
    rows = conn.execute(
        "SELECT p.code AS person_code FROM literary_writers w"
        " JOIN people p ON p.id = w.person_id ORDER BY p.name, p.code"
    ).fetchall()
    views = [get_writer(conn, str(row["person_code"])) for row in rows]
    if status is not None:
        views = [v for v in views if v["status"] == status]
    return views


def set_writer_status(
    conn: sqlite3.Connection, actor: str, person_code: str, status: str
) -> dict[str, Any]:
    """Activate/deactivate a writer; live work blocks deactivation."""
    _choice(status, WRITER_STATUSES, "status")
    with mutate(conn):
        writer = _writer_row(conn, person_code)
        if writer["status"] == status:
            raise StateError(
                f"writer {writer['person_code']} is already {status}", code="no_change"
            )
        if status == "inactive":
            live = conn.execute(
                "SELECT"
                " (SELECT COUNT(*) FROM literary_commissions"
                "   WHERE writer_id = ? AND status = 'active')"
                " + (SELECT COUNT(*) FROM literary_options"
                "   WHERE writer_id = ? AND status = 'active') AS n",
                (writer["id"], writer["id"]),
            ).fetchone()["n"]
            if int(live):
                raise StateError(
                    f"writer {writer['person_code']} has {live} live commission(s)/option(s)",
                    code="writer_has_live_work",
                )
        conn.execute("UPDATE literary_writers SET status = ? WHERE id = ?", (status, writer["id"]))
        audit.record(
            conn,
            actor,
            "literary.writer_status",
            "literary_writer",
            int(writer["id"]),
            {"person_code": writer["person_code"], "from": writer["status"], "to": status},
        )
    return get_writer(conn, person_code)


def _require_active_writer(conn: sqlite3.Connection, person_code: str) -> dict[str, Any]:
    writer = _writer_row(conn, person_code)
    if writer["status"] != "active":
        raise StateError(f"writer {writer['person_code']} is inactive", code="writer_inactive")
    return writer


# -------------------------------------------------------------- submissions


def _submission_view(conn: sqlite3.Connection, submission_id: int) -> dict[str, Any]:
    row = conn.execute(
        "SELECT s.*, p.code AS writer_code, p.name AS writer_name"
        " FROM literary_submissions s"
        " JOIN literary_writers w ON w.id = s.writer_id"
        " JOIN people p ON p.id = w.person_id WHERE s.id = ?",
        (submission_id,),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"submission {submission_id} not found", code="submission_not_found")
    view = dict(row)
    reports = rows_list(
        conn.execute(
            "SELECT * FROM literary_reader_reports WHERE submission_id = ?"
            " ORDER BY reported_on, id",
            (submission_id,),
        ).fetchall()
    )
    view["reader_reports"] = reports
    view["reader_count"] = len({str(r["reader_name"]).casefold() for r in reports})
    view["mean_score"] = (
        round(sum(int(r["score"]) for r in reports) / len(reports), 2) if reports else None
    )
    received = parse_date(str(view["received_on"]), "received_on")
    view["turnaround_due_on"] = (
        received + timedelta(days=int(view["turnaround_target_days"]))
    ).isoformat()
    view["turnaround_days"] = (
        (parse_date(str(view["decided_on"]), "decided_on") - received).days
        if view["decided_on"]
        else None
    )
    return view


def get_submission(conn: sqlite3.Connection, submission_id: int) -> dict[str, Any]:
    """One submission with its reader reports."""
    return _submission_view(conn, submission_id)


def add_submission(
    conn: sqlite3.Connection,
    actor: str,
    writer_code: str,
    *,
    title: str,
    received_on: str,
    genre: str = "",
    synopsis: str = "",
    page_count: int = 0,
    cast_size: int = 0,
    turnaround_target_days: int = DEFAULT_TURNAROUND_DAYS,
) -> dict[str, Any]:
    """Log a script submission from a registered writer."""
    with mutate(conn):
        writer = _require_active_writer(conn, writer_code)
        received = parse_date(received_on, "received_on")
        bounded_int(page_count, "page_count", minimum=0, maximum=2000)
        bounded_int(cast_size, "cast_size", minimum=0, maximum=500)
        bounded_int(turnaround_target_days, "turnaround_target_days", minimum=1, maximum=730)
        clean_title = clean_text(title, "title", max_length=200)
        live = conn.execute(
            "SELECT id FROM literary_submissions WHERE writer_id = ?"
            " AND lower(title) = lower(?)"
            " AND status IN ('received', 'in_reading', 'shortlisted', 'optioned')",
            (writer["id"], clean_title),
        ).fetchone()
        if live:
            raise ConflictError(
                f"{writer['person_code']} already has a live submission titled"
                f" {clean_title!r} (#{live['id']})",
                code="submission_exists",
            )
        cursor = conn.execute(
            "INSERT INTO literary_submissions (writer_id, title, genre, synopsis,"
            " page_count, cast_size, received_on, turnaround_target_days)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                writer["id"],
                clean_title,
                clean_text(genre, "genre", max_length=80, allow_empty=True),
                clean_text(synopsis, "synopsis", max_length=2000, allow_empty=True),
                page_count,
                cast_size,
                received.isoformat(),
                turnaround_target_days,
            ),
        )
        audit.record(
            conn,
            actor,
            "literary.submission_add",
            "literary_submission",
            int(cursor.lastrowid or 0),
            {"writer_code": writer["person_code"], "title": clean_title},
        )
    return get_submission(conn, int(cursor.lastrowid or 0))


def list_submissions(
    conn: sqlite3.Connection,
    *,
    status: str | None = None,
    writer_code: str | None = None,
) -> list[dict[str, Any]]:
    """Submissions, oldest first, optionally filtered."""
    if status is not None:
        _choice(status, SUBMISSION_STATUSES, "status")
    rows = conn.execute("SELECT id FROM literary_submissions ORDER BY received_on, id").fetchall()
    views = [_submission_view(conn, int(row["id"])) for row in rows]
    if status is not None:
        views = [v for v in views if v["status"] == status]
    if writer_code is not None:
        wanted = clean_code(writer_code, "writer code")
        views = [v for v in views if v["writer_code"] == wanted]
    return views


def start_reading(
    conn: sqlite3.Connection, actor: str, submission_id: int, *, started_on: str
) -> dict[str, Any]:
    """Move a received submission into reading."""
    with mutate(conn):
        submission = _submission_view(conn, submission_id)
        started = parse_date(started_on, "started_on")
        if submission["status"] != "received":
            raise StateError(
                f"submission {submission_id} is {submission['status']}, not received",
                code="bad_transition",
            )
        if started < parse_date(str(submission["received_on"]), "received_on"):
            raise ValidationError(
                "started_on is before the submission was received", code="bad_date_range"
            )
        conn.execute(
            "UPDATE literary_submissions SET status = 'in_reading',"
            " reading_started_on = ? WHERE id = ?",
            (started.isoformat(), submission_id),
        )
        audit.record(
            conn,
            actor,
            "literary.submission_reading",
            "literary_submission",
            submission_id,
            {"title": submission["title"]},
        )
    return get_submission(conn, submission_id)


def add_reader_report(
    conn: sqlite3.Connection,
    actor: str,
    submission_id: int,
    *,
    reader: str,
    score: int,
    recommendation: str,
    summary: str,
    reported_on: str,
) -> dict[str, Any]:
    """Record one reader's report; one report per reader per script."""
    _choice(recommendation, RECOMMENDATIONS, "recommendation")
    bounded_int(score, "score", minimum=1, maximum=10)
    with mutate(conn):
        submission = _submission_view(conn, submission_id)
        if submission["status"] != "in_reading":
            raise StateError(
                f"submission {submission_id} is {submission['status']};"
                " reader reports need it in_reading",
                code="bad_transition",
            )
        reader_name = clean_text(reader, "reader", max_length=120)
        writer = _writer_by_id(conn, int(submission["writer_id"]))
        if _same_name(reader_name, str(writer["person_name"])) or (
            writer["pen_name"] and _same_name(reader_name, str(writer["pen_name"]))
        ):
            raise StateError("a writer cannot report on their own script", code="reader_is_writer")
        reported = parse_date(reported_on, "reported_on")
        if reported < parse_date(str(submission["received_on"]), "received_on"):
            raise ValidationError(
                "reported_on is before the submission was received", code="bad_date_range"
            )
        if conn.execute(
            "SELECT id FROM literary_reader_reports WHERE submission_id = ?"
            " AND lower(reader_name) = lower(?)",
            (submission_id, reader_name),
        ).fetchone():
            raise ConflictError(
                f"{reader_name} has already reported on submission {submission_id}",
                code="reader_report_exists",
            )
        cursor = conn.execute(
            "INSERT INTO literary_reader_reports (submission_id, reader_name, score,"
            " recommendation, summary, reported_on) VALUES (?, ?, ?, ?, ?, ?)",
            (
                submission_id,
                reader_name,
                score,
                recommendation,
                clean_text(summary, "summary", max_length=4000),
                reported.isoformat(),
            ),
        )
        audit.record(
            conn,
            actor,
            "literary.reader_report",
            "literary_submission",
            submission_id,
            {"reader": reader_name, "score": score, "recommendation": recommendation},
        )
    view = get_submission(conn, submission_id)
    view["report_id"] = int(cursor.lastrowid or 0)
    return view


def _decide_submission(
    conn: sqlite3.Connection,
    actor: str,
    submission_id: int,
    *,
    status: str,
    decided_on: str,
    action: str,
    rejection_category: str = "",
    rejection_note: str = "",
    guard: Callable[[dict[str, Any]], str | None] | None = None,
) -> dict[str, Any]:
    # ``guard`` re-runs the caller's submission checks against the
    # submission as read inside the write transaction; a returned
    # string replaces the rejection note.
    with mutate(conn):
        submission = _submission_view(conn, submission_id)
        if guard is not None:
            override = guard(submission)
            if override is not None:
                rejection_note = override
        decided = parse_date(decided_on, "decided_on")
        if decided < parse_date(str(submission["received_on"]), "received_on"):
            raise ValidationError(
                "decided_on is before the submission was received", code="bad_date_range"
            )
        conn.execute(
            "UPDATE literary_submissions SET status = ?, decided_on = ?,"
            " rejection_category = ?, rejection_note = ? WHERE id = ?",
            (status, decided.isoformat(), rejection_category, rejection_note, submission_id),
        )
        audit.record(
            conn,
            actor,
            action,
            "literary_submission",
            submission_id,
            {"title": submission["title"], "from": submission["status"], "to": status},
        )
    return get_submission(conn, submission_id)


def shortlist_submission(
    conn: sqlite3.Connection, actor: str, submission_id: int, *, decided_on: str
) -> dict[str, Any]:
    """Shortlist a script: two different readers must have reported."""

    def guard(submission: dict[str, Any]) -> None:
        if submission["status"] != "in_reading":
            raise StateError(
                f"submission {submission_id} is {submission['status']}, not in_reading",
                code="bad_transition",
            )
        if int(submission["reader_count"]) < 2:
            raise StateError(
                f"submission {submission_id} has reports from"
                f" {submission['reader_count']} reader(s); shortlisting needs two",
                code="two_readers_required",
            )
        decided = parse_date(decided_on, "decided_on")
        last_report = max(str(r["reported_on"]) for r in submission["reader_reports"])
        if decided < parse_date(last_report, "reported_on"):
            raise ValidationError(
                "decided_on is before the latest reader report", code="bad_date_range"
            )

    guard(_submission_view(conn, submission_id))
    return _decide_submission(
        conn,
        actor,
        submission_id,
        status="shortlisted",
        decided_on=decided_on,
        action="literary.submission_shortlist",
        guard=guard,
    )


def reject_submission(
    conn: sqlite3.Connection,
    actor: str,
    submission_id: int,
    *,
    category: str,
    decided_on: str,
    note: str = "",
) -> dict[str, Any]:
    """Reject a script; a reason category is required."""
    _choice(category, REJECTION_CATEGORIES, "category")

    def guard(submission: dict[str, Any]) -> str:
        if submission["status"] not in ("received", "in_reading", "shortlisted"):
            raise StateError(
                f"submission {submission_id} is {submission['status']}" " and cannot be rejected",
                code="bad_transition",
            )
        return clean_text(note, "note", max_length=1000, allow_empty=True)

    guard(_submission_view(conn, submission_id))
    return _decide_submission(
        conn,
        actor,
        submission_id,
        status="rejected",
        decided_on=decided_on,
        action="literary.submission_reject",
        rejection_category=category,
        guard=guard,
    )


def withdraw_submission(
    conn: sqlite3.Connection, actor: str, submission_id: int, *, withdrawn_on: str
) -> dict[str, Any]:
    """The writer withdraws a live submission."""

    def guard(submission: dict[str, Any]) -> None:
        if submission["status"] not in SUBMISSION_LIVE:
            raise StateError(
                f"submission {submission_id} is {submission['status']}" " and cannot be withdrawn",
                code="bad_transition",
            )

    guard(_submission_view(conn, submission_id))
    return _decide_submission(
        conn,
        actor,
        submission_id,
        status="withdrawn",
        decided_on=withdrawn_on,
        action="literary.submission_withdraw",
        guard=guard,
    )


# -------------------------------------------------------------- commissions


def _milestone_rows(conn: sqlite3.Connection, commission_id: int) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT * FROM literary_milestones WHERE commission_id = ? ORDER BY id",
        (commission_id,),
    ).fetchall()
    return rows_list(rows)


def _commission_view(conn: sqlite3.Connection, commission_id: int) -> dict[str, Any]:
    row = conn.execute(
        "SELECT c.*, p.code AS writer_code, p.name AS writer_name,"
        " s.title AS submission_title FROM literary_commissions c"
        " JOIN literary_writers w ON w.id = c.writer_id"
        " JOIN people p ON p.id = w.person_id"
        " LEFT JOIN literary_submissions s ON s.id = c.submission_id"
        " WHERE c.id = ?",
        (commission_id,),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"commission {commission_id} not found", code="commission_not_found")
    view = dict(row)
    milestones = _milestone_rows(conn, commission_id)
    view["milestones"] = milestones
    view["paid_cents"] = sum(int(m["amount_cents"]) for m in milestones if m["status"] == "paid")
    view["outstanding_cents"] = (
        0 if view["status"] == "cancelled" else int(view["fee_cents"]) - int(view["paid_cents"])
    )
    view["draft_count"] = int(
        conn.execute(
            "SELECT COUNT(*) AS n FROM literary_drafts WHERE commission_id = ?",
            (commission_id,),
        ).fetchone()["n"]
    )
    return view


def _commission_row(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT id FROM literary_commissions WHERE code = ?",
        (clean_code(code, "commission code"),),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"commission {code} not found", code="commission_not_found")
    return _commission_view(conn, int(row["id"]))


def get_commission(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """One commission with milestones and money position."""
    return _commission_row(conn, code)


def add_commission(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    writer_code: str,
    working_title: str,
    editor: str,
    fee_cents: int,
    contract_signed_on: str,
    signing_bp: int,
    first_draft_bp: int,
    second_draft_bp: int,
    final_bp: int,
    first_draft_due_on: str,
    second_draft_due_on: str,
    final_due_on: str,
    submission_id: int | None = None,
) -> dict[str, Any]:
    """Contract a writer; milestone percentages must sum to 100%.

    Amounts allocate exactly (final milestone takes the rounding
    remainder). Draft deadlines must run in order after signing.
    """
    commission_code = clean_code(code, "commission code")
    with mutate(conn):
        writer = _require_active_writer(conn, writer_code)
        bounded_int(fee_cents, "fee_cents", minimum=1, maximum=MAX_FEE_CENTS)
        splits = {
            "signing": signing_bp,
            "first_draft": first_draft_bp,
            "second_draft": second_draft_bp,
            "final": final_bp,
        }
        for kind, bp in splits.items():
            bounded_int(bp, f"{kind}_bp", minimum=1, maximum=10_000)
        if sum(splits.values()) != 10_000:
            raise ValidationError(
                f"milestone percentages sum to {sum(splits.values())}bp, not 10000bp (100%)",
                code="split_must_sum_100",
            )
        signed = parse_date(contract_signed_on, "contract_signed_on")
        dues = {
            "signing": signed,
            "first_draft": parse_date(first_draft_due_on, "first_draft_due_on"),
            "second_draft": parse_date(second_draft_due_on, "second_draft_due_on"),
            "final": parse_date(final_due_on, "final_due_on"),
        }
        ordered = [dues[kind] for kind in MILESTONE_KINDS]
        if ordered != sorted(ordered):
            raise ValidationError(
                "milestone deadlines must run signing <= first draft <=" " second draft <= final",
                code="bad_date_range",
            )
        editor_name = clean_text(editor, "editor", max_length=120)
        if _same_name(editor_name, str(writer["person_name"])) or (
            writer["pen_name"] and _same_name(editor_name, str(writer["pen_name"]))
        ):
            raise ValidationError("the editor cannot be the writer", code="editor_is_writer")
        submission = None
        if submission_id is not None:
            submission = _submission_view(conn, submission_id)
            if int(submission["writer_id"]) != int(writer["id"]):
                raise ValidationError(
                    "submission belongs to a different writer", code="writer_mismatch"
                )
            if submission["status"] not in ("shortlisted", "optioned"):
                raise StateError(
                    f"submission {submission_id} is {submission['status']};"
                    " commission from a shortlisted or optioned script",
                    code="submission_not_ready",
                )
        amounts: dict[str, int] = {}
        allocated = 0
        for kind in MILESTONE_KINDS[:-1]:
            amounts[kind] = apply_bp(fee_cents, splits[kind])
            allocated += amounts[kind]
        amounts["final"] = fee_cents - allocated
        if amounts["final"] < 0:
            raise ValidationError(
                "fee is too small to allocate across these percentages",
                code="fee_too_small",
            )
        if conn.execute(
            "SELECT id FROM literary_commissions WHERE code = ?", (commission_code,)
        ).fetchone():
            raise ConflictError(
                f"commission {commission_code} already exists", code="commission_exists"
            )
        cursor = conn.execute(
            "INSERT INTO literary_commissions (code, writer_id, submission_id,"
            " working_title, editor_name, fee_cents, contract_signed_on)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                commission_code,
                writer["id"],
                submission_id,
                clean_text(working_title, "working_title", max_length=200),
                editor_name,
                fee_cents,
                signed.isoformat(),
            ),
        )
        commission_id = int(cursor.lastrowid or 0)
        for kind in MILESTONE_KINDS:
            conn.execute(
                "INSERT INTO literary_milestones (commission_id, kind, percent_bp,"
                " amount_cents, due_on) VALUES (?, ?, ?, ?, ?)",
                (commission_id, kind, splits[kind], amounts[kind], dues[kind].isoformat()),
            )
        audit.record(
            conn,
            actor,
            "literary.commission_add",
            "literary_commission",
            commission_id,
            {"code": commission_code, "writer_code": writer["person_code"], "fee_cents": fee_cents},
        )
    return get_commission(conn, commission_code)


def list_commissions(
    conn: sqlite3.Connection,
    *,
    status: str | None = None,
    writer_code: str | None = None,
) -> list[dict[str, Any]]:
    """Commissions, optionally filtered."""
    if status is not None:
        _choice(status, COMMISSION_STATUSES, "status")
    rows = conn.execute(
        "SELECT id FROM literary_commissions ORDER BY contract_signed_on, id"
    ).fetchall()
    views = [_commission_view(conn, int(row["id"])) for row in rows]
    if status is not None:
        views = [v for v in views if v["status"] == status]
    if writer_code is not None:
        wanted = clean_code(writer_code, "writer code")
        views = [v for v in views if v["writer_code"] == wanted]
    return views


def _milestone(commission: dict[str, Any], kind: str) -> dict[str, Any]:
    _choice(kind, MILESTONE_KINDS, "milestone kind")
    milestones: list[dict[str, Any]] = commission["milestones"]
    for milestone in milestones:
        if milestone["kind"] == kind:
            return milestone
    raise NotFoundError(  # pragma: no cover - milestones are created whole
        f"milestone {kind} not found", code="milestone_not_found"
    )


def accept_milestone(
    conn: sqlite3.Connection,
    actor: str,
    commission_code: str,
    kind: str,
    *,
    accepted_by: str,
    accepted_on: str,
) -> dict[str, Any]:
    """Accept a milestone; neither the editor nor the writer may accept.

    Draft milestones must have a delivered draft first; the signing
    milestone accepts against the signed contract.
    """
    with mutate(conn):
        commission = _commission_row(conn, commission_code)
        milestone = _milestone(commission, kind)
        if commission["status"] != "active":
            raise StateError(
                f"commission {commission['code']} is {commission['status']}",
                code="commission_not_active",
            )
        if milestone["status"] not in ("pending", "delivered"):
            raise StateError(
                f"milestone {kind} is {milestone['status']} and cannot be accepted",
                code="bad_transition",
            )
        if kind in DRAFT_MILESTONE_KINDS and milestone["status"] != "delivered":
            raise StateError(
                f"milestone {kind} has no delivered draft to accept",
                code="draft_required",
            )
        accepter = clean_text(accepted_by, "accepted_by", max_length=120)
        if _same_name(accepter, str(commission["editor_name"])):
            raise StateError(
                "the writer's editor cannot accept their own milestone",
                code="accepter_is_editor",
            )
        writer = _writer_by_id(conn, int(commission["writer_id"]))
        if _same_name(accepter, str(writer["person_name"])) or (
            writer["pen_name"] and _same_name(accepter, str(writer["pen_name"]))
        ):
            raise StateError(
                "the writer cannot accept their own milestone", code="accepter_is_writer"
            )
        accepted = parse_date(accepted_on, "accepted_on")
        if accepted < parse_date(str(commission["contract_signed_on"]), "contract_signed_on"):
            raise ValidationError("accepted_on is before the contract", code="bad_date_range")
        if kind in DRAFT_MILESTONE_KINDS:
            draft = conn.execute(
                "SELECT submitted_on FROM literary_drafts WHERE commission_id = ?"
                " AND milestone_kind = ?",
                (commission["id"], kind),
            ).fetchone()
            if draft is not None and accepted < parse_date(
                str(draft["submitted_on"]), "submitted_on"
            ):
                raise ValidationError(
                    "accepted_on is before the draft was submitted", code="bad_date_range"
                )
        conn.execute(
            "UPDATE literary_milestones SET status = 'accepted', accepted_by = ?,"
            " accepted_on = ? WHERE id = ?",
            (accepter, accepted.isoformat(), milestone["id"]),
        )
        audit.record(
            conn,
            actor,
            "literary.milestone_accept",
            "literary_commission",
            int(commission["id"]),
            {"code": commission["code"], "kind": kind, "accepted_by": accepter},
        )
    return get_commission(conn, commission_code)


def pay_milestone(
    conn: sqlite3.Connection,
    actor: str,
    commission_code: str,
    kind: str,
    *,
    paid_on: str,
    reference: str,
) -> dict[str, Any]:
    """Pay an accepted milestone, exactly once; last payment completes."""
    with mutate(conn):
        commission = _commission_row(conn, commission_code)
        milestone = _milestone(commission, kind)
        if milestone["status"] == "paid":
            raise StateError(f"milestone {kind} is already paid", code="already_paid")
        if milestone["status"] != "accepted":
            raise StateError(
                f"milestone {kind} is {milestone['status']}; accept it before paying",
                code="bad_transition",
            )
        paid = parse_date(paid_on, "paid_on")
        if paid < parse_date(str(milestone["accepted_on"]), "accepted_on"):
            raise ValidationError("paid_on is before acceptance", code="bad_date_range")
        ref = clean_text(reference, "reference", max_length=120)
        conn.execute(
            "UPDATE literary_milestones SET status = 'paid', paid_on = ?,"
            " payment_reference = ? WHERE id = ?",
            (paid.isoformat(), ref, milestone["id"]),
        )
        remaining = conn.execute(
            "SELECT COUNT(*) AS n FROM literary_milestones WHERE commission_id = ?"
            " AND status <> 'paid'",
            (commission["id"],),
        ).fetchone()["n"]
        completed = int(remaining) == 0
        if completed:
            conn.execute(
                "UPDATE literary_commissions SET status = 'completed' WHERE id = ?",
                (commission["id"],),
            )
        audit.record(
            conn,
            actor,
            "literary.milestone_pay",
            "literary_commission",
            int(commission["id"]),
            {
                "code": commission["code"],
                "kind": kind,
                "amount_cents": milestone["amount_cents"],
                "reference": ref,
                "completed": completed,
            },
        )
    return get_commission(conn, commission_code)


def cancel_commission(
    conn: sqlite3.Connection,
    actor: str,
    commission_code: str,
    *,
    cancelled_on: str,
    kill_fee_bp: int,
    reason: str,
) -> dict[str, Any]:
    """Cancel a commission; kill fee is a percentage of the unpaid balance."""
    bounded_int(kill_fee_bp, "kill_fee_bp", minimum=0, maximum=10_000)
    with mutate(conn):
        commission = _commission_row(conn, commission_code)
        if commission["status"] != "active":
            raise StateError(
                f"commission {commission['code']} is {commission['status']}",
                code="commission_not_active",
            )
        cancelled = parse_date(cancelled_on, "cancelled_on")
        if cancelled < parse_date(str(commission["contract_signed_on"]), "contract_signed_on"):
            raise ValidationError("cancelled_on is before the contract", code="bad_date_range")
        unpaid = int(commission["fee_cents"]) - int(commission["paid_cents"])
        kill_fee = apply_bp(unpaid, kill_fee_bp)
        conn.execute(
            "UPDATE literary_commissions SET status = 'cancelled', cancelled_on = ?,"
            " cancel_reason = ?, kill_fee_bp = ?, kill_fee_cents = ? WHERE id = ?",
            (
                cancelled.isoformat(),
                clean_text(reason, "reason", max_length=1000),
                kill_fee_bp,
                kill_fee,
                commission["id"],
            ),
        )
        conn.execute(
            "UPDATE literary_milestones SET status = 'waived' WHERE commission_id = ?"
            " AND status <> 'paid'",
            (commission["id"],),
        )
        audit.record(
            conn,
            actor,
            "literary.commission_cancel",
            "literary_commission",
            int(commission["id"]),
            {"code": commission["code"], "unpaid_cents": unpaid, "kill_fee_cents": kill_fee},
        )
    return get_commission(conn, commission_code)


def pay_kill_fee(
    conn: sqlite3.Connection,
    actor: str,
    commission_code: str,
    *,
    paid_on: str,
    reference: str,
) -> dict[str, Any]:
    """Pay a cancelled commission's kill fee, exactly once."""
    with mutate(conn):
        commission = _commission_row(conn, commission_code)
        if commission["status"] != "cancelled":
            raise StateError(
                f"commission {commission['code']} is {commission['status']};"
                " kill fees belong to cancelled commissions",
                code="bad_transition",
            )
        if int(commission["kill_fee_cents"]) <= 0:
            raise StateError("this cancellation carries no kill fee", code="no_kill_fee")
        if commission["kill_fee_paid_on"]:
            raise StateError("kill fee is already paid", code="already_paid")
        paid = parse_date(paid_on, "paid_on")
        if paid < parse_date(str(commission["cancelled_on"]), "cancelled_on"):
            raise ValidationError("paid_on is before cancellation", code="bad_date_range")
        conn.execute(
            "UPDATE literary_commissions SET kill_fee_paid_on = ?,"
            " kill_fee_reference = ? WHERE id = ?",
            (
                paid.isoformat(),
                clean_text(reference, "reference", max_length=120),
                commission["id"],
            ),
        )
        audit.record(
            conn,
            actor,
            "literary.kill_fee_pay",
            "literary_commission",
            int(commission["id"]),
            {"code": commission["code"], "amount_cents": commission["kill_fee_cents"]},
        )
    return get_commission(conn, commission_code)


# ------------------------------------------------------------------- drafts


def _draft_view(conn: sqlite3.Connection, draft_id: int) -> dict[str, Any]:
    row = conn.execute(
        "SELECT d.*, c.code AS commission_code, c.working_title,"
        " p.code AS writer_code FROM literary_drafts d"
        " JOIN literary_commissions c ON c.id = d.commission_id"
        " JOIN literary_writers w ON w.id = c.writer_id"
        " JOIN people p ON p.id = w.person_id WHERE d.id = ?",
        (draft_id,),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"draft {draft_id} not found", code="draft_not_found")
    view = dict(row)
    if view["deadline_on"]:
        late = (
            parse_date(str(view["submitted_on"]), "submitted_on")
            - parse_date(str(view["deadline_on"]), "deadline_on")
        ).days
        view["days_late"] = max(0, late)
        view["days_early"] = max(0, -late)
    else:
        view["days_late"] = None
        view["days_early"] = None
    view["notes"] = rows_list(
        conn.execute(
            "SELECT * FROM literary_draft_notes WHERE draft_id = ? ORDER BY noted_on, id",
            (draft_id,),
        ).fetchall()
    )
    return view


def get_draft(conn: sqlite3.Connection, draft_id: int) -> dict[str, Any]:
    """One draft with lateness and dramaturg notes."""
    return _draft_view(conn, draft_id)


def deliver_draft(
    conn: sqlite3.Connection,
    actor: str,
    commission_code: str,
    *,
    submitted_on: str,
    page_count: int,
    word_count: int,
    milestone_kind: str = "",
    deadline_on: str = "",
) -> dict[str, Any]:
    """Record a numbered draft delivery against a commission.

    A draft tied to a milestone takes that milestone's deadline and
    moves it to ``delivered``; interim drafts may carry their own
    deadline. Lateness is measured, never hidden.
    """
    if milestone_kind:
        _choice(milestone_kind, DRAFT_MILESTONE_KINDS, "milestone kind")
    bounded_int(page_count, "page_count", minimum=1, maximum=2000)
    bounded_int(word_count, "word_count", minimum=1, maximum=2_000_000)
    with mutate(conn):
        commission = _commission_row(conn, commission_code)
        if commission["status"] != "active":
            raise StateError(
                f"commission {commission['code']} is {commission['status']}",
                code="commission_not_active",
            )
        submitted = parse_date(submitted_on, "submitted_on")
        if submitted < parse_date(str(commission["contract_signed_on"]), "contract_signed_on"):
            raise ValidationError("submitted_on is before the contract", code="bad_date_range")
        deadline: date | None = None
        milestone = None
        if milestone_kind:
            milestone = _milestone(commission, milestone_kind)
            if milestone["status"] != "pending":
                raise StateError(
                    f"milestone {milestone_kind} is {milestone['status']};"
                    " its draft is already in",
                    code="bad_transition",
                )
            deadline = parse_date(str(milestone["due_on"]), "due_on")
            if deadline_on and parse_date(deadline_on, "deadline_on") != deadline:
                raise ValidationError(
                    "deadline_on disagrees with the milestone deadline",
                    code="deadline_mismatch",
                )
        elif deadline_on:
            deadline = parse_date(deadline_on, "deadline_on")
        number = int(
            conn.execute(
                "SELECT COALESCE(MAX(draft_number), 0) + 1 AS n FROM literary_drafts"
                " WHERE commission_id = ?",
                (commission["id"],),
            ).fetchone()["n"]
        )
        cursor = conn.execute(
            "INSERT INTO literary_drafts (commission_id, draft_number, milestone_kind,"
            " submitted_on, deadline_on, page_count, word_count)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                commission["id"],
                number,
                milestone_kind,
                submitted.isoformat(),
                deadline.isoformat() if deadline else None,
                page_count,
                word_count,
            ),
        )
        if milestone is not None:
            conn.execute(
                "UPDATE literary_milestones SET status = 'delivered' WHERE id = ?",
                (milestone["id"],),
            )
        audit.record(
            conn,
            actor,
            "literary.draft_deliver",
            "literary_commission",
            int(commission["id"]),
            {"code": commission["code"], "draft_number": number, "milestone_kind": milestone_kind},
        )
    return get_draft(conn, int(cursor.lastrowid or 0))


def list_drafts(conn: sqlite3.Connection, commission_code: str) -> list[dict[str, Any]]:
    """Drafts of a commission, in delivery order."""
    commission = _commission_row(conn, commission_code)
    rows = conn.execute(
        "SELECT id FROM literary_drafts WHERE commission_id = ? ORDER BY draft_number",
        (commission["id"],),
    ).fetchall()
    return [_draft_view(conn, int(row["id"])) for row in rows]


def add_draft_note(
    conn: sqlite3.Connection,
    actor: str,
    draft_id: int,
    *,
    author: str,
    verdict: str,
    note: str,
    noted_on: str,
) -> dict[str, Any]:
    """A reader/dramaturg note with a verdict on a delivered draft."""
    _choice(verdict, NOTE_VERDICTS, "verdict")
    with mutate(conn):
        draft = _draft_view(conn, draft_id)
        author_name = clean_text(author, "author", max_length=120)
        commission = _commission_row(conn, str(draft["commission_code"]))
        writer = _writer_by_id(conn, int(commission["writer_id"]))
        if _same_name(author_name, str(writer["person_name"])) or (
            writer["pen_name"] and _same_name(author_name, str(writer["pen_name"]))
        ):
            raise StateError("the writer cannot note their own draft", code="author_is_writer")
        noted = parse_date(noted_on, "noted_on")
        if noted < parse_date(str(draft["submitted_on"]), "submitted_on"):
            raise ValidationError("noted_on is before the draft arrived", code="bad_date_range")
        cursor = conn.execute(
            "INSERT INTO literary_draft_notes (draft_id, author_name, verdict, note,"
            " noted_on) VALUES (?, ?, ?, ?, ?)",
            (
                draft_id,
                author_name,
                verdict,
                clean_text(note, "note", max_length=4000),
                noted.isoformat(),
            ),
        )
        audit.record(
            conn,
            actor,
            "literary.draft_note",
            "literary_draft",
            draft_id,
            {"author": author_name, "verdict": verdict},
        )
    view = get_draft(conn, draft_id)
    view["note_id"] = int(cursor.lastrowid or 0)
    return view


# ----------------------------------------------------------------- readings


def _reading_view(conn: sqlite3.Connection, reading_id: int) -> dict[str, Any]:
    row = conn.execute(
        "SELECT r.*, d.draft_number, d.submitted_on AS draft_submitted_on,"
        " c.code AS commission_code, c.working_title FROM literary_readings r"
        " JOIN literary_drafts d ON d.id = r.draft_id"
        " JOIN literary_commissions c ON c.id = d.commission_id WHERE r.id = ?",
        (reading_id,),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"reading {reading_id} not found", code="reading_not_found")
    return dict(row)


def get_reading(conn: sqlite3.Connection, reading_id: int) -> dict[str, Any]:
    """One workshop/reading."""
    return _reading_view(conn, reading_id)


def schedule_reading(
    conn: sqlite3.Connection,
    actor: str,
    draft_id: int,
    *,
    kind: str,
    scheduled_on: str,
    room: str,
    cast_size: int,
    cost_cents: int = 0,
) -> dict[str, Any]:
    """Schedule a workshop/reading of a draft that already exists."""
    _choice(kind, READING_KINDS, "kind")
    bounded_int(cast_size, "cast_size", minimum=1, maximum=500)
    bounded_int(cost_cents, "cost_cents", minimum=0, maximum=MAX_FEE_CENTS)
    with mutate(conn):
        draft = _draft_view(conn, draft_id)
        commission = _commission_row(conn, str(draft["commission_code"]))
        if commission["status"] == "cancelled":
            raise StateError(
                f"commission {commission['code']} is cancelled", code="commission_not_active"
            )
        scheduled = parse_date(scheduled_on, "scheduled_on")
        if scheduled < parse_date(str(draft["submitted_on"]), "submitted_on"):
            raise ValidationError(
                "a reading cannot be scheduled before its draft was submitted",
                code="reading_before_draft",
            )
        clash = conn.execute(
            "SELECT id FROM literary_readings WHERE draft_id = ? AND kind = ?"
            " AND scheduled_on = ? AND status = 'scheduled'",
            (draft_id, kind, scheduled.isoformat()),
        ).fetchone()
        if clash:
            raise ConflictError(
                f"draft {draft_id} already has a {kind} scheduled on" f" {scheduled.isoformat()}",
                code="reading_exists",
            )
        cursor = conn.execute(
            "INSERT INTO literary_readings (draft_id, kind, scheduled_on, room,"
            " cast_size, cost_cents) VALUES (?, ?, ?, ?, ?, ?)",
            (
                draft_id,
                kind,
                scheduled.isoformat(),
                clean_text(room, "room", max_length=120),
                cast_size,
                cost_cents,
            ),
        )
        audit.record(
            conn,
            actor,
            "literary.reading_schedule",
            "literary_reading",
            int(cursor.lastrowid or 0),
            {"draft_id": draft_id, "kind": kind, "scheduled_on": scheduled.isoformat()},
        )
    return get_reading(conn, int(cursor.lastrowid or 0))


def complete_reading(
    conn: sqlite3.Connection,
    actor: str,
    reading_id: int,
    *,
    outcome: str,
    completed_on: str = "",
    audience_size: int = 0,
    notes: str = "",
) -> dict[str, Any]:
    """Complete a workshop/reading and record its outcome."""
    _choice(outcome, READING_OUTCOMES, "outcome")
    bounded_int(audience_size, "audience_size", minimum=0, maximum=100_000)
    with mutate(conn):
        reading = _reading_view(conn, reading_id)
        if reading["status"] != "scheduled":
            raise StateError(f"reading {reading_id} is {reading['status']}", code="bad_transition")
        completed = (
            parse_date(completed_on, "completed_on")
            if completed_on
            else parse_date(str(reading["scheduled_on"]), "scheduled_on")
        )
        if completed < parse_date(str(reading["draft_submitted_on"]), "submitted_on"):
            raise ValidationError(
                "completed_on is before the draft was submitted", code="bad_date_range"
            )
        conn.execute(
            "UPDATE literary_readings SET status = 'completed', outcome = ?,"
            " completed_on = ?, audience_size = ?, notes = ? WHERE id = ?",
            (
                outcome,
                completed.isoformat(),
                audience_size,
                clean_text(notes, "notes", max_length=2000, allow_empty=True),
                reading_id,
            ),
        )
        audit.record(
            conn,
            actor,
            "literary.reading_complete",
            "literary_reading",
            reading_id,
            {"outcome": outcome},
        )
    return get_reading(conn, reading_id)


def cancel_reading(
    conn: sqlite3.Connection, actor: str, reading_id: int, *, reason: str
) -> dict[str, Any]:
    """Cancel a scheduled workshop/reading."""
    with mutate(conn):
        reading = _reading_view(conn, reading_id)
        if reading["status"] != "scheduled":
            raise StateError(f"reading {reading_id} is {reading['status']}", code="bad_transition")
        conn.execute(
            "UPDATE literary_readings SET status = 'cancelled', cancel_reason = ?" " WHERE id = ?",
            (clean_text(reason, "reason", max_length=1000), reading_id),
        )
        audit.record(conn, actor, "literary.reading_cancel", "literary_reading", reading_id, {})
    return get_reading(conn, reading_id)


def list_readings(
    conn: sqlite3.Connection,
    *,
    commission_code: str | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    """Workshops/readings, optionally filtered."""
    if status is not None:
        _choice(status, READING_STATUSES, "status")
    rows = conn.execute("SELECT id FROM literary_readings ORDER BY scheduled_on, id").fetchall()
    views = [_reading_view(conn, int(row["id"])) for row in rows]
    if commission_code is not None:
        wanted = clean_code(commission_code, "commission code")
        views = [v for v in views if v["commission_code"] == wanted]
    if status is not None:
        views = [v for v in views if v["status"] == status]
    return views


# ------------------------------------------------------------------ options


def _option_view(conn: sqlite3.Connection, option_id: int) -> dict[str, Any]:
    row = conn.execute(
        "SELECT o.*, p.code AS writer_code, p.name AS writer_name,"
        " c.code AS commission_code, pr.code AS production_code"
        " FROM literary_options o"
        " JOIN literary_writers w ON w.id = o.writer_id"
        " JOIN people p ON p.id = w.person_id"
        " LEFT JOIN literary_commissions c ON c.id = o.commission_id"
        " LEFT JOIN productions pr ON pr.id = o.production_id"
        " WHERE o.id = ?",
        (option_id,),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"option {option_id} not found", code="option_not_found")
    view = dict(row)
    renewals = rows_list(
        conn.execute(
            "SELECT * FROM literary_option_renewals WHERE option_id = ?" " ORDER BY renewed_on, id",
            (option_id,),
        ).fetchall()
    )
    view["renewals"] = renewals
    view["renewal_count"] = len(renewals)
    view["total_fee_cents"] = int(view["fee_cents"]) + sum(int(r["fee_cents"]) for r in renewals)
    return view


def _option_row(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT id FROM literary_options WHERE code = ?",
        (clean_code(code, "option code"),),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"option {code} not found", code="option_not_found")
    return _option_view(conn, int(row["id"]))


def get_option(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """One option with its renewal ledger."""
    return _option_row(conn, code)


def add_option(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    writer_code: str,
    fee_cents: int,
    starts_on: str,
    period_months: int,
    submission_id: int | None = None,
    commission_code: str = "",
    title: str = "",
) -> dict[str, Any]:
    """Option a shortlisted submission or a commissioned play.

    Exactly one source; the writer must own it; one live option per
    source. Optioning a submission moves it to ``optioned``.
    """
    option_code = clean_code(code, "option code")
    with mutate(conn):
        writer = _require_active_writer(conn, writer_code)
        bounded_int(fee_cents, "fee_cents", minimum=0, maximum=MAX_FEE_CENTS)
        bounded_int(period_months, "period_months", minimum=1, maximum=120)
        if (submission_id is None) == (not commission_code):
            raise ValidationError(
                "give exactly one of submission_id or commission_code",
                code="option_source_required",
            )
        starts = parse_date(starts_on, "starts_on")
        expires = _add_months(starts, period_months)
        commission_id: int | None = None
        option_title = clean_text(title, "title", max_length=200, allow_empty=True)
        if submission_id is not None:
            submission = _submission_view(conn, submission_id)
            if int(submission["writer_id"]) != int(writer["id"]):
                raise ValidationError(
                    "submission belongs to a different writer", code="writer_mismatch"
                )
            if submission["status"] != "shortlisted":
                raise StateError(
                    f"submission {submission_id} is {submission['status']};"
                    " only a shortlisted script can be optioned",
                    code="submission_not_ready",
                )
            option_title = option_title or str(submission["title"])
        else:
            commission = _commission_row(conn, commission_code)
            if int(commission["writer_id"]) != int(writer["id"]):
                raise ValidationError(
                    "commission belongs to a different writer", code="writer_mismatch"
                )
            if commission["status"] == "cancelled":
                raise StateError(
                    f"commission {commission['code']} is cancelled",
                    code="commission_not_active",
                )
            commission_id = int(commission["id"])
            option_title = option_title or str(commission["working_title"])
        if conn.execute(
            "SELECT id FROM literary_options WHERE code = ?", (option_code,)
        ).fetchone():
            raise ConflictError(f"option {option_code} already exists", code="option_exists")
        live = conn.execute(
            "SELECT id FROM literary_options WHERE status = 'active'"
            " AND ((submission_id IS NOT NULL AND submission_id = ?)"
            " OR (commission_id IS NOT NULL AND commission_id = ?))",
            (submission_id, commission_id),
        ).fetchone()
        if live:
            raise ConflictError("this script already has a live option", code="option_live_exists")
        cursor = conn.execute(
            "INSERT INTO literary_options (code, writer_id, submission_id,"
            " commission_id, title, fee_cents, starts_on, period_months, expires_on)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                option_code,
                writer["id"],
                submission_id,
                commission_id,
                option_title,
                fee_cents,
                starts.isoformat(),
                period_months,
                expires.isoformat(),
            ),
        )
        if submission_id is not None:
            conn.execute(
                "UPDATE literary_submissions SET status = 'optioned' WHERE id = ?",
                (submission_id,),
            )
        audit.record(
            conn,
            actor,
            "literary.option_add",
            "literary_option",
            int(cursor.lastrowid or 0),
            {
                "code": option_code,
                "writer_code": writer["person_code"],
                "expires_on": expires.isoformat(),
            },
        )
    return get_option(conn, option_code)


def list_options(conn: sqlite3.Connection, *, status: str | None = None) -> list[dict[str, Any]]:
    """Options, soonest expiry first, optionally filtered."""
    if status is not None:
        _choice(status, OPTION_STATUSES, "status")
    rows = conn.execute("SELECT id FROM literary_options ORDER BY expires_on, id").fetchall()
    views = [_option_view(conn, int(row["id"])) for row in rows]
    if status is not None:
        views = [v for v in views if v["status"] == status]
    return views


def renew_option(
    conn: sqlite3.Connection,
    actor: str,
    code: str,
    *,
    renewed_on: str,
    extra_months: int,
    fee_cents: int,
) -> dict[str, Any]:
    """Extend a live option from its current expiry, for a further fee."""
    bounded_int(extra_months, "extra_months", minimum=1, maximum=120)
    bounded_int(fee_cents, "fee_cents", minimum=0, maximum=MAX_FEE_CENTS)
    with mutate(conn):
        option = _option_row(conn, code)
        if option["status"] != "active":
            raise StateError(
                f"option {option['code']} is {option['status']}", code="bad_transition"
            )
        renewed = parse_date(renewed_on, "renewed_on")
        expires = parse_date(str(option["expires_on"]), "expires_on")
        if renewed < parse_date(str(option["starts_on"]), "starts_on"):
            raise ValidationError("renewed_on is before the option starts", code="bad_date_range")
        if renewed > expires:
            raise StateError(
                f"option {option['code']} expired on {option['expires_on']};"
                " an expired option cannot be renewed",
                code="option_expired",
            )
        new_expires = _add_months(expires, extra_months)
        conn.execute(
            "INSERT INTO literary_option_renewals (option_id, renewed_on,"
            " extra_months, fee_cents, new_expires_on) VALUES (?, ?, ?, ?, ?)",
            (option["id"], renewed.isoformat(), extra_months, fee_cents, new_expires.isoformat()),
        )
        conn.execute(
            "UPDATE literary_options SET expires_on = ? WHERE id = ?",
            (new_expires.isoformat(), option["id"]),
        )
        audit.record(
            conn,
            actor,
            "literary.option_renew",
            "literary_option",
            int(option["id"]),
            {
                "code": option["code"],
                "fee_cents": fee_cents,
                "new_expires_on": new_expires.isoformat(),
            },
        )
    return get_option(conn, code)


def exercise_option(
    conn: sqlite3.Connection,
    actor: str,
    code: str,
    *,
    production_code: str,
    exercised_on: str,
) -> dict[str, Any]:
    """Exercise a live option into a real production, before expiry."""
    with mutate(conn):
        option = _option_row(conn, code)
        if option["status"] != "active":
            raise StateError(
                f"option {option['code']} is {option['status']}", code="bad_transition"
            )
        exercised = parse_date(exercised_on, "exercised_on")
        if exercised < parse_date(str(option["starts_on"]), "starts_on"):
            raise ValidationError("exercised_on is before the option starts", code="bad_date_range")
        if exercised > parse_date(str(option["expires_on"]), "expires_on"):
            raise StateError(
                f"option {option['code']} expired on {option['expires_on']};"
                " an expired option cannot be exercised",
                code="option_expired",
            )
        production = productions.get_production(conn, production_code)
        if production["status"] in productions.FROZEN:
            raise StateError(
                f"production {production['code']} is {production['status']}",
                code="production_frozen",
            )
        conn.execute(
            "UPDATE literary_options SET status = 'exercised', production_id = ?,"
            " exercised_on = ? WHERE id = ?",
            (production["id"], exercised.isoformat(), option["id"]),
        )
        audit.record(
            conn,
            actor,
            "literary.option_exercise",
            "literary_option",
            int(option["id"]),
            {"code": option["code"], "production_code": production["code"]},
        )
    return get_option(conn, code)


def lapse_option(
    conn: sqlite3.Connection, actor: str, code: str, *, lapsed_on: str
) -> dict[str, Any]:
    """Let an option lapse; an optioned script returns to the shortlist."""
    with mutate(conn):
        option = _option_row(conn, code)
        if option["status"] != "active":
            raise StateError(
                f"option {option['code']} is {option['status']}", code="bad_transition"
            )
        lapsed = parse_date(lapsed_on, "lapsed_on")
        if lapsed < parse_date(str(option["starts_on"]), "starts_on"):
            raise ValidationError("lapsed_on is before the option starts", code="bad_date_range")
        conn.execute(
            "UPDATE literary_options SET status = 'lapsed', lapsed_on = ? WHERE id = ?",
            (lapsed.isoformat(), option["id"]),
        )
        if option["submission_id"] is not None:
            conn.execute(
                "UPDATE literary_submissions SET status = 'shortlisted'"
                " WHERE id = ? AND status = 'optioned'",
                (option["submission_id"],),
            )
        audit.record(
            conn,
            actor,
            "literary.option_lapse",
            "literary_option",
            int(option["id"]),
            {"code": option["code"]},
        )
    return get_option(conn, code)


# ------------------------------------------------------------------ reports


def _median(values: list[int]) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    middle = len(ordered) // 2
    if len(ordered) % 2:
        return float(ordered[middle])
    return (ordered[middle - 1] + ordered[middle]) / 2


def pipeline_report(conn: sqlite3.Connection, *, as_of: str) -> dict[str, Any]:
    """Submissions by status, median turnaround, overdue count."""
    asof = parse_date(as_of, "as_of")
    views = list_submissions(conn)
    by_status = {status: 0 for status in SUBMISSION_STATUSES}
    turnarounds: list[int] = []
    overdue = 0
    for view in views:
        by_status[str(view["status"])] += 1
        if view["turnaround_days"] is not None:
            turnarounds.append(int(view["turnaround_days"]))
        if view["status"] in ("received", "in_reading") and asof > parse_date(
            str(view["turnaround_due_on"]), "turnaround_due_on"
        ):
            overdue += 1
    return {
        "as_of": asof.isoformat(),
        "total": len(views),
        "by_status": by_status,
        "decided": len(turnarounds),
        "median_turnaround_days": _median(turnarounds),
        "overdue": overdue,
    }


def overdue_submissions(conn: sqlite3.Connection, *, as_of: str) -> dict[str, Any]:
    """Undecided submissions past their turnaround target, worst first."""
    asof = parse_date(as_of, "as_of")
    overdue = []
    for view in list_submissions(conn):
        if view["status"] not in ("received", "in_reading"):
            continue
        due = parse_date(str(view["turnaround_due_on"]), "turnaround_due_on")
        if asof > due:
            item = dict(view)
            item["days_overdue"] = (asof - due).days
            overdue.append(item)
    overdue.sort(key=lambda v: -int(v["days_overdue"]))
    return {"as_of": asof.isoformat(), "count": len(overdue), "overdue": overdue}


def overdue_deliveries(conn: sqlite3.Connection, *, as_of: str) -> dict[str, Any]:
    """Draft milestones past due undelivered, plus drafts delivered late."""
    asof = parse_date(as_of, "as_of")
    overdue = []
    delivered_late = []
    for commission in list_commissions(conn, status="active"):
        for milestone in commission["milestones"]:
            if milestone["kind"] not in DRAFT_MILESTONE_KINDS:
                continue
            due = parse_date(str(milestone["due_on"]), "due_on")
            if milestone["status"] == "pending" and asof > due:
                overdue.append(
                    {
                        "commission_code": commission["code"],
                        "working_title": commission["working_title"],
                        "writer_code": commission["writer_code"],
                        "kind": milestone["kind"],
                        "due_on": milestone["due_on"],
                        "days_overdue": (asof - due).days,
                    }
                )
        for draft in list_drafts(conn, str(commission["code"])):
            if draft["days_late"]:
                delivered_late.append(
                    {
                        "commission_code": commission["code"],
                        "draft_number": draft["draft_number"],
                        "milestone_kind": draft["milestone_kind"],
                        "submitted_on": draft["submitted_on"],
                        "deadline_on": draft["deadline_on"],
                        "days_late": draft["days_late"],
                    }
                )
    overdue.sort(key=lambda v: -int(v["days_overdue"]))
    return {
        "as_of": asof.isoformat(),
        "count": len(overdue),
        "overdue": overdue,
        "delivered_late": delivered_late,
    }


def commission_money_report(conn: sqlite3.Connection) -> dict[str, Any]:
    """Committed / paid / outstanding / kill fees across commissions.

    Committed counts the full fee of live and completed commissions,
    and for cancelled ones what was actually earned (milestones paid
    plus the kill fee). Outstanding is unpaid milestones on live
    commissions plus unpaid kill fees.
    """
    rows = []
    totals = {
        "committed_cents": 0,
        "paid_cents": 0,
        "outstanding_cents": 0,
        "kill_fees_cents": 0,
        "kill_fees_paid_cents": 0,
        "kill_fees_outstanding_cents": 0,
    }
    for commission in list_commissions(conn):
        kill = int(commission["kill_fee_cents"])
        kill_paid = kill if commission["kill_fee_paid_on"] else 0
        if commission["status"] == "cancelled":
            committed = int(commission["paid_cents"]) + kill
            outstanding = kill - kill_paid
        else:
            committed = int(commission["fee_cents"])
            outstanding = int(commission["outstanding_cents"])
        paid = int(commission["paid_cents"]) + kill_paid
        rows.append(
            {
                "commission_code": commission["code"],
                "working_title": commission["working_title"],
                "writer_code": commission["writer_code"],
                "status": commission["status"],
                "fee_cents": commission["fee_cents"],
                "committed_cents": committed,
                "paid_cents": paid,
                "outstanding_cents": outstanding,
                "kill_fee_cents": kill,
            }
        )
        totals["committed_cents"] += committed
        totals["paid_cents"] += paid
        totals["outstanding_cents"] += outstanding
        totals["kill_fees_cents"] += kill
        totals["kill_fees_paid_cents"] += kill_paid
        totals["kill_fees_outstanding_cents"] += kill - kill_paid
    return {"commissions": rows, **totals}


def options_expiring(
    conn: sqlite3.Connection, *, as_of: str, within_days: int = 90
) -> dict[str, Any]:
    """Live options expiring within a window, plus already-expired ones."""
    bounded_int(within_days, "within_days", minimum=0, maximum=3650)
    asof = parse_date(as_of, "as_of")
    horizon = asof + timedelta(days=within_days)
    expiring = []
    expired = []
    for option in list_options(conn, status="active"):
        expires = parse_date(str(option["expires_on"]), "expires_on")
        item = dict(option)
        item["days_left"] = (expires - asof).days
        if expires < asof:
            expired.append(item)
        elif expires <= horizon:
            expiring.append(item)
    return {
        "as_of": asof.isoformat(),
        "within_days": within_days,
        "count": len(expiring),
        "expiring": expiring,
        "expired_active": expired,
    }


def writer_history(conn: sqlite3.Connection, writer_code: str) -> dict[str, Any]:
    """Everything the department holds on one writer."""
    writer = get_writer(conn, writer_code)
    submissions = list_submissions(conn, writer_code=writer_code)
    commissions = list_commissions(conn, writer_code=writer_code)
    options = [o for o in list_options(conn) if o["writer_code"] == writer["person_code"]]
    money = commission_money_report(conn)
    mine = [r for r in money["commissions"] if r["writer_code"] == writer["person_code"]]
    return {
        "writer": writer,
        "submissions": submissions,
        "commissions": commissions,
        "options": options,
        "submission_count": len(submissions),
        "commission_count": len(commissions),
        "option_count": len(options),
        "paid_cents": sum(int(r["paid_cents"]) for r in mine),
        "outstanding_cents": sum(int(r["outstanding_cents"]) for r in mine),
        "option_fees_cents": sum(int(o["total_fee_cents"]) for o in options),
    }


def summary_report(conn: sqlite3.Connection, *, as_of: str) -> dict[str, Any]:
    """One-screen literary digest as of a date."""
    pipeline = pipeline_report(conn, as_of=as_of)
    deliveries = overdue_deliveries(conn, as_of=as_of)
    money = commission_money_report(conn)
    expiring = options_expiring(conn, as_of=as_of, within_days=90)
    return {
        "as_of": as_of,
        "writers": len(list_writers(conn, status="active")),
        "pipeline": pipeline,
        "overdue_deliveries": deliveries["count"],
        "delivered_late": len(deliveries["delivered_late"]),
        "committed_cents": money["committed_cents"],
        "paid_cents": money["paid_cents"],
        "outstanding_cents": money["outstanding_cents"],
        "kill_fees_outstanding_cents": money["kill_fees_outstanding_cents"],
        "options_expiring_90d": expiring["count"],
        "options_expired_active": len(expiring["expired_active"]),
    }
