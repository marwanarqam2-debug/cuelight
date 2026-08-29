"""Artist immigration and work permits: sponsorship to right to work.

The permission side of engaging international artists, distinct from
``travel`` (trips, manifests and per-diems for people who may already
work) and from ``people`` (contracts and casting): here the question
is whether a person may legally do the engagement at all.

The house holds a **sponsor licence** with a rating and a finite
**certificate of sponsorship** allocation. A **visa application**
ties a person to a production and an engagement window on a route
(creative worker, skilled worker, global talent, permitted paid
engagement, other). Sponsored routes need a certificate assigned
from the licence allocation before submission; assigning consumes
allocation, withdrawing an unused certificate returns it. Submission
is gated on the licence being active, the passport outliving the
engagement by six months, the route salary floor, and the
application fee plus immigration health surcharge being paid.
The surcharge is charged per six-month block of validity, main
applicant and each dependant alike, and is refundable on refusal
while the application fee is not.

Decisions grant a **validity window** that must be checked against
the engagement: a grant starting after the engagement begins, or
ending before it finishes, leaves a coverage gap the cover check
reports. Refusal opens an **appeal** window (fourteen days in
country, twenty-eight out); an allowed appeal returns the case for
a fresh decision. **Dependants** ride on the main application, a
child dependant being under eighteen at submission. **Right-to-work
checks** record who checked what and when permission ends, with a
follow-up date; nobody is cleared to work a date their permission
and check do not both cover. Sponsor **reporting events** (arrival,
no-show, change of circumstances, absence, early termination) fall
due ten days after the event and lateness is recorded. Curtailment
shortens a grant when an engagement ends early. Reports: the expiry
horizon across licences, visas, checks and passports, the cover
check for a person and window, costs per production, the pipeline,
allocation usage, and overdue sponsor reports. Money is integer
USD cents throughout.
"""

from __future__ import annotations

import sqlite3
from datetime import date, timedelta
from typing import Any

from cuelight import audit, people, productions, records
from cuelight.db import mutate, row_dict
from cuelight.errors import ConflictError, NotFoundError, StateError, ValidationError
from cuelight.validation import bounded_cents, bounded_int, clean_code, clean_text, parse_date
from cuelight.validation import choice as _choice

LICENCE_STATUSES = ("applied", "active", "suspended", "revoked", "expired")
LICENCE_RATINGS = ("A", "B")
ROUTES = (
    "creative_worker",
    "skilled_worker",
    "global_talent",
    "permitted_paid_engagement",
    "student",
    "other",
)
SPONSORED_ROUTES = ("creative_worker", "skilled_worker")
# Route salary floors, annualised integer cents.
ROUTE_SALARY_FLOOR_CENTS = {
    "creative_worker": 0,
    "skilled_worker": 3_870_000,
    "global_talent": 0,
    "permitted_paid_engagement": 0,
    "student": 0,
    "other": 0,
}
# Application fees by route, integer cents.
ROUTE_FEE_CENTS = {
    "creative_worker": 29_800,
    "skilled_worker": 71_900,
    "global_talent": 71_600,
    "permitted_paid_engagement": 11_500,
    "student": 49_000,
    "other": 29_800,
}
HEALTH_SURCHARGE_YEAR_CENTS = 103_500
APPLICATION_STATUSES = (
    "draft",
    "ready",
    "submitted",
    "biometrics",
    "granted",
    "refused",
    "appeal",
    "withdrawn",
    "curtailed",
    "expired",
)
LIVE_STATUSES = ("draft", "ready", "submitted", "biometrics", "appeal")
CERTIFICATE_STATUSES = ("assigned", "used", "withdrawn", "expired")
DEPENDANT_RELATIONS = ("spouse", "partner", "child", "other")
DEPENDANT_STATUSES = ("included", "granted", "refused", "withdrawn")
FEE_KINDS = (
    "application_fee",
    "health_surcharge",
    "dependant_fee",
    "dependant_surcharge",
    "priority",
    "other",
)
FEE_STATUSES = ("due", "paid", "refund_pending", "refunded", "waived")
REFUNDABLE_KINDS = ("health_surcharge", "dependant_surcharge")
CHECK_KINDS = ("online_share_code", "manual_document", "employer_checking_service")
CHECK_OUTCOMES = ("clear", "restricted", "failed")
EVENT_KINDS = (
    "arrival",
    "no_show",
    "change_of_circumstances",
    "absence",
    "early_termination",
    "address_change",
)
APPEAL_OUTCOMES = ("allowed", "dismissed", "withdrawn")
MAX_MONEY_CENTS = 10_000_000_000
PASSPORT_MARGIN_DAYS = 183
REPORT_DUE_DAYS = 10
APPEAL_DAYS_IN_COUNTRY = 14
APPEAL_DAYS_OUT_COUNTRY = 28
CERTIFICATE_VALID_DAYS = 90


# Explicit allowlists for the SQL identifiers this
# module interpolates (see cuelight.records).
_CODE_TABLES = frozenset(
    {
        "certificates_of_sponsorship",
        "immigration_applications",
        "immigration_fees",
        "sponsor_licences",
    }
)
_LIST_FROM = frozenset(
    {
        "certificates_of_sponsorship",
        "immigration_applications",
        "immigration_dependants",
        "immigration_events",
        "immigration_fees",
        "right_to_work_checks",
        "sponsor_licences",
    }
)
_LIST_ORDERS = frozenset(
    {
        "assigned_on, code",
        "checked_on DESC, id DESC",
        "code",
        "due_on, id",
        "engagement_starts_on, code",
        "id",
    }
)
_LIST_ID_COLUMNS = frozenset({"id"})


_records = records.RecordSet(
    code_tables=_CODE_TABLES,
    list_from=_LIST_FROM,
    list_orders=_LIST_ORDERS,
    list_id_columns=_LIST_ID_COLUMNS,
)
_list = _records.list_views
_by_code = _records.by_code
_check_unique = _records.check_unique


def _transition_day(current: str | None, on: str, field: str = "on") -> date:
    day = parse_date(on, field)
    if current and day.isoformat() < current:
        raise ValidationError(f"{field} cannot precede {current}", code="bad_range")
    return day


