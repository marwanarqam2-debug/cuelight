"""Animal performers: licensed handlers, welfare gates, appearances.

The animal side of the house, distinct from ``young`` (young human
performers and their chaperones) and ``health`` (company health):
here the performers are animals -- a dog in the panto, a horse in
the history play, doves in the opera -- and every appearance is
gated on welfare, not just availability.

A **handler** holds a licence with a species scope and an expiry;
only a handler whose licence is current on the day, and whose scope
covers the animal's category, may be named on an engagement,
appearance, sign-off or transport. An **animal** carries species,
category, microchip and licence numbers, owner/agency, weight, date
of birth and its own welfare limits (appearances per day,
consecutive working days before a mandatory rest, minimum and
maximum working age). **Veterinary checks** expire; the latest
check on or before a date decides fitness, an ``unfit`` outcome
suspends the animal, and a later fit check lifts that suspension
only when no incident is open.

**Housing** (kennels, stables, aviaries) sits at a venue with a
capacity, a weight limit, allowed categories and an inspection
regime: a failed inspection quarantines it. **Placements** put one
animal in one housing unit at a time; an appearance needs the
animal housed at the performance's venue on the day, so touring an
animal means recording a **transport** movement that ends the old
placement and opens the new one on arrival.

An **engagement** contracts an animal (and a named handler) to a
production for a date range at a per-performance fee in integer USD
cents, optionally exclusive and optionally capped at a contracted
number of appearances. An **appearance** binds an engagement to a
real performance and is refused unless every welfare gate passes:
animal active, vet check current, handler licensed and in scope,
housed at the venue, age inside the working window, no overlapping
appearance or transport, the daily cap, the consecutive-days cap
and the mandatory rest after a full run. Before the show a licensed
handler records a **welfare sign-off** (fed, watered, rested,
equipment checked, vet conditions acknowledged); a failed sign-off
is kept on record and the animal does not go on. **Incidents**
(escape, injury, refusal, audience contact, illness, aggression)
suspend the animal until cleared -- injury and illness need a fit
vet check dated after the incident -- and closing the last incident
lifts the suspension only when the vet check is still current.
Cancellation fees are tiered by notice. Retirement is planned and
blocked by future appearances; death is not, and cancels them.
Reports: the welfare horizon, appearance load, fees per
production, open incidents and housing occupancy.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from datetime import date, datetime, timedelta
from typing import Any

from cuelight import audit, boxoffice, people, productions, records, venues
from cuelight.db import mutate, row_dict
from cuelight.errors import ConflictError, NotFoundError, StateError, ValidationError
from cuelight.validation import (
    apply_bp,
    bounded_cents,
    bounded_int,
    clean_code,
    clean_text,
    format_datetime,
    parse_date,
    parse_datetime,
)
from cuelight.validation import choice as _choice

HANDLER_STATUSES = ("active", "suspended", "revoked")
LICENCE_KINDS = ("general", "equine", "canine", "avian", "exotic", "livestock", "other")
CATEGORIES = ("dog", "cat", "horse", "bird", "livestock", "exotic", "other")
HANDLER_SCOPES = ("all", *CATEGORIES)
SEXES = ("female", "male", "unknown")
ANIMAL_STATUSES = ("active", "suspended", "retired", "deceased")
HOUSING_STATUSES = ("active", "quarantined", "closed")
INSPECTION_OUTCOMES = ("pass", "fail")
VET_KINDS = ("fitness", "annual", "vaccination", "dental", "pre_tour", "post_incident", "other")
VET_OUTCOMES = ("fit", "fit_with_conditions", "unfit")
ENGAGEMENT_STATUSES = ("draft", "active", "completed", "cancelled")
APPEARANCE_STATUSES = ("scheduled", "signed_off", "performed", "refused", "no_show", "cancelled")
LIVE_APPEARANCES = ("scheduled", "signed_off", "performed")
INCIDENT_KINDS = (
    "escape",
    "injury",
    "refusal",
    "audience_contact",
    "illness",
    "aggression",
    "other",
)
INCIDENT_SEVERITIES = ("minor", "major", "critical")
INCIDENT_STATUSES = ("open", "under_investigation", "closed")
VET_CLEARANCE_KINDS = ("injury", "illness")
TRANSPORT_STATUSES = ("scheduled", "in_transit", "arrived", "cancelled")
MAX_MONEY_CENTS = 10_000_000_000
VET_INTERVAL_DAYS = 182
HOUSING_INSPECTION_DAYS = 182
SIGNOFF_WINDOW_HOURS = 12
FULL_FEE_NOTICE_HOURS = 48
FREE_CANCEL_DAYS = 7


# Explicit allowlists for the SQL identifiers this
# module interpolates (see cuelight.records).
_CODE_TABLES = frozenset(
    {"animal_engagements", "animal_handlers", "animal_housing", "stage_animals"}
)
_LIST_FROM = frozenset(
    {
        "animal_engagements",
        "animal_handlers",
        "animal_housing",
        "animal_housing_inspections",
        "animal_incidents",
        "animal_placements",
        "animal_signoffs",
        "animal_transports",
        "animal_vet_checks",
        "stage_animals",
    }
)
_LIST_ORDERS = frozenset(
    {
        "checked_at, id",
        "checked_on DESC, id DESC",
        "code",
        "depart_at, id",
        "from_on, id",
        "inspected_on DESC, id DESC",
        "occurred_at, id",
        "starts_on, code",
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


def _age_months(born: date, on: date) -> int:
    months = (on.year - born.year) * 12 + (on.month - born.month)
    if on.day < born.day:
        months -= 1
    return months


# -------------------------------------------------------------------- handlers


def _handler_view(conn: sqlite3.Connection, handler_id: int) -> dict[str, Any]:
    row = conn.execute(
        "SELECT h.*, p.code AS person_code FROM animal_handlers h"
        " LEFT JOIN people p ON p.id = h.person_id WHERE h.id = ?",
        (handler_id,),
    ).fetchone()
    view = row_dict(row)
    if view is None:
        raise NotFoundError(f"handler #{handler_id} does not exist", code="handler_not_found")
    counts = conn.execute(
        "SELECT COUNT(*) AS animals FROM stage_animals WHERE primary_handler_id = ?"
        " AND status IN ('active', 'suspended')",
        (handler_id,),
    ).fetchone()
    view["animals"] = int(counts["animals"])
    return view


def get_handler(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """Fetch one animal handler by code."""
    row = _by_code(conn, "animal_handlers", code, "handler", "handler code")
    return _handler_view(conn, int(row["id"]))


def register_handler(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    full_name: str,
    licence_number: str,
    issued_on: str,
    expires_on: str,
    licence_kind: str = "general",
    scope: str = "all",
    person_code: str | None = None,
    notes: str = "",
) -> dict[str, Any]:
    """Register a licensed animal handler."""
    handler_code = clean_code(code, "handler code")
    kind = _choice(licence_kind, LICENCE_KINDS, "licence_kind")
    scope = _choice(scope, HANDLER_SCOPES, "scope")
    person = people.get_person(conn, person_code) if person_code else None
    issued = parse_date(issued_on, "issued_on")
    expires = parse_date(expires_on, "expires_on")
    if expires <= issued:
        raise ValidationError("expires_on must follow issued_on", code="bad_range")
    number = clean_text(licence_number, "licence_number", max_length=60)
    with mutate(conn):
        _check_unique(conn, "animal_handlers", handler_code, "handler")
        if conn.execute(
            "SELECT id FROM animal_handlers WHERE licence_number = ?", (number,)
        ).fetchone():
            raise ConflictError(f"licence {number} is already registered", code="licence_taken")
        cursor = conn.execute(
            "INSERT INTO animal_handlers (code, full_name, person_id, licence_number,"
            " licence_kind, scope, issued_on, expires_on, notes)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                handler_code,
                clean_text(full_name, "full_name", max_length=120),
                int(person["id"]) if person else None,
                number,
                kind,
                scope,
                issued.isoformat(),
                expires.isoformat(),
                clean_text(notes, "notes", max_length=1000, allow_empty=True),
            ),
        )
        handler_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "animals.handler_register",
            "animal_handler",
            handler_id,
            {"code": handler_code, "scope": scope},
        )
    return _handler_view(conn, handler_id)


def list_handlers(
    conn: sqlite3.Connection, *, status: str | None = None, scope: str | None = None
) -> list[dict[str, Any]]:
    """List animal handlers."""
    clauses: list[str] = []
    params: list[Any] = []
    if status is not None:
        clauses.append("status = ?")
        params.append(_choice(status, HANDLER_STATUSES, "status"))
    if scope is not None:
        clauses.append("scope = ?")
        params.append(_choice(scope, HANDLER_SCOPES, "scope"))
    return _list(conn, "animal_handlers", clauses, params, "code", lambda i: _handler_view(conn, i))


def renew_handler(
    conn: sqlite3.Connection,
    actor: str,
    code: str,
    *,
    issued_on: str,
    expires_on: str,
    licence_number: str | None = None,
) -> dict[str, Any]:
    """Renew a handler's licence."""
    handler = get_handler(conn, code)
    if handler["status"] == "revoked":
        raise StateError(f"{handler['code']} is revoked", code="bad_transition")
    issued = parse_date(issued_on, "issued_on")
    expires = parse_date(expires_on, "expires_on")
    if expires <= issued:
        raise ValidationError("expires_on must follow issued_on", code="bad_range")
    if issued.isoformat() < handler["issued_on"]:
        raise ValidationError("a renewal cannot predate the current licence", code="bad_range")
    number = (
        clean_text(licence_number, "licence_number", max_length=60)
        if licence_number
        else handler["licence_number"]
    )
    with mutate(conn):
        if (
            number != handler["licence_number"]
            and conn.execute(
                "SELECT id FROM animal_handlers WHERE licence_number = ? AND id <> ?",
                (number, handler["id"]),
            ).fetchone()
        ):
            raise ConflictError(f"licence {number} is already registered", code="licence_taken")
        conn.execute(
            "UPDATE animal_handlers SET licence_number = ?, issued_on = ?, expires_on = ?"
            " WHERE id = ?",
            (number, issued.isoformat(), expires.isoformat(), handler["id"]),
        )
        audit.record(
            conn,
            actor,
            "animals.handler_renew",
            "animal_handler",
            int(handler["id"]),
            {"code": handler["code"]},
        )
    return _handler_view(conn, int(handler["id"]))


def set_handler_status(
    conn: sqlite3.Connection, actor: str, code: str, status: str, *, on: str, note: str = ""
) -> dict[str, Any]:
    """Suspend, reinstate or revoke a handler."""
    handler = get_handler(conn, code)
    status = _choice(status, HANDLER_STATUSES, "status")
    day = parse_date(on, "on")
    allowed = {
        "active": ("suspended", "revoked"),
        "suspended": ("active", "revoked"),
        "revoked": (),
    }
    if status not in allowed[str(handler["status"])]:
        raise StateError(
            f"{handler['code']} is {handler['status']} and cannot become {status}",
            code="bad_transition",
        )
    if status != "active" and not note.strip():
        raise ValidationError(f"{status} needs a note", code="note_required")
    with mutate(conn):
        conn.execute(
            "UPDATE animal_handlers SET status = ?, status_on = ?, status_note = ? WHERE id = ?",
            (
                status,
                day.isoformat(),
                clean_text(note, "note", max_length=500, allow_empty=True),
                handler["id"],
            ),
        )
        audit.record(
            conn,
            actor,
            "animals.handler_status",
            "animal_handler",
            int(handler["id"]),
            {"code": handler["code"], "status": status},
        )
    return _handler_view(conn, int(handler["id"]))


