"""Facilities maintenance: assets, service compliance, work orders.

The building itself is an operation: **assets** (HVAC, rigging, fire
systems, lifts, stage machinery) each carry a service interval, so
the next due date is always known and an overdue safety asset is
visible before an inspector finds it. **Service records** are the
evidence — who came, pass/fail/advisory, the certificate reference —
and recording one rolls the asset's due date forward by its interval.

**Maintenance contracts** cover a category at a venue for a term with
a number of included visits; a service inside the term and category
consumes a visit and costs nothing extra until the visits run out,
after which it is charged at the recorded cost.

**Work orders** are the jobs: planned, reactive or inspection, with
priority and a strict lifecycle (open → scheduled → in progress →
completed, with on-hold and cancelled branches). Completing a
planned or inspection order against an asset writes the service
record and rolls its due date in the same transaction; actual cost
and downtime are captured either way. Reports cover due/overdue
assets, the open backlog by priority and age, spend by category and
contractor, and service compliance.
"""

from __future__ import annotations

import sqlite3
from datetime import timedelta
from typing import Any

from cuelight import audit, records, venues
from cuelight.db import mutate, row_dict, rows_list
from cuelight.errors import (
    ConflictError,
    NotFoundError,
    StateError,
    ValidationError,
    require_not_none,
)
from cuelight.validation import bounded_int, clean_code, clean_text, parse_date
from cuelight.validation import choice as _choice

CATEGORIES = (
    "hvac",
    "electrical",
    "plumbing",
    "rigging",
    "fire",
    "lift",
    "stage_machinery",
    "other",
)
CRITICALITIES = ("low", "normal", "high", "safety")
ASSET_STATUSES = ("active", "retired")
CONTRACT_STATUSES = ("active", "ended")
WORK_ORDER_KINDS = ("planned", "reactive", "inspection")
PRIORITIES = ("low", "normal", "high", "urgent")
WORK_ORDER_STATUSES = (
    "open",
    "scheduled",
    "in_progress",
    "on_hold",
    "completed",
    "cancelled",
)
SERVICE_RESULTS = ("pass", "fail", "advisory")
MAX_CENTS = 100_000_000

TRANSITIONS: dict[str, tuple[str, ...]] = {
    "open": ("scheduled", "in_progress", "cancelled"),
    "scheduled": ("in_progress", "on_hold", "cancelled"),
    "in_progress": ("on_hold", "completed", "cancelled"),
    "on_hold": ("scheduled", "in_progress", "cancelled"),
    "completed": (),
    "cancelled": (),
}


# ------------------------------------------------------------------- assets


def _asset_view(conn: sqlite3.Connection, asset_id: int) -> dict[str, Any]:
    row = conn.execute(
        """
        SELECT a.*, v.code AS venue_code,
               (SELECT COUNT(*) FROM service_records s WHERE s.asset_id = a.id)
                   AS services,
               (SELECT COUNT(*) FROM work_orders w
                 WHERE w.asset_id = a.id
                   AND w.status NOT IN ('completed', 'cancelled'))
                   AS open_work_orders,
               (SELECT COALESCE(SUM(cost_cents), 0) FROM service_records s
                 WHERE s.asset_id = a.id) AS service_spend_cents
          FROM maintenance_assets a
          JOIN venues v ON v.id = a.venue_id
         WHERE a.id = ?
        """,
        (asset_id,),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"maintenance asset #{asset_id} not found", code="asset_not_found")
    result = row_dict(row)
    result = require_not_none(result, "result")
    return result


def get_asset(conn: sqlite3.Connection, venue_code: str, code: str) -> dict[str, Any]:
    """Fetch one asset by venue and code."""
    venue = venues.get_venue(conn, venue_code)
    row = conn.execute(
        "SELECT id FROM maintenance_assets WHERE venue_id = ? AND code = ?",
        (int(venue["id"]), clean_code(code, "asset code")),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"asset {code} not found at {venue['code']}", code="asset_not_found")
    return _asset_view(conn, int(row["id"]))


