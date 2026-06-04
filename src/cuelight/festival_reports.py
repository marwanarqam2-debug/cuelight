"""Festival reports: read-only aggregations split out of ``festival.py``.

These builders only aggregate the views ``festival`` already exposes
and mutate nothing. They are re-exported from ``festival`` so the
public API is unchanged. ``festival`` is imported inside each builder
rather than at module level: ``festival`` imports this module to
re-export the builders, so a top-level import here would be
circular. By call time both modules are fully loaded.
"""

from __future__ import annotations

import sqlite3
from typing import TYPE_CHECKING, Any

from cuelight.validation import (
    parse_date,
)

if TYPE_CHECKING:
    pass


def schedule_report(
    conn: sqlite3.Connection,
    festival_code: str,
    *,
    stage_code: str | None = None,
    on_date: str | None = None,
    include_cancelled: bool = False,
) -> dict[str, Any]:
    """The programme grouped by day, then stage, chronologically."""
    from cuelight import festival as _owner

    festival = _owner.get_festival(conn, festival_code)
    slots = _owner.list_slots(
        conn, festival_code=festival_code, stage_code=stage_code, on_date=on_date
    )
    if not include_cancelled:
        slots = [slot for slot in slots if slot["status"] != "cancelled"]
    days: dict[str, dict[str, list[dict[str, Any]]]] = {}
    for slot in slots:
        day = str(slot["starts_at"])[:10]
        days.setdefault(day, {}).setdefault(str(slot["stage_code"]), []).append(slot)
    return {
        "festival_code": festival["code"],
        "festival_name": festival["name"],
        "status": festival["status"],
        "starts_on": festival["starts_on"],
        "ends_on": festival["ends_on"],
        "slot_count": len(slots),
        "days": [
            {
                "date": day,
                "stages": [
                    {"stage_code": stage, "slots": stage_slots}
                    for stage, stage_slots in sorted(stages.items())
                ],
            }
            for day, stages in sorted(days.items())
        ],
    }