def _handler_reasons(handler: dict[str, Any], category: str, on: date) -> list[str]:
    reasons: list[str] = []
    if handler["status"] != "active":
        reasons.append(f"handler {handler['code']} is {handler['status']}")
    elif not handler["issued_on"] <= on.isoformat() <= handler["expires_on"]:
        reasons.append(
            f"handler {handler['code']}'s licence is not current on {on.isoformat()}"
            f" (expires {handler['expires_on']})"
        )
    if handler["scope"] not in ("all", category):
        reasons.append(
            f"handler {handler['code']}'s licence scope is {handler['scope']}," f" not {category}"
        )
    return reasons


def _require_handler(handler: dict[str, Any], category: str, on: date) -> None:
    reasons = _handler_reasons(handler, category, on)
    if reasons:
        raise StateError("; ".join(reasons), code="handler_not_licensed")


# --------------------------------------------------------------------- housing


def _allowed_categories(value: str) -> list[str]:
    if value == "all":
        return ["all"]
    return [part for part in value.split(",") if part]


def _housing_view(conn: sqlite3.Connection, housing_id: int) -> dict[str, Any]:
    row = conn.execute(
        "SELECT h.*, v.code AS venue_code FROM animal_housing h"
        " JOIN venues v ON v.id = h.venue_id WHERE h.id = ?",
        (housing_id,),
    ).fetchone()
    view = row_dict(row)
    if view is None:
        raise NotFoundError(f"housing #{housing_id} does not exist", code="housing_not_found")
    occupants = conn.execute(
        "SELECT COUNT(*) AS n FROM animal_placements" " WHERE housing_id = ? AND to_on IS NULL",
        (housing_id,),
    ).fetchone()
    view["occupants"] = int(occupants["n"])
    view["places_left"] = int(view["capacity"]) - view["occupants"]
    view["categories"] = _allowed_categories(str(view["allowed_categories"]))
    return view


def get_housing(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """Fetch one housing unit (kennel/stable/aviary) by code."""
    row = _by_code(conn, "animal_housing", code, "housing", "housing code")
    return _housing_view(conn, int(row["id"]))


def create_housing(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    name: str,
    venue_code: str,
    capacity: int = 4,
    max_weight_grams: int = 0,
    categories: tuple[str, ...] = (),
    location: str = "",
    notes: str = "",
) -> dict[str, Any]:
    """Register animal housing at a venue."""
    housing_code = clean_code(code, "housing code")
    venue = venues.get_venue(conn, venue_code)
    if venue["status"] == "closed":
        raise StateError(f"venue {venue['code']} is closed", code="venue_closed")
    capacity = bounded_int(capacity, "capacity", minimum=1, maximum=10000)
    max_weight = bounded_int(max_weight_grams, "max_weight_grams", minimum=0, maximum=10_000_000)
    allowed = "all"
    if categories:
        chosen = [_choice(item, CATEGORIES, "category") for item in categories]
        allowed = ",".join(dict.fromkeys(chosen))
    with mutate(conn):
        _check_unique(conn, "animal_housing", housing_code, "housing")
        cursor = conn.execute(
            "INSERT INTO animal_housing (code, name, venue_id, capacity,"
            " max_weight_grams, allowed_categories, location, notes)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                housing_code,
                clean_text(name, "name", max_length=160),
                venue["id"],
                capacity,
                max_weight,
                allowed,
                clean_text(location, "location", max_length=200, allow_empty=True),
                clean_text(notes, "notes", max_length=1000, allow_empty=True),
            ),
        )
        housing_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "animals.housing_create",
            "animal_housing",
            housing_id,
            {"code": housing_code, "venue": venue["code"]},
        )
    return _housing_view(conn, housing_id)


def list_housing(
    conn: sqlite3.Connection, *, venue_code: str | None = None, status: str | None = None
) -> list[dict[str, Any]]:
    """List housing units."""
    clauses: list[str] = []
    params: list[Any] = []
    if venue_code is not None:
        clauses.append("venue_id = ?")
        params.append(venues.get_venue(conn, venue_code)["id"])
    if status is not None:
        clauses.append("status = ?")
        params.append(_choice(status, HOUSING_STATUSES, "status"))
    return _list(conn, "animal_housing", clauses, params, "code", lambda i: _housing_view(conn, i))


def _housing_inspection_view(conn: sqlite3.Connection, inspection_id: int) -> dict[str, Any]:
    row = conn.execute(
        "SELECT i.*, h.code AS housing_code FROM animal_housing_inspections i"
        " JOIN animal_housing h ON h.id = i.housing_id WHERE i.id = ?",
        (inspection_id,),
    ).fetchone()
    view = row_dict(row)
    if view is None:
        raise NotFoundError(
            f"inspection #{inspection_id} does not exist", code="inspection_not_found"
        )
    return view


def inspect_housing(
    conn: sqlite3.Connection,
    actor: str,
    housing_code: str,
    *,
    inspected_on: str,
    inspector: str,
    outcome: str,
    findings: str = "",
) -> dict[str, Any]:
    """Inspect housing: a fail quarantines it, a pass reopens it."""
    housing = get_housing(conn, housing_code)
    if housing["status"] == "closed":
        raise StateError(f"{housing['code']} is closed", code="bad_transition")
    outcome = _choice(outcome, INSPECTION_OUTCOMES, "outcome")
    inspected = parse_date(inspected_on, "inspected_on")
    if housing["last_inspected_on"] and inspected.isoformat() < housing["last_inspected_on"]:
        raise ValidationError(
            "an inspection cannot predate the latest recorded inspection", code="bad_range"
        )
    if outcome == "fail" and not findings.strip():
        raise ValidationError("a failed inspection needs findings", code="findings_required")
    next_due = inspected + timedelta(days=HOUSING_INSPECTION_DAYS)
    with mutate(conn):
        cursor = conn.execute(
            "INSERT INTO animal_housing_inspections (housing_id, inspected_on, inspector,"
            " outcome, findings, next_due_on) VALUES (?, ?, ?, ?, ?, ?)",
            (
                housing["id"],
                inspected.isoformat(),
                clean_text(inspector, "inspector", max_length=120),
                outcome,
                clean_text(findings, "findings", max_length=2000, allow_empty=True),
                next_due.isoformat() if outcome == "pass" else None,
            ),
        )
        inspection_id = int(cursor.lastrowid or 0)
        conn.execute(
            "UPDATE animal_housing SET status = ?, last_inspected_on = ?,"
            " inspection_due_on = ? WHERE id = ?",
            (
                "active" if outcome == "pass" else "quarantined",
                inspected.isoformat(),
                next_due.isoformat() if outcome == "pass" else inspected.isoformat(),
                housing["id"],
            ),
        )
        audit.record(
            conn,
            actor,
            "animals.housing_inspect",
            "animal_housing",
            int(housing["id"]),
            {"code": housing["code"], "outcome": outcome},
        )
    return _housing_inspection_view(conn, inspection_id)


def list_housing_inspections(conn: sqlite3.Connection, housing_code: str) -> list[dict[str, Any]]:
    """List a housing unit's inspections, newest first."""
    housing = get_housing(conn, housing_code)
    return _list(
        conn,
        "animal_housing_inspections",
        ["housing_id = ?"],
        [housing["id"]],
        "inspected_on DESC, id DESC",
        lambda i: _housing_inspection_view(conn, i),
    )


def close_housing(
    conn: sqlite3.Connection, actor: str, code: str, *, on: str, note: str
) -> dict[str, Any]:
    """Close an empty housing unit."""
    housing = get_housing(conn, code)
    if housing["status"] == "closed":
        raise StateError(f"{housing['code']} is already closed", code="bad_transition")
    if int(housing["occupants"]):
        raise StateError(
            f"{housing['code']} still houses {housing['occupants']} animal(s)",
            code="housing_not_empty",
        )
    day = parse_date(on, "on")
    with mutate(conn):
        conn.execute(
            "UPDATE animal_housing SET status = 'closed', status_on = ?, status_note = ?"
            " WHERE id = ?",
            (day.isoformat(), clean_text(note, "note", max_length=500), housing["id"]),
        )
        audit.record(
            conn,
            actor,
            "animals.housing_close",
            "animal_housing",
            int(housing["id"]),
            {"code": housing["code"]},
        )
    return _housing_view(conn, int(housing["id"]))


def _housing_reasons(housing: dict[str, Any], animal: dict[str, Any]) -> list[str]:
    reasons: list[str] = []
    if housing["status"] == "closed":
        reasons.append(f"housing {housing['code']} is closed")
    if housing["status"] == "quarantined":
        reasons.append(f"housing {housing['code']} is quarantined after a failed inspection")
    categories = _allowed_categories(str(housing["allowed_categories"]))
    if categories != ["all"] and animal["category"] not in categories:
        reasons.append(
            f"housing {housing['code']} takes {', '.join(categories)}," f" not {animal['category']}"
        )
    max_weight = int(housing["max_weight_grams"])
    if max_weight and int(animal["weight_grams"]) > max_weight:
        reasons.append(
            f"{animal['code']} weighs {animal['weight_grams']}g, over the"
            f" {max_weight}g limit of {housing['code']}"
        )
    return reasons


# --------------------------------------------------------------------- animals


def _animal_view(conn: sqlite3.Connection, animal_id: int) -> dict[str, Any]:
    row = conn.execute(
        "SELECT a.*, h.code AS primary_handler_code FROM stage_animals a"
        " LEFT JOIN animal_handlers h ON h.id = a.primary_handler_id WHERE a.id = ?",
        (animal_id,),
    ).fetchone()
    view = row_dict(row)
    if view is None:
        raise NotFoundError(f"animal #{animal_id} does not exist", code="animal_not_found")
    placement = conn.execute(
        "SELECT p.id, p.from_on, hs.code AS housing_code, hs.status AS housing_status,"
        " v.code AS venue_code FROM animal_placements p"
        " JOIN animal_housing hs ON hs.id = p.housing_id"
        " JOIN venues v ON v.id = hs.venue_id"
        " WHERE p.animal_id = ? AND p.to_on IS NULL",
        (animal_id,),
    ).fetchone()
    view["placement_id"] = int(placement["id"]) if placement else None
    view["housing_code"] = placement["housing_code"] if placement else None
    view["housing_status"] = placement["housing_status"] if placement else None
    view["venue_code"] = placement["venue_code"] if placement else None
    view["housed_from_on"] = placement["from_on"] if placement else None
    vet = conn.execute(
        "SELECT * FROM animal_vet_checks WHERE animal_id = ?"
        " ORDER BY checked_on DESC, id DESC LIMIT 1",
        (animal_id,),
    ).fetchone()
    view["last_vet_outcome"] = vet["outcome"] if vet else None
    view["last_vet_on"] = vet["checked_on"] if vet else None
    view["vet_expires_on"] = vet["expires_on"] if vet else None
    counts = conn.execute(
        "SELECT"
        " (SELECT COUNT(*) FROM animal_incidents WHERE animal_id = ?"
        "   AND status IN ('open', 'under_investigation')) AS open_incidents,"
        " (SELECT COUNT(*) FROM animal_appearances WHERE animal_id = ?"
        "   AND status = 'performed') AS appearances_performed,"
        " (SELECT COALESCE(SUM(fee_due_cents), 0) FROM animal_appearances"
        "   WHERE animal_id = ?) AS fees_due_cents",
        (animal_id, animal_id, animal_id),
    ).fetchone()
    view["open_incidents"] = int(counts["open_incidents"])
    view["appearances_performed"] = int(counts["appearances_performed"])
    view["fees_due_cents"] = int(counts["fees_due_cents"])
    return view


