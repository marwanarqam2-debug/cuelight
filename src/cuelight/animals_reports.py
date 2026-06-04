"""Animals reports: read-only aggregations split out of ``animals.py``.

These builders only aggregate the views ``animals`` already exposes
and mutate nothing. They are re-exported from ``animals`` so the
public API is unchanged. ``animals`` is imported inside each builder
rather than at module level: ``animals`` imports this module to
re-export the builders, so a top-level import here would be
circular. By call time both modules are fully loaded.
"""

from __future__ import annotations

import sqlite3
from datetime import date, timedelta
from typing import TYPE_CHECKING, Any

from cuelight.errors import ValidationError
from cuelight.validation import (
    parse_date,
)

if TYPE_CHECKING:
    pass


def load_report(conn: sqlite3.Connection, *, from_on: str, to_on: str) -> list[dict[str, Any]]:
    """Appearance load per animal over a date range.

    Counts live and performed appearances, the distinct working
    days, the longest consecutive run inside the range, and fees
    earned (performed) versus still scheduled.
    """
    from cuelight import animals as _owner

    start = parse_date(from_on, "from_on")
    end = parse_date(to_on, "to_on")
    if end < start:
        raise ValidationError("to_on precedes from_on", code="bad_range")
    rows: list[dict[str, Any]] = []
    for animal in _owner.list_animals(conn):
        appearances = [
            item
            for item in _owner.list_appearances(conn, animal_code=str(animal["code"]))
            if start.isoformat() <= str(item["starts_at"])[:10] <= end.isoformat()
        ]
        live = [a for a in appearances if a["status"] in _owner.LIVE_APPEARANCES]
        worked = sorted({parse_date(str(a["starts_at"])[:10], "starts_at") for a in live})
        longest = 0
        run = 0
        previous: date | None = None
        for worked_day in worked:
            run = (
                run + 1
                if previous is not None and worked_day == previous + timedelta(days=1)
                else 1
            )
            longest = max(longest, run)
            previous = worked_day
        rows.append(
            {
                "animal_code": animal["code"],
                "animal_name": animal["name"],
                "category": animal["category"],
                "status": animal["status"],
                "appearances": len(live),
                "performed": sum(1 for a in appearances if a["status"] == "performed"),
                "refused": sum(1 for a in appearances if a["status"] == "refused"),
                "working_days": len(worked),
                "longest_run_days": longest,
                "max_consecutive_days": animal["max_consecutive_days"],
                "fees_earned_cents": sum(
                    int(a["fee_due_cents"]) for a in appearances if a["status"] == "performed"
                ),
                "fees_scheduled_cents": sum(
                    int(a["fee_cents"])
                    for a in appearances
                    if a["status"] in ("scheduled", "signed_off")
                ),
                "cancellation_fees_cents": sum(
                    int(a["fee_due_cents"]) for a in appearances if a["status"] == "cancelled"
                ),
            }
        )
    rows.sort(key=lambda r: (-int(r["appearances"]), str(r["animal_code"])))
    return rows


def fee_report(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    """Animal fees totalled per production."""
    from cuelight import animals as _owner

    totals: dict[str, dict[str, Any]] = {}
    for engagement in _owner.list_engagements(conn):
        row = totals.setdefault(
            str(engagement["production_code"]),
            {
                "production_code": engagement["production_code"],
                "engagements": 0,
                "animals": set(),
                "performed": 0,
                "upcoming": 0,
                "cancelled": 0,
                "fees_due_cents": 0,
                "fees_scheduled_cents": 0,
            },
        )
        row["engagements"] += 1
        row["animals"].add(engagement["animal_code"])
        row["performed"] += int(engagement["appearances_performed"])
        row["upcoming"] += int(engagement["appearances_upcoming"])
        row["cancelled"] += int(engagement["appearances_cancelled"])
        row["fees_due_cents"] += int(engagement["fees_due_cents"])
        row["fees_scheduled_cents"] += int(engagement["fees_scheduled_cents"])
    result = []
    for code in sorted(totals):
        row = totals[code]
        row["animals"] = len(row["animals"])
        result.append(row)
    return result


def open_incidents_report(conn: sqlite3.Connection, *, on: str) -> list[dict[str, Any]]:
    """Open incidents, oldest first, with the suspension age."""
    from cuelight import animals as _owner

    day = parse_date(on, "on")
    result = []
    for incident in _owner.list_incidents(conn):
        if incident["status"] == "closed":
            continue
        occurred = parse_date(str(incident["occurred_at"])[:10], "occurred_at")
        result.append(
            {
                "incident_id": incident["id"],
                "animal_code": incident["animal_code"],
                "kind": incident["kind"],
                "severity": incident["severity"],
                "occurred_at": incident["occurred_at"],
                "status": incident["status"],
                "days_open": max((day - occurred).days, 0),
                "needs_vet_clearance": incident["kind"] in _owner.VET_CLEARANCE_KINDS,
            }
        )
    result.sort(key=lambda r: -int(r["days_open"]))
    return result


def occupancy_report(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    """Housing occupancy per unit, with its current animals."""
    from cuelight import animals as _owner

    result = []
    for housing in _owner.list_housing(conn):
        occupants = [
            str(p["animal_code"])
            for p in _owner.list_placements(conn, housing_code=str(housing["code"]), open_only=True)
        ]
        result.append(
            {
                "housing_code": housing["code"],
                "venue_code": housing["venue_code"],
                "status": housing["status"],
                "capacity": housing["capacity"],
                "occupants": housing["occupants"],
                "places_left": housing["places_left"],
                "animals": occupants,
                "inspection_due_on": housing["inspection_due_on"],
            }
        )
    return result


def animal_history(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """An animal with its checks, placements, engagements,
    appearances, incidents and transports."""
    from cuelight import animals as _owner

    animal = _owner.get_animal(conn, code)
    return {
        "animal": animal,
        "vet_checks": _owner.list_vet_checks(conn, code),
        "placements": _owner.list_placements(conn, animal_code=code),
        "engagements": _owner.list_engagements(conn, animal_code=code),
        "appearances": _owner.list_appearances(conn, animal_code=code),
        "incidents": _owner.list_incidents(conn, animal_code=code),
        "transports": _owner.list_transports(conn, animal_code=code),
    }