def add_asset(
    conn: sqlite3.Connection,
    actor: str,
    venue_code: str,
    *,
    code: str,
    name: str,
    category: str,
    location: str = "",
    installed_on: str | None = None,
    service_interval_days: int = 365,
    last_serviced_on: str | None = None,
    criticality: str = "normal",
    replacement_cents: int = 0,
) -> dict[str, Any]:
    """Register a maintainable asset; next due derives from last service."""
    _choice(category, CATEGORIES, "category")
    _choice(criticality, CRITICALITIES, "criticality")
    with mutate(conn):
        venue = venues.get_venue(conn, venue_code)
        asset_code = clean_code(code, "asset code")
        bounded_int(service_interval_days, "service interval", minimum=1, maximum=3650)
        bounded_int(replacement_cents, "replacement", minimum=0, maximum=MAX_CENTS)
        installed = parse_date(installed_on, "installed_on") if installed_on else None
        last = parse_date(last_serviced_on, "last_serviced_on") if last_serviced_on else None
        if installed and last and last < installed:
            raise ValidationError("last serviced before it was installed", code="bad_dates")
        anchor = last or installed
        next_due = anchor + timedelta(days=service_interval_days) if anchor else None
        clash = conn.execute(
            "SELECT id FROM maintenance_assets WHERE venue_id = ? AND code = ?",
            (int(venue["id"]), asset_code),
        ).fetchone()
        if clash is not None:
            raise ConflictError(
                f"asset {asset_code} already exists at {venue['code']}",
                code="asset_exists",
            )
        cursor = conn.execute(
            "INSERT INTO maintenance_assets (venue_id, code, name, category,"
            " location, installed_on, service_interval_days, last_serviced_on,"
            " next_due_on, criticality, replacement_cents)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                int(venue["id"]),
                asset_code,
                clean_text(name, "name"),
                category,
                clean_text(location, "location", allow_empty=True),
                installed.isoformat() if installed else None,
                service_interval_days,
                last.isoformat() if last else None,
                next_due.isoformat() if next_due else None,
                criticality,
                replacement_cents,
            ),
        )
        asset_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "maintenance.asset_add",
            "maintenance_asset",
            asset_id,
            {"venue": venue["code"], "code": asset_code, "category": category},
        )
    return _asset_view(conn, asset_id)


def set_asset_status(
    conn: sqlite3.Connection, actor: str, venue_code: str, code: str, status: str
) -> dict[str, Any]:
    """Retire or reactivate an asset; retired assets leave the due list."""
    _choice(status, ASSET_STATUSES, "status")
    with mutate(conn):
        asset = get_asset(conn, venue_code, code)
        conn.execute(
            "UPDATE maintenance_assets SET status = ? WHERE id = ?",
            (status, int(asset["id"])),
        )
        audit.record(
            conn,
            actor,
            "maintenance.asset_status",
            "maintenance_asset",
            int(asset["id"]),
            {"code": asset["code"], "status": status},
        )
    return _asset_view(conn, int(asset["id"]))