def get_animal(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """Fetch one stage animal by code."""
    row = _by_code(conn, "stage_animals", code, "animal", "animal code")
    return _animal_view(conn, int(row["id"]))


def register_animal(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    name: str,
    species: str,
    category: str,
    breed: str = "",
    sex: str = "unknown",
    born_on: str | None = None,
    weight_grams: int = 0,
    microchip: str = "",
    licence_number: str = "",
    owner_name: str = "",
    agency_name: str = "",
    handler_code: str | None = None,
    max_appearances_per_day: int = 2,
    max_consecutive_days: int = 4,
    min_rest_days: int = 1,
    min_age_months: int = 6,
    max_age_years: int = 0,
    notes: str = "",
) -> dict[str, Any]:
    """Register an animal performer with its welfare limits."""
    animal_code = clean_code(code, "animal code")
    category = _choice(category, CATEGORIES, "category")
    sex = _choice(sex, SEXES, "sex")
    handler = get_handler(conn, handler_code) if handler_code else None
    if handler is not None and handler["scope"] not in ("all", category):
        raise StateError(
            f"handler {handler['code']}'s licence scope is {handler['scope']}," f" not {category}",
            code="handler_not_licensed",
        )
    born = parse_date(born_on, "born_on") if born_on else None
    weight = bounded_int(weight_grams, "weight_grams", minimum=0, maximum=10_000_000)
    per_day = bounded_int(max_appearances_per_day, "max_appearances_per_day", minimum=1, maximum=10)
    consecutive = bounded_int(max_consecutive_days, "max_consecutive_days", minimum=1, maximum=30)
    rest = bounded_int(min_rest_days, "min_rest_days", minimum=0, maximum=30)
    min_age = bounded_int(min_age_months, "min_age_months", minimum=0, maximum=120)
    max_age = bounded_int(max_age_years, "max_age_years", minimum=0, maximum=100)
    if max_age and min_age > max_age * 12:
        raise ValidationError("min_age_months exceeds max_age_years", code="bad_range")
    chip = clean_text(microchip, "microchip", max_length=40, allow_empty=True)
    with mutate(conn):
        _check_unique(conn, "stage_animals", animal_code, "animal")
        if (
            chip
            and conn.execute("SELECT id FROM stage_animals WHERE microchip = ?", (chip,)).fetchone()
        ):
            raise ConflictError(f"microchip {chip} is already registered", code="microchip_taken")
        cursor = conn.execute(
            "INSERT INTO stage_animals (code, name, species, category, breed, sex, born_on,"
            " weight_grams, microchip, licence_number, owner_name, agency_name,"
            " primary_handler_id, max_appearances_per_day, max_consecutive_days,"
            " min_rest_days, min_age_months, max_age_years, notes)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                animal_code,
                clean_text(name, "name", max_length=120),
                clean_text(species, "species", max_length=80),
                category,
                clean_text(breed, "breed", max_length=80, allow_empty=True),
                sex,
                born.isoformat() if born else None,
                weight,
                chip,
                clean_text(licence_number, "licence_number", max_length=60, allow_empty=True),
                clean_text(owner_name, "owner_name", max_length=120, allow_empty=True),
                clean_text(agency_name, "agency_name", max_length=120, allow_empty=True),
                int(handler["id"]) if handler else None,
                per_day,
                consecutive,
                rest,
                min_age,
                max_age,
                clean_text(notes, "notes", max_length=1000, allow_empty=True),
            ),
        )
        animal_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "animals.animal_register",
            "stage_animal",
            animal_id,
            {"code": animal_code, "category": category},
        )
    return _animal_view(conn, animal_id)


def list_animals(
    conn: sqlite3.Connection,
    *,
    status: str | None = None,
    category: str | None = None,
    housing_code: str | None = None,
) -> list[dict[str, Any]]:
    """List stage animals."""
    clauses: list[str] = []
    params: list[Any] = []
    if status is not None:
        clauses.append("status = ?")
        params.append(_choice(status, ANIMAL_STATUSES, "status"))
    if category is not None:
        clauses.append("category = ?")
        params.append(_choice(category, CATEGORIES, "category"))
    if housing_code is not None:
        clauses.append(
            "id IN (SELECT animal_id FROM animal_placements"
            " WHERE housing_id = ? AND to_on IS NULL)"
        )
        params.append(get_housing(conn, housing_code)["id"])
    return _list(conn, "stage_animals", clauses, params, "code", lambda i: _animal_view(conn, i))


def update_weight(
    conn: sqlite3.Connection, actor: str, code: str, *, weight_grams: int, on: str
) -> dict[str, Any]:
    """Record a new weight; housing limits are re-checked at once."""
    animal = get_animal(conn, code)
    if animal["status"] == "deceased":
        raise StateError(f"{animal['code']} is deceased", code="bad_transition")
    weight = bounded_int(weight_grams, "weight_grams", minimum=1, maximum=10_000_000)
    day = parse_date(on, "on")
    if animal["housing_code"]:
        housing = get_housing(conn, str(animal["housing_code"]))
        max_weight = int(housing["max_weight_grams"])
        if max_weight and weight > max_weight:
            raise StateError(
                f"{weight}g is over the {max_weight}g limit of {housing['code']};"
                " move the animal first",
                code="housing_weight_limit",
            )
    with mutate(conn):
        conn.execute(
            "UPDATE stage_animals SET weight_grams = ? WHERE id = ?", (weight, animal["id"])
        )
        audit.record(
            conn,
            actor,
            "animals.animal_weight",
            "stage_animal",
            int(animal["id"]),
            {"code": animal["code"], "weight_grams": weight, "on": day.isoformat()},
        )
    return _animal_view(conn, int(animal["id"]))


# ------------------------------------------------------------------ vet checks


def _vet_view(conn: sqlite3.Connection, check_id: int) -> dict[str, Any]:
    row = conn.execute(
        "SELECT c.*, a.code AS animal_code FROM animal_vet_checks c"
        " JOIN stage_animals a ON a.id = c.animal_id WHERE c.id = ?",
        (check_id,),
    ).fetchone()
    view = row_dict(row)
    if view is None:
        raise NotFoundError(f"vet check #{check_id} does not exist", code="vet_check_not_found")
    return view


def _latest_vet(conn: sqlite3.Connection, animal_id: int, on: date) -> dict[str, Any] | None:
    row = conn.execute(
        "SELECT * FROM animal_vet_checks WHERE animal_id = ? AND checked_on <= ?"
        " ORDER BY checked_on DESC, id DESC LIMIT 1",
        (animal_id, on.isoformat()),
    ).fetchone()
    return row_dict(row)


def _vet_reasons(conn: sqlite3.Connection, animal: dict[str, Any], on: date) -> list[str]:
    check = _latest_vet(conn, int(animal["id"]), on)
    if check is None:
        return [f"{animal['code']} has no veterinary check on or before {on.isoformat()}"]
    if check["outcome"] == "unfit":
        return [f"{animal['code']} was passed unfit on {check['checked_on']}"]
    if check["expires_on"] < on.isoformat():
        return [f"{animal['code']}'s veterinary check expired on {check['expires_on']}"]
    return []


def record_vet_check(
    conn: sqlite3.Connection,
    actor: str,
    animal_code: str,
    *,
    checked_on: str,
    vet_name: str,
    outcome: str = "fit",
    kind: str = "fitness",
    expires_on: str | None = None,
    conditions: str = "",
    cost_cents: int = 0,
    notes: str = "",
) -> dict[str, Any]:
    """Record a veterinary check; unfit suspends, fit may reinstate."""
    animal = get_animal(conn, animal_code)
    if animal["status"] in ("retired", "deceased"):
        raise StateError(f"{animal['code']} is {animal['status']}", code="bad_transition")
    kind = _choice(kind, VET_KINDS, "kind")
    outcome = _choice(outcome, VET_OUTCOMES, "outcome")
    checked = parse_date(checked_on, "checked_on")
    if animal["last_vet_on"] and checked.isoformat() < animal["last_vet_on"]:
        raise ValidationError(
            "a vet check cannot predate the latest recorded check", code="bad_range"
        )
    if outcome == "fit_with_conditions" and not conditions.strip():
        raise ValidationError(
            "fit_with_conditions needs the conditions spelled out", code="conditions_required"
        )
    expires = (
        parse_date(expires_on, "expires_on")
        if expires_on
        else checked + timedelta(days=VET_INTERVAL_DAYS)
    )
    if expires <= checked:
        raise ValidationError("expires_on must follow checked_on", code="bad_range")
    cost = bounded_cents(cost_cents, "cost_cents", maximum=MAX_MONEY_CENTS)
    with mutate(conn):
        cursor = conn.execute(
            "INSERT INTO animal_vet_checks (animal_id, kind, checked_on, expires_on,"
            " vet_name, outcome, conditions, cost_cents, notes)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                animal["id"],
                kind,
                checked.isoformat(),
                expires.isoformat(),
                clean_text(vet_name, "vet_name", max_length=120),
                outcome,
                clean_text(conditions, "conditions", max_length=1000, allow_empty=True),
                cost,
                clean_text(notes, "notes", max_length=1000, allow_empty=True),
            ),
        )
        check_id = int(cursor.lastrowid or 0)
        if outcome == "unfit" and animal["status"] == "active":
            conn.execute(
                "UPDATE stage_animals SET status = 'suspended', status_on = ?,"
                " status_note = ? WHERE id = ?",
                (checked.isoformat(), f"Passed unfit by {vet_name}", animal["id"]),
            )
        elif (
            outcome != "unfit"
            and animal["status"] == "suspended"
            and not int(animal["open_incidents"])
        ):
            conn.execute(
                "UPDATE stage_animals SET status = 'active', status_on = ?,"
                " status_note = '' WHERE id = ?",
                (checked.isoformat(), animal["id"]),
            )
        audit.record(
            conn,
            actor,
            "animals.vet_check",
            "animal_vet_check",
            check_id,
            {"animal": animal["code"], "outcome": outcome, "kind": kind},
        )
    return _vet_view(conn, check_id)


def list_vet_checks(conn: sqlite3.Connection, animal_code: str) -> list[dict[str, Any]]:
    """List an animal's veterinary checks, newest first."""
    animal = get_animal(conn, animal_code)
    return _list(
        conn,
        "animal_vet_checks",
        ["animal_id = ?"],
        [animal["id"]],
        "checked_on DESC, id DESC",
        lambda i: _vet_view(conn, i),
    )


# ------------------------------------------------------------------ placements


def _placement_view(conn: sqlite3.Connection, placement_id: int) -> dict[str, Any]:
    row = conn.execute(
        "SELECT p.*, a.code AS animal_code, h.code AS housing_code,"
        " v.code AS venue_code FROM animal_placements p"
        " JOIN stage_animals a ON a.id = p.animal_id"
        " JOIN animal_housing h ON h.id = p.housing_id"
        " JOIN venues v ON v.id = h.venue_id WHERE p.id = ?",
        (placement_id,),
    ).fetchone()
    view = row_dict(row)
    if view is None:
        raise NotFoundError(f"placement #{placement_id} does not exist", code="placement_not_found")
    return view


def _place(
    conn: sqlite3.Connection,
    animal: dict[str, Any],
    housing: dict[str, Any],
    from_on: date,
    note: str,
) -> int:
    cursor = conn.execute(
        "INSERT INTO animal_placements (animal_id, housing_id, from_on, note)"
        " VALUES (?, ?, ?, ?)",
        (
            animal["id"],
            housing["id"],
            from_on.isoformat(),
            clean_text(note, "note", max_length=500, allow_empty=True),
        ),
    )
    return int(cursor.lastrowid or 0)