def health_surcharge_cents(validity_days: int) -> int:
    """Surcharge for one person: per started six-month block of validity."""
    blocks = -(-validity_days // 183)
    return blocks * (HEALTH_SURCHARGE_YEAR_CENTS // 2)


def _age_on(born: date, day: date) -> int:
    years = day.year - born.year
    if (day.month, day.day) < (born.month, born.day):
        years -= 1
    return years


# ------------------------------------------------------------------- licences


def _licence_view(conn: sqlite3.Connection, licence_id: int) -> dict[str, Any]:
    row = conn.execute("SELECT * FROM sponsor_licences WHERE id = ?", (licence_id,)).fetchone()
    view = row_dict(row)
    if view is None:
        raise NotFoundError(
            f"sponsor licence #{licence_id} does not exist", code="licence_not_found"
        )
    counts = conn.execute(
        "SELECT COALESCE(SUM(status = 'assigned'), 0) AS assigned,"
        " COALESCE(SUM(status = 'used'), 0) AS used,"
        " COALESCE(SUM(status = 'withdrawn'), 0) AS withdrawn,"
        " COALESCE(SUM(status = 'expired'), 0) AS expired"
        " FROM certificates_of_sponsorship WHERE licence_id = ?",
        (licence_id,),
    ).fetchone()
    view["certificates_assigned"] = int(counts["assigned"])
    view["certificates_used"] = int(counts["used"])
    view["certificates_withdrawn"] = int(counts["withdrawn"])
    view["certificates_expired"] = int(counts["expired"])
    # An expired certificate was spent: it does not return allocation.
    view["allocation_used"] = (
        view["certificates_assigned"] + view["certificates_used"] + view["certificates_expired"]
    )
    view["allocation_left"] = int(view["allocation_total"]) - view["allocation_used"]
    return view


def get_licence(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """Fetch one sponsor licence by code, with allocation usage."""
    row = _by_code(conn, "sponsor_licences", code, "licence", "licence code")
    return _licence_view(conn, int(row["id"]))


def create_licence(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    holder_name: str,
    licence_number: str = "",
    allocation_total: int = 0,
    authorising_officer: str = "",
    notes: str = "",
) -> dict[str, Any]:
    """Record a sponsor licence application (activate when granted)."""
    licence_code = clean_code(code, "licence code")
    allocation = bounded_int(allocation_total, "allocation_total", minimum=0, maximum=10000)
    number = clean_text(licence_number, "licence_number", max_length=40, allow_empty=True)
    with mutate(conn):
        _check_unique(conn, "sponsor_licences", licence_code, "licence")
        if (
            number
            and conn.execute(
                "SELECT id FROM sponsor_licences WHERE licence_number = ?", (number,)
            ).fetchone()
        ):
            raise ConflictError(
                f"licence number {number} is already recorded", code="licence_number_taken"
            )
        cursor = conn.execute(
            "INSERT INTO sponsor_licences (code, holder_name, licence_number,"
            " allocation_total, authorising_officer, notes) VALUES (?, ?, ?, ?, ?, ?)",
            (
                licence_code,
                clean_text(holder_name, "holder_name", max_length=160),
                number,
                allocation,
                clean_text(
                    authorising_officer, "authorising_officer", max_length=120, allow_empty=True
                ),
                clean_text(notes, "notes", max_length=1000, allow_empty=True),
            ),
        )
        licence_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "immigration.licence_create",
            "sponsor_licence",
            licence_id,
            {"code": licence_code},
        )
    return _licence_view(conn, licence_id)


def list_licences(conn: sqlite3.Connection, *, status: str | None = None) -> list[dict[str, Any]]:
    """List sponsor licences, optionally by status."""
    clauses: list[str] = []
    params: list[Any] = []
    if status is not None:
        clauses.append("status = ?")
        params.append(_choice(status, LICENCE_STATUSES, "status"))
    return _list(
        conn, "sponsor_licences", clauses, params, "code", lambda i: _licence_view(conn, i)
    )


def set_licence_status(
    conn: sqlite3.Connection,
    actor: str,
    code: str,
    status: str,
    *,
    on: str,
    licence_number: str | None = None,
    issued_on: str | None = None,
    expires_on: str | None = None,
    rating: str | None = None,
    allocation_total: int | None = None,
    note: str = "",
) -> dict[str, Any]:
    """Activate, suspend, reinstate, revoke or expire a licence.

    Activation needs a licence number, an issue and expiry date and a
    rating. Suspension and revocation block new certificates and
    submissions but leave granted visas standing.
    """
    with mutate(conn):
        licence = get_licence(conn, code)
        status = _choice(status, LICENCE_STATUSES, "status")
        day = parse_date(on, "on")
        current = str(licence["status"])
        allowed = {
            "applied": ("active", "revoked"),
            "active": ("suspended", "revoked", "expired"),
            "suspended": ("active", "revoked", "expired"),
            "revoked": (),
            "expired": (),
        }
        if status not in allowed[current]:
            raise StateError(
                f"{licence['code']} is {current}; it cannot become {status}",
                code="bad_transition",
            )
        number = licence["licence_number"]
        issued = licence["issued_on"]
        expires = licence["expires_on"]
        grade = licence["rating"]
        allocation = int(licence["allocation_total"])
        if status == "active" and current == "applied":
            number = clean_text(licence_number or "", "licence_number", max_length=40)
            if issued_on is None or expires_on is None:
                raise ValidationError(
                    "activation needs issued_on and expires_on", code="bad_licence"
                )
            issued_day = parse_date(issued_on, "issued_on")
            expires_day = parse_date(expires_on, "expires_on")
            if expires_day <= issued_day:
                raise ValidationError("expires_on must follow issued_on", code="bad_range")
            issued, expires = issued_day.isoformat(), expires_day.isoformat()
            grade = _choice(rating or "A", LICENCE_RATINGS, "rating")
            if allocation_total is not None:
                allocation = bounded_int(
                    allocation_total, "allocation_total", minimum=0, maximum=10000
                )
        if status in ("suspended", "revoked") and not note.strip():
            raise ValidationError(f"{status} needs a note", code="note_required")
        if (
            number
            and number != licence["licence_number"]
            and conn.execute(
                "SELECT id FROM sponsor_licences WHERE licence_number = ? AND id <> ?",
                (number, licence["id"]),
            ).fetchone()
        ):
            raise ConflictError(
                f"licence number {number} is already recorded", code="licence_number_taken"
            )
        conn.execute(
            "UPDATE sponsor_licences SET status = ?, licence_number = ?, issued_on = ?,"
            " expires_on = ?, rating = ?, allocation_total = ?, status_on = ?,"
            " status_note = ? WHERE id = ?",
            (
                status,
                number,
                issued,
                expires,
                grade,
                allocation,
                day.isoformat(),
                clean_text(note, "note", max_length=500, allow_empty=True),
                licence["id"],
            ),
        )
        audit.record(
            conn,
            actor,
            "immigration.licence_status",
            "sponsor_licence",
            int(licence["id"]),
            {"code": licence["code"], "status": status},
        )
    return _licence_view(conn, int(licence["id"]))


def set_licence_allocation(
    conn: sqlite3.Connection, actor: str, code: str, *, allocation_total: int, on: str
) -> dict[str, Any]:
    """Resize a licence's certificate allocation, never below usage."""
    with mutate(conn):
        licence = get_licence(conn, code)
        if licence["status"] in ("revoked", "expired"):
            raise StateError(f"{licence['code']} is {licence['status']}", code="bad_transition")
        allocation = bounded_int(allocation_total, "allocation_total", minimum=0, maximum=10000)
        if allocation < int(licence["allocation_used"]):
            raise ValidationError(
                "allocation cannot fall below certificates already assigned or used",
                code="allocation_below_usage",
            )
        day = parse_date(on, "on")
        conn.execute(
            "UPDATE sponsor_licences SET allocation_total = ?, status_on = ? WHERE id = ?",
            (allocation, day.isoformat(), licence["id"]),
        )
        audit.record(
            conn,
            actor,
            "immigration.licence_allocation",
            "sponsor_licence",
            int(licence["id"]),
            {"code": licence["code"], "allocation_total": allocation},
        )
    return _licence_view(conn, int(licence["id"]))


# ---------------------------------------------------------------- applications


def _fee_sums(conn: sqlite3.Connection, application_id: int) -> dict[str, int]:
    row = conn.execute(
        "SELECT COALESCE(SUM(CASE WHEN status = 'due' THEN amount_cents END), 0) AS due,"
        " COALESCE(SUM(CASE WHEN status = 'paid' THEN amount_cents END), 0) AS paid,"
        " COALESCE(SUM(CASE WHEN status = 'refund_pending' THEN amount_cents END), 0)"
        "   AS refund_pending,"
        " COALESCE(SUM(CASE WHEN status = 'refunded' THEN amount_cents END), 0) AS refunded,"
        " COALESCE(SUM(CASE WHEN status = 'waived' THEN amount_cents END), 0) AS waived"
        " FROM immigration_fees WHERE application_id = ?",
        (application_id,),
    ).fetchone()
    return {
        f"fees_{key}_cents": int(row[key])
        for key in ("due", "paid", "refund_pending", "refunded", "waived")
    }


def _application_view(conn: sqlite3.Connection, application_id: int) -> dict[str, Any]:
    row = conn.execute(
        "SELECT a.*, p.code AS person_code, p.name AS person_name,"
        " prod.code AS production_code, lic.code AS licence_code,"
        " lic.status AS licence_status,"
        " cert.code AS certificate_code, cert.status AS certificate_status,"
        " cert.reference AS certificate_reference"
        " FROM immigration_applications a"
        " JOIN people p ON p.id = a.person_id"
        " LEFT JOIN productions prod ON prod.id = a.production_id"
        " LEFT JOIN sponsor_licences lic ON lic.id = a.licence_id"
        " LEFT JOIN certificates_of_sponsorship cert ON cert.id = a.certificate_id"
        " WHERE a.id = ?",
        (application_id,),
    ).fetchone()
    view = row_dict(row)
    if view is None:
        raise NotFoundError(
            f"application #{application_id} does not exist", code="application_not_found"
        )
    view.update(_fee_sums(conn, application_id))
    dependants = conn.execute(
        "SELECT COUNT(*) AS total,"
        " COALESCE(SUM(status = 'included'), 0) AS included,"
        " COALESCE(SUM(status = 'granted'), 0) AS granted"
        " FROM immigration_dependants WHERE application_id = ?",
        (application_id,),
    ).fetchone()
    view["dependants"] = int(dependants["total"])
    view["dependants_included"] = int(dependants["included"])
    view["dependants_granted"] = int(dependants["granted"])
    # Coverage of the engagement by the granted validity window.
    gaps: list[str] = []
    if view["valid_from"] and view["valid_from"] > view["engagement_starts_on"]:
        gaps.append("validity starts after the engagement begins")
    if view["valid_until"] and view["valid_until"] < view["engagement_ends_on"]:
        gaps.append("validity ends before the engagement finishes")
    view["coverage_gaps"] = gaps
    return view


def get_application(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """Fetch one immigration application by code."""
    row = _by_code(conn, "immigration_applications", code, "application", "application code")
    return _application_view(conn, int(row["id"]))


def create_application(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    person_code: str,
    route: str,
    engagement_starts_on: str,
    engagement_ends_on: str,
    production_code: str | None = None,
    licence_code: str | None = None,
    job_title: str = "",
    salary_cents: int = 0,
    passport_country: str = "",
    passport_expires_on: str | None = None,
    in_country: bool = False,
    notes: str = "",
) -> dict[str, Any]:
    """Draft a visa/permit application for a person and engagement.

    One live application per person per overlapping engagement: a
    second draft whose window overlaps a live case for the same
    person is a conflict, not a queue.
    """
    application_code = clean_code(code, "application code")
    route = _choice(route, ROUTES, "route")
    with mutate(conn):
        person = people.get_person(conn, person_code)
        production = productions.get_production(conn, production_code) if production_code else None
        licence = get_licence(conn, licence_code) if licence_code else None
        if route in SPONSORED_ROUTES and licence is None:
            raise ValidationError(
                f"the {route} route needs a sponsor licence", code="licence_required"
            )
        starts = parse_date(engagement_starts_on, "engagement_starts_on")
        ends = parse_date(engagement_ends_on, "engagement_ends_on")
        if ends < starts:
            raise ValidationError(
                "engagement_ends_on cannot precede engagement_starts_on", code="bad_range"
            )
        salary = bounded_cents(salary_cents, "salary_cents", maximum=MAX_MONEY_CENTS)
        passport_expires = (
            parse_date(passport_expires_on, "passport_expires_on") if passport_expires_on else None
        )
        overlap = conn.execute(
            "SELECT code FROM immigration_applications WHERE person_id = ?"
            " AND status IN ('draft', 'ready', 'submitted', 'biometrics', 'appeal', 'granted')"
            " AND engagement_starts_on <= ? AND engagement_ends_on >= ?",
            (person["id"], ends.isoformat(), starts.isoformat()),
        ).fetchone()
        if overlap is not None:
            raise ConflictError(
                f"{person['code']} already has live application {overlap['code']}"
                " overlapping this engagement",
                code="application_overlap",
            )
        _check_unique(conn, "immigration_applications", application_code, "application")
        cursor = conn.execute(
            "INSERT INTO immigration_applications (code, person_id, production_id,"
            " licence_id, route, job_title, salary_cents, engagement_starts_on,"
            " engagement_ends_on, passport_country, passport_expires_on, in_country,"
            " notes) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                application_code,
                person["id"],
                int(production["id"]) if production else None,
                int(licence["id"]) if licence else None,
                route,
                clean_text(job_title, "job_title", max_length=120, allow_empty=True),
                salary,
                starts.isoformat(),
                ends.isoformat(),
                clean_text(passport_country, "passport_country", max_length=60, allow_empty=True),
                passport_expires.isoformat() if passport_expires else None,
                1 if in_country else 0,
                clean_text(notes, "notes", max_length=1000, allow_empty=True),
            ),
        )
        application_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "immigration.application_create",
            "immigration_application",
            application_id,
            {"code": application_code, "person": person["code"], "route": route},
        )
    return _application_view(conn, application_id)


def list_applications(
    conn: sqlite3.Connection,
    *,
    person_code: str | None = None,
    production_code: str | None = None,
    status: str | None = None,
    route: str | None = None,
) -> list[dict[str, Any]]:
    """List applications, optionally by person, production, status, route."""
    clauses: list[str] = []
    params: list[Any] = []
    if person_code is not None:
        clauses.append("person_id = ?")
        params.append(people.get_person(conn, person_code)["id"])
    if production_code is not None:
        clauses.append("production_id = ?")
        params.append(productions.get_production(conn, production_code)["id"])
    if status is not None:
        clauses.append("status = ?")
        params.append(_choice(status, APPLICATION_STATUSES, "status"))
    if route is not None:
        clauses.append("route = ?")
        params.append(_choice(route, ROUTES, "route"))
    return _list(
        conn,
        "immigration_applications",
        clauses,
        params,
        "engagement_starts_on, code",
        lambda i: _application_view(conn, i),
    )


def _validity_days(application: dict[str, Any]) -> int:
    starts = parse_date(str(application["engagement_starts_on"]), "engagement_starts_on")
    ends = parse_date(str(application["engagement_ends_on"]), "engagement_ends_on")
    return (ends - starts).days + 1


def quote_fees(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """The fee schedule an application should carry, before recording."""
    application = get_application(conn, code)
    days = _validity_days(application)
    surcharge = health_surcharge_cents(days)
    dependants = int(application["dependants_included"]) + int(application["dependants_granted"])
    lines: list[dict[str, Any]] = [
        {"kind": "application_fee", "amount_cents": ROUTE_FEE_CENTS[application["route"]]},
        {"kind": "health_surcharge", "amount_cents": surcharge},
    ]
    if dependants:
        lines.append(
            {
                "kind": "dependant_fee",
                "amount_cents": ROUTE_FEE_CENTS[application["route"]] * dependants,
            }
        )
        lines.append({"kind": "dependant_surcharge", "amount_cents": surcharge * dependants})
    return {
        "application_code": application["code"],
        "route": application["route"],
        "validity_days": days,
        "dependants": dependants,
        "lines": lines,
        "total_cents": sum(int(line["amount_cents"]) for line in lines),
    }


def submission_reasons(
    conn: sqlite3.Connection, application: dict[str, Any], on: date
) -> list[str]:
    """Every reason an application may not be submitted on ``on``."""
    reasons: list[str] = []
    if application["status"] not in ("draft", "ready"):
        reasons.append(f"application is {application['status']}")
    if application["route"] in SPONSORED_ROUTES:
        if application["licence_status"] != "active":
            reasons.append(f"sponsor licence is {application['licence_status']}")
        if application["certificate_status"] != "assigned":
            reasons.append("no certificate of sponsorship is assigned")
    floor = ROUTE_SALARY_FLOOR_CENTS[str(application["route"])]
    if int(application["salary_cents"]) < floor:
        reasons.append("salary is below the route floor")
    if not application["passport_expires_on"]:
        reasons.append("passport expiry is not recorded")
    else:
        needed = parse_date(
            str(application["engagement_ends_on"]), "engagement_ends_on"
        ) + timedelta(days=PASSPORT_MARGIN_DAYS)
        if application["passport_expires_on"] < needed.isoformat():
            reasons.append("passport expires within six months of the engagement end")
    quote = quote_fees(conn, str(application["code"]))
    covered = int(application["fees_paid_cents"]) + int(application["fees_waived_cents"])
    if covered < int(quote["total_cents"]):
        reasons.append("application fee and health surcharge are not fully paid")
    if on.isoformat() > application["engagement_ends_on"]:
        reasons.append("the engagement has already ended")
    return reasons


def check_submission(conn: sqlite3.Connection, code: str, *, on: str) -> dict[str, Any]:
    """Answer whether an application could be submitted on a date."""
    application = get_application(conn, code)
    day = parse_date(on, "on")
    reasons = submission_reasons(conn, application, day)
    return {
        "application_code": application["code"],
        "on": day.isoformat(),
        "ready": not reasons,
        "reasons": reasons,
    }


# ---------------------------------------------------------------- certificates


def _certificate_view(conn: sqlite3.Connection, certificate_id: int) -> dict[str, Any]:
    row = conn.execute(
        "SELECT c.*, lic.code AS licence_code, a.code AS application_code,"
        " p.code AS person_code"
        " FROM certificates_of_sponsorship c"
        " JOIN sponsor_licences lic ON lic.id = c.licence_id"
        " JOIN immigration_applications a ON a.id = c.application_id"
        " JOIN people p ON p.id = a.person_id WHERE c.id = ?",
        (certificate_id,),
    ).fetchone()
    view = row_dict(row)
    if view is None:
        raise NotFoundError(
            f"certificate #{certificate_id} does not exist", code="certificate_not_found"
        )
    return view


def assign_certificate(
    conn: sqlite3.Connection,
    actor: str,
    application_code: str,
    *,
    code: str,
    reference: str,
    assigned_on: str,
) -> dict[str, Any]:
    """Assign a certificate of sponsorship, consuming licence allocation.

    The certificate is valid for ninety days from assignment; the
    application must be submitted inside that window.
    """
    with mutate(conn):
        application = get_application(conn, application_code)
        if application["route"] not in SPONSORED_ROUTES:
            raise StateError(
                f"the {application['route']} route is not sponsored", code="not_sponsored"
            )
        if application["status"] not in ("draft", "ready"):
            raise StateError(
                f"{application['code']} is {application['status']}; certificates are"
                " assigned before submission",
                code="bad_transition",
            )
        if application["certificate_status"] == "assigned":
            raise ConflictError(
                f"{application['code']} already holds certificate"
                f" {application['certificate_code']}",
                code="certificate_assigned",
            )
        licence = _licence_view(conn, int(application["licence_id"]))
        if licence["status"] != "active":
            raise StateError(
                f"licence {licence['code']} is {licence['status']}", code="licence_not_active"
            )
        if int(licence["allocation_left"]) < 1:
            raise StateError(
                f"licence {licence['code']} has no certificate allocation left",
                code="allocation_exhausted",
            )
        certificate_code = clean_code(code, "certificate code")
        ref = clean_text(reference, "reference", max_length=40)
        assigned = parse_date(assigned_on, "assigned_on")
        valid_until = assigned + timedelta(days=CERTIFICATE_VALID_DAYS)
        _check_unique(conn, "certificates_of_sponsorship", certificate_code, "certificate")
        if conn.execute(
            "SELECT id FROM certificates_of_sponsorship WHERE reference = ?", (ref,)
        ).fetchone():
            raise ConflictError(f"reference {ref} is already used", code="reference_taken")
        cursor = conn.execute(
            "INSERT INTO certificates_of_sponsorship (code, reference, licence_id,"
            " application_id, assigned_on, valid_until) VALUES (?, ?, ?, ?, ?, ?)",
            (
                certificate_code,
                ref,
                licence["id"],
                application["id"],
                assigned.isoformat(),
                valid_until.isoformat(),
            ),
        )
        certificate_id = int(cursor.lastrowid or 0)
        conn.execute(
            "UPDATE immigration_applications SET certificate_id = ? WHERE id = ?",
            (certificate_id, application["id"]),
        )
        audit.record(
            conn,
            actor,
            "immigration.certificate_assign",
            "certificate_of_sponsorship",
            certificate_id,
            {"code": certificate_code, "application": application["code"]},
        )
    return _certificate_view(conn, certificate_id)


def withdraw_certificate(
    conn: sqlite3.Connection, actor: str, code: str, *, on: str, note: str
) -> dict[str, Any]:
    """Withdraw an unused certificate, returning its allocation."""
    with mutate(conn):
        row = _by_code(conn, "certificates_of_sponsorship", code, "certificate", "certificate code")
        certificate = _certificate_view(conn, int(row["id"]))
        if certificate["status"] != "assigned":
            raise StateError(
                f"certificate {certificate['code']} is {certificate['status']} and cannot"
                " be withdrawn",
                code="bad_transition",
            )
        day = _transition_day(certificate["assigned_on"], on)
        conn.execute(
            "UPDATE certificates_of_sponsorship SET status = 'withdrawn',"
            " decided_on = ?, decision_note = ? WHERE id = ?",
            (day.isoformat(), clean_text(note, "note", max_length=500), certificate["id"]),
        )
        conn.execute(
            "UPDATE immigration_applications SET certificate_id = NULL" " WHERE certificate_id = ?",
            (certificate["id"],),
        )
        audit.record(
            conn,
            actor,
            "immigration.certificate_withdraw",
            "certificate_of_sponsorship",
            int(certificate["id"]),
            {"code": certificate["code"]},
        )
    return _certificate_view(conn, int(certificate["id"]))


def expire_certificates(conn: sqlite3.Connection, actor: str, *, on: str) -> list[dict[str, Any]]:
    """Expire assigned certificates past their ninety-day validity.

    Expiry does not return allocation: the certificate was spent.
    """
    day = parse_date(on, "on")
    with mutate(conn):
        rows = conn.execute(
            "SELECT id FROM certificates_of_sponsorship"
            " WHERE status = 'assigned' AND valid_until < ? ORDER BY id",
            (day.isoformat(),),
        ).fetchall()
        expired: list[dict[str, Any]] = []
        for row in rows:
            conn.execute(
                "UPDATE certificates_of_sponsorship SET status = 'expired',"
                " decided_on = ? WHERE id = ?",
                (day.isoformat(), row["id"]),
            )
            conn.execute(
                "UPDATE immigration_applications SET certificate_id = NULL"
                " WHERE certificate_id = ?",
                (row["id"],),
            )
            audit.record(
                conn,
                actor,
                "immigration.certificate_expire",
                "certificate_of_sponsorship",
                int(row["id"]),
                {},
            )
            expired.append(_certificate_view(conn, int(row["id"])))
    return expired


def list_certificates(
    conn: sqlite3.Connection,
    *,
    licence_code: str | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    """List certificates of sponsorship."""
    clauses: list[str] = []
    params: list[Any] = []
    if licence_code is not None:
        clauses.append("licence_id = ?")
        params.append(get_licence(conn, licence_code)["id"])
    if status is not None:
        clauses.append("status = ?")
        params.append(_choice(status, CERTIFICATE_STATUSES, "status"))
    return _list(
        conn,
        "certificates_of_sponsorship",
        clauses,
        params,
        "assigned_on, code",
        lambda i: _certificate_view(conn, i),
    )


# ----------------------------------------------------------------- dependants


def _dependant_view(conn: sqlite3.Connection, dependant_id: int) -> dict[str, Any]:
    row = conn.execute(
        "SELECT d.*, a.code AS application_code FROM immigration_dependants d"
        " JOIN immigration_applications a ON a.id = d.application_id WHERE d.id = ?",
        (dependant_id,),
    ).fetchone()
    view = row_dict(row)
    if view is None:
        raise NotFoundError(f"dependant #{dependant_id} does not exist", code="dependant_not_found")
    return view


def add_dependant(
    conn: sqlite3.Connection,
    actor: str,
    application_code: str,
    *,
    full_name: str,
    relation: str,
    date_of_birth: str,
    passport_expires_on: str | None = None,
) -> dict[str, Any]:
    """Add a dependant to a draft application (children under eighteen)."""
    with mutate(conn):
        application = get_application(conn, application_code)
        if application["status"] not in ("draft", "ready"):
            raise StateError(
                f"{application['code']} is {application['status']}; dependants are added"
                " before submission",
                code="bad_transition",
            )
        relation = _choice(relation, DEPENDANT_RELATIONS, "relation")
        born = parse_date(date_of_birth, "date_of_birth")
        starts = parse_date(str(application["engagement_starts_on"]), "engagement_starts_on")
        if born >= starts:
            raise ValidationError("date_of_birth must precede the engagement", code="bad_range")
        if relation == "child" and _age_on(born, starts) >= 18:
            raise ValidationError(
                "a child dependant must be under eighteen at the engagement start",
                code="dependant_too_old",
            )
        passport_expires = (
            parse_date(passport_expires_on, "passport_expires_on") if passport_expires_on else None
        )
        cursor = conn.execute(
            "INSERT INTO immigration_dependants (application_id, full_name, relation,"
            " date_of_birth, passport_expires_on) VALUES (?, ?, ?, ?, ?)",
            (
                application["id"],
                clean_text(full_name, "full_name", max_length=120),
                relation,
                born.isoformat(),
                passport_expires.isoformat() if passport_expires else None,
            ),
        )
        dependant_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "immigration.dependant_add",
            "immigration_dependant",
            dependant_id,
            {"application": application["code"], "relation": relation},
        )
    return _dependant_view(conn, dependant_id)


def withdraw_dependant(
    conn: sqlite3.Connection, actor: str, dependant_id: int, *, on: str
) -> dict[str, Any]:
    """Withdraw an included dependant before decision."""
    with mutate(conn):
        dependant = _dependant_view(conn, dependant_id)
        if dependant["status"] != "included":
            raise StateError(
                f"dependant #{dependant_id} is {dependant['status']}", code="bad_transition"
            )
        day = parse_date(on, "on")
        conn.execute(
            "UPDATE immigration_dependants SET status = 'withdrawn', decided_on = ?"
            " WHERE id = ?",
            (day.isoformat(), dependant_id),
        )
        audit.record(
            conn,
            actor,
            "immigration.dependant_withdraw",
            "immigration_dependant",
            dependant_id,
            {"application": dependant["application_code"]},
        )
    return _dependant_view(conn, dependant_id)


def list_dependants(conn: sqlite3.Connection, application_code: str) -> list[dict[str, Any]]:
    """List an application's dependants."""
    application = get_application(conn, application_code)
    return _list(
        conn,
        "immigration_dependants",
        ["application_id = ?"],
        [application["id"]],
        "id",
        lambda i: _dependant_view(conn, i),
    )


# ----------------------------------------------------------------------- fees


def _fee_view(conn: sqlite3.Connection, fee_id: int) -> dict[str, Any]:
    row = conn.execute(
        "SELECT f.*, a.code AS application_code FROM immigration_fees f"
        " JOIN immigration_applications a ON a.id = f.application_id WHERE f.id = ?",
        (fee_id,),
    ).fetchone()
    view = row_dict(row)
    if view is None:
        raise NotFoundError(f"fee #{fee_id} does not exist", code="fee_not_found")
    return view


def record_fee(
    conn: sqlite3.Connection,
    actor: str,
    application_code: str,
    *,
    code: str,
    kind: str,
    amount_cents: int,
    due_on: str,
    notes: str = "",
) -> dict[str, Any]:
    """Record a fee due on an application."""
    with mutate(conn):
        application = get_application(conn, application_code)
        if application["status"] in ("withdrawn", "expired"):
            raise StateError(
                f"{application['code']} is {application['status']}", code="bad_transition"
            )
        fee_code = clean_code(code, "fee code")
        kind = _choice(kind, FEE_KINDS, "kind")
        amount = bounded_cents(amount_cents, "amount_cents", minimum=1, maximum=MAX_MONEY_CENTS)
        due = parse_date(due_on, "due_on")
        _check_unique(conn, "immigration_fees", fee_code, "fee")
        cursor = conn.execute(
            "INSERT INTO immigration_fees (code, application_id, kind, amount_cents,"
            " due_on, notes) VALUES (?, ?, ?, ?, ?, ?)",
            (
                fee_code,
                application["id"],
                kind,
                amount,
                due.isoformat(),
                clean_text(notes, "notes", max_length=500, allow_empty=True),
            ),
        )
        fee_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "immigration.fee_record",
            "immigration_fee",
            fee_id,
            {"application": application["code"], "kind": kind, "amount_cents": amount},
        )
    return _fee_view(conn, fee_id)


def charge_quoted_fees(
    conn: sqlite3.Connection, actor: str, application_code: str, *, due_on: str
) -> list[dict[str, Any]]:
    """Record every quoted fee line not already charged, in one go."""
    application = get_application(conn, application_code)
    quote = quote_fees(conn, application_code)
    existing = {
        str(row["kind"])
        for row in conn.execute(
            "SELECT kind FROM immigration_fees WHERE application_id = ?"
            " AND status IN ('due', 'paid', 'waived')",
            (application["id"],),
        ).fetchall()
    }
    charged: list[dict[str, Any]] = []
    for line in quote["lines"]:
        if line["kind"] in existing:
            continue
        charged.append(
            record_fee(
                conn,
                actor,
                application_code,
                code=f"FEE-{application['id']}-{str(line['kind']).split('_')[0].upper()}",
                kind=str(line["kind"]),
                amount_cents=int(line["amount_cents"]),
                due_on=due_on,
            )
        )
    return charged


def advance_fee(
    conn: sqlite3.Connection,
    actor: str,
    code: str,
    *,
    outcome: str,
    on: str,
    reference: str = "",
    note: str = "",
) -> dict[str, Any]:
    """Pay, waive or refund a fee along its state machine."""
    with mutate(conn):
        row = _by_code(conn, "immigration_fees", code, "fee", "fee code")
        fee = _fee_view(conn, int(row["id"]))
        outcome = _choice(outcome, ("paid", "waived", "refunded"), "outcome")
        allowed = {"due": ("paid", "waived"), "refund_pending": ("refunded",)}
        if outcome not in allowed.get(str(fee["status"]), ()):
            raise StateError(
                f"fee {fee['code']} is {fee['status']} and cannot become {outcome}",
                code="bad_transition",
            )
        if outcome == "waived" and not note.strip():
            raise ValidationError("waiving a fee needs a note", code="note_required")
        day = _transition_day(fee["due_on"], on) if outcome == "paid" else parse_date(on, "on")
        column = records.require_identifier(
            {"paid": "paid_on", "waived": "decided_on", "refunded": "decided_on"}[outcome],
            frozenset({"decided_on", "paid_on"}),
            "column",
        )
        conn.execute(
            f"UPDATE immigration_fees SET status = ?, {column} = ?, reference = ?,"
            " decision_note = ? WHERE id = ?",
            (
                outcome,
                day.isoformat(),
                clean_text(reference, "reference", max_length=80, allow_empty=True),
                clean_text(note, "note", max_length=500, allow_empty=True),
                fee["id"],
            ),
        )
        audit.record(
            conn,
            actor,
            "immigration.fee_advance",
            "immigration_fee",
            int(fee["id"]),
            {"application": fee["application_code"], "outcome": outcome},
        )
    return _fee_view(conn, int(fee["id"]))


def list_fees(
    conn: sqlite3.Connection,
    application_code: str,
    *,
    status: str | None = None,
) -> list[dict[str, Any]]:
    """List an application's fees."""
    application = get_application(conn, application_code)
    clauses = ["application_id = ?"]
    params: list[Any] = [application["id"]]
    if status is not None:
        clauses.append("status = ?")
        params.append(_choice(status, FEE_STATUSES, "status"))
    return _list(
        conn, "immigration_fees", clauses, params, "due_on, id", lambda i: _fee_view(conn, i)
    )


# ------------------------------------------------------------------ decisions


def submit_application(
    conn: sqlite3.Connection, actor: str, code: str, *, on: str
) -> dict[str, Any]:
    """Submit an application, gated on every submission rule.

    The certificate, if any, must still be inside its ninety-day
    validity and is marked used.
    """
    with mutate(conn):
        application = get_application(conn, code)
        day = parse_date(on, "on")
        reasons = submission_reasons(conn, application, day)
        if application["certificate_id"] is not None:
            certificate = _certificate_view(conn, int(application["certificate_id"]))
            if day.isoformat() > certificate["valid_until"]:
                reasons.append("the certificate of sponsorship has expired")
        if reasons:
            raise StateError(
                f"{application['code']} cannot be submitted: {'; '.join(reasons)}",
                code="not_ready",
            )
        if application["certificate_id"] is not None:
            conn.execute(
                "UPDATE certificates_of_sponsorship SET status = 'used', decided_on = ?"
                " WHERE id = ?",
                (day.isoformat(), application["certificate_id"]),
            )
        conn.execute(
            "UPDATE immigration_applications SET status = 'submitted', submitted_on = ?,"
            " submitted_by = ? WHERE id = ?",
            (day.isoformat(), actor, application["id"]),
        )
        audit.record(
            conn,
            actor,
            "immigration.application_submit",
            "immigration_application",
            int(application["id"]),
            {"code": application["code"]},
        )
    return _application_view(conn, int(application["id"]))


def record_biometrics(
    conn: sqlite3.Connection, actor: str, code: str, *, on: str
) -> dict[str, Any]:
    """Record biometrics enrolment on a submitted application."""
    with mutate(conn):
        application = get_application(conn, code)
        if application["status"] != "submitted":
            raise StateError(
                f"{application['code']} is {application['status']}; biometrics follow"
                " submission",
                code="bad_transition",
            )
        day = _transition_day(application["submitted_on"], on)
        conn.execute(
            "UPDATE immigration_applications SET status = 'biometrics',"
            " biometrics_on = ? WHERE id = ?",
            (day.isoformat(), application["id"]),
        )
        audit.record(
            conn,
            actor,
            "immigration.biometrics",
            "immigration_application",
            int(application["id"]),
            {"code": application["code"]},
        )
    return _application_view(conn, int(application["id"]))


def decide_application(
    conn: sqlite3.Connection,
    actor: str,
    code: str,
    *,
    outcome: str,
    on: str,
    valid_from: str | None = None,
    valid_until: str | None = None,
    conditions: str = "",
    refusal_reasons: str = "",
) -> dict[str, Any]:
    """Grant or refuse a submitted application.

    A grant carries its validity window (coverage gaps against the
    engagement are reported, not hidden) and grants included
    dependants. A refusal sets the appeal deadline and moves paid
    health-surcharge fees to refund-pending; the application fee is
    never refundable.
    """
    with mutate(conn):
        application = get_application(conn, code)
        outcome = _choice(outcome, ("granted", "refused"), "outcome")
        if application["status"] not in ("submitted", "biometrics"):
            raise StateError(
                f"{application['code']} is {application['status']} and cannot be decided",
                code="bad_transition",
            )
        day = _transition_day(application["submitted_on"], on)
        starts: date | None = None
        ends: date | None = None
        appeal_by: date | None = None
        if outcome == "granted":
            if valid_from is None or valid_until is None:
                raise ValidationError(
                    "a grant needs valid_from and valid_until", code="bad_decision"
                )
            starts = parse_date(valid_from, "valid_from")
            ends = parse_date(valid_until, "valid_until")
            if ends < starts:
                raise ValidationError("valid_until cannot precede valid_from", code="bad_range")
        else:
            if not refusal_reasons.strip():
                raise ValidationError("a refusal needs reasons", code="reasons_required")
            window = (
                APPEAL_DAYS_IN_COUNTRY if application["in_country"] else APPEAL_DAYS_OUT_COUNTRY
            )
            appeal_by = day + timedelta(days=window)
        conn.execute(
            "UPDATE immigration_applications SET status = ?, decided_on = ?,"
            " valid_from = ?, valid_until = ?, conditions_text = ?,"
            " refusal_reasons = ?, appeal_by_on = ? WHERE id = ?",
            (
                outcome,
                day.isoformat(),
                starts.isoformat() if starts else None,
                ends.isoformat() if ends else None,
                clean_text(conditions, "conditions", max_length=1000, allow_empty=True),
                clean_text(refusal_reasons, "refusal_reasons", max_length=2000, allow_empty=True),
                appeal_by.isoformat() if appeal_by else None,
                application["id"],
            ),
        )
        if outcome == "granted":
            conn.execute(
                "UPDATE immigration_dependants SET status = 'granted', decided_on = ?"
                " WHERE application_id = ? AND status = 'included'",
                (day.isoformat(), application["id"]),
            )
        else:
            conn.execute(
                "UPDATE immigration_dependants SET status = 'refused', decided_on = ?"
                " WHERE application_id = ? AND status = 'included'",
                (day.isoformat(), application["id"]),
            )
            conn.execute(
                "UPDATE immigration_fees SET status = 'refund_pending'"
                " WHERE application_id = ? AND status = 'paid'"
                " AND kind IN ('health_surcharge', 'dependant_surcharge')",
                (application["id"],),
            )
        audit.record(
            conn,
            actor,
            "immigration.application_decide",
            "immigration_application",
            int(application["id"]),
            {"code": application["code"], "outcome": outcome},
        )
    return _application_view(conn, int(application["id"]))


def lodge_appeal(
    conn: sqlite3.Connection, actor: str, code: str, *, on: str, grounds: str
) -> dict[str, Any]:
    """Lodge an appeal against a refusal, inside its deadline."""
    with mutate(conn):
        application = get_application(conn, code)
        if application["status"] != "refused":
            raise StateError(
                f"{application['code']} is {application['status']}; only refusals appeal",
                code="bad_transition",
            )
        day = _transition_day(application["decided_on"], on)
        if application["appeal_by_on"] and day.isoformat() > application["appeal_by_on"]:
            raise StateError(
                f"the appeal deadline {application['appeal_by_on']} has passed",
                code="appeal_late",
            )
        conn.execute(
            "UPDATE immigration_applications SET status = 'appeal', appeal_on = ?,"
            " appeal_grounds = ? WHERE id = ?",
            (day.isoformat(), clean_text(grounds, "grounds", max_length=2000), application["id"]),
        )
        audit.record(
            conn,
            actor,
            "immigration.appeal_lodge",
            "immigration_application",
            int(application["id"]),
            {"code": application["code"]},
        )
    return _application_view(conn, int(application["id"]))


def decide_appeal(
    conn: sqlite3.Connection,
    actor: str,
    code: str,
    *,
    outcome: str,
    on: str,
    note: str = "",
) -> dict[str, Any]:
    """Decide an appeal: allowed returns the case for a fresh decision."""
    with mutate(conn):
        application = get_application(conn, code)
        outcome = _choice(outcome, APPEAL_OUTCOMES, "outcome")
        if application["status"] != "appeal":
            raise StateError(f"{application['code']} is not under appeal", code="bad_transition")
        day = _transition_day(application["appeal_on"], on)
        status = "submitted" if outcome == "allowed" else "refused"
        conn.execute(
            "UPDATE immigration_applications SET status = ?, appeal_outcome = ?,"
            " appeal_decided_on = ?, decision_note = ? WHERE id = ?",
            (
                status,
                outcome,
                day.isoformat(),
                clean_text(note, "note", max_length=1000, allow_empty=True),
                application["id"],
            ),
        )
        if outcome == "allowed":
            # Surcharge refunds are cancelled: the case is live again.
            conn.execute(
                "UPDATE immigration_fees SET status = 'paid'"
                " WHERE application_id = ? AND status = 'refund_pending'",
                (application["id"],),
            )
            conn.execute(
                "UPDATE immigration_dependants SET status = 'included',"
                " decided_on = NULL WHERE application_id = ? AND status = 'refused'",
                (application["id"],),
            )
        audit.record(
            conn,
            actor,
            "immigration.appeal_decide",
            "immigration_application",
            int(application["id"]),
            {"code": application["code"], "outcome": outcome},
        )
    return _application_view(conn, int(application["id"]))


def withdraw_application(
    conn: sqlite3.Connection, actor: str, code: str, *, on: str, note: str = ""
) -> dict[str, Any]:
    """Withdraw a live application; paid surcharge becomes refundable."""
    with mutate(conn):
        application = get_application(conn, code)
        if application["status"] not in LIVE_STATUSES:
            raise StateError(
                f"{application['code']} is {application['status']} and cannot be withdrawn",
                code="bad_transition",
            )
        day = parse_date(on, "on")
        if application["certificate_status"] == "assigned":
            conn.execute(
                "UPDATE certificates_of_sponsorship SET status = 'withdrawn',"
                " decided_on = ?, decision_note = ? WHERE id = ?",
                (day.isoformat(), "application withdrawn", application["certificate_id"]),
            )
            conn.execute(
                "UPDATE immigration_applications SET certificate_id = NULL WHERE id = ?",
                (application["id"],),
            )
        conn.execute(
            "UPDATE immigration_applications SET status = 'withdrawn', decided_on = ?,"
            " decision_note = ? WHERE id = ?",
            (
                day.isoformat(),
                clean_text(note, "note", max_length=500, allow_empty=True),
                application["id"],
            ),
        )
        conn.execute(
            "UPDATE immigration_fees SET status = 'refund_pending'"
            " WHERE application_id = ? AND status = 'paid'"
            " AND kind IN ('health_surcharge', 'dependant_surcharge')",
            (application["id"],),
        )
        audit.record(
            conn,
            actor,
            "immigration.application_withdraw",
            "immigration_application",
            int(application["id"]),
            {"code": application["code"]},
        )
    return _application_view(conn, int(application["id"]))


def curtail_application(
    conn: sqlite3.Connection,
    actor: str,
    code: str,
    *,
    on: str,
    new_valid_until: str,
    reason: str,
) -> dict[str, Any]:
    """Curtail a grant when the engagement ends early."""
    with mutate(conn):
        application = get_application(conn, code)
        if application["status"] != "granted":
            raise StateError(
                f"{application['code']} is {application['status']}; only grants curtail",
                code="bad_transition",
            )
        day = parse_date(on, "on")
        new_end = parse_date(new_valid_until, "new_valid_until")
        if application["valid_until"] and new_end.isoformat() >= application["valid_until"]:
            raise ValidationError("curtailment must shorten the validity window", code="bad_range")
        if application["valid_from"] and new_end.isoformat() < application["valid_from"]:
            raise ValidationError("new_valid_until precedes the validity start", code="bad_range")
        conn.execute(
            "UPDATE immigration_applications SET status = 'curtailed',"
            " valid_until = ?, decided_on = ?, decision_note = ? WHERE id = ?",
            (
                new_end.isoformat(),
                day.isoformat(),
                clean_text(reason, "reason", max_length=1000),
                application["id"],
            ),
        )
        audit.record(
            conn,
            actor,
            "immigration.application_curtail",
            "immigration_application",
            int(application["id"]),
            {"code": application["code"], "new_valid_until": new_end.isoformat()},
        )
    return _application_view(conn, int(application["id"]))


def record_arrival(
    conn: sqlite3.Connection, actor: str, code: str, *, entered_on: str
) -> dict[str, Any]:
    """Record entry on a granted visa, inside its validity window."""
    with mutate(conn):
        application = get_application(conn, code)
        if application["status"] not in ("granted", "curtailed"):
            raise StateError(
                f"{application['code']} is {application['status']}; arrival needs a grant",
                code="bad_transition",
            )
        day = parse_date(entered_on, "entered_on")
        if application["valid_from"] and day.isoformat() < application["valid_from"]:
            raise ValidationError("entry precedes the validity window", code="bad_range")
        if application["valid_until"] and day.isoformat() > application["valid_until"]:
            raise ValidationError("entry falls after the validity window", code="bad_range")
        conn.execute(
            "UPDATE immigration_applications SET entered_on = ? WHERE id = ?",
            (day.isoformat(), application["id"]),
        )
        audit.record(
            conn,
            actor,
            "immigration.arrival",
            "immigration_application",
            int(application["id"]),
            {"code": application["code"]},
        )
    return _application_view(conn, int(application["id"]))


def expire_applications(conn: sqlite3.Connection, actor: str, *, on: str) -> list[dict[str, Any]]:
    """Expire grants whose validity window has ended."""
    day = parse_date(on, "on")
    with mutate(conn):
        rows = conn.execute(
            "SELECT id FROM immigration_applications"
            " WHERE status IN ('granted', 'curtailed') AND valid_until < ? ORDER BY id",
            (day.isoformat(),),
        ).fetchall()
        expired: list[dict[str, Any]] = []
        for row in rows:
            conn.execute(
                "UPDATE immigration_applications SET status = 'expired' WHERE id = ?",
                (row["id"],),
            )
            audit.record(
                conn,
                actor,
                "immigration.application_expire",
                "immigration_application",
                int(row["id"]),
                {},
            )
            expired.append(_application_view(conn, int(row["id"])))
    return expired


# ------------------------------------------------------------ right to work


def _check_view(conn: sqlite3.Connection, check_id: int) -> dict[str, Any]:
    row = conn.execute(
        "SELECT c.*, p.code AS person_code FROM right_to_work_checks c"
        " JOIN people p ON p.id = c.person_id WHERE c.id = ?",
        (check_id,),
    ).fetchone()
    view = row_dict(row)
    if view is None:
        raise NotFoundError(f"check #{check_id} does not exist", code="check_not_found")
    return view


def record_check(
    conn: sqlite3.Connection,
    actor: str,
    person_code: str,
    *,
    kind: str,
    outcome: str,
    checked_on: str,
    permission_until: str | None = None,
    follow_up_on: str | None = None,
    application_code: str | None = None,
    notes: str = "",
) -> dict[str, Any]:
    """Record a right-to-work check with its permission expiry.

    A clear check on time-limited permission needs the permission end
    date; the follow-up defaults to thirty days before it.
    """
    with mutate(conn):
        person = people.get_person(conn, person_code)
        kind = _choice(kind, CHECK_KINDS, "kind")
        outcome = _choice(outcome, CHECK_OUTCOMES, "outcome")
        checked = parse_date(checked_on, "checked_on")
        permission = parse_date(permission_until, "permission_until") if permission_until else None
        if outcome == "clear" and permission is None:
            raise ValidationError(
                "a clear check needs permission_until", code="permission_required"
            )
        if permission is not None and permission < checked:
            raise ValidationError("permission_until precedes the check", code="bad_range")
        follow_up = parse_date(follow_up_on, "follow_up_on") if follow_up_on else None
        if follow_up is None and permission is not None and outcome == "clear":
            follow_up = permission - timedelta(days=30)
        if follow_up is not None and permission is not None and follow_up > permission:
            raise ValidationError("follow_up_on cannot follow permission_until", code="bad_range")
        application = get_application(conn, application_code) if application_code else None
        if application is not None and int(application["person_id"]) != int(person["id"]):
            raise ValidationError(
                "the application belongs to a different person", code="person_mismatch"
            )
        cursor = conn.execute(
            "INSERT INTO right_to_work_checks (person_id, application_id, kind, outcome,"
            " checked_on, checked_by, permission_until, follow_up_on, notes)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                person["id"],
                int(application["id"]) if application else None,
                kind,
                outcome,
                checked.isoformat(),
                actor,
                permission.isoformat() if permission else None,
                follow_up.isoformat() if follow_up else None,
                clean_text(notes, "notes", max_length=1000, allow_empty=True),
            ),
        )
        check_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "immigration.rtw_check",
            "right_to_work_check",
            check_id,
            {"person": person["code"], "outcome": outcome},
        )
    return _check_view(conn, check_id)