def list_assets(
    conn: sqlite3.Connection,
    venue_code: str,
    *,
    category: str | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    """List a venue's assets, soonest due first."""
    venue = venues.get_venue(conn, venue_code)
    clauses = ["venue_id = ?"]
    params: list[Any] = [int(venue["id"])]
    if category is not None:
        clauses.append("category = ?")
        params.append(_choice(category, CATEGORIES, "category"))
    if status is not None:
        clauses.append("status = ?")
        params.append(_choice(status, ASSET_STATUSES, "status"))
    rows = conn.execute(
        f"SELECT id FROM maintenance_assets WHERE {' AND '.join(clauses)}"
        " ORDER BY next_due_on IS NULL, next_due_on, code",
        params,
    ).fetchall()
    return [_asset_view(conn, int(row["id"])) for row in rows]


# ---------------------------------------------------------------- contracts


def _contract_view(conn: sqlite3.Connection, contract_id: int) -> dict[str, Any]:
    row = conn.execute(
        """
        SELECT c.*, v.code AS venue_code,
               (SELECT COUNT(*) FROM service_records s
                 WHERE s.contract_id = c.id AND s.covered_by_contract = 1)
                   AS visits_used
          FROM maintenance_contracts c
          JOIN venues v ON v.id = c.venue_id
         WHERE c.id = ?
        """,
        (contract_id,),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"contract #{contract_id} not found", code="contract_not_found")
    result = row_dict(row)
    result = require_not_none(result, "result")
    result["visits_remaining"] = max(0, int(result["visits_included"]) - int(result["visits_used"]))
    return result


def get_contract(conn: sqlite3.Connection, venue_code: str, code: str) -> dict[str, Any]:
    """Fetch one maintenance contract by venue and code."""
    venue = venues.get_venue(conn, venue_code)
    row = conn.execute(
        "SELECT id FROM maintenance_contracts WHERE venue_id = ? AND code = ?",
        (int(venue["id"]), clean_code(code, "contract code")),
    ).fetchone()
    if row is None:
        raise NotFoundError(
            f"contract {code} not found at {venue['code']}", code="contract_not_found"
        )
    return _contract_view(conn, int(row["id"]))


def add_contract(
    conn: sqlite3.Connection,
    actor: str,
    venue_code: str,
    *,
    code: str,
    contractor: str,
    category: str,
    starts_on: str,
    ends_on: str,
    annual_cents: int = 0,
    visits_included: int = 0,
    response_hours: int = 0,
) -> dict[str, Any]:
    """Add a term contract covering one category at a venue."""
    _choice(category, CATEGORIES, "category")
    with mutate(conn):
        venue = venues.get_venue(conn, venue_code)
        contract_code = clean_code(code, "contract code")
        bounded_int(annual_cents, "annual cost", minimum=0, maximum=MAX_CENTS)
        bounded_int(visits_included, "visits included", minimum=0, maximum=10_000)
        bounded_int(response_hours, "response hours", minimum=0, maximum=24 * 30)
        start = parse_date(starts_on, "starts_on")
        end = parse_date(ends_on, "ends_on")
        if end < start:
            raise ValidationError("ends_on is before starts_on", code="bad_range")
        clash = conn.execute(
            "SELECT id FROM maintenance_contracts WHERE venue_id = ? AND code = ?",
            (int(venue["id"]), contract_code),
        ).fetchone()
        if clash is not None:
            raise ConflictError(
                f"contract {contract_code} already exists at {venue['code']}",
                code="contract_exists",
            )
        cursor = conn.execute(
            "INSERT INTO maintenance_contracts (venue_id, code, contractor,"
            " category, starts_on, ends_on, annual_cents, visits_included,"
            " response_hours) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                int(venue["id"]),
                contract_code,
                clean_text(contractor, "contractor"),
                category,
                start.isoformat(),
                end.isoformat(),
                annual_cents,
                visits_included,
                response_hours,
            ),
        )
        contract_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "maintenance.contract_add",
            "maintenance_contract",
            contract_id,
            {"venue": venue["code"], "code": contract_code, "category": category},
        )
    return _contract_view(conn, contract_id)


def set_contract_status(
    conn: sqlite3.Connection, actor: str, venue_code: str, code: str, status: str
) -> dict[str, Any]:
    """End or reactivate a maintenance contract."""
    _choice(status, CONTRACT_STATUSES, "status")
    with mutate(conn):
        contract = get_contract(conn, venue_code, code)
        conn.execute(
            "UPDATE maintenance_contracts SET status = ? WHERE id = ?",
            (status, int(contract["id"])),
        )
        audit.record(
            conn,
            actor,
            "maintenance.contract_status",
            "maintenance_contract",
            int(contract["id"]),
            {"code": contract["code"], "status": status},
        )
    return _contract_view(conn, int(contract["id"]))