def place_animal(
    conn: sqlite3.Connection,
    actor: str,
    animal_code: str,
    housing_code: str,
    *,
    from_on: str,
    note: str = "",
) -> dict[str, Any]:
    """House an animal in a unit with a free place that fits it."""
    animal = get_animal(conn, animal_code)
    if animal["status"] in ("retired", "deceased"):
        raise StateError(f"{animal['code']} is {animal['status']}", code="bad_transition")
    if animal["placement_id"] is not None:
        raise StateError(
            f"{animal['code']} is already housed at {animal['housing_code']};"
            " end that placement or record a transport",
            code="already_housed",
        )
    housing = get_housing(conn, housing_code)
    reasons = _housing_reasons(housing, animal)
    if int(housing["places_left"]) < 1:
        reasons.append(f"housing {housing['code']} is full")
    if reasons:
        raise StateError("; ".join(reasons), code="housing_blocked")
    start = parse_date(from_on, "from_on")
    with mutate(conn):
        placement_id = _place(conn, animal, housing, start, note)
        audit.record(
            conn,
            actor,
            "animals.placement_start",
            "animal_placement",
            placement_id,
            {"animal": animal["code"], "housing": housing["code"]},
        )
    return _placement_view(conn, placement_id)


def end_placement(
    conn: sqlite3.Connection, actor: str, animal_code: str, *, to_on: str, note: str = ""
) -> dict[str, Any]:
    """End an animal's open placement (it leaves the housing)."""
    animal = get_animal(conn, animal_code)
    if animal["placement_id"] is None:
        raise StateError(f"{animal['code']} is not housed anywhere", code="not_housed")
    end = parse_date(to_on, "to_on")
    if end.isoformat() < str(animal["housed_from_on"]):
        raise ValidationError("to_on precedes the placement start", code="bad_range")
    placement_id = int(animal["placement_id"])
    with mutate(conn):
        conn.execute(
            "UPDATE animal_placements SET to_on = ?,"
            " note = CASE WHEN ? <> '' THEN ? ELSE note END WHERE id = ?",
            (
                end.isoformat(),
                clean_text(note, "note", max_length=500, allow_empty=True),
                clean_text(note, "note", max_length=500, allow_empty=True),
                placement_id,
            ),
        )
        audit.record(
            conn,
            actor,
            "animals.placement_end",
            "animal_placement",
            placement_id,
            {"animal": animal["code"], "housing": animal["housing_code"]},
        )
    return _placement_view(conn, placement_id)


def list_placements(
    conn: sqlite3.Connection,
    *,
    animal_code: str | None = None,
    housing_code: str | None = None,
    open_only: bool = False,
) -> list[dict[str, Any]]:
    """List placements."""
    clauses: list[str] = []
    params: list[Any] = []
    if animal_code is not None:
        clauses.append("animal_id = ?")
        params.append(get_animal(conn, animal_code)["id"])
    if housing_code is not None:
        clauses.append("housing_id = ?")
        params.append(get_housing(conn, housing_code)["id"])
    if open_only:
        clauses.append("to_on IS NULL")
    return _list(
        conn,
        "animal_placements",
        clauses,
        params,
        "from_on, id",
        lambda i: _placement_view(conn, i),
    )


def _placement_on(conn: sqlite3.Connection, animal_id: int, on: date) -> dict[str, Any] | None:
    row = conn.execute(
        "SELECT p.*, h.code AS housing_code, h.status AS housing_status,"
        " h.venue_id, v.code AS venue_code FROM animal_placements p"
        " JOIN animal_housing h ON h.id = p.housing_id"
        " JOIN venues v ON v.id = h.venue_id"
        " WHERE p.animal_id = ? AND p.from_on <= ?"
        " AND (p.to_on IS NULL OR p.to_on >= ?)"
        " ORDER BY p.from_on DESC, p.id DESC LIMIT 1",
        (animal_id, on.isoformat(), on.isoformat()),
    ).fetchone()
    return row_dict(row)


# ----------------------------------------------------------------- engagements


def _engagement_view(conn: sqlite3.Connection, engagement_id: int) -> dict[str, Any]:
    row = conn.execute(
        "SELECT e.*, a.code AS animal_code, a.name AS animal_name,"
        " pr.code AS production_code, h.code AS handler_code"
        " FROM animal_engagements e"
        " JOIN stage_animals a ON a.id = e.animal_id"
        " JOIN productions pr ON pr.id = e.production_id"
        " JOIN animal_handlers h ON h.id = e.handler_id WHERE e.id = ?",
        (engagement_id,),
    ).fetchone()
    view = row_dict(row)
    if view is None:
        raise NotFoundError(
            f"engagement #{engagement_id} does not exist", code="engagement_not_found"
        )
    counts = conn.execute(
        "SELECT COUNT(*) AS booked,"
        " COALESCE(SUM(status = 'performed'), 0) AS performed,"
        " COALESCE(SUM(status IN ('scheduled', 'signed_off')), 0) AS upcoming,"
        " COALESCE(SUM(status = 'cancelled'), 0) AS cancelled,"
        " COALESCE(SUM(fee_due_cents), 0) AS fees_due,"
        " COALESCE(SUM(CASE WHEN status IN ('scheduled', 'signed_off')"
        "   THEN fee_cents ELSE 0 END), 0) AS fees_scheduled"
        " FROM animal_appearances WHERE engagement_id = ?",
        (engagement_id,),
    ).fetchone()
    view["appearances_booked"] = int(counts["booked"])
    view["appearances_performed"] = int(counts["performed"])
    view["appearances_upcoming"] = int(counts["upcoming"])
    view["appearances_cancelled"] = int(counts["cancelled"])
    view["fees_due_cents"] = int(counts["fees_due"])
    view["fees_scheduled_cents"] = int(counts["fees_scheduled"])
    return view


def get_engagement(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """Fetch one animal engagement by code."""
    row = _by_code(conn, "animal_engagements", code, "engagement", "engagement code")
    return _engagement_view(conn, int(row["id"]))


def create_engagement(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    animal_code: str,
    production_code: str,
    handler_code: str,
    starts_on: str,
    ends_on: str,
    fee_cents: int = 0,
    rehearsal_fee_cents: int = 0,
    cancel_fee_bp: int = 5000,
    contracted_appearances: int = 0,
    exclusive: bool = False,
    notes: str = "",
) -> dict[str, Any]:
    """Draft an engagement of an animal to a production."""
    engagement_code = clean_code(code, "engagement code")
    animal = get_animal(conn, animal_code)
    if animal["status"] in ("retired", "deceased"):
        raise StateError(f"{animal['code']} is {animal['status']}", code="bad_transition")
    production = productions.get_production(conn, production_code)
    if production["status"] in productions.FROZEN:
        raise StateError(
            f"production {production['code']} is {production['status']}",
            code="production_frozen",
        )
    handler = get_handler(conn, handler_code)
    if handler["scope"] not in ("all", animal["category"]):
        raise StateError(
            f"handler {handler['code']}'s licence scope is {handler['scope']},"
            f" not {animal['category']}",
            code="handler_not_licensed",
        )
    starts = parse_date(starts_on, "starts_on")
    ends = parse_date(ends_on, "ends_on")
    if ends < starts:
        raise ValidationError("ends_on precedes starts_on", code="bad_range")
    fee = bounded_cents(fee_cents, "fee_cents", maximum=MAX_MONEY_CENTS)
    rehearsal_fee = bounded_cents(
        rehearsal_fee_cents, "rehearsal_fee_cents", maximum=MAX_MONEY_CENTS
    )
    cancel_bp = bounded_int(cancel_fee_bp, "cancel_fee_bp", minimum=0, maximum=10_000)
    contracted = bounded_int(
        contracted_appearances, "contracted_appearances", minimum=0, maximum=100_000
    )
    with mutate(conn):
        _check_unique(conn, "animal_engagements", engagement_code, "engagement")
        cursor = conn.execute(
            "INSERT INTO animal_engagements (code, animal_id, production_id, handler_id,"
            " starts_on, ends_on, fee_cents, rehearsal_fee_cents, cancel_fee_bp,"
            " contracted_appearances, exclusive, notes)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                engagement_code,
                animal["id"],
                production["id"],
                handler["id"],
                starts.isoformat(),
                ends.isoformat(),
                fee,
                rehearsal_fee,
                cancel_bp,
                contracted,
                int(exclusive),
                clean_text(notes, "notes", max_length=1000, allow_empty=True),
            ),
        )
        engagement_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "animals.engagement_create",
            "animal_engagement",
            engagement_id,
            {"code": engagement_code, "animal": animal["code"], "production": production["code"]},
        )
    return _engagement_view(conn, engagement_id)