def utilisation_report(conn: sqlite3.Connection, festival_code: str) -> dict[str, Any]:
    """Per-stage use of the festival window and of seat capacity.

    Minutes used counts live slots (scheduled, confirmed, performed)
    against the whole festival window in minutes; tickets compare
    performed sales with the capacity those performed slots offered.
    Stages at the venue with no slots still appear, at zero.
    """
    from cuelight import festival as _owner

    festival = _owner.get_festival(conn, festival_code)
    window_minutes = int(festival["festival_days"]) * 24 * 60
    rows = conn.execute(
        "SELECT st.code AS stage_code, st.name AS stage_name,"
        " st.licensed_capacity,"
        " COALESCE(SUM(sl.status IN ('scheduled', 'confirmed', 'performed')), 0)"
        "   AS live_slots,"
        " COALESCE(SUM(sl.status = 'performed'), 0) AS performed_slots,"
        " COALESCE(SUM(sl.status = 'cancelled'), 0) AS cancelled_slots,"
        " COALESCE(SUM(CASE WHEN sl.status = 'performed'"
        "   THEN sl.capacity ELSE 0 END), 0) AS performed_capacity,"
        " COALESCE(SUM(CASE WHEN sl.status = 'performed'"
        "   THEN sl.tickets_sold ELSE 0 END), 0) AS tickets_sold,"
        " COALESCE(SUM(CASE WHEN sl.status = 'performed'"
        "   THEN sl.gross_cents - sl.refunds_cents ELSE 0 END), 0) AS net_cents"
        " FROM stages st"
        " LEFT JOIN festival_slots sl"
        "   ON sl.stage_id = st.id AND sl.festival_id = ?"
        " WHERE st.venue_id = ? GROUP BY st.id ORDER BY st.code",
        (festival["id"], festival["venue_id"]),
    ).fetchall()
    minutes: dict[str, int] = {}
    for slot in _owner.list_slots(conn, festival_code=festival_code):
        if slot["status"] in _owner.LIVE_SLOT_STATUSES:
            stage = str(slot["stage_code"])
            minutes[stage] = minutes.get(stage, 0) + int(slot["duration_minutes"])
    stages: list[dict[str, Any]] = []
    for row in rows:
        entry = dict(row)
        used = minutes.get(str(entry["stage_code"]), 0)
        entry["minutes_used"] = used
        entry["window_minutes"] = window_minutes
        entry["utilisation_bp"] = (
            (used * 10_000 + window_minutes // 2) // window_minutes if window_minutes else 0
        )
        capacity = int(entry["performed_capacity"])
        entry["sell_through_bp"] = (
            (int(entry["tickets_sold"]) * 10_000 + capacity // 2) // capacity if capacity else 0
        )
        for key in (
            "licensed_capacity",
            "live_slots",
            "performed_slots",
            "cancelled_slots",
            "performed_capacity",
            "tickets_sold",
            "net_cents",
        ):
            entry[key] = int(entry[key])
        stages.append(entry)
    return {
        "festival_code": festival["code"],
        "festival_days": festival["festival_days"],
        "window_minutes": window_minutes,
        "stages": stages,
    }


def company_summary(conn: sqlite3.Connection, festival_code: str) -> dict[str, Any]:
    """Every company that submitted, with slots, box office, settlement."""
    from cuelight import festival as _owner

    festival = _owner.get_festival(conn, festival_code)
    rows = conn.execute(
        "SELECT c.code AS company_code, c.name AS company_name,"
        " c.status AS company_status,"
        " COUNT(DISTINCT sub.id) AS submissions,"
        " COALESCE(SUM(sub.state = 'accepted'), 0) AS accepted,"
        " COALESCE(SUM(sub.state = 'waitlisted'), 0) AS waitlisted"
        " FROM festival_companies c"
        " JOIN festival_submissions sub"
        "   ON sub.company_id = c.id AND sub.festival_id = ?"
        " GROUP BY c.id ORDER BY c.name, c.code",
        (festival["id"],),
    ).fetchall()
    companies: list[dict[str, Any]] = []
    for row in rows:
        entry = dict(row)
        slots = conn.execute(
            "SELECT COUNT(*) AS slots,"
            " COALESCE(SUM(status = 'performed'), 0) AS performed,"
            " COALESCE(SUM(status IN ('scheduled', 'confirmed')), 0) AS upcoming,"
            " COALESCE(SUM(CASE WHEN status = 'performed'"
            "   THEN tickets_sold ELSE 0 END), 0) AS tickets_sold,"
            " COALESCE(SUM(CASE WHEN status = 'performed'"
            "   THEN gross_cents ELSE 0 END), 0) AS gross_cents,"
            " COALESCE(SUM(CASE WHEN status = 'performed'"
            "   THEN refunds_cents ELSE 0 END), 0) AS refunds_cents,"
            " COALESCE(SUM(CASE WHEN status = 'performed'"
            "   THEN slot_fee_cents ELSE 0 END), 0) AS fees_cents"
            " FROM festival_slots WHERE festival_id = ?"
            "   AND company_id = (SELECT id FROM festival_companies"
            "                      WHERE code = ?)",
            (festival["id"], entry["company_code"]),
        ).fetchone()
        for key in (
            "slots",
            "performed",
            "upcoming",
            "tickets_sold",
            "gross_cents",
            "refunds_cents",
            "fees_cents",
        ):
            entry[key] = int(slots[key])
        entry["net_cents"] = entry["gross_cents"] - entry["refunds_cents"]
        share = 0
        for slot in _owner.list_slots(
            conn, festival_code=festival_code, company_code=str(entry["company_code"])
        ):
            if slot["status"] == "performed":
                share += int(slot["company_share_cents"])
        entry["share_cents"] = share
        entry["submissions"] = int(entry["submissions"])
        entry["accepted"] = int(entry["accepted"])
        entry["waitlisted"] = int(entry["waitlisted"])
        live = conn.execute(
            "SELECT code, status, amount_due_cents, paid_cents"
            " FROM festival_settlements WHERE festival_id = ?"
            "   AND company_id = (SELECT id FROM festival_companies"
            "                      WHERE code = ?)"
            "   AND status IN ('draft', 'issued', 'part_paid', 'paid')",
            (festival["id"], entry["company_code"]),
        ).fetchone()
        if live is None:
            entry["settlement_code"] = None
            entry["settlement_status"] = None
            entry["amount_due_cents"] = None
            entry["outstanding_cents"] = None
        else:
            entry["settlement_code"] = str(live["code"])
            entry["settlement_status"] = str(live["status"])
            entry["amount_due_cents"] = int(live["amount_due_cents"])
            entry["outstanding_cents"] = _owner._outstanding(dict(live))
        companies.append(entry)
    return {"festival_code": festival["code"], "companies": companies}


def settlement_summary(
    conn: sqlite3.Connection, *, festival_code: str | None = None, as_of: str
) -> dict[str, Any]:
    """Settlement exposure: what is owed each way, and what is overdue."""
    from cuelight import festival as _owner

    as_of_date = parse_date(as_of, "as_of")
    settlements = _owner.list_settlements(conn, festival_code=festival_code)
    by_status: dict[str, dict[str, int]] = {}
    owed_to_companies = 0
    owed_by_companies = 0
    overdue: list[dict[str, Any]] = []
    for settlement in settlements:
        bucket = by_status.setdefault(
            str(settlement["status"]), {"count": 0, "amount_due_cents": 0}
        )
        bucket["count"] += 1
        bucket["amount_due_cents"] += int(settlement["amount_due_cents"])
        if settlement["status"] in ("issued", "part_paid"):
            outstanding = int(settlement["outstanding_cents"])
            if outstanding > 0:
                owed_to_companies += outstanding
            elif outstanding < 0:
                owed_by_companies += -outstanding
            due_on = settlement["due_on"]
            if due_on is not None and parse_date(str(due_on), "due_on") < as_of_date:
                overdue.append(
                    {
                        "code": settlement["code"],
                        "festival_code": settlement["festival_code"],
                        "company_code": settlement["company_code"],
                        "due_on": due_on,
                        "outstanding_cents": outstanding,
                    }
                )
    return {
        "festival_code": festival_code.upper() if festival_code else None,
        "as_of": as_of_date.isoformat(),
        "by_status": by_status,
        "owed_to_companies_cents": owed_to_companies,
        "owed_by_companies_cents": owed_by_companies,
        "overdue": overdue,
        "overdue_count": len(overdue),
    }


def pipeline_report(conn: sqlite3.Connection, festival_code: str) -> dict[str, Any]:
    """Submissions by state and genre, acceptance rate and the waitlist."""
    from cuelight import festival as _owner

    festival = _owner.get_festival(conn, festival_code)
    submissions = _owner.list_submissions(conn, festival_code=festival_code)
    by_state = {state: 0 for state in _owner.SUBMISSION_STATES}
    by_genre: dict[str, int] = {}
    for submission in submissions:
        by_state[str(submission["state"])] += 1
        genre = str(submission["genre"])
        by_genre[genre] = by_genre.get(genre, 0) + 1
    decided = by_state["accepted"] + by_state["rejected"]
    return {
        "festival_code": festival["code"],
        "festival_status": festival["status"],
        "submission_deadline_on": festival["submission_deadline_on"],
        "total": len(submissions),
        "by_state": by_state,
        "by_genre": by_genre,
        "acceptance_bp": (
            (by_state["accepted"] * 10_000 + decided // 2) // decided if decided else 0
        ),
        "waitlist": [
            {
                "position": entry["waitlist_position"],
                "code": entry["code"],
                "company_code": entry["company_code"],
                "title": entry["title"],
                "submitted_on": entry["submitted_on"],
            }
            for entry in submissions
            if entry["state"] == "waitlisted"
        ],
    }


def digest(conn: sqlite3.Connection, festival_code: str, *, as_of: str) -> dict[str, Any]:
    """One-screen position: programme, box office, money, loose ends."""
    from cuelight import festival as _owner

    as_of_date = parse_date(as_of, "as_of")
    festival = _owner.get_festival(conn, festival_code)
    slots = _owner.list_slots(conn, festival_code=festival_code)
    missing_boxoffice = [
        str(slot["code"])
        for slot in slots
        if slot["status"] == "performed" and slot["boxoffice_on"] is None
    ]
    next_slots = [
        {
            "code": slot["code"],
            "stage_code": slot["stage_code"],
            "company_code": slot["company_code"],
            "title": slot["show_title"],
            "starts_at": slot["starts_at"],
            "status": slot["status"],
        }
        for slot in slots
        if slot["status"] in ("scheduled", "confirmed")
        and str(slot["starts_at"])[:10] >= as_of_date.isoformat()
    ][:10]
    summary = settlement_summary(conn, festival_code=festival_code, as_of=as_of)
    pipeline = pipeline_report(conn, festival_code)
    return {
        "festival_code": festival["code"],
        "festival_name": festival["name"],
        "status": festival["status"],
        "as_of": as_of_date.isoformat(),
        "starts_on": festival["starts_on"],
        "ends_on": festival["ends_on"],
        "submissions": pipeline["total"],
        "submissions_by_state": pipeline["by_state"],
        "slots": festival["slots"],
        "performed_slots": festival["performed"],
        "upcoming_slots": festival["upcoming"],
        "cancelled_slots": festival["cancelled"],
        "tickets_sold": festival["tickets_sold"],
        "gross_cents": festival["gross_cents"],
        "refunds_cents": festival["refunds_cents"],
        "net_cents": festival["net_cents"],
        "missing_boxoffice": missing_boxoffice,
        "owed_to_companies_cents": summary["owed_to_companies_cents"],
        "owed_by_companies_cents": summary["owed_by_companies_cents"],
        "overdue_settlements": summary["overdue_count"],
        "next_slots": next_slots,
    }