def list_contracts(conn: sqlite3.Connection, venue_code: str) -> list[dict[str, Any]]:
    """List a venue's maintenance contracts with visits remaining."""
    venue = venues.get_venue(conn, venue_code)
    rows = conn.execute(
        "SELECT id FROM maintenance_contracts WHERE venue_id = ? ORDER BY code",
        (int(venue["id"]),),
    ).fetchall()
    return [_contract_view(conn, int(row["id"])) for row in rows]


def _covering_contract(
    conn: sqlite3.Connection, asset: dict[str, Any], serviced_on: str
) -> dict[str, Any] | None:
    """The live contract covering this asset's category on a date."""
    row = conn.execute(
        "SELECT id FROM maintenance_contracts WHERE venue_id = ?"
        " AND category = ? AND status = 'active'"
        " AND starts_on <= ? AND ends_on >= ? ORDER BY ends_on, id LIMIT 1",
        (int(asset["venue_id"]), asset["category"], serviced_on, serviced_on),
    ).fetchone()
    return _contract_view(conn, int(row["id"])) if row else None


# ------------------------------------------------------------------ service


def _record_service(
    conn: sqlite3.Connection,
    asset: dict[str, Any],
    *,
    serviced_on: str,
    contractor: str,
    result: str,
    cost_cents: int,
    certificate_ref: str,
    notes: str,
    work_order_id: int | None,
) -> dict[str, Any]:
    """Insert a service record and roll the due date; caller transacts."""
    contract = _covering_contract(conn, asset, serviced_on)
    covered = bool(contract and int(contract["visits_remaining"]) > 0)
    charged = 0 if covered else cost_cents
    cursor = conn.execute(
        "INSERT INTO service_records (asset_id, work_order_id, contract_id,"
        " serviced_on, contractor, result, cost_cents, covered_by_contract,"
        " certificate_ref, notes) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            int(asset["id"]),
            work_order_id,
            int(contract["id"]) if contract else None,
            serviced_on,
            contractor,
            result,
            charged,
            int(covered),
            certificate_ref,
            notes,
        ),
    )
    # A failed service does not reset the clock: the asset is still due.
    if result != "fail":
        next_due = parse_date(serviced_on, "serviced_on") + timedelta(
            days=int(asset["service_interval_days"])
        )
        conn.execute(
            "UPDATE maintenance_assets SET last_serviced_on = ?," " next_due_on = ? WHERE id = ?",
            (serviced_on, next_due.isoformat(), int(asset["id"])),
        )
    return {
        "id": int(cursor.lastrowid or 0),
        "contract_code": contract["code"] if contract else None,
        "covered_by_contract": covered,
        "charged_cents": charged,
    }


def record_service(
    conn: sqlite3.Connection,
    actor: str,
    venue_code: str,
    code: str,
    *,
    serviced_on: str,
    contractor: str = "",
    result: str = "pass",
    cost_cents: int = 0,
    certificate_ref: str = "",
    notes: str = "",
) -> dict[str, Any]:
    """Record a service visit against an asset."""
    _choice(result, SERVICE_RESULTS, "result")
    bounded_int(cost_cents, "cost", minimum=0, maximum=MAX_CENTS)
    with mutate(conn):
        asset = get_asset(conn, venue_code, code)
        if asset["status"] != "active":
            raise StateError(f"asset {asset['code']} is retired", code="asset_retired")
        day = parse_date(serviced_on, "serviced_on")
        if asset["installed_on"] and day.isoformat() < str(asset["installed_on"]):
            raise ValidationError("serviced before it was installed", code="bad_dates")
        record = _record_service(
            conn,
            asset,
            serviced_on=day.isoformat(),
            contractor=clean_text(contractor, "contractor", allow_empty=True),
            result=result,
            cost_cents=cost_cents,
            certificate_ref=clean_text(certificate_ref, "certificate", allow_empty=True),
            notes=clean_text(notes, "notes", allow_empty=True),
            work_order_id=None,
        )
        audit.record(
            conn,
            actor,
            "maintenance.service",
            "maintenance_asset",
            int(asset["id"]),
            {
                "code": asset["code"],
                "result": result,
                "charged_cents": record["charged_cents"],
                "covered": record["covered_by_contract"],
            },
        )
    view = _asset_view(conn, int(asset["id"]))
    view.update(record)
    view["service_result"] = result
    return view