def list_engagements(
    conn: sqlite3.Connection,
    *,
    animal_code: str | None = None,
    production_code: str | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    """List animal engagements."""
    clauses: list[str] = []
    params: list[Any] = []
    if animal_code is not None:
        clauses.append("animal_id = ?")
        params.append(get_animal(conn, animal_code)["id"])
    if production_code is not None:
        clauses.append("production_id = ?")
        params.append(productions.get_production(conn, production_code)["id"])
    if status is not None:
        clauses.append("status = ?")
        params.append(_choice(status, ENGAGEMENT_STATUSES, "status"))
    return _list(
        conn,
        "animal_engagements",
        clauses,
        params,
        "starts_on, code",
        lambda i: _engagement_view(conn, i),
    )


def activate_engagement(
    conn: sqlite3.Connection, actor: str, code: str, *, on: str
) -> dict[str, Any]:
    """Activate a draft engagement once every welfare gate passes."""
    engagement = get_engagement(conn, code)
    if engagement["status"] != "draft":
        raise StateError(
            f"{engagement['code']} is {engagement['status']}, not draft", code="bad_transition"
        )
    day = parse_date(on, "on")
    animal = get_animal(conn, str(engagement["animal_code"]))
    handler = get_handler(conn, str(engagement["handler_code"]))
    starts = parse_date(str(engagement["starts_on"]), "starts_on")
    reasons: list[str] = []
    if animal["status"] != "active":
        reasons.append(f"{animal['code']} is {animal['status']}")
    if int(animal["open_incidents"]):
        reasons.append(f"{animal['code']} has open incidents")
    reasons += _vet_reasons(conn, animal, starts)
    reasons += _handler_reasons(handler, str(animal["category"]), starts)
    production = productions.get_production(conn, str(engagement["production_code"]))
    if production["status"] in productions.FROZEN:
        reasons.append(f"production {production['code']} is {production['status']}")
    # Exclusivity cuts both ways: an exclusive engagement cannot overlap
    # any live one, and a plain one cannot overlap an exclusive live one.
    for other in list_engagements(conn, animal_code=str(animal["code"]), status="active"):
        if (
            other["starts_on"] <= engagement["ends_on"]
            and engagement["starts_on"] <= other["ends_on"]
            and (engagement["exclusive"] or other["exclusive"])
        ):
            reasons.append(
                f"overlaps exclusive engagement {other['code']}"
                f" ({other['starts_on']} to {other['ends_on']})"
            )
    if reasons:
        raise StateError(
            f"{engagement['code']} cannot activate: {'; '.join(reasons)}",
            code="engagement_blocked",
        )
    with mutate(conn):
        conn.execute(
            "UPDATE animal_engagements SET status = 'active', status_on = ? WHERE id = ?",
            (day.isoformat(), engagement["id"]),
        )
        audit.record(
            conn,
            actor,
            "animals.engagement_activate",
            "animal_engagement",
            int(engagement["id"]),
            {"code": engagement["code"]},
        )
    return _engagement_view(conn, int(engagement["id"]))


def _cancel_fee_cents(
    engagement: dict[str, Any], fee_cents: int, starts_at: datetime, cancelled_at: datetime
) -> int:
    """Tiered cancellation fee: free at a week's notice, then half
    the contracted rate inside a week, the full rate inside 48h."""
    notice = starts_at - cancelled_at
    if notice >= timedelta(days=FREE_CANCEL_DAYS):
        return 0
    rate = int(engagement["cancel_fee_bp"])
    if notice >= timedelta(hours=FULL_FEE_NOTICE_HOURS):
        rate //= 2
    return apply_bp(fee_cents, rate)


def complete_engagement(
    conn: sqlite3.Connection, actor: str, code: str, *, on: str
) -> dict[str, Any]:
    """Complete an active engagement with nothing left upcoming."""
    engagement = get_engagement(conn, code)
    if engagement["status"] != "active":
        raise StateError(
            f"{engagement['code']} is {engagement['status']}, not active", code="bad_transition"
        )
    if int(engagement["appearances_upcoming"]):
        raise StateError(
            f"{engagement['code']} still has {engagement['appearances_upcoming']}"
            " upcoming appearance(s)",
            code="appearances_upcoming",
        )
    day = parse_date(on, "on")
    with mutate(conn):
        conn.execute(
            "UPDATE animal_engagements SET status = 'completed', status_on = ? WHERE id = ?",
            (day.isoformat(), engagement["id"]),
        )
        audit.record(
            conn,
            actor,
            "animals.engagement_complete",
            "animal_engagement",
            int(engagement["id"]),
            {"code": engagement["code"]},
        )
    return _engagement_view(conn, int(engagement["id"]))


def cancel_engagement(
    conn: sqlite3.Connection, actor: str, code: str, *, at: str, note: str
) -> dict[str, Any]:
    """Cancel an engagement, cancelling its upcoming appearances at
    the tiered cancellation fee for the notice given."""
    engagement = get_engagement(conn, code)
    if engagement["status"] not in ("draft", "active"):
        raise StateError(f"{engagement['code']} is {engagement['status']}", code="bad_transition")
    moment = parse_datetime(at, "at")
    reason = clean_text(note, "note", max_length=500)
    upcoming = list_appearances(conn, engagement_code=code)
    with mutate(conn):
        fees = 0
        for appearance in upcoming:
            if appearance["status"] not in ("scheduled", "signed_off"):
                continue
            starts = parse_datetime(str(appearance["starts_at"]), "starts_at")
            fee_due = _cancel_fee_cents(engagement, int(appearance["fee_cents"]), starts, moment)
            fees += fee_due
            conn.execute(
                "UPDATE animal_appearances SET status = 'cancelled', fee_due_cents = ?,"
                " decided_at = ?, decision_note = ? WHERE id = ?",
                (fee_due, format_datetime(moment), reason, appearance["id"]),
            )
        conn.execute(
            "UPDATE animal_engagements SET status = 'cancelled', status_on = ?,"
            " status_note = ? WHERE id = ?",
            (moment.date().isoformat(), reason, engagement["id"]),
        )
        audit.record(
            conn,
            actor,
            "animals.engagement_cancel",
            "animal_engagement",
            int(engagement["id"]),
            {"code": engagement["code"], "cancellation_fees_cents": fees},
        )
    return _engagement_view(conn, int(engagement["id"]))


# ----------------------------------------------------------------- appearances


def _appearance_view(conn: sqlite3.Connection, appearance_id: int) -> dict[str, Any]:
    row = conn.execute(
        "SELECT ap.*, e.code AS engagement_code, a.code AS animal_code,"
        " a.name AS animal_name, h.code AS handler_code,"
        " pr.code AS production_code, pf.starts_at, pf.status AS performance_status,"
        " st.code AS stage_code, v.code AS venue_code"
        " FROM animal_appearances ap"
        " JOIN animal_engagements e ON e.id = ap.engagement_id"
        " JOIN stage_animals a ON a.id = ap.animal_id"
        " JOIN animal_handlers h ON h.id = ap.handler_id"
        " JOIN performances pf ON pf.id = ap.performance_id"
        " JOIN productions pr ON pr.id = pf.production_id"
        " JOIN stages st ON st.id = pf.stage_id"
        " JOIN venues v ON v.id = st.venue_id WHERE ap.id = ?",
        (appearance_id,),
    ).fetchone()
    view = row_dict(row)
    if view is None:
        raise NotFoundError(
            f"appearance #{appearance_id} does not exist", code="appearance_not_found"
        )
    performance = boxoffice.get_performance(conn, int(view["performance_id"]))
    view["ends_at"] = performance["ends_at"]
    return view


def get_appearance(conn: sqlite3.Connection, appearance_id: int) -> dict[str, Any]:
    """Fetch one appearance by id."""
    return _appearance_view(conn, appearance_id)


def list_appearances(
    conn: sqlite3.Connection,
    *,
    animal_code: str | None = None,
    engagement_code: str | None = None,
    handler_code: str | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    """List appearances in performance order."""
    clauses: list[str] = []
    params: list[Any] = []
    if animal_code is not None:
        clauses.append("ap.animal_id = ?")
        params.append(get_animal(conn, animal_code)["id"])
    if engagement_code is not None:
        clauses.append("ap.engagement_id = ?")
        params.append(get_engagement(conn, engagement_code)["id"])
    if handler_code is not None:
        clauses.append("ap.handler_id = ?")
        params.append(get_handler(conn, handler_code)["id"])
    if status is not None:
        clauses.append("ap.status = ?")
        params.append(_choice(status, APPEARANCE_STATUSES, "status"))
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        "SELECT ap.id FROM animal_appearances ap"
        " JOIN performances pf ON pf.id = ap.performance_id"
        f" {where} ORDER BY pf.starts_at, ap.id",
        params,
    ).fetchall()
    return [_appearance_view(conn, int(row["id"])) for row in rows]


def _live_appearance_windows(
    conn: sqlite3.Connection, *, animal_id: int | None = None, handler_id: int | None = None
) -> list[tuple[int, datetime, datetime]]:
    """(appearance id, start, end) for every live appearance."""
    clauses = ["ap.status IN ('scheduled', 'signed_off', 'performed')"]
    params: list[Any] = []
    if animal_id is not None:
        clauses.append("ap.animal_id = ?")
        params.append(animal_id)
    if handler_id is not None:
        clauses.append("ap.handler_id = ?")
        params.append(handler_id)
    rows = conn.execute(
        "SELECT ap.id, pf.starts_at, pr.runtime_minutes, pr.intervals"
        " FROM animal_appearances ap"
        " JOIN performances pf ON pf.id = ap.performance_id"
        " JOIN productions pr ON pr.id = pf.production_id"
        f" WHERE {' AND '.join(clauses)}",
        params,
    ).fetchall()
    windows = []
    for row in rows:
        start = parse_datetime(str(row["starts_at"]), "starts_at")
        end = start + timedelta(minutes=boxoffice.performance_minutes(dict(row)))
        windows.append((int(row["id"]), start, end))
    return windows


def _rest_reasons(animal: dict[str, Any], worked: set[date], new_day: date) -> list[str]:
    """Daily cap is counted by the caller; here the run/rest rules.

    A run of working days may not exceed ``max_consecutive_days``,
    and after a full run the animal must rest at least
    ``min_rest_days`` before working again -- so with a four-day cap
    and one rest day, day five is refused and day six is fine, but
    with two rest days day six is refused too.
    """
    reasons: list[str] = []
    days = sorted(worked | {new_day})
    runs: list[tuple[date, date]] = []
    start = previous = days[0]
    for day in days[1:]:
        if day == previous + timedelta(days=1):
            previous = day
        else:
            runs.append((start, previous))
            start = previous = day
    runs.append((start, previous))
    max_run = int(animal["max_consecutive_days"])
    min_rest = int(animal["min_rest_days"])
    for index, (run_start, run_end) in enumerate(runs):
        length = (run_end - run_start).days + 1
        if length > max_run and run_start <= new_day <= run_end:
            reasons.append(
                f"{animal['code']} would work {length} consecutive days" f" (limit {max_run})"
            )
        if index and min_rest:
            prev_start, prev_end = runs[index - 1]
            prev_length = (prev_end - prev_start).days + 1
            rest_days = (run_start - prev_end).days - 1
            if prev_length >= max_run and rest_days < min_rest and run_start <= new_day <= run_end:
                reasons.append(
                    f"{animal['code']} needs {min_rest} rest day(s) after"
                    f" {prev_length} consecutive days; only {rest_days} given"
                )
    return reasons


def appearance_reasons(
    conn: sqlite3.Connection,
    engagement: dict[str, Any],
    performance: dict[str, Any],
    handler: dict[str, Any],
) -> list[str]:
    """Every welfare/booking reason an appearance may not be scheduled."""
    animal = get_animal(conn, str(engagement["animal_code"]))
    starts = parse_datetime(str(performance["starts_at"]), "starts_at")
    ends = parse_datetime(str(performance["ends_at"]), "ends_at")
    day = starts.date()
    reasons: list[str] = []
    if engagement["status"] != "active":
        reasons.append(f"engagement {engagement['code']} is {engagement['status']}, not active")
    if int(performance["production_id"]) != int(engagement["production_id"]):
        reasons.append(
            f"performance #{performance['id']} is {performance['production_code']},"
            f" not {engagement['production_code']}"
        )
    if performance["status"] in ("cancelled", "postponed", "performed"):
        reasons.append(f"performance #{performance['id']} is {performance['status']}")
    if not engagement["starts_on"] <= day.isoformat() <= engagement["ends_on"]:
        reasons.append(
            f"{day.isoformat()} is outside the engagement"
            f" ({engagement['starts_on']} to {engagement['ends_on']})"
        )
    contracted = int(engagement["contracted_appearances"])
    if contracted:
        booked = conn.execute(
            "SELECT COUNT(*) AS n FROM animal_appearances WHERE engagement_id = ?"
            " AND status IN ('scheduled', 'signed_off', 'performed')",
            (engagement["id"],),
        ).fetchone()["n"]
        if int(booked) >= contracted:
            reasons.append(
                f"engagement {engagement['code']} is contracted for"
                f" {contracted} appearance(s) and all are booked"
            )
    if animal["status"] != "active":
        reasons.append(f"{animal['code']} is {animal['status']}")
    if int(animal["open_incidents"]):
        reasons.append(f"{animal['code']} has open incidents")
    reasons += _vet_reasons(conn, animal, day)
    reasons += _handler_reasons(handler, str(animal["category"]), day)
    if animal["born_on"]:
        age = _age_months(parse_date(str(animal["born_on"]), "born_on"), day)
        if age < int(animal["min_age_months"]):
            reasons.append(
                f"{animal['code']} is {age} months old on {day.isoformat()},"
                f" under the {animal['min_age_months']}-month minimum"
            )
        if int(animal["max_age_years"]) and age >= int(animal["max_age_years"]) * 12:
            reasons.append(
                f"{animal['code']} reaches its {animal['max_age_years']}-year" " working-age limit"
            )
    placement = _placement_on(conn, int(animal["id"]), day)
    if placement is None:
        reasons.append(f"{animal['code']} is not housed anywhere on {day.isoformat()}")
    elif int(placement["venue_id"]) != int(
        conn.execute(
            "SELECT venue_id FROM stages WHERE id = ?", (performance["stage_id"],)
        ).fetchone()["venue_id"]
    ):
        reasons.append(
            f"{animal['code']} is housed at {placement['venue_code']},"
            f" not {performance['venue_code']}"
        )
    elif placement["housing_status"] != "active":
        reasons.append(f"housing {placement['housing_code']} is {placement['housing_status']}")
    duplicate = conn.execute(
        "SELECT id FROM animal_appearances WHERE animal_id = ? AND performance_id = ?"
        " AND status IN ('scheduled', 'signed_off', 'performed')",
        (animal["id"], performance["id"]),
    ).fetchone()
    if duplicate:
        reasons.append(f"{animal['code']} already appears in performance #{performance['id']}")
    same_day = 0
    worked: set[date] = set()
    for _appearance_id, other_start, other_end in _live_appearance_windows(
        conn, animal_id=int(animal["id"])
    ):
        worked.add(other_start.date())
        if other_start.date() == day:
            same_day += 1
        if starts < other_end and other_start < ends:
            reasons.append(
                f"overlaps appearance #{_appearance_id} at" f" {format_datetime(other_start)}"
            )
    if same_day >= int(animal["max_appearances_per_day"]):
        reasons.append(
            f"{animal['code']} already has {same_day} appearance(s) on"
            f" {day.isoformat()} (limit {animal['max_appearances_per_day']} a day)"
        )
    reasons += _rest_reasons(animal, worked, day)
    for appearance_id, other_start, other_end in _live_appearance_windows(
        conn, handler_id=int(handler["id"])
    ):
        if starts < other_end and other_start < ends:
            other = _appearance_view(conn, appearance_id)
            if int(other["performance_id"]) != int(performance["id"]):
                reasons.append(
                    f"handler {handler['code']} is already at performance"
                    f" #{other['performance_id']} at that time"
                )
    for transport in conn.execute(
        "SELECT id, depart_at, arrive_at FROM animal_transports"
        " WHERE animal_id = ? AND status IN ('scheduled', 'in_transit')",
        (animal["id"],),
    ).fetchall():
        depart = parse_datetime(str(transport["depart_at"]), "depart_at")
        arrive = parse_datetime(str(transport["arrive_at"]), "arrive_at")
        if starts < arrive and depart < ends:
            reasons.append(f"{animal['code']} is in transport #{transport['id']} then")
    return reasons


def check_appearance(
    conn: sqlite3.Connection,
    engagement_code: str,
    performance_id: int,
    *,
    handler_code: str | None = None,
) -> dict[str, Any]:
    """Answer whether an appearance may be scheduled, with reasons."""
    engagement = get_engagement(conn, engagement_code)
    performance = boxoffice.get_performance(conn, performance_id)
    handler = get_handler(conn, handler_code or str(engagement["handler_code"]))
    reasons = appearance_reasons(conn, engagement, performance, handler)
    return {
        "engagement_code": engagement["code"],
        "animal_code": engagement["animal_code"],
        "performance_id": performance_id,
        "handler_code": handler["code"],
        "starts_at": performance["starts_at"],
        "ok": not reasons,
        "reasons": reasons,
    }


def schedule_appearance(
    conn: sqlite3.Connection,
    actor: str,
    engagement_code: str,
    performance_id: int,
    *,
    handler_code: str | None = None,
    scene_note: str = "",
) -> dict[str, Any]:
    """Schedule an appearance, refusing unless every gate passes."""
    engagement = get_engagement(conn, engagement_code)
    performance = boxoffice.get_performance(conn, performance_id)
    handler = get_handler(conn, handler_code or str(engagement["handler_code"]))
    reasons = appearance_reasons(conn, engagement, performance, handler)
    if reasons:
        raise StateError(
            f"{engagement['animal_code']} cannot appear: {'; '.join(reasons)}",
            code="appearance_blocked",
        )
    with mutate(conn):
        cursor = conn.execute(
            "INSERT INTO animal_appearances (engagement_id, animal_id, performance_id,"
            " handler_id, fee_cents, scene_note) VALUES (?, ?, ?, ?, ?, ?)",
            (
                engagement["id"],
                engagement["animal_id"],
                performance_id,
                handler["id"],
                engagement["fee_cents"],
                clean_text(scene_note, "scene_note", max_length=500, allow_empty=True),
            ),
        )
        appearance_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "animals.appearance_schedule",
            "animal_appearance",
            appearance_id,
            {
                "animal": engagement["animal_code"],
                "performance_id": performance_id,
                "handler": handler["code"],
            },
        )
    return _appearance_view(conn, appearance_id)