def list_checks(
    conn: sqlite3.Connection,
    person_code: str | None = None,
    *,
    outcome: str | None = None,
) -> list[dict[str, Any]]:
    """List right-to-work checks, newest first."""
    clauses: list[str] = []
    params: list[Any] = []
    if person_code is not None:
        clauses.append("person_id = ?")
        params.append(people.get_person(conn, person_code)["id"])
    if outcome is not None:
        clauses.append("outcome = ?")
        params.append(_choice(outcome, CHECK_OUTCOMES, "outcome"))
    return _list(
        conn,
        "right_to_work_checks",
        clauses,
        params,
        "checked_on DESC, id DESC",
        lambda i: _check_view(conn, i),
    )


def cover_check(
    conn: sqlite3.Connection, person_code: str, *, starts_on: str, ends_on: str
) -> dict[str, Any]:
    """May this person work the whole window? Permission and check alike.

    Needs a granted (or curtailed) application whose validity covers
    the window and a clear right-to-work check whose permission
    covers it, checked no later than the window start.
    """
    person = people.get_person(conn, person_code)
    starts = parse_date(starts_on, "starts_on")
    ends = parse_date(ends_on, "ends_on")
    if ends < starts:
        raise ValidationError("ends_on cannot precede starts_on", code="bad_range")
    reasons: list[str] = []
    grant = conn.execute(
        "SELECT code FROM immigration_applications WHERE person_id = ?"
        " AND status IN ('granted', 'curtailed')"
        " AND valid_from <= ? AND valid_until >= ? ORDER BY valid_until DESC LIMIT 1",
        (person["id"], starts.isoformat(), ends.isoformat()),
    ).fetchone()
    if grant is None:
        reasons.append("no granted permission covers the whole window")
    check = conn.execute(
        "SELECT id FROM right_to_work_checks WHERE person_id = ? AND outcome = 'clear'"
        " AND checked_on <= ? AND permission_until >= ?"
        " ORDER BY permission_until DESC LIMIT 1",
        (person["id"], starts.isoformat(), ends.isoformat()),
    ).fetchone()
    if check is None:
        reasons.append("no clear right-to-work check covers the whole window")
    return {
        "person_code": person["code"],
        "starts_on": starts.isoformat(),
        "ends_on": ends.isoformat(),
        "covered": not reasons,
        "reasons": reasons,
        "application_code": grant["code"] if grant else None,
        "check_id": int(check["id"]) if check else None,
    }