def list_services(conn: sqlite3.Connection, venue_code: str, code: str) -> list[dict[str, Any]]:
    """An asset's service history, newest first."""
    asset = get_asset(conn, venue_code, code)
    rows = conn.execute(
        "SELECT s.*, c.code AS contract_code FROM service_records s"
        " LEFT JOIN maintenance_contracts c ON c.id = s.contract_id"
        " WHERE s.asset_id = ? ORDER BY s.serviced_on DESC, s.id DESC",
        (int(asset["id"]),),
    ).fetchall()
    result = rows_list(rows)
    for row in result:
        row["covered_by_contract"] = bool(row["covered_by_contract"])
    return result


# -------------------------------------------------------------- work orders


def _work_order_view(conn: sqlite3.Connection, work_order_id: int) -> dict[str, Any]:
    row = conn.execute(
        """
        SELECT w.*, v.code AS venue_code, a.code AS asset_code,
               a.category AS asset_category
          FROM work_orders w
          JOIN venues v ON v.id = w.venue_id
          LEFT JOIN maintenance_assets a ON a.id = w.asset_id
         WHERE w.id = ?
        """,
        (work_order_id,),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"work order #{work_order_id} not found", code="work_order_not_found")
    result = row_dict(row)
    result = require_not_none(result, "result")
    result["variance_cents"] = int(result["actual_cents"]) - int(result["estimated_cents"])
    return result


def get_work_order(conn: sqlite3.Connection, work_order_id: int) -> dict[str, Any]:
    """Fetch one work order."""
    return _work_order_view(conn, work_order_id)


def add_work_order(
    conn: sqlite3.Connection,
    actor: str,
    venue_code: str,
    *,
    title: str,
    kind: str = "reactive",
    priority: str = "normal",
    reported_on: str,
    asset_code: str | None = None,
    scheduled_on: str | None = None,
    contractor: str = "",
    estimated_cents: int = 0,
    notes: str = "",
) -> dict[str, Any]:
    """Raise a work order, optionally against an asset."""
    _choice(kind, WORK_ORDER_KINDS, "kind")
    _choice(priority, PRIORITIES, "priority")
    with mutate(conn):
        venue = venues.get_venue(conn, venue_code)
        bounded_int(estimated_cents, "estimate", minimum=0, maximum=MAX_CENTS)
        reported = parse_date(reported_on, "reported_on")
        scheduled = parse_date(scheduled_on, "scheduled_on") if scheduled_on else None
        if scheduled and scheduled < reported:
            raise ValidationError("scheduled before it was reported", code="bad_dates")
        asset = get_asset(conn, venue_code, asset_code) if asset_code else None
        if kind in ("planned", "inspection") and asset is None:
            raise ValidationError(f"a {kind} work order needs an asset", code="asset_required")
        status = "scheduled" if scheduled else "open"
        cursor = conn.execute(
            "INSERT INTO work_orders (venue_id, asset_id, title, kind,"
            " priority, status, reported_on, scheduled_on, contractor,"
            " estimated_cents, notes) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                int(venue["id"]),
                int(asset["id"]) if asset else None,
                clean_text(title, "title"),
                kind,
                priority,
                status,
                reported.isoformat(),
                scheduled.isoformat() if scheduled else None,
                clean_text(contractor, "contractor", allow_empty=True),
                estimated_cents,
                clean_text(notes, "notes", allow_empty=True),
            ),
        )
        work_order_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "maintenance.work_order_add",
            "work_order",
            work_order_id,
            {
                "venue": venue["code"],
                "kind": kind,
                "priority": priority,
                "asset": asset["code"] if asset else None,
            },
        )
    return _work_order_view(conn, work_order_id)