def _signoff_view(conn: sqlite3.Connection, signoff_id: int) -> dict[str, Any]:
    row = conn.execute(
        "SELECT s.*, h.code AS handler_code, ap.animal_id FROM animal_signoffs s"
        " JOIN animal_handlers h ON h.id = s.handler_id"
        " JOIN animal_appearances ap ON ap.id = s.appearance_id WHERE s.id = ?",
        (signoff_id,),
    ).fetchone()
    view = row_dict(row)
    if view is None:
        raise NotFoundError(f"sign-off #{signoff_id} does not exist", code="signoff_not_found")
    return view


def sign_off_appearance(
    conn: sqlite3.Connection,
    actor: str,
    appearance_id: int,
    *,
    handler_code: str,
    at: str,
    fed: bool = True,
    watered: bool = True,
    rested: bool = True,
    equipment_ok: bool = True,
    conditions_acknowledged: bool = False,
    note: str = "",
) -> dict[str, Any]:
    """Pre-show welfare sign-off by a licensed handler.

    The checklist is recorded either way: a fail leaves the
    appearance scheduled (and the animal off stage) with the failed
    items on record; a pass moves it to ``signed_off``. The window
    is the twelve hours before curtain, and a fit-with-conditions
    vet check must be explicitly acknowledged.
    """
    appearance = _appearance_view(conn, appearance_id)
    if appearance["status"] != "scheduled":
        raise StateError(
            f"appearance #{appearance_id} is {appearance['status']}, not scheduled",
            code="bad_transition",
        )
    animal = get_animal(conn, str(appearance["animal_code"]))
    handler = get_handler(conn, handler_code)
    moment = parse_datetime(at, "at")
    starts = parse_datetime(str(appearance["starts_at"]), "starts_at")
    if moment > starts:
        raise ValidationError("sign-off is after curtain-up", code="bad_range")
    if starts - moment > timedelta(hours=SIGNOFF_WINDOW_HOURS):
        raise ValidationError(
            f"sign-off is more than {SIGNOFF_WINDOW_HOURS} hours before curtain",
            code="signoff_too_early",
        )
    reasons: list[str] = []
    if animal["status"] != "active":
        reasons.append(f"{animal['code']} is {animal['status']}")
    if int(animal["open_incidents"]):
        reasons.append(f"{animal['code']} has open incidents")
    reasons += _vet_reasons(conn, animal, starts.date())
    reasons += _handler_reasons(handler, str(animal["category"]), starts.date())
    if reasons:
        raise StateError(
            f"appearance #{appearance_id} cannot be signed off: {'; '.join(reasons)}",
            code="signoff_blocked",
        )
    check = _latest_vet(conn, int(animal["id"]), starts.date())
    if (
        check is not None
        and check["outcome"] == "fit_with_conditions"
        and not conditions_acknowledged
    ):
        raise ValidationError(
            f"the vet check carries conditions ({check['conditions']});"
            " acknowledge them to sign off",
            code="conditions_not_acknowledged",
        )
    passed = fed and watered and rested and equipment_ok
    with mutate(conn):
        cursor = conn.execute(
            "INSERT INTO animal_signoffs (appearance_id, handler_id, checked_at, outcome,"
            " fed, watered, rested, equipment_ok, conditions_acknowledged, note)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                appearance_id,
                handler["id"],
                format_datetime(moment),
                "pass" if passed else "fail",
                int(fed),
                int(watered),
                int(rested),
                int(equipment_ok),
                int(conditions_acknowledged),
                clean_text(note, "note", max_length=1000, allow_empty=True),
            ),
        )
        signoff_id = int(cursor.lastrowid or 0)
        if passed:
            conn.execute(
                "UPDATE animal_appearances SET status = 'signed_off', signed_off_at = ?,"
                " signed_off_by_handler_id = ? WHERE id = ?",
                (format_datetime(moment), handler["id"], appearance_id),
            )
        audit.record(
            conn,
            actor,
            "animals.appearance_signoff",
            "animal_appearance",
            appearance_id,
            {
                "animal": animal["code"],
                "handler": handler["code"],
                "outcome": "pass" if passed else "fail",
            },
        )
    view = _signoff_view(conn, signoff_id)
    view["appearance_status"] = "signed_off" if passed else "scheduled"
    return view


def list_signoffs(conn: sqlite3.Connection, appearance_id: int) -> list[dict[str, Any]]:
    """List an appearance's welfare sign-off attempts."""
    _appearance_view(conn, appearance_id)
    return _list(
        conn,
        "animal_signoffs",
        ["appearance_id = ?"],
        [appearance_id],
        "checked_at, id",
        lambda i: _signoff_view(conn, i),
    )


def perform_appearance(
    conn: sqlite3.Connection, actor: str, appearance_id: int, *, at: str, note: str = ""
) -> dict[str, Any]:
    """Mark a signed-off appearance performed; the fee falls due."""
    appearance = _appearance_view(conn, appearance_id)
    if appearance["status"] != "signed_off":
        raise StateError(
            f"appearance #{appearance_id} is {appearance['status']};"
            " only a signed-off animal goes on",
            code="bad_transition",
        )
    moment = parse_datetime(at, "at")
    if format_datetime(moment) < appearance["starts_at"]:
        raise ValidationError("performed_at precedes the performance", code="bad_range")
    with mutate(conn):
        conn.execute(
            "UPDATE animal_appearances SET status = 'performed', performed_at = ?,"
            " fee_due_cents = fee_cents, decided_at = ?, decision_note = ? WHERE id = ?",
            (
                format_datetime(moment),
                format_datetime(moment),
                clean_text(note, "note", max_length=500, allow_empty=True),
                appearance_id,
            ),
        )
        audit.record(
            conn,
            actor,
            "animals.appearance_perform",
            "animal_appearance",
            appearance_id,
            {"animal": appearance["animal_code"], "fee_cents": appearance["fee_cents"]},
        )
    return _appearance_view(conn, appearance_id)


def decide_appearance(
    conn: sqlite3.Connection,
    actor: str,
    appearance_id: int,
    outcome: str,
    *,
    at: str,
    note: str,
) -> dict[str, Any]:
    """Cancel, refuse or no-show an appearance.

    Cancellation earns the tiered cancellation fee for the notice
    given; a refusal (the animal will not go on) and a no-show earn
    nothing -- welfare refusals are never penalised.
    """
    appearance = _appearance_view(conn, appearance_id)
    outcome = _choice(outcome, ("cancelled", "refused", "no_show"), "outcome")
    if appearance["status"] not in ("scheduled", "signed_off"):
        raise StateError(
            f"appearance #{appearance_id} is {appearance['status']}", code="bad_transition"
        )
    moment = parse_datetime(at, "at")
    reason = clean_text(note, "note", max_length=500)
    fee_due = 0
    if outcome == "cancelled":
        engagement = get_engagement(conn, str(appearance["engagement_code"]))
        starts = parse_datetime(str(appearance["starts_at"]), "starts_at")
        fee_due = _cancel_fee_cents(engagement, int(appearance["fee_cents"]), starts, moment)
    with mutate(conn):
        conn.execute(
            "UPDATE animal_appearances SET status = ?, fee_due_cents = ?, decided_at = ?,"
            " decision_note = ? WHERE id = ?",
            (outcome, fee_due, format_datetime(moment), reason, appearance_id),
        )
        audit.record(
            conn,
            actor,
            "animals.appearance_decide",
            "animal_appearance",
            appearance_id,
            {"animal": appearance["animal_code"], "outcome": outcome, "fee_due_cents": fee_due},
        )
    return _appearance_view(conn, appearance_id)


# ------------------------------------------------------------------- incidents


