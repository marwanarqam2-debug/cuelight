"""Privacy reports: read-only aggregations split out of ``privacy.py``.

These builders only aggregate the views ``privacy`` already exposes
and mutate nothing. They are re-exported from ``privacy`` so the
public API is unchanged. ``privacy`` is imported inside each builder
rather than at module level: ``privacy`` imports this module to
re-export the builders, so a top-level import here would be
circular. By call time both modules are fully loaded.
"""

from __future__ import annotations

import sqlite3
from datetime import timedelta
from typing import TYPE_CHECKING, Any

from cuelight.validation import (
    bounded_int,
    parse_date,
    parse_datetime,
)

if TYPE_CHECKING:
    pass


def activity_register(conn: sqlite3.Connection, *, on: str) -> list[dict[str, Any]]:
    """The record of processing: every activity with its failing gates."""
    from cuelight import privacy as _owner

    day = parse_date(on, "on").isoformat()
    rows: list[dict[str, Any]] = []
    for activity in _owner.list_activities(conn):
        failures = _owner.activity_gate_failures(conn, activity, on=day)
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
    from cuelight import privacy as _owner

    day = parse_date(on, "on")
    rows: list[dict[str, Any]] = []
    for request in _owner.list_requests(conn):
        if request["status"] not in _owner.OPEN_REQUEST_STATUSES:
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
    from cuelight import privacy as _owner

    moment = parse_datetime(now, "now")
    rows: list[dict[str, Any]] = []
    for breach in _owner.list_breaches(conn):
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
    from cuelight import privacy as _owner

    day = parse_date(on, "on").isoformat()
    rows: list[dict[str, Any]] = []
    for purpose in _owner.CONSENT_PURPOSES:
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
        channel = _owner.PURPOSE_CHANNELS[purpose]
        stale = 0
        suppressed = 0
        contactable = 0
        for row in live:
            is_stale = _owner.consent_stale_on(str(row["captured_on"])) <= day
            is_suppressed = False
            if channel in ("email", "sms"):
                raw = str(row["email"]) if channel == "email" else str(row["phone"])
                is_suppressed = bool(
                    raw and _owner.check_suppression(conn, channel=channel, value=raw)["suppressed"]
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
    from cuelight import privacy as _owner

    day = parse_date(on, "on")
    horizon = day + timedelta(days=bounded_int(within_days, "within_days", minimum=0, maximum=3650))
    rows: list[dict[str, Any]] = []
    for processor in _owner.list_processors(conn):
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
    from cuelight import privacy as _owner

    day = parse_date(on, "on")
    rows: list[dict[str, Any]] = []
    for activity in _owner.list_activities(conn):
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