def set_work_order_status(
    conn: sqlite3.Connection,
    actor: str,
    work_order_id: int,
    status: str,
    *,
    on: str | None = None,
    scheduled_on: str | None = None,
    actual_cents: int | None = None,
    downtime_minutes: int | None = None,
    service_result: str = "pass",
    certificate_ref: str = "",
) -> dict[str, Any]:
    """Move a work order through its lifecycle.

    Completing a planned/inspection order against an asset writes
    the service record (contract coverage applied) and rolls the
    asset's due date, in the same transaction.
    """
    _choice(status, WORK_ORDER_STATUSES, "status")
    _choice(service_result, SERVICE_RESULTS, "service result")
    with mutate(conn):
        order = _work_order_view(conn, work_order_id)
        current = str(order["status"])
        if status not in TRANSITIONS[current]:
            raise StateError(
                f"work order cannot go from {current} to {status}", code="bad_transition"
            )
        day = parse_date(on, "on") if on else None
        scheduled = parse_date(scheduled_on, "scheduled_on") if scheduled_on else None
        if scheduled and scheduled.isoformat() < str(order["reported_on"]):
            raise ValidationError("scheduled before it was reported", code="bad_dates")
        if status == "scheduled" and scheduled is None and not order["scheduled_on"]:
            raise ValidationError("scheduling needs a date", code="date_required")
        if status == "completed" and day is None:
            raise ValidationError("completing needs a completion date", code="date_required")
        if day and day.isoformat() < str(order["reported_on"]):
            raise ValidationError("completion is before the report date", code="bad_dates")
        if actual_cents is not None:
            bounded_int(actual_cents, "actual cost", minimum=0, maximum=MAX_CENTS)
        if downtime_minutes is not None:
            bounded_int(downtime_minutes, "downtime", minimum=0, maximum=60 * 24 * 30)
        service: dict[str, Any] | None = None
        updates: dict[str, Any] = {"status": status}
        if scheduled:
            updates["scheduled_on"] = scheduled.isoformat()
        if status == "completed":
            day = require_not_none(day, "day")
            updates["completed_on"] = day.isoformat()
            updates["actual_cents"] = (
                actual_cents if actual_cents is not None else int(order["estimated_cents"])
            )
            if downtime_minutes is not None:
                updates["downtime_minutes"] = downtime_minutes
            if order["asset_id"] is not None and order["kind"] in ("planned", "inspection"):
                asset = _asset_view(conn, int(order["asset_id"]))
                service = _record_service(
                    conn,
                    asset,
                    serviced_on=day.isoformat(),
                    contractor=str(order["contractor"]),
                    result=service_result,
                    cost_cents=int(updates["actual_cents"]),
                    certificate_ref=clean_text(certificate_ref, "certificate", allow_empty=True),
                    notes=f"work order #{work_order_id}",
                    work_order_id=work_order_id,
                )
                # The service charge is what the job actually cost the
                # house: contract-covered visits land at zero.
                updates["actual_cents"] = int(service["charged_cents"])
        assignments = records.assignments_sql(
            updates,
            frozenset(
                {"actual_cents", "completed_on", "downtime_minutes", "scheduled_on", "status"}
            ),
        )
        conn.execute(
            f"UPDATE work_orders SET {assignments} WHERE id = ?",
            (*updates.values(), work_order_id),
        )
        audit.record(
            conn,
            actor,
            "maintenance.work_order_status",
            "work_order",
            work_order_id,
            {"status": status, "actual_cents": updates.get("actual_cents")},
        )
    view = _work_order_view(conn, work_order_id)
    if service is not None:
        view["service"] = service
    return view