# ------------------------------------------------------------- sponsor events


def _event_view(conn: sqlite3.Connection, event_id: int) -> dict[str, Any]:
    row = conn.execute(
        "SELECT e.*, a.code AS application_code, lic.code AS licence_code"
        " FROM immigration_events e"
        " LEFT JOIN immigration_applications a ON a.id = e.application_id"
        " LEFT JOIN sponsor_licences lic ON lic.id = e.licence_id WHERE e.id = ?",
        (event_id,),
    ).fetchone()
    view = row_dict(row)
    if view is None:
        raise NotFoundError(f"event #{event_id} does not exist", code="event_not_found")
    return view


def record_event(
    conn: sqlite3.Connection,
    actor: str,
    *,
    kind: str,
    occurred_on: str,
    application_code: str | None = None,
    licence_code: str | None = None,
    notes: str = "",
) -> dict[str, Any]:
    """Record a sponsor-reportable event, due ten days after it happens."""
    kind = _choice(kind, EVENT_KINDS, "kind")
    if (application_code is None) == (licence_code is None):
        raise ValidationError(
            "name an application or a licence, not both and not neither",
            code="bad_scope",
        )
    with mutate(conn):
        application = get_application(conn, application_code) if application_code else None
        licence = get_licence(conn, licence_code) if licence_code else None
        occurred = parse_date(occurred_on, "occurred_on")
        due = occurred + timedelta(days=REPORT_DUE_DAYS)
        cursor = conn.execute(
            "INSERT INTO immigration_events (application_id, licence_id, kind,"
            " occurred_on, due_on, notes) VALUES (?, ?, ?, ?, ?, ?)",
            (
                int(application["id"]) if application else None,
                int(licence["id"]) if licence else None,
                kind,
                occurred.isoformat(),
                due.isoformat(),
                clean_text(notes, "notes", max_length=1000, allow_empty=True),
            ),
        )
        event_id = int(cursor.lastrowid or 0)
        audit.record(
            conn, actor, "immigration.event_record", "immigration_event", event_id, {"kind": kind}
        )
    return _event_view(conn, event_id)