def _incident_view(conn: sqlite3.Connection, incident_id: int) -> dict[str, Any]:
    row = conn.execute(
        "SELECT i.*, a.code AS animal_code FROM animal_incidents i"
        " JOIN stage_animals a ON a.id = i.animal_id WHERE i.id = ?",
        (incident_id,),
    ).fetchone()
    view = row_dict(row)
    if view is None:
        raise NotFoundError(f"incident #{incident_id} does not exist", code="incident_not_found")
    return view


def record_incident(
    conn: sqlite3.Connection,
    actor: str,
    animal_code: str,
    *,
    kind: str,
    occurred_at: str,
    description: str,
    severity: str = "minor",
    appearance_id: int | None = None,
) -> dict[str, Any]:
    """Record an incident; the animal is suspended until cleared."""
    animal = get_animal(conn, animal_code)
    if animal["status"] in ("retired", "deceased"):
        raise StateError(f"{animal['code']} is {animal['status']}", code="bad_transition")
    kind = _choice(kind, INCIDENT_KINDS, "kind")
    severity = _choice(severity, INCIDENT_SEVERITIES, "severity")
    occurred = parse_datetime(occurred_at, "occurred_at")
    if appearance_id is not None:
        appearance = _appearance_view(conn, appearance_id)
        if int(appearance["animal_id"]) != int(animal["id"]):
            raise ValidationError(
                "the appearance is for a different animal", code="animal_mismatch"
            )
    with mutate(conn):
        cursor = conn.execute(
            "INSERT INTO animal_incidents (animal_id, appearance_id, kind, severity,"
            " occurred_at, description, reported_by) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                animal["id"],
                appearance_id,
                kind,
                severity,
                format_datetime(occurred),
                clean_text(description, "description", max_length=2000),
                actor,
            ),
        )
        incident_id = int(cursor.lastrowid or 0)
        if animal["status"] == "active":
            conn.execute(
                "UPDATE stage_animals SET status = 'suspended', status_on = ?,"
                " status_note = ? WHERE id = ?",
                (occurred.date().isoformat(), f"{kind} incident #{incident_id}", animal["id"]),
            )
        audit.record(
            conn,
            actor,
            "animals.incident_record",
            "animal_incident",
            incident_id,
            {"animal": animal["code"], "kind": kind, "severity": severity},
        )
    return _incident_view(conn, incident_id)


def advance_incident(
    conn: sqlite3.Connection,
    actor: str,
    incident_id: int,
    *,
    outcome: str,
    on: str,
    cleared_by: str = "",
    note: str = "",
) -> dict[str, Any]:
    """Investigate or close an incident.

    Closing needs clearance from someone other than the reporter;
    injury and illness additionally need a fit vet check dated on
    or after the incident. Closing the last open incident lifts
    the suspension only when the vet check is still current.
    """
    incident = _incident_view(conn, incident_id)
    outcome = _choice(outcome, ("under_investigation", "closed"), "outcome")
    allowed = {
        "open": ("under_investigation", "closed"),
        "under_investigation": ("closed",),
        "closed": (),
    }
    if outcome not in allowed[str(incident["status"])]:
        raise StateError(
            f"incident #{incident_id} is {incident['status']} and cannot become {outcome}",
            code="bad_transition",
        )
    day = parse_date(on, "on")
    if outcome == "closed":
        if actor == incident["reported_by"]:
            raise StateError("an incident cannot be closed by its reporter", code="same_actor")
        if not cleared_by.strip():
            raise ValidationError(
                "closing an incident needs who cleared the animal", code="clearance_required"
            )
        if cleared_by.strip().casefold() == str(incident["reported_by"]).casefold():
            raise StateError("an incident cannot be cleared by its reporter", code="same_actor")
        if not note.strip():
            raise ValidationError("closing an incident needs a note", code="note_required")
        if incident["kind"] in VET_CLEARANCE_KINDS:
            occurred_day = str(incident["occurred_at"])[:10]
            fit = conn.execute(
                "SELECT id FROM animal_vet_checks WHERE animal_id = ?"
                " AND checked_on >= ? AND outcome <> 'unfit'"
                " ORDER BY checked_on DESC LIMIT 1",
                (incident["animal_id"], occurred_day),
            ).fetchone()
            if fit is None:
                raise StateError(
                    f"a {incident['kind']} incident needs a fit vet check"
                    f" on or after {occurred_day} before it closes",
                    code="vet_clearance_required",
                )
    with mutate(conn):
        conn.execute(
            "UPDATE animal_incidents SET status = ?, decided_on = ?, decided_by = ?,"
            " decision_note = ?, cleared_by = ? WHERE id = ?",
            (
                outcome,
                day.isoformat() if outcome == "closed" else None,
                actor if outcome == "closed" else "",
                clean_text(note, "note", max_length=1000, allow_empty=True),
                clean_text(cleared_by, "cleared_by", max_length=120, allow_empty=True),
                incident_id,
            ),
        )
        if outcome == "closed":
            animal = _animal_view(conn, int(incident["animal_id"]))
            if (
                animal["status"] == "suspended"
                and int(animal["open_incidents"]) <= 1
                and not _vet_reasons(conn, animal, day)
            ):
                conn.execute(
                    "UPDATE stage_animals SET status = 'active', status_on = ?,"
                    " status_note = '' WHERE id = ?",
                    (day.isoformat(), animal["id"]),
                )
        audit.record(
            conn,
            actor,
            "animals.incident_advance",
            "animal_incident",
            incident_id,
            {"animal": incident["animal_code"], "outcome": outcome},
        )
    return _incident_view(conn, incident_id)


def list_incidents(
    conn: sqlite3.Connection,
    *,
    animal_code: str | None = None,
    status: str | None = None,
    kind: str | None = None,
) -> list[dict[str, Any]]:
    """List animal incidents."""
    clauses: list[str] = []
    params: list[Any] = []
    if animal_code is not None:
        clauses.append("animal_id = ?")
        params.append(get_animal(conn, animal_code)["id"])
    if status is not None:
        clauses.append("status = ?")
        params.append(_choice(status, INCIDENT_STATUSES, "status"))
    if kind is not None:
        clauses.append("kind = ?")
        params.append(_choice(kind, INCIDENT_KINDS, "kind"))
    return _list(
        conn,
        "animal_incidents",
        clauses,
        params,
        "occurred_at, id",
        lambda i: _incident_view(conn, i),
    )


# ------------------------------------------------------------ retirement/death


def retire_animal(
    conn: sqlite3.Connection, actor: str, code: str, *, on: str, note: str
) -> dict[str, Any]:
    """Retire an animal: planned, so blocked by future appearances
    and by active engagements; the placement is ended."""
    animal = get_animal(conn, code)
    if animal["status"] in ("retired", "deceased"):
        raise StateError(f"{animal['code']} is already {animal['status']}", code="bad_transition")
    day = parse_date(on, "on")
    upcoming = conn.execute(
        "SELECT COUNT(*) AS n FROM animal_appearances ap"
        " JOIN performances pf ON pf.id = ap.performance_id"
        " WHERE ap.animal_id = ? AND ap.status IN ('scheduled', 'signed_off')"
        " AND substr(pf.starts_at, 1, 10) >= ?",
        (animal["id"], day.isoformat()),
    ).fetchone()["n"]
    if int(upcoming):
        raise StateError(
            f"{animal['code']} still has {upcoming} upcoming appearance(s);"
            " cancel them before retiring",
            code="appearances_upcoming",
        )
    active = conn.execute(
        "SELECT COUNT(*) AS n FROM animal_engagements" " WHERE animal_id = ? AND status = 'active'",
        (animal["id"],),
    ).fetchone()["n"]
    if int(active):
        raise StateError(
            f"{animal['code']} still has {active} active engagement(s)",
            code="engagements_active",
        )
    with mutate(conn):
        conn.execute(
            "UPDATE animal_placements SET to_on = ? WHERE animal_id = ? AND to_on IS NULL",
            (day.isoformat(), animal["id"]),
        )
        conn.execute(
            "UPDATE stage_animals SET status = 'retired', status_on = ?, status_note = ?"
            " WHERE id = ?",
            (day.isoformat(), clean_text(note, "note", max_length=500), animal["id"]),
        )
        audit.record(
            conn,
            actor,
            "animals.animal_retire",
            "stage_animal",
            int(animal["id"]),
            {"code": animal["code"]},
        )
    return _animal_view(conn, int(animal["id"]))


def record_death(
    conn: sqlite3.Connection, actor: str, code: str, *, on: str, cause: str
) -> dict[str, Any]:
    """Record an animal's death: upcoming appearances and transports
    are cancelled with no fee due, the placement ends, and active
    engagements are cancelled. Irreversible."""
    animal = get_animal(conn, code)
    if animal["status"] == "deceased":
        raise StateError(f"{animal['code']} is already deceased", code="bad_transition")
    day = parse_date(on, "on")
    reason = clean_text(cause, "cause", max_length=500)
    with mutate(conn):
        cancelled = conn.execute(
            "UPDATE animal_appearances SET status = 'cancelled', fee_due_cents = 0,"
            " decided_at = ?, decision_note = ?"
            " WHERE animal_id = ? AND status IN ('scheduled', 'signed_off')",
            (f"{day.isoformat()}T00:00", f"Animal deceased: {reason}", animal["id"]),
        ).rowcount
        conn.execute(
            "UPDATE animal_transports SET status = 'cancelled'"
            " WHERE animal_id = ? AND status IN ('scheduled', 'in_transit')",
            (animal["id"],),
        )
        conn.execute(
            "UPDATE animal_engagements SET status = 'cancelled', status_on = ?,"
            " status_note = ? WHERE animal_id = ? AND status IN ('draft', 'active')",
            (day.isoformat(), f"Animal deceased: {reason}", animal["id"]),
        )
        conn.execute(
            "UPDATE animal_placements SET to_on = ? WHERE animal_id = ? AND to_on IS NULL",
            (day.isoformat(), animal["id"]),
        )
        conn.execute(
            "UPDATE stage_animals SET status = 'deceased', status_on = ?, status_note = ?"
            " WHERE id = ?",
            (day.isoformat(), reason, animal["id"]),
        )
        audit.record(
            conn,
            actor,
            "animals.animal_death",
            "stage_animal",
            int(animal["id"]),
            {"code": animal["code"], "appearances_cancelled": cancelled},
        )
    view = _animal_view(conn, int(animal["id"]))
    view["appearances_cancelled"] = cancelled
    return view


# ------------------------------------------------------------------- transport