def list_work_orders(
    conn: sqlite3.Connection,
    venue_code: str,
    *,
    status: str | None = None,
    priority: str | None = None,
    open_only: bool = False,
) -> list[dict[str, Any]]:
    """List a venue's work orders, urgent and oldest first."""
    venue = venues.get_venue(conn, venue_code)
    clauses = ["w.venue_id = ?"]
    params: list[Any] = [int(venue["id"])]
    if status is not None:
        clauses.append("w.status = ?")
        params.append(_choice(status, WORK_ORDER_STATUSES, "status"))
    if priority is not None:
        clauses.append("w.priority = ?")
        params.append(_choice(priority, PRIORITIES, "priority"))
    if open_only:
        clauses.append("w.status NOT IN ('completed', 'cancelled')")
    rows = conn.execute(
        f"SELECT w.id FROM work_orders w WHERE {' AND '.join(clauses)}"
        " ORDER BY CASE w.priority WHEN 'urgent' THEN 0 WHEN 'high' THEN 1"
        " WHEN 'normal' THEN 2 ELSE 3 END, w.reported_on, w.id",
        params,
    ).fetchall()
    return [_work_order_view(conn, int(row["id"])) for row in rows]


# ------------------------------------------------------------------ reports


def due_report(conn: sqlite3.Connection, *, as_of: str, within_days: int = 30) -> dict[str, Any]:
    """Assets overdue or due soon, safety-critical first."""
    day = parse_date(as_of, "as_of")
    bounded_int(within_days, "within_days", minimum=0, maximum=3650)
    horizon = day + timedelta(days=within_days)
    rows = conn.execute(
        """
        SELECT a.id FROM maintenance_assets a
         WHERE a.status = 'active' AND a.next_due_on IS NOT NULL
           AND a.next_due_on <= ?
         ORDER BY CASE a.criticality WHEN 'safety' THEN 0 WHEN 'high' THEN 1
                  WHEN 'normal' THEN 2 ELSE 3 END, a.next_due_on, a.code
        """,
        (horizon.isoformat(),),
    ).fetchall()
    assets = [_asset_view(conn, int(row["id"])) for row in rows]
    for asset in assets:
        due = parse_date(str(asset["next_due_on"]), "next_due_on")
        asset["days_overdue"] = max(0, (day - due).days)
        asset["overdue"] = due < day
    return {
        "as_of": day.isoformat(),
        "within_days": within_days,
        "overdue": sum(1 for a in assets if a["overdue"]),
        "due_soon": sum(1 for a in assets if not a["overdue"]),
        "safety_overdue": sum(1 for a in assets if a["overdue"] and a["criticality"] == "safety"),
        "assets": assets,
    }


def backlog_report(conn: sqlite3.Connection, *, as_of: str) -> dict[str, Any]:
    """Open work orders by priority, with age and estimate exposure."""
    day = parse_date(as_of, "as_of")
    rows = conn.execute(
        """
        SELECT w.*, v.code AS venue_code, a.code AS asset_code
          FROM work_orders w
          JOIN venues v ON v.id = w.venue_id
          LEFT JOIN maintenance_assets a ON a.id = w.asset_id
         WHERE w.status NOT IN ('completed', 'cancelled')
         ORDER BY CASE w.priority WHEN 'urgent' THEN 0 WHEN 'high' THEN 1
                  WHEN 'normal' THEN 2 ELSE 3 END, w.reported_on, w.id
        """
    ).fetchall()
    orders = rows_list(rows)
    for order in orders:
        reported = parse_date(str(order["reported_on"]), "reported_on")
        order["age_days"] = (day - reported).days
    by_priority: dict[str, dict[str, int]] = {}
    for order in orders:
        bucket = by_priority.setdefault(
            str(order["priority"]), {"count": 0, "estimated_cents": 0, "oldest_days": 0}
        )
        bucket["count"] += 1
        bucket["estimated_cents"] += int(order["estimated_cents"])
        bucket["oldest_days"] = max(bucket["oldest_days"], int(order["age_days"]))
    return {
        "as_of": day.isoformat(),
        "open": len(orders),
        "estimated_cents": sum(int(o["estimated_cents"]) for o in orders),
        "by_priority": by_priority,
        "orders": orders,
    }