def report_event(conn: sqlite3.Connection, actor: str, event_id: int, *, on: str) -> dict[str, Any]:
    """Mark a sponsor event reported; lateness is recorded in days."""
    with mutate(conn):
        event = _event_view(conn, event_id)
        if event["reported_on"] is not None:
            raise StateError(f"event #{event_id} is already reported", code="bad_transition")
        day = _transition_day(event["occurred_on"], on)
        late = max((day - parse_date(str(event["due_on"]), "due_on")).days, 0)
        conn.execute(
            "UPDATE immigration_events SET reported_on = ?, reported_by = ?,"
            " late_days = ? WHERE id = ?",
            (day.isoformat(), actor, late, event_id),
        )
        audit.record(
            conn,
            actor,
            "immigration.event_report",
            "immigration_event",
            event_id,
            {"kind": event["kind"], "late_days": late},
        )
    view = _event_view(conn, event_id)
    view["late_days"] = late
    return view


def list_events(
    conn: sqlite3.Connection,
    *,
    application_code: str | None = None,
    overdue_on: str | None = None,
    unreported: bool = False,
) -> list[dict[str, Any]]:
    """List sponsor events, optionally only overdue/unreported ones."""
    clauses: list[str] = []
    params: list[Any] = []
    if application_code is not None:
        clauses.append("application_id = ?")
        params.append(get_application(conn, application_code)["id"])
    if unreported:
        clauses.append("reported_on IS NULL")
    if overdue_on is not None:
        clauses.append("reported_on IS NULL AND due_on < ?")
        params.append(parse_date(overdue_on, "overdue_on").isoformat())
    return _list(
        conn, "immigration_events", clauses, params, "due_on, id", lambda i: _event_view(conn, i)
    )