def _transport_view(conn: sqlite3.Connection, transport_id: int) -> dict[str, Any]:
    row = conn.execute(
        "SELECT t.*, a.code AS animal_code, h.code AS handler_code,"
        " fh.code AS from_housing_code, th.code AS to_housing_code,"
        " v.code AS to_venue_code FROM animal_transports t"
        " JOIN stage_animals a ON a.id = t.animal_id"
        " JOIN animal_handlers h ON h.id = t.handler_id"
        " LEFT JOIN animal_housing fh ON fh.id = t.from_housing_id"
        " LEFT JOIN animal_housing th ON th.id = t.to_housing_id"
        " LEFT JOIN venues v ON v.id = t.to_venue_id WHERE t.id = ?",
        (transport_id,),
    ).fetchone()
    view = row_dict(row)
    if view is None:
        raise NotFoundError(f"transport #{transport_id} does not exist", code="transport_not_found")
    if view["actual_arrive_at"]:
        planned = parse_datetime(str(view["arrive_at"]), "arrive_at")
        actual = parse_datetime(str(view["actual_arrive_at"]), "actual_arrive_at")
        view["late_minutes"] = max(int((actual - planned).total_seconds()) // 60, 0)
    else:
        view["late_minutes"] = 0
    return view


def schedule_transport(
    conn: sqlite3.Connection,
    actor: str,
    animal_code: str,
    *,
    handler_code: str,
    depart_at: str,
    arrive_at: str,
    to_housing_code: str | None = None,
    to_venue_code: str | None = None,
    vehicle: str = "",
    cost_cents: int = 0,
    note: str = "",
) -> dict[str, Any]:
    """Schedule a transport movement between venues/housing.

    The destination housing must fit the animal and have a place;
    the window may not overlap a live appearance or another
    transport, and the handler must be licensed for the animal.
    """
    animal = get_animal(conn, animal_code)
    if animal["status"] in ("retired", "deceased"):
        raise StateError(f"{animal['code']} is {animal['status']}", code="bad_transition")
    handler = get_handler(conn, handler_code)
    depart = parse_datetime(depart_at, "depart_at")
    arrive = parse_datetime(arrive_at, "arrive_at")
    if arrive <= depart:
        raise ValidationError("arrive_at must follow depart_at", code="bad_range")
    _require_handler(handler, str(animal["category"]), depart.date())
    destination = get_housing(conn, to_housing_code) if to_housing_code else None
    venue = venues.get_venue(conn, to_venue_code) if to_venue_code else None
    if destination is None and venue is None:
        raise ValidationError(
            "a transport needs a destination housing or venue", code="destination_required"
        )
    if (
        destination is not None
        and venue is not None
        and int(destination["venue_id"]) != int(venue["id"])
    ):
        raise ValidationError("the destination housing is not at that venue", code="venue_mismatch")
    if destination is not None:
        reasons = _housing_reasons(destination, animal)
        already_there = animal["housing_code"] == destination["code"]
        if int(destination["places_left"]) < 1 and not already_there:
            reasons.append(f"housing {destination['code']} is full")
        if reasons:
            raise StateError("; ".join(reasons), code="housing_blocked")
    for appearance_id, start, end in _live_appearance_windows(conn, animal_id=int(animal["id"])):
        if depart < end and start < arrive:
            raise StateError(
                f"transport overlaps appearance #{appearance_id} at" f" {format_datetime(start)}",
                code="transport_conflict",
            )
    for other in conn.execute(
        "SELECT id, depart_at, arrive_at FROM animal_transports"
        " WHERE animal_id = ? AND status IN ('scheduled', 'in_transit')",
        (animal["id"],),
    ).fetchall():
        other_depart = parse_datetime(str(other["depart_at"]), "depart_at")
        other_arrive = parse_datetime(str(other["arrive_at"]), "arrive_at")
        if depart < other_arrive and other_depart < arrive:
            raise StateError(
                f"transport overlaps transport #{other['id']}", code="transport_conflict"
            )
    cost = bounded_cents(cost_cents, "cost_cents", maximum=MAX_MONEY_CENTS)
    if destination is not None:
        to_venue_id = int(destination["venue_id"])
    elif venue is not None:
        to_venue_id = int(venue["id"])
    else:  # pragma: no cover - destination enforced above
        raise ValidationError("a transport needs a destination", code="destination_required")
    from_housing_id = None
    if animal["housing_code"]:
        from_housing_id = int(get_housing(conn, str(animal["housing_code"]))["id"])
    with mutate(conn):
        cursor = conn.execute(
            "INSERT INTO animal_transports (animal_id, handler_id, from_housing_id,"
            " to_housing_id, to_venue_id, depart_at, arrive_at, vehicle, cost_cents, note)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                animal["id"],
                handler["id"],
                from_housing_id,
                int(destination["id"]) if destination else None,
                to_venue_id,
                format_datetime(depart),
                format_datetime(arrive),
                clean_text(vehicle, "vehicle", max_length=120, allow_empty=True),
                cost,
                clean_text(note, "note", max_length=500, allow_empty=True),
            ),
        )
        transport_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "animals.transport_schedule",
            "animal_transport",
            transport_id,
            {"animal": animal["code"], "handler": handler["code"]},
        )
    return _transport_view(conn, transport_id)


def depart_transport(
    conn: sqlite3.Connection, actor: str, transport_id: int, *, at: str
) -> dict[str, Any]:
    """Mark a scheduled transport departed."""
    transport = _transport_view(conn, transport_id)
    if transport["status"] != "scheduled":
        raise StateError(
            f"transport #{transport_id} is {transport['status']}", code="bad_transition"
        )
    moment = parse_datetime(at, "at")
    with mutate(conn):
        conn.execute(
            "UPDATE animal_transports SET status = 'in_transit', actual_depart_at = ?"
            " WHERE id = ?",
            (format_datetime(moment), transport_id),
        )
        audit.record(
            conn,
            actor,
            "animals.transport_depart",
            "animal_transport",
            transport_id,
            {"animal": transport["animal_code"]},
        )
    return _transport_view(conn, transport_id)


def arrive_transport(
    conn: sqlite3.Connection, actor: str, transport_id: int, *, at: str
) -> dict[str, Any]:
    """Mark a transport arrived, moving the placement with it.

    Arrival re-checks destination capacity (another animal may
    have taken the place meanwhile); the old placement ends the
    day before the new one opens when they differ.
    """
    transport = _transport_view(conn, transport_id)
    if transport["status"] not in ("scheduled", "in_transit"):
        raise StateError(
            f"transport #{transport_id} is {transport['status']}", code="bad_transition"
        )
    moment = parse_datetime(at, "at")
    if transport["actual_depart_at"] and format_datetime(moment) < transport["actual_depart_at"]:
        raise ValidationError("arrival precedes departure", code="bad_range")
    animal = get_animal(conn, str(transport["animal_code"]))
    destination = (
        get_housing(conn, str(transport["to_housing_code"]))
        if transport["to_housing_code"]
        else None
    )
    if destination is not None and animal["housing_code"] != destination["code"]:
        reasons = _housing_reasons(destination, animal)
        if int(destination["places_left"]) < 1:
            reasons.append(f"housing {destination['code']} is full")
        if reasons:
            raise StateError("; ".join(reasons), code="housing_blocked")
    arrival_day = moment.date()
    with mutate(conn):
        conn.execute(
            "UPDATE animal_transports SET status = 'arrived',"
            " actual_depart_at = COALESCE(actual_depart_at, depart_at),"
            " actual_arrive_at = ? WHERE id = ?",
            (format_datetime(moment), transport_id),
        )
        if destination is None:
            conn.execute(
                "UPDATE animal_placements SET to_on = ?" " WHERE animal_id = ? AND to_on IS NULL",
                (arrival_day.isoformat(), animal["id"]),
            )
        elif animal["housing_code"] != destination["code"]:
            conn.execute(
                "UPDATE animal_placements SET to_on = ?" " WHERE animal_id = ? AND to_on IS NULL",
                ((arrival_day - timedelta(days=1)).isoformat(), animal["id"]),
            )
            _place(conn, animal, destination, arrival_day, f"Transport #{transport_id}")
        audit.record(
            conn,
            actor,
            "animals.transport_arrive",
            "animal_transport",
            transport_id,
            {"animal": animal["code"], "to_housing": destination["code"] if destination else None},
        )
    return _transport_view(conn, transport_id)


def cancel_transport(
    conn: sqlite3.Connection, actor: str, transport_id: int, *, note: str = ""
) -> dict[str, Any]:
    """Cancel a scheduled transport."""
    transport = _transport_view(conn, transport_id)
    if transport["status"] != "scheduled":
        raise StateError(
            f"transport #{transport_id} is {transport['status']}", code="bad_transition"
        )
    with mutate(conn):
        conn.execute(
            "UPDATE animal_transports SET status = 'cancelled',"
            " note = CASE WHEN ? <> '' THEN ? ELSE note END WHERE id = ?",
            (
                clean_text(note, "note", max_length=500, allow_empty=True),
                clean_text(note, "note", max_length=500, allow_empty=True),
                transport_id,
            ),
        )
        audit.record(
            conn,
            actor,
            "animals.transport_cancel",
            "animal_transport",
            transport_id,
            {"animal": transport["animal_code"]},
        )
    return _transport_view(conn, transport_id)


def list_transports(
    conn: sqlite3.Connection,
    *,
    animal_code: str | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    """List transport movements."""
    clauses: list[str] = []
    params: list[Any] = []
    if animal_code is not None:
        clauses.append("animal_id = ?")
        params.append(get_animal(conn, animal_code)["id"])
    if status is not None:
        clauses.append("status = ?")
        params.append(_choice(status, TRANSPORT_STATUSES, "status"))
    return _list(
        conn,
        "animal_transports",
        clauses,
        params,
        "depart_at, id",
        lambda i: _transport_view(conn, i),
    )


# --------------------------------------------------------------------- reports


def welfare_horizon(
    conn: sqlite3.Connection, *, on: str, within_days: int = 90
) -> list[dict[str, Any]]:
    """Handler licences, vet checks and housing inspections expiring."""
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

    for handler in list_handlers(conn, status="active"):
        if handler["expires_on"] <= horizon.isoformat():
            add("handler_licence", str(handler["code"]), str(handler["expires_on"]))
    for animal in list_animals(conn):
        if animal["status"] in ("retired", "deceased"):
            continue
        if animal["vet_expires_on"] is None:
            add("vet_check_missing", str(animal["code"]), day.isoformat())
        elif animal["vet_expires_on"] <= horizon.isoformat():
            add("vet_check", str(animal["code"]), str(animal["vet_expires_on"]))
    for housing in list_housing(conn):
        if housing["status"] == "closed":
            continue
        if housing["inspection_due_on"] and housing["inspection_due_on"] <= horizon.isoformat():
            add("housing_inspection", str(housing["code"]), str(housing["inspection_due_on"]))
    entries.sort(key=lambda e: (str(e["expires_on"]), str(e["kind"]), str(e["label"])))
    return entries


def load_report(conn: sqlite3.Connection, *, from_on: str, to_on: str) -> list[dict[str, Any]]:
    """Appearance load per animal over a date range.

    Counts live and performed appearances, the distinct working
    days, the longest consecutive run inside the range, and fees
    earned (performed) versus still scheduled.
    """
    start = parse_date(from_on, "from_on")
    end = parse_date(to_on, "to_on")
    if end < start:
        raise ValidationError("to_on precedes from_on", code="bad_range")
    rows: list[dict[str, Any]] = []
    for animal in list_animals(conn):
        appearances = [
            item
            for item in list_appearances(conn, animal_code=str(animal["code"]))
            if start.isoformat() <= str(item["starts_at"])[:10] <= end.isoformat()
        ]
        live = [a for a in appearances if a["status"] in LIVE_APPEARANCES]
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
    totals: dict[str, dict[str, Any]] = {}
    for engagement in list_engagements(conn):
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
    day = parse_date(on, "on")
    result = []
    for incident in list_incidents(conn):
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
                "needs_vet_clearance": incident["kind"] in VET_CLEARANCE_KINDS,
            }
        )
    result.sort(key=lambda r: -int(r["days_open"]))
    return result


def occupancy_report(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    """Housing occupancy per unit, with its current animals."""
    result = []
    for housing in list_housing(conn):
        occupants = [
            str(p["animal_code"])
            for p in list_placements(conn, housing_code=str(housing["code"]), open_only=True)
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
    animal = get_animal(conn, code)
    return {
        "animal": animal,
        "vet_checks": list_vet_checks(conn, code),
        "placements": list_placements(conn, animal_code=code),
        "engagements": list_engagements(conn, animal_code=code),
        "appearances": list_appearances(conn, animal_code=code),
        "incidents": list_incidents(conn, animal_code=code),
        "transports": list_transports(conn, animal_code=code),
    }