def spend_report(conn: sqlite3.Connection, *, since: str, until: str) -> dict[str, Any]:
    """Maintenance spend in a window, by category and contractor."""
    start = parse_date(since, "since")
    end = parse_date(until, "until")
    if end < start:
        raise ValidationError("until is before since", code="bad_window")
    services = conn.execute(
        """
        SELECT a.category, s.contractor, COUNT(*) AS n,
               COALESCE(SUM(s.cost_cents), 0) AS charged,
               SUM(s.covered_by_contract) AS covered
          FROM service_records s
          JOIN maintenance_assets a ON a.id = s.asset_id
         WHERE s.serviced_on BETWEEN ? AND ?
         GROUP BY a.category, s.contractor
         ORDER BY a.category, s.contractor
        """,
        (start.isoformat(), end.isoformat()),
    ).fetchall()
    reactive = conn.execute(
        """
        SELECT COUNT(*) AS n, COALESCE(SUM(actual_cents), 0) AS charged,
               COALESCE(SUM(downtime_minutes), 0) AS downtime
          FROM work_orders
         WHERE status = 'completed' AND kind = 'reactive'
           AND completed_on BETWEEN ? AND ?
        """,
        (start.isoformat(), end.isoformat()),
    ).fetchone()
    by_category: dict[str, int] = {}
    by_contractor: dict[str, int] = {}
    for row in services:
        by_category[str(row["category"])] = by_category.get(str(row["category"]), 0) + int(
            row["charged"]
        )
        name = str(row["contractor"]) or "(in-house)"
        by_contractor[name] = by_contractor.get(name, 0) + int(row["charged"])
    return {
        "since": start.isoformat(),
        "until": end.isoformat(),
        "service_visits": sum(int(row["n"]) for row in services),
        "covered_visits": sum(int(row["covered"] or 0) for row in services),
        "service_charged_cents": sum(by_category.values()),
        "by_category": by_category,
        "by_contractor": by_contractor,
        "reactive_jobs": int(reactive["n"]),
        "reactive_cents": int(reactive["charged"]),
        "downtime_minutes": int(reactive["downtime"]),
    }


def compliance_report(conn: sqlite3.Connection, *, as_of: str) -> dict[str, Any]:
    """Service compliance across active assets as of a date."""
    day = parse_date(as_of, "as_of")
    rows = conn.execute(
        "SELECT category, criticality, next_due_on FROM maintenance_assets"
        " WHERE status = 'active'"
    ).fetchall()
    total = len(rows)
    overdue = [r for r in rows if r["next_due_on"] and str(r["next_due_on"]) < day.isoformat()]
    unscheduled = [r for r in rows if not r["next_due_on"]]
    by_category: dict[str, dict[str, int]] = {}
    for row in rows:
        bucket = by_category.setdefault(str(row["category"]), {"assets": 0, "overdue": 0})
        bucket["assets"] += 1
        if row["next_due_on"] and str(row["next_due_on"]) < day.isoformat():
            bucket["overdue"] += 1
    compliant = total - len(overdue) - len(unscheduled)
    return {
        "as_of": day.isoformat(),
        "assets": total,
        "compliant": compliant,
        "overdue": len(overdue),
        "unscheduled": len(unscheduled),
        "safety_overdue": sum(1 for r in overdue if r["criticality"] == "safety"),
        "compliance_percent": round(100.0 * compliant / total, 1) if total else None,
        "by_category": by_category,
    }