# -------------------------------------------------------------------- reports


def expiry_horizon(
    conn: sqlite3.Connection, *, on: str, within_days: int = 180
) -> list[dict[str, Any]]:
    """Licences, visas, checks and passports expiring inside a horizon."""
    day = parse_date(on, "on")
    horizon = day + timedelta(days=bounded_int(within_days, "within_days", minimum=0, maximum=3650))
    entries: list[dict[str, Any]] = []

    def add(kind: str, label: str, expires: str) -> None:
        expires_day = parse_date(expires, "expires_on")
        entries.append(
            {
                "kind": kind,
                "label": label,
                "expires_on": expires,
                "days_until_expiry": (expires_day - day).days,
                "expired": expires_day < day,
            }
        )

    for row in conn.execute(
        "SELECT code, expires_on FROM sponsor_licences"
        " WHERE status IN ('active', 'suspended') AND expires_on IS NOT NULL"
        " AND expires_on <= ?",
        (horizon.isoformat(),),
    ).fetchall():
        add("licence", row["code"], row["expires_on"])
    for row in conn.execute(
        "SELECT a.code AS code, a.valid_until AS expires_on, p.code AS person_code"
        " FROM immigration_applications a JOIN people p ON p.id = a.person_id"
        " WHERE a.status IN ('granted', 'curtailed') AND a.valid_until <= ?",
        (horizon.isoformat(),),
    ).fetchall():
        add("visa", f"{row['code']} ({row['person_code']})", row["expires_on"])
    for row in conn.execute(
        "SELECT c.id AS id, c.permission_until AS expires_on, p.code AS person_code"
        " FROM right_to_work_checks c JOIN people p ON p.id = c.person_id"
        " WHERE c.outcome = 'clear' AND c.permission_until <= ?"
        " AND c.id = (SELECT MAX(id) FROM right_to_work_checks"
        "             WHERE person_id = c.person_id AND outcome = 'clear')",
        (horizon.isoformat(),),
    ).fetchall():
        add("right_to_work", f"check #{row['id']} ({row['person_code']})", row["expires_on"])
    for row in conn.execute(
        "SELECT a.code AS code, a.passport_expires_on AS expires_on,"
        " p.code AS person_code FROM immigration_applications a"
        " JOIN people p ON p.id = a.person_id"
        " WHERE a.status IN ('draft', 'ready', 'submitted', 'biometrics', 'granted')"
        " AND a.passport_expires_on IS NOT NULL AND a.passport_expires_on <= ?",
        (horizon.isoformat(),),
    ).fetchall():
        add("passport", f"{row['code']} ({row['person_code']})", row["expires_on"])
    entries.sort(key=lambda e: (str(e["expires_on"]), str(e["kind"])))
    return entries


def pipeline_report(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    """Applications by route and status."""
    rows = conn.execute(
        "SELECT route, status, COUNT(*) AS applications"
        " FROM immigration_applications GROUP BY route, status"
        " ORDER BY route, status"
    ).fetchall()
    return [
        {"route": r["route"], "status": r["status"], "applications": int(r["applications"])}
        for r in rows
    ]


def costs_report(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    """Fee money by production (and unassigned), paid net of refunds."""
    rows = conn.execute(
        "SELECT prod.code AS production_code,"
        " COALESCE(SUM(CASE WHEN f.status = 'paid' THEN f.amount_cents END), 0) AS paid,"
        " COALESCE(SUM(CASE WHEN f.status = 'refunded' THEN f.amount_cents END), 0)"
        "   AS refunded,"
        " COALESCE(SUM(CASE WHEN f.status = 'due' THEN f.amount_cents END), 0) AS due,"
        " COALESCE(SUM(CASE WHEN f.status = 'refund_pending' THEN f.amount_cents END), 0)"
        "   AS refund_pending"
        " FROM immigration_fees f"
        " JOIN immigration_applications a ON a.id = f.application_id"
        " LEFT JOIN productions prod ON prod.id = a.production_id"
        " GROUP BY prod.code ORDER BY prod.code"
    ).fetchall()
    return [
        {
            "production_code": r["production_code"],
            "paid_cents": int(r["paid"]),
            "refunded_cents": int(r["refunded"]),
            "due_cents": int(r["due"]),
            "refund_pending_cents": int(r["refund_pending"]),
            "net_cents": int(r["paid"]) - int(r["refunded"]),
        }
        for r in rows
    ]


def allocation_report(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    """Certificate allocation usage per licence."""
    return [
        {
            "licence_code": lic["code"],
            "status": lic["status"],
            "rating": lic["rating"],
            "allocation_total": lic["allocation_total"],
            "allocation_used": lic["allocation_used"],
            "allocation_left": lic["allocation_left"],
            "certificates_expired": lic["certificates_expired"],
            "expires_on": lic["expires_on"],
        }
        for lic in list_licences(conn)
    ]
