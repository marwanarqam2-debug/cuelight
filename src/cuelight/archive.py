"""Production archive and heritage: holdings, loans, conservation.

The archive is what remains when the set is struck: prompt books,
designs, costumes of record, recordings, posters, programmes,
photographs and correspondence, kept as evidence of the work rather
than as working stock (that is ``stock``/``scenic``/``dressing``) or
as a streamable capture (that is ``capture``).  Every item is
**accessioned** with a number unique and sequential within its
acquisition year (``2026.001``, ``2026.002``, ...), carries its
provenance and donor, a condition grade, an access level and an
appraisal/insurance value in integer cents, and lives in a
**storage location** whose capacity counts every item still held
for it -- an item out on loan keeps its shelf, so a return can
never overflow the store.

An item is ``held``, ``on_loan``, ``in_conservation``,
``deaccession_pending`` or ``deaccessioned``, and only ``held``
items can start anything new.  **Conservation** treatments walk
``proposed -> approved -> in_progress -> completed`` (cancellable
before work starts); starting one moves the item into conservation
and completing it records the actual cost and the condition after.
**Loans** out to exhibitions and institutions walk ``requested ->
approved -> out -> returned``: a fragile item never travels, loans
for one item may not overlap, and approval of a loan whose value
exceeds the insurance threshold requires an insurance reference
covering at least the item's insured value.  Return records the
condition in; coming back worse than it left requires damage notes.
**Digitisation** jobs walk ``queued -> in_progress -> completed``
(``failed``/``cancelled`` aside), one live job per item, and
completion requires the file URI, its byte size and a SHA-256
checksum.  **Access requests** are researcher visits: closed items
are never approved, restricted items only supervised, and the
reading room seats a bounded number of approved visits a day.
**Deaccession** is deliberately hard: it can only be proposed for
a held item with nothing live against it -- never while on loan --
must be approved by someone other than the proposer, and only then
completed by transfer, sale (with proceeds), destruction, return
to donor or disposal.

Reports answer the archivist's questions: holdings by kind and by
production with the insured total, which valuable items are
uninsured or underinsured, which loans are overdue, the
conservation backlog and its estimated cost, and digitisation
coverage by kind.
"""

from __future__ import annotations

import re
import sqlite3
from datetime import date
from typing import Any

from cuelight import audit, records
from cuelight.db import mutate, row_dict, rows_list
from cuelight.errors import ConflictError, NotFoundError, StateError, ValidationError
from cuelight.validation import (
    bounded_cents,
    bounded_int,
    clean_code,
    clean_email,
    clean_text,
    parse_date,
)
from cuelight.validation import (
    choice as _choice,
)

LOCATION_KINDS = ("store", "strongroom", "offsite", "display", "reading_room")
LOCATION_STATUSES = ("active", "closed")
ITEM_KINDS = (
    "prompt_book",
    "design",
    "costume_of_record",
    "recording",
    "poster",
    "programme",
    "photograph",
    "correspondence",
    "model",
    "prop_of_record",
    "manuscript",
    "other",
)
SOURCE_KINDS = (
    "donation",
    "purchase",
    "transfer",
    "bequest",
    "company_creation",
    "unknown",
)
CONDITION_GRADES = ("excellent", "good", "fair", "poor", "fragile")
_CONDITION_RANK = {
    grade: len(CONDITION_GRADES) - index for index, grade in enumerate(CONDITION_GRADES)
}
ITEM_STATUSES = ("held", "on_loan", "in_conservation", "deaccession_pending", "deaccessioned")
ACCESS_LEVELS = ("open", "restricted", "closed")
TREATMENT_KINDS = (
    "cleaning",
    "repair",
    "remounting",
    "stabilisation",
    "restoration",
    "framing",
    "pest_treatment",
    "other",
)
TREATMENT_STATUSES = ("proposed", "approved", "in_progress", "completed", "cancelled")
LOAN_PURPOSES = ("exhibition", "research", "display", "touring", "other")
LOAN_STATUSES = ("requested", "approved", "out", "returned", "rejected", "cancelled")
DIGITISATION_FORMATS = ("pdf", "tiff", "jpeg", "wav", "mp4", "other")
DIGITISATION_STATUSES = ("queued", "in_progress", "completed", "failed", "cancelled")
ACCESS_STATUSES = ("requested", "approved", "denied", "completed", "cancelled", "no_show")
DEACCESSION_REASONS = (
    "duplicate",
    "out_of_scope",
    "deteriorated",
    "lost",
    "stolen",
    "transfer",
    "other",
)
DEACCESSION_METHODS = ("transfer", "sale", "destruction", "return_to_donor", "disposal")
DEACCESSION_STATUSES = ("proposed", "approved", "rejected", "completed")
#: Loans of items valued above this need named insurance cover.
INSURANCE_THRESHOLD_CENTS = 500_000
#: Approved researcher visits the reading room seats in one day.
READING_ROOM_SEATS = 8
#: Longest single loan, planned out to due back.
MAX_LOAN_DAYS = 366
_MAX_CENTS = 10_000_000_000
_CHECKSUM_RE = re.compile(r"^[0-9a-f]{64}$")


_LIVE_CHECK_TABLES = frozenset(
    {"archive_access_requests", "archive_conservation", "archive_digitisation", "archive_loans"}
)
_LIVE_CHECK_CONDITIONS = frozenset(
    {
        "status = 'approved'",
        "status IN ('proposed', 'approved', 'in_progress')",
        "status IN ('queued', 'in_progress')",
        "status IN ('requested', 'approved', 'out')",
    }
)

# Explicit allowlists for the SQL identifiers this
# module interpolates (see cuelight.records).
_LOOKUP_TABLES = frozenset({"archive_locations", "productions", "seasons", "venues"})


_records = records.RecordSet(
    code_tables=_LOOKUP_TABLES,
)
_lookup_id = _records.lookup_id


def _optional_id(conn: sqlite3.Connection, table: str, code: str | None, label: str) -> int | None:
    if code is None:
        return None
    return _lookup_id(conn, table, code, label)


def _date_not_before(value: str, field: str, floor: str, floor_label: str) -> date:
    parsed = parse_date(value, field)
    if parsed.isoformat() < floor:
        raise ValidationError(f"{field} cannot precede {floor_label}", code="bad_range")
    return parsed


# ---------------------------------------------------------------- locations


def _location_view(conn: sqlite3.Connection, location_id: int) -> dict[str, Any]:
    row = conn.execute(
        """
        SELECT al.*, v.code AS venue_code,
               (SELECT COUNT(*) FROM archive_items i
                 WHERE i.location_id = al.id AND i.status != 'deaccessioned')
                   AS occupancy
          FROM archive_locations al
          LEFT JOIN venues v ON v.id = al.venue_id
         WHERE al.id = ?
        """,
        (location_id,),
    ).fetchone()
    view = row_dict(row)
    if view is None:
        raise NotFoundError(
            f"archive location #{location_id} does not exist", code="location_not_found"
        )
    view["climate_controlled"] = bool(view["climate_controlled"])
    view["free_spaces"] = int(view["capacity_items"]) - int(view["occupancy"])
    return view


def get_location(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """Fetch one storage location by code."""
    return _location_view(conn, _lookup_id(conn, "archive_locations", code, "location"))


def add_location(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    name: str,
    kind: str = "store",
    capacity_items: int,
    venue_code: str | None = None,
    climate_controlled: bool = False,
    notes: str = "",
) -> dict[str, Any]:
    """Register a storage location with a hard item capacity."""
    location_code = clean_code(code, "location code")
    kind = _choice(kind, LOCATION_KINDS, "kind")
    capacity = bounded_int(capacity_items, "capacity_items", minimum=1, maximum=100_000)
    with mutate(conn):
        venue_id = _optional_id(conn, "venues", venue_code, "venue")
        if conn.execute(
            "SELECT id FROM archive_locations WHERE code = ?", (location_code,)
        ).fetchone():
            raise ConflictError(
                f"archive location {location_code} already exists", code="location_exists"
            )
        cursor = conn.execute(
            "INSERT INTO archive_locations (code, name, venue_id, kind,"
            " capacity_items, climate_controlled, notes)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                location_code,
                clean_text(name, "name"),
                venue_id,
                kind,
                capacity,
                int(climate_controlled),
                clean_text(notes, "notes", max_length=500, allow_empty=True),
            ),
        )
        location_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "archive.location_add",
            "archive_location",
            location_id,
            {"code": location_code, "kind": kind, "capacity_items": capacity},
        )
    return _location_view(conn, location_id)


def list_locations(
    conn: sqlite3.Connection, *, kind: str | None = None, status: str | None = None
) -> list[dict[str, Any]]:
    """List storage locations with occupancy, by code."""
    clauses: list[str] = []
    params: list[Any] = []
    if kind is not None:
        clauses.append("kind = ?")
        params.append(_choice(kind, LOCATION_KINDS, "kind"))
    if status is not None:
        clauses.append("status = ?")
        params.append(_choice(status, LOCATION_STATUSES, "status"))
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"SELECT id FROM archive_locations {where} ORDER BY code", params
    ).fetchall()
    return [_location_view(conn, int(row["id"])) for row in rows]


def set_location_status(
    conn: sqlite3.Connection, actor: str, code: str, status: str
) -> dict[str, Any]:
    """Close/reopen a location; a location holding items stays open."""
    status = _choice(status, LOCATION_STATUSES, "status")
    with mutate(conn):
        location = get_location(conn, code)
        if status == "closed" and int(location["occupancy"]) > 0:
            raise StateError(
                f"{location['code']} still holds {location['occupancy']} item(s)",
                code="location_occupied",
            )
        conn.execute(
            "UPDATE archive_locations SET status = ? WHERE id = ?",
            (status, location["id"]),
        )
        audit.record(
            conn,
            actor,
            "archive.location_status",
            "archive_location",
            int(location["id"]),
            {"status": status},
        )
    return _location_view(conn, int(location["id"]))


def _check_capacity(conn: sqlite3.Connection, location_id: int) -> dict[str, Any]:
    """Refuse a placement into a closed or full location."""
    location = _location_view(conn, location_id)
    if location["status"] != "active":
        raise StateError(f"{location['code']} is closed", code="location_closed")
    if int(location["free_spaces"]) <= 0:
        raise ConflictError(
            f"{location['code']} is full"
            f" ({location['occupancy']}/{location['capacity_items']} items)",
            code="location_full",
        )
    return location


# -------------------------------------------------------------------- items


def _item_view(conn: sqlite3.Connection, item_id: int) -> dict[str, Any]:
    row = conn.execute(
        """
        SELECT ai.*, pr.code AS production_code, pr.title AS production_title,
               se.code AS season_code, v.code AS venue_code,
               al.code AS location_code,
               EXISTS (SELECT 1 FROM archive_digitisation d
                        WHERE d.item_id = ai.id AND d.status = 'completed')
                   AS digitised,
               (SELECT COUNT(*) FROM archive_loans l
                 WHERE l.item_id = ai.id AND l.status = 'out') AS loans_out,
               (SELECT COUNT(*) FROM archive_conservation c
                 WHERE c.item_id = ai.id
                   AND c.status IN ('proposed', 'approved', 'in_progress'))
                   AS open_treatments
          FROM archive_items ai
          LEFT JOIN productions pr ON pr.id = ai.production_id
          LEFT JOIN seasons se ON se.id = ai.season_id
          LEFT JOIN venues v ON v.id = ai.venue_id
          LEFT JOIN archive_locations al ON al.id = ai.location_id
         WHERE ai.id = ?
        """,
        (item_id,),
    ).fetchone()
    view = row_dict(row)
    if view is None:
        raise NotFoundError(f"archive item #{item_id} does not exist", code="item_not_found")
    view["digitised"] = bool(view["digitised"])
    view["insured"] = int(view["insurance_cents"]) > 0
    view["underinsured"] = int(view["insurance_cents"]) < int(view["appraisal_cents"])
    return view


def get_item(conn: sqlite3.Connection, accession_number: str) -> dict[str, Any]:
    """Fetch one item by accession number (e.g. ``2026.001``)."""
    row = conn.execute(
        "SELECT id FROM archive_items WHERE accession_number = ?",
        (accession_number.strip(),),
    ).fetchone()
    if row is None:
        raise NotFoundError(
            f"archive item {accession_number} does not exist", code="item_not_found"
        )
    return _item_view(conn, int(row["id"]))


def add_item(
    conn: sqlite3.Connection,
    actor: str,
    *,
    title: str,
    kind: str,
    location_code: str,
    acquired_on: str,
    source_kind: str = "company_creation",
    provenance: str = "",
    donor_name: str = "",
    condition_grade: str = "good",
    access_level: str = "open",
    production_code: str | None = None,
    season_code: str | None = None,
    venue_code: str | None = None,
    appraisal_cents: int = 0,
    insurance_cents: int | None = None,
    appraiser: str = "",
    description: str = "",
) -> dict[str, Any]:
    """Accession an item, numbering it sequentially within its year.

    The location must be active with a free space.  Insurance
    defaults to the appraisal; appraising without naming an
    appraiser, or a donation/bequest without a donor, is refused so
    provenance is never a blank where it matters.
    """
    kind = _choice(kind, ITEM_KINDS, "kind")
    source_kind = _choice(source_kind, SOURCE_KINDS, "source_kind")
    condition_grade = _choice(condition_grade, CONDITION_GRADES, "condition_grade")
    access_level = _choice(access_level, ACCESS_LEVELS, "access_level")
    acquired = parse_date(acquired_on, "acquired_on")
    appraisal = bounded_cents(appraisal_cents, "appraisal_cents", maximum=_MAX_CENTS)
    insurance = (
        appraisal
        if insurance_cents is None
        else bounded_cents(insurance_cents, "insurance_cents", maximum=_MAX_CENTS)
    )
    donor = clean_text(donor_name, "donor_name", allow_empty=True)
    if source_kind in ("donation", "bequest") and not donor:
        raise ValidationError(f"a {source_kind} must name its donor", code="donor_required")
    appraiser_name = clean_text(appraiser, "appraiser", allow_empty=True)
    if appraisal > 0 and not appraiser_name:
        raise ValidationError("an appraisal must name its appraiser", code="appraiser_required")
    with mutate(conn):
        location_id = _lookup_id(conn, "archive_locations", location_code, "location")
        production_id = _optional_id(conn, "productions", production_code, "production")
        season_id = _optional_id(conn, "seasons", season_code, "season")
        venue_id = _optional_id(conn, "venues", venue_code, "venue")
        _check_capacity(conn, location_id)
        row = conn.execute(
            "SELECT COALESCE(MAX(accession_seq), 0) AS top FROM archive_items"
            " WHERE accession_year = ?",
            (acquired.year,),
        ).fetchone()
        seq = int(row["top"]) + 1
        accession = f"{acquired.year}.{seq:03d}"
        cursor = conn.execute(
            "INSERT INTO archive_items (accession_number, accession_year,"
            " accession_seq, title, kind, production_id, season_id, venue_id,"
            " location_id, source_kind, provenance, donor_name, acquired_on,"
            " condition_grade, access_level, appraisal_cents,"
            " insurance_cents, appraised_on, appraiser, description)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                accession,
                acquired.year,
                seq,
                clean_text(title, "title", max_length=300),
                kind,
                production_id,
                season_id,
                venue_id,
                location_id,
                source_kind,
                clean_text(provenance, "provenance", max_length=1000, allow_empty=True),
                donor,
                acquired.isoformat(),
                condition_grade,
                access_level,
                appraisal,
                insurance,
                acquired.isoformat() if appraisal > 0 else None,
                appraiser_name,
                clean_text(description, "description", max_length=1000, allow_empty=True),
            ),
        )
        item_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "archive.item_add",
            "archive_item",
            item_id,
            {"accession_number": accession, "kind": kind, "source_kind": source_kind},
        )
    return _item_view(conn, item_id)


def list_items(
    conn: sqlite3.Connection,
    *,
    kind: str | None = None,
    status: str | None = None,
    condition_grade: str | None = None,
    access_level: str | None = None,
    production_code: str | None = None,
    location_code: str | None = None,
    digitised: bool | None = None,
) -> list[dict[str, Any]]:
    """List items in accession order, optionally filtered."""
    clauses: list[str] = []
    params: list[Any] = []
    if kind is not None:
        clauses.append("ai.kind = ?")
        params.append(_choice(kind, ITEM_KINDS, "kind"))
    if status is not None:
        clauses.append("ai.status = ?")
        params.append(_choice(status, ITEM_STATUSES, "status"))
    if condition_grade is not None:
        clauses.append("ai.condition_grade = ?")
        params.append(_choice(condition_grade, CONDITION_GRADES, "condition_grade"))
    if access_level is not None:
        clauses.append("ai.access_level = ?")
        params.append(_choice(access_level, ACCESS_LEVELS, "access_level"))
    if production_code is not None:
        clauses.append("ai.production_id = ?")
        params.append(_lookup_id(conn, "productions", production_code, "production"))
    if location_code is not None:
        clauses.append("ai.location_id = ?")
        params.append(_lookup_id(conn, "archive_locations", location_code, "location"))
    if digitised is not None:
        clauses.append(
            "EXISTS (SELECT 1 FROM archive_digitisation d"
            " WHERE d.item_id = ai.id AND d.status = 'completed')"
            if digitised
            else "NOT EXISTS (SELECT 1 FROM archive_digitisation d"
            " WHERE d.item_id = ai.id AND d.status = 'completed')"
        )
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"SELECT ai.id FROM archive_items ai {where}"
        " ORDER BY ai.accession_year, ai.accession_seq",
        params,
    ).fetchall()
    return [_item_view(conn, int(row["id"])) for row in rows]


def _require_held(item: dict[str, Any], action: str) -> None:
    if item["status"] != "held":
        raise StateError(
            f"{item['accession_number']} is {item['status']}; it cannot {action}",
            code="item_not_held",
        )


def move_item(
    conn: sqlite3.Connection, actor: str, accession_number: str, *, location_code: str
) -> dict[str, Any]:
    """Move a held item to another location, capacity-checked."""
    with mutate(conn):
        item = get_item(conn, accession_number)
        _require_held(item, "be moved")
        location_id = _lookup_id(conn, "archive_locations", location_code, "location")
        if location_id == item["location_id"]:
            raise ConflictError(
                f"{item['accession_number']} is already in {item['location_code']}",
                code="already_there",
            )
        _check_capacity(conn, location_id)
        conn.execute(
            "UPDATE archive_items SET location_id = ? WHERE id = ?",
            (location_id, item["id"]),
        )
        audit.record(
            conn,
            actor,
            "archive.item_move",
            "archive_item",
            int(item["id"]),
            {"from": item["location_code"], "to": location_code.strip().upper()},
        )
    return _item_view(conn, int(item["id"]))


def record_condition_check(
    conn: sqlite3.Connection,
    actor: str,
    accession_number: str,
    *,
    checked_on: str,
    condition_grade: str,
    checker: str,
    notes: str = "",
) -> dict[str, Any]:
    """Record a condition check and update the item's grade.

    Checks are refused while an item is out on loan or deaccessioned:
    the loan return and the deaccession record are those moments.
    """
    with mutate(conn):
        item = get_item(conn, accession_number)
        if item["status"] in ("on_loan", "deaccessioned"):
            raise StateError(
                f"{item['accession_number']} is {item['status']};"
                " condition is recorded on return or not at all",
                code="item_not_held",
            )
        grade = _choice(condition_grade, CONDITION_GRADES, "condition_grade")
        checked = _date_not_before(
            checked_on, "checked_on", str(item["acquired_on"]), "acquisition"
        )
        cursor = conn.execute(
            "INSERT INTO archive_condition_checks"
            " (item_id, checked_on, condition_grade, checker, notes)"
            " VALUES (?, ?, ?, ?, ?)",
            (
                item["id"],
                checked.isoformat(),
                grade,
                clean_text(checker, "checker"),
                clean_text(notes, "notes", max_length=500, allow_empty=True),
            ),
        )
        check_id = int(cursor.lastrowid or 0)
        conn.execute(
            "UPDATE archive_items SET condition_grade = ? WHERE id = ?",
            (grade, item["id"]),
        )
        audit.record(
            conn,
            actor,
            "archive.condition_check",
            "archive_item",
            int(item["id"]),
            {"from": item["condition_grade"], "to": grade},
        )
    row = conn.execute(
        "SELECT cc.*, ai.accession_number FROM archive_condition_checks cc"
        " JOIN archive_items ai ON ai.id = cc.item_id WHERE cc.id = ?",
        (check_id,),
    ).fetchone()
    return row_dict(row) or {}


def appraise_item(
    conn: sqlite3.Connection,
    actor: str,
    accession_number: str,
    *,
    appraised_on: str,
    appraiser: str,
    value_cents: int,
    insurance_cents: int | None = None,
    method: str = "",
    notes: str = "",
) -> dict[str, Any]:
    """Record a fresh appraisal; it becomes the item's current value.

    Insurance defaults to the appraised value but may deliberately
    sit below it -- the insurance report then flags the item as
    underinsured rather than the gap being hidden.
    """
    with mutate(conn):
        item = get_item(conn, accession_number)
        if item["status"] == "deaccessioned":
            raise StateError(
                f"{item['accession_number']} is deaccessioned", code="item_deaccessioned"
            )
        appraised = _date_not_before(
            appraised_on, "appraised_on", str(item["acquired_on"]), "acquisition"
        )
        value = bounded_cents(value_cents, "value_cents", maximum=_MAX_CENTS)
        insurance = (
            value
            if insurance_cents is None
            else bounded_cents(insurance_cents, "insurance_cents", maximum=_MAX_CENTS)
        )
        appraiser_name = clean_text(appraiser, "appraiser")
        cursor = conn.execute(
            "INSERT INTO archive_appraisals (item_id, appraised_on, appraiser,"
            " value_cents, insurance_cents, method, notes)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                item["id"],
                appraised.isoformat(),
                appraiser_name,
                value,
                insurance,
                clean_text(method, "method", max_length=120, allow_empty=True),
                clean_text(notes, "notes", max_length=500, allow_empty=True),
            ),
        )
        appraisal_id = int(cursor.lastrowid or 0)
        conn.execute(
            "UPDATE archive_items SET appraisal_cents = ?, insurance_cents = ?,"
            " appraised_on = ?, appraiser = ? WHERE id = ?",
            (value, insurance, appraised.isoformat(), appraiser_name, item["id"]),
        )
        audit.record(
            conn,
            actor,
            "archive.item_appraise",
            "archive_item",
            int(item["id"]),
            {"value_cents": value, "insurance_cents": insurance},
        )
    row = conn.execute(
        "SELECT ap.*, ai.accession_number FROM archive_appraisals ap"
        " JOIN archive_items ai ON ai.id = ap.item_id WHERE ap.id = ?",
        (appraisal_id,),
    ).fetchone()
    return row_dict(row) or {}


def list_appraisals(conn: sqlite3.Connection, accession_number: str) -> list[dict[str, Any]]:
    """Appraisal history for one item, oldest first."""
    item = get_item(conn, accession_number)
    rows = conn.execute(
        "SELECT ap.*, ai.accession_number FROM archive_appraisals ap"
        " JOIN archive_items ai ON ai.id = ap.item_id"
        " WHERE ap.item_id = ? ORDER BY ap.appraised_on, ap.id",
        (item["id"],),
    ).fetchall()
    return rows_list(rows)


# ------------------------------------------------------------- conservation


def _treatment_view(conn: sqlite3.Connection, treatment_id: int) -> dict[str, Any]:
    row = conn.execute(
        """
        SELECT c.*, ai.accession_number, ai.title AS item_title,
               ai.status AS item_status
          FROM archive_conservation c
          JOIN archive_items ai ON ai.id = c.item_id
         WHERE c.id = ?
        """,
        (treatment_id,),
    ).fetchone()
    view = row_dict(row)
    if view is None:
        raise NotFoundError(
            f"conservation treatment #{treatment_id} does not exist",
            code="treatment_not_found",
        )
    return view


def get_treatment(conn: sqlite3.Connection, treatment_id: int) -> dict[str, Any]:
    """Fetch one conservation treatment by id."""
    return _treatment_view(conn, treatment_id)


def propose_treatment(
    conn: sqlite3.Connection,
    actor: str,
    accession_number: str,
    *,
    kind: str,
    proposed_on: str,
    estimated_cost_cents: int = 0,
    conservator: str = "",
    notes: str = "",
) -> dict[str, Any]:
    """Propose a treatment for a held item with no live treatment."""
    with mutate(conn):
        item = get_item(conn, accession_number)
        _require_held(item, "be treated")
        kind = _choice(kind, TREATMENT_KINDS, "kind")
        proposed = _date_not_before(
            proposed_on, "proposed_on", str(item["acquired_on"]), "acquisition"
        )
        estimate = bounded_cents(estimated_cost_cents, "estimated_cost_cents", maximum=_MAX_CENTS)
        live = conn.execute(
            "SELECT id FROM archive_conservation WHERE item_id = ?"
            " AND status IN ('proposed', 'approved', 'in_progress')",
            (item["id"],),
        ).fetchone()
        if live:
            raise ConflictError(
                f"{item['accession_number']} already has a live treatment" f" (#{live['id']})",
                code="treatment_live",
            )
        cursor = conn.execute(
            "INSERT INTO archive_conservation (item_id, kind, conservator,"
            " estimated_cost_cents, condition_before, proposed_on, notes)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                item["id"],
                kind,
                clean_text(conservator, "conservator", allow_empty=True),
                estimate,
                item["condition_grade"],
                proposed.isoformat(),
                clean_text(notes, "notes", max_length=500, allow_empty=True),
            ),
        )
        treatment_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "archive.treatment_propose",
            "archive_conservation",
            treatment_id,
            {"accession_number": item["accession_number"], "kind": kind},
        )
    return _treatment_view(conn, treatment_id)


def list_treatments(
    conn: sqlite3.Connection,
    *,
    accession_number: str | None = None,
    status: str | None = None,
    kind: str | None = None,
) -> list[dict[str, Any]]:
    """List treatments, oldest proposal first."""
    clauses: list[str] = []
    params: list[Any] = []
    if accession_number is not None:
        clauses.append("c.item_id = ?")
        params.append(get_item(conn, accession_number)["id"])
    if status is not None:
        clauses.append("c.status = ?")
        params.append(_choice(status, TREATMENT_STATUSES, "status"))
    if kind is not None:
        clauses.append("c.kind = ?")
        params.append(_choice(kind, TREATMENT_KINDS, "kind"))
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"SELECT c.id FROM archive_conservation c {where}" " ORDER BY c.proposed_on, c.id",
        params,
    ).fetchall()
    return [_treatment_view(conn, int(row["id"])) for row in rows]


def _treatment_transition(
    conn: sqlite3.Connection,
    actor: str,
    treatment_id: int,
    *,
    from_status: tuple[str, ...],
    action: str,
) -> dict[str, Any]:
    treatment = _treatment_view(conn, treatment_id)
    if treatment["status"] not in from_status:
        raise StateError(
            f"treatment #{treatment_id} is {treatment['status']};" f" it cannot {action}",
            code="bad_transition",
        )
    return treatment


def approve_treatment(conn: sqlite3.Connection, actor: str, treatment_id: int) -> dict[str, Any]:
    """Approve a proposed treatment."""
    with mutate(conn):
        _treatment_transition(
            conn, actor, treatment_id, from_status=("proposed",), action="be approved"
        )
        conn.execute(
            "UPDATE archive_conservation SET status = 'approved' WHERE id = ?",
            (treatment_id,),
        )
        audit.record(
            conn, actor, "archive.treatment_approve", "archive_conservation", treatment_id, {}
        )
    return _treatment_view(conn, treatment_id)


def start_treatment(
    conn: sqlite3.Connection,
    actor: str,
    treatment_id: int,
    *,
    started_on: str,
    conservator: str = "",
) -> dict[str, Any]:
    """Start an approved treatment; the item enters conservation."""
    with mutate(conn):
        treatment = _treatment_transition(
            conn, actor, treatment_id, from_status=("approved",), action="be started"
        )
        item = _item_view(conn, int(treatment["item_id"]))
        _require_held(item, "enter conservation")
        started = _date_not_before(
            started_on, "started_on", str(treatment["proposed_on"]), "the proposal"
        )
        name = clean_text(conservator, "conservator", allow_empty=True) or str(
            treatment["conservator"]
        )
        if not name:
            raise ValidationError(
                "a treatment must name its conservator before it starts",
                code="conservator_required",
            )
        conn.execute(
            "UPDATE archive_conservation SET status = 'in_progress',"
            " started_on = ?, conservator = ? WHERE id = ?",
            (started.isoformat(), name, treatment_id),
        )
        conn.execute(
            "UPDATE archive_items SET status = 'in_conservation' WHERE id = ?",
            (item["id"],),
        )
        audit.record(
            conn,
            actor,
            "archive.treatment_start",
            "archive_conservation",
            treatment_id,
            {"conservator": name},
        )
    return _treatment_view(conn, treatment_id)


def complete_treatment(
    conn: sqlite3.Connection,
    actor: str,
    treatment_id: int,
    *,
    completed_on: str,
    actual_cost_cents: int,
    condition_after: str,
    notes: str = "",
) -> dict[str, Any]:
    """Complete a treatment; the item returns held at its new grade."""
    with mutate(conn):
        treatment = _treatment_transition(
            conn, actor, treatment_id, from_status=("in_progress",), action="be completed"
        )
        grade = _choice(condition_after, CONDITION_GRADES, "condition_after")
        completed = _date_not_before(
            completed_on, "completed_on", str(treatment["started_on"]), "the start"
        )
        cost = bounded_cents(actual_cost_cents, "actual_cost_cents", maximum=_MAX_CENTS)
        conn.execute(
            "UPDATE archive_conservation SET status = 'completed',"
            " completed_on = ?, closed_on = ?, actual_cost_cents = ?,"
            " condition_after = ?, notes = CASE WHEN ? != '' THEN ?"
            " ELSE notes END WHERE id = ?",
            (
                completed.isoformat(),
                completed.isoformat(),
                cost,
                grade,
                clean_text(notes, "notes", max_length=500, allow_empty=True),
                clean_text(notes, "notes", max_length=500, allow_empty=True),
                treatment_id,
            ),
        )
        conn.execute(
            "UPDATE archive_items SET status = 'held', condition_grade = ?" " WHERE id = ?",
            (grade, treatment["item_id"]),
        )
        audit.record(
            conn,
            actor,
            "archive.treatment_complete",
            "archive_conservation",
            treatment_id,
            {"actual_cost_cents": cost, "condition_after": grade},
        )
    return _treatment_view(conn, treatment_id)


def cancel_treatment(
    conn: sqlite3.Connection, actor: str, treatment_id: int, *, cancelled_on: str
) -> dict[str, Any]:
    """Cancel a treatment before work starts; in-progress work finishes."""
    with mutate(conn):
        treatment = _treatment_transition(
            conn,
            actor,
            treatment_id,
            from_status=("proposed", "approved"),
            action="be cancelled",
        )
        cancelled = _date_not_before(
            cancelled_on, "cancelled_on", str(treatment["proposed_on"]), "the proposal"
        )
        conn.execute(
            "UPDATE archive_conservation SET status = 'cancelled'," " closed_on = ? WHERE id = ?",
            (cancelled.isoformat(), treatment_id),
        )
        audit.record(
            conn, actor, "archive.treatment_cancel", "archive_conservation", treatment_id, {}
        )
    return _treatment_view(conn, treatment_id)


# -------------------------------------------------------------------- loans


def _loan_view(conn: sqlite3.Connection, loan_id: int, *, on: str | None = None) -> dict[str, Any]:
    row = conn.execute(
        """
        SELECT l.*, ai.accession_number, ai.title AS item_title,
               ai.kind AS item_kind, ai.status AS item_status,
               ai.appraisal_cents, ai.insurance_cents AS item_insurance_cents
          FROM archive_loans l
          JOIN archive_items ai ON ai.id = l.item_id
         WHERE l.id = ?
        """,
        (loan_id,),
    ).fetchone()
    view = row_dict(row)
    if view is None:
        raise NotFoundError(f"archive loan #{loan_id} does not exist", code="loan_not_found")
    if on is not None:
        day = parse_date(on, "on")
        view["overdue"] = view["status"] == "out" and str(view["due_on"]) < day.isoformat()
        view["days_overdue"] = (
            (day - parse_date(str(view["due_on"]), "due_on")).days if view["overdue"] else 0
        )
    if view["returned_on"] is not None:
        view["days_late"] = max(
            0,
            (
                parse_date(str(view["returned_on"]), "returned_on")
                - parse_date(str(view["due_on"]), "due_on")
            ).days,
        )
    return view


def get_loan(conn: sqlite3.Connection, loan_id: int) -> dict[str, Any]:
    """Fetch one loan by id."""
    return _loan_view(conn, loan_id)


def request_loan(
    conn: sqlite3.Connection,
    actor: str,
    accession_number: str,
    *,
    borrower: str,
    purpose: str,
    requested_on: str,
    planned_out_on: str,
    due_on: str,
    contact_name: str = "",
    contact_email: str = "",
    fee_cents: int = 0,
) -> dict[str, Any]:
    """Request a loan of a held, non-fragile item, overlap-checked.

    Overlap is judged against approved and out loans for the same
    item: two institutions may ask for the same weeks, but only one
    can be approved into them.
    """
    with mutate(conn):
        item = get_item(conn, accession_number)
        _require_held(item, "be lent")
        if item["condition_grade"] == "fragile":
            raise StateError(
                f"{item['accession_number']} is fragile and does not travel;"
                " conservation or digitisation first",
                code="item_fragile",
            )
        purpose = _choice(purpose, LOAN_PURPOSES, "purpose")
        requested = parse_date(requested_on, "requested_on")
        planned = _date_not_before(
            planned_out_on, "planned_out_on", requested.isoformat(), "the request"
        )
        due = _date_not_before(due_on, "due_on", planned.isoformat(), "the planned out date")
        if (due - planned).days > MAX_LOAN_DAYS:
            raise ValidationError(
                f"a loan may run at most {MAX_LOAN_DAYS} days", code="loan_too_long"
            )
        fee = bounded_cents(fee_cents, "fee_cents", maximum=_MAX_CENTS)
        email = clean_email(contact_email) if contact_email.strip() else ""
        clash = conn.execute(
            "SELECT id FROM archive_loans WHERE item_id = ?"
            " AND status IN ('approved', 'out')"
            " AND planned_out_on <= ? AND due_on >= ?",
            (item["id"], due.isoformat(), planned.isoformat()),
        ).fetchone()
        if clash:
            raise ConflictError(
                f"{item['accession_number']} is already committed to loan"
                f" #{clash['id']} over those dates",
                code="loan_overlap",
            )
        cursor = conn.execute(
            "INSERT INTO archive_loans (item_id, borrower, contact_name,"
            " contact_email, purpose, requested_on, planned_out_on, due_on,"
            " fee_cents) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                item["id"],
                clean_text(borrower, "borrower"),
                clean_text(contact_name, "contact_name", allow_empty=True),
                email,
                purpose,
                requested.isoformat(),
                planned.isoformat(),
                due.isoformat(),
                fee,
            ),
        )
        loan_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "archive.loan_request",
            "archive_loan",
            loan_id,
            {"accession_number": item["accession_number"], "purpose": purpose},
        )
    return _loan_view(conn, loan_id)


def list_loans(
    conn: sqlite3.Connection,
    *,
    accession_number: str | None = None,
    status: str | None = None,
    borrower: str | None = None,
) -> list[dict[str, Any]]:
    """List loans by planned out date."""
    clauses: list[str] = []
    params: list[Any] = []
    if accession_number is not None:
        clauses.append("l.item_id = ?")
        params.append(get_item(conn, accession_number)["id"])
    if status is not None:
        clauses.append("l.status = ?")
        params.append(_choice(status, LOAN_STATUSES, "status"))
    if borrower is not None:
        clauses.append("l.borrower LIKE ?")
        params.append(f"%{clean_text(borrower, 'borrower')}%")
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"SELECT l.id FROM archive_loans l {where} ORDER BY l.planned_out_on, l.id",
        params,
    ).fetchall()
    return [_loan_view(conn, int(row["id"])) for row in rows]


def _loan_transition(
    conn: sqlite3.Connection, loan_id: int, *, from_status: tuple[str, ...], action: str
) -> dict[str, Any]:
    loan = _loan_view(conn, loan_id)
    if loan["status"] not in from_status:
        raise StateError(
            f"loan #{loan_id} is {loan['status']}; it cannot {action}",
            code="bad_transition",
        )
    return loan


def approve_loan(
    conn: sqlite3.Connection,
    actor: str,
    loan_id: int,
    *,
    insurance_cents: int = 0,
    insurance_reference: str = "",
    note: str = "",
) -> dict[str, Any]:
    """Approve a loan, enforcing insurance above the threshold.

    When the item's value (the greater of appraisal and insured
    value) exceeds :data:`INSURANCE_THRESHOLD_CENTS`, approval
    requires an insurance reference and cover at least the item's
    insured value.  Approval also re-checks overlap, since another
    request may have been approved into the same weeks meanwhile.
    """
    with mutate(conn):
        loan = _loan_transition(conn, loan_id, from_status=("requested",), action="be approved")
        cover = bounded_cents(insurance_cents, "insurance_cents", maximum=_MAX_CENTS)
        reference = clean_text(
            insurance_reference, "insurance_reference", max_length=120, allow_empty=True
        )
        value = max(int(loan["appraisal_cents"]), int(loan["item_insurance_cents"]))
        if value > INSURANCE_THRESHOLD_CENTS:
            if not reference:
                raise ValidationError(
                    f"{loan['accession_number']} is valued above the insurance"
                    " threshold; an insurance reference is required",
                    code="insurance_required",
                )
            if cover < int(loan["item_insurance_cents"]):
                raise ValidationError(
                    "loan insurance cover must be at least the item's insured"
                    f" value ({loan['item_insurance_cents']} cents)",
                    code="insurance_short",
                )
        clash = conn.execute(
            "SELECT id FROM archive_loans WHERE item_id = ? AND id != ?"
            " AND status IN ('approved', 'out')"
            " AND planned_out_on <= ? AND due_on >= ?",
            (loan["item_id"], loan_id, loan["due_on"], loan["planned_out_on"]),
        ).fetchone()
        if clash:
            raise ConflictError(
                f"{loan['accession_number']} is already committed to loan"
                f" #{clash['id']} over those dates",
                code="loan_overlap",
            )
        conn.execute(
            "UPDATE archive_loans SET status = 'approved', insurance_cents = ?,"
            " insurance_reference = ?, decision_note = ? WHERE id = ?",
            (
                cover,
                reference,
                clean_text(note, "note", max_length=500, allow_empty=True),
                loan_id,
            ),
        )
        audit.record(
            conn,
            actor,
            "archive.loan_approve",
            "archive_loan",
            loan_id,
            {"insurance_cents": cover},
        )
    return _loan_view(conn, loan_id)


def reject_loan(conn: sqlite3.Connection, actor: str, loan_id: int, *, note: str) -> dict[str, Any]:
    """Reject a requested loan, with the reason on record."""
    with mutate(conn):
        _loan_transition(conn, loan_id, from_status=("requested",), action="be rejected")
        conn.execute(
            "UPDATE archive_loans SET status = 'rejected', decision_note = ?" " WHERE id = ?",
            (clean_text(note, "note", max_length=500), loan_id),
        )
        audit.record(conn, actor, "archive.loan_reject", "archive_loan", loan_id, {})
    return _loan_view(conn, loan_id)


def cancel_loan(conn: sqlite3.Connection, actor: str, loan_id: int) -> dict[str, Any]:
    """Cancel a requested or approved loan before it goes out."""
    with mutate(conn):
        _loan_transition(
            conn, loan_id, from_status=("requested", "approved"), action="be cancelled"
        )
        conn.execute("UPDATE archive_loans SET status = 'cancelled' WHERE id = ?", (loan_id,))
        audit.record(conn, actor, "archive.loan_cancel", "archive_loan", loan_id, {})
    return _loan_view(conn, loan_id)


def checkout_loan(
    conn: sqlite3.Connection,
    actor: str,
    loan_id: int,
    *,
    out_on: str,
    condition_out: str | None = None,
) -> dict[str, Any]:
    """Send an approved loan out, recording the condition it left in."""
    with mutate(conn):
        loan = _loan_transition(conn, loan_id, from_status=("approved",), action="go out")
        item = _item_view(conn, int(loan["item_id"]))
        _require_held(item, "go out on loan")
        out = _date_not_before(out_on, "out_on", str(loan["requested_on"]), "the request")
        if out.isoformat() > str(loan["due_on"]):
            raise ValidationError("an item cannot go out after its due date", code="bad_range")
        grade = _choice(
            condition_out if condition_out is not None else str(item["condition_grade"]),
            CONDITION_GRADES,
            "condition_out",
        )
        conn.execute(
            "UPDATE archive_loans SET status = 'out', out_on = ?,"
            " condition_out = ? WHERE id = ?",
            (out.isoformat(), grade, loan_id),
        )
        conn.execute("UPDATE archive_items SET status = 'on_loan' WHERE id = ?", (item["id"],))
        audit.record(
            conn,
            actor,
            "archive.loan_checkout",
            "archive_loan",
            loan_id,
            {"condition_out": grade},
        )
    return _loan_view(conn, loan_id)


def return_loan(
    conn: sqlite3.Connection,
    actor: str,
    loan_id: int,
    *,
    returned_on: str,
    condition_in: str,
    damage_notes: str = "",
) -> dict[str, Any]:
    """Take a loan back, condition-checked against how it left.

    Coming back in a worse grade than it went out requires damage
    notes; the item's grade becomes the condition in either way.
    """
    with mutate(conn):
        loan = _loan_transition(conn, loan_id, from_status=("out",), action="be returned")
        returned = _date_not_before(returned_on, "returned_on", str(loan["out_on"]), "going out")
        grade = _choice(condition_in, CONDITION_GRADES, "condition_in")
        notes = clean_text(damage_notes, "damage_notes", max_length=1000, allow_empty=True)
        if _CONDITION_RANK[grade] < _CONDITION_RANK[str(loan["condition_out"])] and not notes:
            raise ValidationError(
                f"{loan['accession_number']} came back {grade} after leaving"
                f" {loan['condition_out']}; damage notes are required",
                code="damage_notes_required",
            )
        conn.execute(
            "UPDATE archive_loans SET status = 'returned', returned_on = ?,"
            " condition_in = ?, damage_notes = ? WHERE id = ?",
            (returned.isoformat(), grade, notes, loan_id),
        )
        conn.execute(
            "UPDATE archive_items SET status = 'held', condition_grade = ?" " WHERE id = ?",
            (grade, loan["item_id"]),
        )
        audit.record(
            conn,
            actor,
            "archive.loan_return",
            "archive_loan",
            loan_id,
            {"condition_in": grade, "damaged": bool(notes)},
        )
    return _loan_view(conn, loan_id)


# ------------------------------------------------------------- digitisation


def _job_view(conn: sqlite3.Connection, job_id: int) -> dict[str, Any]:
    row = conn.execute(
        "SELECT d.*, ai.accession_number, ai.title AS item_title"
        " FROM archive_digitisation d JOIN archive_items ai ON ai.id = d.item_id"
        " WHERE d.id = ?",
        (job_id,),
    ).fetchone()
    view = row_dict(row)
    if view is None:
        raise NotFoundError(
            f"digitisation job #{job_id} does not exist", code="digitisation_not_found"
        )
    return view


def get_digitisation(conn: sqlite3.Connection, job_id: int) -> dict[str, Any]:
    """Fetch one digitisation job by id."""
    return _job_view(conn, job_id)


def queue_digitisation(
    conn: sqlite3.Connection,
    actor: str,
    accession_number: str,
    *,
    format: str,
    queued_on: str,
    priority: int = 3,
    operator: str = "",
    notes: str = "",
) -> dict[str, Any]:
    """Queue digitisation of a held item; one live job per item."""
    with mutate(conn):
        item = get_item(conn, accession_number)
        _require_held(item, "be digitised")
        format = _choice(format, DIGITISATION_FORMATS, "format")
        queued = _date_not_before(queued_on, "queued_on", str(item["acquired_on"]), "acquisition")
        priority = bounded_int(priority, "priority", minimum=1, maximum=5)
        live = conn.execute(
            "SELECT id FROM archive_digitisation WHERE item_id = ?"
            " AND status IN ('queued', 'in_progress')",
            (item["id"],),
        ).fetchone()
        if live:
            raise ConflictError(
                f"{item['accession_number']} already has a live digitisation"
                f" job (#{live['id']})",
                code="digitisation_live",
            )
        cursor = conn.execute(
            "INSERT INTO archive_digitisation (item_id, format, priority,"
            " queued_on, operator, notes) VALUES (?, ?, ?, ?, ?, ?)",
            (
                item["id"],
                format,
                priority,
                queued.isoformat(),
                clean_text(operator, "operator", allow_empty=True),
                clean_text(notes, "notes", max_length=500, allow_empty=True),
            ),
        )
        job_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "archive.digitisation_queue",
            "archive_digitisation",
            job_id,
            {"accession_number": item["accession_number"], "format": format},
        )
    return _job_view(conn, job_id)


def list_digitisation(
    conn: sqlite3.Connection,
    *,
    accession_number: str | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    """List digitisation jobs, highest priority then oldest first."""
    clauses: list[str] = []
    params: list[Any] = []
    if accession_number is not None:
        clauses.append("d.item_id = ?")
        params.append(get_item(conn, accession_number)["id"])
    if status is not None:
        clauses.append("d.status = ?")
        params.append(_choice(status, DIGITISATION_STATUSES, "status"))
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"SELECT d.id FROM archive_digitisation d {where}"
        " ORDER BY d.priority, d.queued_on, d.id",
        params,
    ).fetchall()
    return [_job_view(conn, int(row["id"])) for row in rows]


def _job_transition(
    conn: sqlite3.Connection, job_id: int, *, from_status: tuple[str, ...], action: str
) -> dict[str, Any]:
    job = _job_view(conn, job_id)
    if job["status"] not in from_status:
        raise StateError(
            f"digitisation job #{job_id} is {job['status']}; it cannot {action}",
            code="bad_transition",
        )
    return job


def start_digitisation(
    conn: sqlite3.Connection,
    actor: str,
    job_id: int,
    *,
    started_on: str,
    operator: str = "",
) -> dict[str, Any]:
    """Start a queued job; the item must still be held."""
    with mutate(conn):
        job = _job_transition(conn, job_id, from_status=("queued",), action="be started")
        item = _item_view(conn, int(job["item_id"]))
        _require_held(item, "be digitised")
        started = _date_not_before(started_on, "started_on", str(job["queued_on"]), "queueing")
        name = clean_text(operator, "operator", allow_empty=True) or str(job["operator"])
        if not name:
            raise ValidationError(
                "a digitisation job must name its operator", code="operator_required"
            )
        conn.execute(
            "UPDATE archive_digitisation SET status = 'in_progress',"
            " started_on = ?, operator = ? WHERE id = ?",
            (started.isoformat(), name, job_id),
        )
        audit.record(conn, actor, "archive.digitisation_start", "archive_digitisation", job_id, {})
    return _job_view(conn, job_id)


def complete_digitisation(
    conn: sqlite3.Connection,
    actor: str,
    job_id: int,
    *,
    completed_on: str,
    file_uri: str,
    checksum_sha256: str,
    file_bytes: int,
    pages: int | None = None,
) -> dict[str, Any]:
    """Complete a job with its file, size and SHA-256 checksum.

    A surrogate without a verifiable checksum is not a preservation
    copy, so completion refuses anything but 64 lower-case hex.
    """
    with mutate(conn):
        job = _job_transition(conn, job_id, from_status=("in_progress",), action="be completed")
        completed = _date_not_before(
            completed_on, "completed_on", str(job["started_on"]), "the start"
        )
        checksum = checksum_sha256.strip().lower()
        if not _CHECKSUM_RE.match(checksum):
            raise ValidationError(
                "checksum_sha256 must be 64 hexadecimal characters", code="bad_checksum"
            )
        size = bounded_int(file_bytes, "file_bytes", minimum=1, maximum=10**15)
        page_count = (
            bounded_int(pages, "pages", minimum=1, maximum=1_000_000) if pages is not None else None
        )
        conn.execute(
            "UPDATE archive_digitisation SET status = 'completed',"
            " completed_on = ?, file_uri = ?, checksum_sha256 = ?,"
            " file_bytes = ?, pages = ? WHERE id = ?",
            (
                completed.isoformat(),
                clean_text(file_uri, "file_uri", max_length=500),
                checksum,
                size,
                page_count,
                job_id,
            ),
        )
        audit.record(
            conn,
            actor,
            "archive.digitisation_complete",
            "archive_digitisation",
            job_id,
            {"file_bytes": size},
        )
    return _job_view(conn, job_id)


def fail_digitisation(
    conn: sqlite3.Connection, actor: str, job_id: int, *, reason: str
) -> dict[str, Any]:
    """Fail a live job with the reason; it may then be re-queued."""
    with mutate(conn):
        _job_transition(conn, job_id, from_status=("queued", "in_progress"), action="be failed")
        conn.execute(
            "UPDATE archive_digitisation SET status = 'failed'," " failure_reason = ? WHERE id = ?",
            (clean_text(reason, "reason", max_length=500), job_id),
        )
        audit.record(conn, actor, "archive.digitisation_fail", "archive_digitisation", job_id, {})
    return _job_view(conn, job_id)


def cancel_digitisation(conn: sqlite3.Connection, actor: str, job_id: int) -> dict[str, Any]:
    """Cancel a queued job before work starts."""
    with mutate(conn):
        _job_transition(conn, job_id, from_status=("queued",), action="be cancelled")
        conn.execute("UPDATE archive_digitisation SET status = 'cancelled' WHERE id = ?", (job_id,))
        audit.record(conn, actor, "archive.digitisation_cancel", "archive_digitisation", job_id, {})
    return _job_view(conn, job_id)


# ------------------------------------------------------------------- access


def _access_view(conn: sqlite3.Connection, request_id: int) -> dict[str, Any]:
    row = conn.execute(
        "SELECT r.*, ai.accession_number, ai.title AS item_title,"
        " ai.access_level, ai.status AS item_status"
        " FROM archive_access_requests r JOIN archive_items ai ON ai.id = r.item_id"
        " WHERE r.id = ?",
        (request_id,),
    ).fetchone()
    view = row_dict(row)
    if view is None:
        raise NotFoundError(f"access request #{request_id} does not exist", code="access_not_found")
    view["supervised"] = bool(view["supervised"])
    return view


def get_access_request(conn: sqlite3.Connection, request_id: int) -> dict[str, Any]:
    """Fetch one access request by id."""
    return _access_view(conn, request_id)


def request_access(
    conn: sqlite3.Connection,
    actor: str,
    accession_number: str,
    *,
    researcher_name: str,
    researcher_email: str,
    purpose: str,
    requested_on: str,
    visit_on: str,
    institution: str = "",
    supervised: bool = False,
) -> dict[str, Any]:
    """Request a researcher visit to one item.

    Asking is always allowed -- even for closed material, so the
    refusal is on record -- but the visit cannot precede the ask.
    """
    with mutate(conn):
        item = get_item(conn, accession_number)
        if item["status"] == "deaccessioned":
            raise StateError(
                f"{item['accession_number']} is deaccessioned", code="item_deaccessioned"
            )
        requested = parse_date(requested_on, "requested_on")
        visit = _date_not_before(visit_on, "visit_on", requested.isoformat(), "the request")
        cursor = conn.execute(
            "INSERT INTO archive_access_requests (item_id, researcher_name,"
            " researcher_email, institution, purpose, requested_on, visit_on,"
            " supervised) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                item["id"],
                clean_text(researcher_name, "researcher_name"),
                clean_email(researcher_email, "researcher_email"),
                clean_text(institution, "institution", allow_empty=True),
                clean_text(purpose, "purpose", max_length=500),
                requested.isoformat(),
                visit.isoformat(),
                int(supervised),
            ),
        )
        request_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "archive.access_request",
            "archive_access_request",
            request_id,
            {"accession_number": item["accession_number"]},
        )
    return _access_view(conn, request_id)


def list_access_requests(
    conn: sqlite3.Connection,
    *,
    accession_number: str | None = None,
    status: str | None = None,
    visit_on: str | None = None,
) -> list[dict[str, Any]]:
    """List access requests by visit date."""
    clauses: list[str] = []
    params: list[Any] = []
    if accession_number is not None:
        clauses.append("r.item_id = ?")
        params.append(get_item(conn, accession_number)["id"])
    if status is not None:
        clauses.append("r.status = ?")
        params.append(_choice(status, ACCESS_STATUSES, "status"))
    if visit_on is not None:
        clauses.append("r.visit_on = ?")
        params.append(parse_date(visit_on, "visit_on").isoformat())
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"SELECT r.id FROM archive_access_requests r {where}" " ORDER BY r.visit_on, r.id",
        params,
    ).fetchall()
    return [_access_view(conn, int(row["id"])) for row in rows]


def _access_transition(
    conn: sqlite3.Connection, request_id: int, *, from_status: tuple[str, ...], action: str
) -> dict[str, Any]:
    request = _access_view(conn, request_id)
    if request["status"] not in from_status:
        raise StateError(
            f"access request #{request_id} is {request['status']}; it cannot {action}",
            code="bad_transition",
        )
    return request


def decide_access(
    conn: sqlite3.Connection,
    actor: str,
    request_id: int,
    *,
    approved: bool,
    note: str = "",
    supervised: bool | None = None,
) -> dict[str, Any]:
    """Approve or deny a visit.

    Approval requires the item held, never for closed material,
    supervised for restricted material, and a free reading-room
    seat on the visit day.
    """
    with mutate(conn):
        request = _access_transition(
            conn, request_id, from_status=("requested",), action="be decided"
        )
        supervised_flag = bool(request["supervised"]) if supervised is None else supervised
        if approved:
            if request["access_level"] == "closed":
                raise StateError(
                    f"{request['accession_number']} is closed to researchers",
                    code="access_closed",
                )
            if request["access_level"] == "restricted" and not supervised_flag:
                raise StateError(
                    f"{request['accession_number']} is restricted;"
                    " approval requires a supervised visit",
                    code="supervision_required",
                )
            if request["item_status"] != "held":
                raise StateError(
                    f"{request['accession_number']} is {request['item_status']};"
                    " it cannot be visited",
                    code="item_not_held",
                )
        status = "approved" if approved else "denied"
        if approved:
            seats = conn.execute(
                "SELECT COUNT(*) AS taken FROM archive_access_requests"
                " WHERE visit_on = ? AND status = 'approved'",
                (request["visit_on"],),
            ).fetchone()
            if int(seats["taken"]) >= READING_ROOM_SEATS:
                raise ConflictError(
                    f"the reading room is full on {request['visit_on']}"
                    f" ({READING_ROOM_SEATS} approved visits)",
                    code="reading_room_full",
                )
        conn.execute(
            "UPDATE archive_access_requests SET status = ?, supervised = ?,"
            " decision_note = ? WHERE id = ?",
            (
                status,
                int(supervised_flag),
                clean_text(note, "note", max_length=500, allow_empty=True),
                request_id,
            ),
        )
        audit.record(
            conn,
            actor,
            "archive.access_decide",
            "archive_access_request",
            request_id,
            {"status": status},
        )
    return _access_view(conn, request_id)


def complete_access(
    conn: sqlite3.Connection,
    actor: str,
    request_id: int,
    *,
    completed_on: str,
    attended: bool = True,
) -> dict[str, Any]:
    """Close an approved visit as completed, or as a no-show."""
    with mutate(conn):
        request = _access_transition(
            conn, request_id, from_status=("approved",), action="be completed"
        )
        completed = _date_not_before(
            completed_on, "completed_on", str(request["visit_on"]), "the visit"
        )
        status = "completed" if attended else "no_show"
        conn.execute(
            "UPDATE archive_access_requests SET status = ?, completed_on = ?" " WHERE id = ?",
            (status, completed.isoformat(), request_id),
        )
        audit.record(
            conn,
            actor,
            "archive.access_complete",
            "archive_access_request",
            request_id,
            {"status": status},
        )
    return _access_view(conn, request_id)


def cancel_access(conn: sqlite3.Connection, actor: str, request_id: int) -> dict[str, Any]:
    """Cancel a requested or approved visit, freeing its seat."""
    with mutate(conn):
        _access_transition(
            conn, request_id, from_status=("requested", "approved"), action="be cancelled"
        )
        conn.execute(
            "UPDATE archive_access_requests SET status = 'cancelled' WHERE id = ?",
            (request_id,),
        )
        audit.record(conn, actor, "archive.access_cancel", "archive_access_request", request_id, {})
    return _access_view(conn, request_id)


# -------------------------------------------------------------- deaccession


def _deaccession_view(conn: sqlite3.Connection, deaccession_id: int) -> dict[str, Any]:
    row = conn.execute(
        "SELECT d.*, ai.accession_number, ai.title AS item_title,"
        " ai.status AS item_status"
        " FROM archive_deaccessions d JOIN archive_items ai ON ai.id = d.item_id"
        " WHERE d.id = ?",
        (deaccession_id,),
    ).fetchone()
    view = row_dict(row)
    if view is None:
        raise NotFoundError(
            f"deaccession #{deaccession_id} does not exist", code="deaccession_not_found"
        )
    return view


def get_deaccession(conn: sqlite3.Connection, deaccession_id: int) -> dict[str, Any]:
    """Fetch one deaccession by id."""
    return _deaccession_view(conn, deaccession_id)


def propose_deaccession(
    conn: sqlite3.Connection,
    actor: str,
    accession_number: str,
    *,
    reason_kind: str,
    reason: str,
    proposed_on: str,
) -> dict[str, Any]:
    """Propose removing an item from the holdings, permanently.

    Only a held item with nothing live against it -- no loan,
    treatment, digitisation job or approved visit -- may be
    proposed; in particular never while it is out on loan.  The
    item is frozen as ``deaccession_pending`` until decided.
    """
    with mutate(conn):
        item = get_item(conn, accession_number)
        _require_held(item, "be deaccessioned")
        reason_kind = _choice(reason_kind, DEACCESSION_REASONS, "reason_kind")
        proposed = _date_not_before(
            proposed_on, "proposed_on", str(item["acquired_on"]), "acquisition"
        )
        live_checks = (
            ("archive_loans", "status IN ('requested', 'approved', 'out')", "a live loan"),
            (
                "archive_conservation",
                "status IN ('proposed', 'approved', 'in_progress')",
                "a live treatment",
            ),
            (
                "archive_digitisation",
                "status IN ('queued', 'in_progress')",
                "a live digitisation job",
            ),
            ("archive_access_requests", "status = 'approved'", "an approved visit"),
        )
        for table, condition, label in live_checks:
            records.require_identifier(table, _LIVE_CHECK_TABLES, "table")
            records.require_identifier(condition, _LIVE_CHECK_CONDITIONS, "condition")
            live = conn.execute(
                f"SELECT id FROM {table} WHERE item_id = ? AND {condition}",
                (item["id"],),
            ).fetchone()
            if live:
                raise ConflictError(
                    f"{item['accession_number']} has {label} (#{live['id']});"
                    " settle it before deaccession",
                    code="deaccession_blocked",
                )
        cursor = conn.execute(
            "INSERT INTO archive_deaccessions (item_id, reason_kind, reason,"
            " proposed_by, proposed_on) VALUES (?, ?, ?, ?, ?)",
            (
                item["id"],
                reason_kind,
                clean_text(reason, "reason", max_length=1000),
                actor,
                proposed.isoformat(),
            ),
        )
        deaccession_id = int(cursor.lastrowid or 0)
        conn.execute(
            "UPDATE archive_items SET status = 'deaccession_pending' WHERE id = ?",
            (item["id"],),
        )
        audit.record(
            conn,
            actor,
            "archive.deaccession_propose",
            "archive_deaccession",
            deaccession_id,
            {"accession_number": item["accession_number"], "reason_kind": reason_kind},
        )
    return _deaccession_view(conn, deaccession_id)


def list_deaccessions(
    conn: sqlite3.Connection, *, status: str | None = None
) -> list[dict[str, Any]]:
    """List deaccessions, oldest proposal first."""
    clauses: list[str] = []
    params: list[Any] = []
    if status is not None:
        clauses.append("d.status = ?")
        params.append(_choice(status, DEACCESSION_STATUSES, "status"))
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"SELECT d.id FROM archive_deaccessions d {where} ORDER BY d.proposed_on, d.id",
        params,
    ).fetchall()
    return [_deaccession_view(conn, int(row["id"])) for row in rows]


def decide_deaccession(
    conn: sqlite3.Connection,
    actor: str,
    deaccession_id: int,
    *,
    approved: bool,
    decided_on: str,
    note: str = "",
) -> dict[str, Any]:
    """Approve or reject a deaccession; never one's own proposal."""
    with mutate(conn):
        deaccession = _deaccession_view(conn, deaccession_id)
        if deaccession["status"] != "proposed":
            raise StateError(
                f"deaccession #{deaccession_id} is {deaccession['status']};"
                " it cannot be decided",
                code="bad_transition",
            )
        if actor.strip().casefold() == str(deaccession["proposed_by"]).strip().casefold():
            raise StateError(
                "a deaccession must be decided by someone other than its proposer",
                code="self_approval",
            )
        decided = _date_not_before(
            decided_on, "decided_on", str(deaccession["proposed_on"]), "the proposal"
        )
        status = "approved" if approved else "rejected"
        conn.execute(
            "UPDATE archive_deaccessions SET status = ?, approved_by = ?,"
            " decided_on = ?, decision_note = ? WHERE id = ?",
            (
                status,
                actor if approved else "",
                decided.isoformat(),
                clean_text(note, "note", max_length=500, allow_empty=True),
                deaccession_id,
            ),
        )
        if not approved:
            conn.execute(
                "UPDATE archive_items SET status = 'held' WHERE id = ?",
                (deaccession["item_id"],),
            )
        audit.record(
            conn,
            actor,
            "archive.deaccession_decide",
            "archive_deaccession",
            deaccession_id,
            {"status": status},
        )
    return _deaccession_view(conn, deaccession_id)


def complete_deaccession(
    conn: sqlite3.Connection,
    actor: str,
    deaccession_id: int,
    *,
    completed_on: str,
    method: str,
    recipient: str = "",
    proceeds_cents: int = 0,
) -> dict[str, Any]:
    """Complete an approved deaccession and free the shelf space.

    A sale must record proceeds and a recipient; every other method
    records no proceeds, and a transfer names where it went.
    """
    with mutate(conn):
        deaccession = _deaccession_view(conn, deaccession_id)
        if deaccession["status"] != "approved":
            raise StateError(
                f"deaccession #{deaccession_id} is {deaccession['status']};"
                " only an approved deaccession completes",
                code="bad_transition",
            )
        method = _choice(method, DEACCESSION_METHODS, "method")
        proceeds = bounded_cents(proceeds_cents, "proceeds_cents", maximum=_MAX_CENTS)
        recipient_name = clean_text(recipient, "recipient", allow_empty=True)
        if method == "sale" and proceeds <= 0:
            raise ValidationError("a sale must record its proceeds", code="proceeds_required")
        if method != "sale" and proceeds > 0:
            raise ValidationError("only a sale records proceeds", code="proceeds_not_allowed")
        if method in ("sale", "transfer") and not recipient_name:
            raise ValidationError(f"a {method} must name its recipient", code="recipient_required")
        completed = _date_not_before(
            completed_on, "completed_on", str(deaccession["decided_on"]), "the decision"
        )
        conn.execute(
            "UPDATE archive_deaccessions SET status = 'completed',"
            " completed_on = ?, method = ?, recipient = ?,"
            " proceeds_cents = ? WHERE id = ?",
            (completed.isoformat(), method, recipient_name, proceeds, deaccession_id),
        )
        conn.execute(
            "UPDATE archive_items SET status = 'deaccessioned' WHERE id = ?",
            (deaccession["item_id"],),
        )
        audit.record(
            conn,
            actor,
            "archive.deaccession_complete",
            "archive_deaccession",
            deaccession_id,
            {"method": method, "proceeds_cents": proceeds},
        )
    return _deaccession_view(conn, deaccession_id)


# ------------------------------------------------------------------ reports


def holdings_report(conn: sqlite3.Connection) -> dict[str, Any]:
    """Holdings by kind and production, with value and digitisation."""
    by_kind = rows_list(
        conn.execute(
            """
            SELECT kind, COUNT(*) AS items,
                   COALESCE(SUM(appraisal_cents), 0) AS appraisal_cents,
                   COALESCE(SUM(insurance_cents), 0) AS insurance_cents
              FROM archive_items WHERE status != 'deaccessioned'
             GROUP BY kind ORDER BY items DESC, kind
            """
        ).fetchall()
    )
    by_production = rows_list(
        conn.execute(
            """
            SELECT pr.code AS production_code, pr.title,
                   COUNT(*) AS items,
                   COALESCE(SUM(ai.insurance_cents), 0) AS insurance_cents
              FROM archive_items ai
              JOIN productions pr ON pr.id = ai.production_id
             WHERE ai.status != 'deaccessioned'
             GROUP BY pr.id ORDER BY items DESC, pr.code
            """
        ).fetchall()
    )
    totals = (
        row_dict(
            conn.execute(
                """
            SELECT COUNT(*) AS items,
                   SUM(status = 'held') AS held,
                   SUM(status = 'on_loan') AS on_loan,
                   SUM(status = 'in_conservation') AS in_conservation,
                   COALESCE(SUM(appraisal_cents), 0) AS appraisal_cents,
                   COALESCE(SUM(insurance_cents), 0) AS insurance_cents
              FROM archive_items WHERE status != 'deaccessioned'
            """
            ).fetchone()
        )
        or {}
    )
    deaccessioned = conn.execute(
        "SELECT COUNT(*) AS n FROM archive_items WHERE status = 'deaccessioned'"
    ).fetchone()
    return {
        "items": int(totals.get("items") or 0),
        "held": int(totals.get("held") or 0),
        "on_loan": int(totals.get("on_loan") or 0),
        "in_conservation": int(totals.get("in_conservation") or 0),
        "deaccessioned": int(deaccessioned["n"]) if deaccessioned else 0,
        "appraisal_cents": int(totals.get("appraisal_cents") or 0),
        "insurance_cents": int(totals.get("insurance_cents") or 0),
        "by_kind": by_kind,
        "by_production": by_production,
    }


def insurance_report(conn: sqlite3.Connection) -> dict[str, Any]:
    """Insured total plus valuable items uninsured or underinsured."""
    totals = (
        row_dict(
            conn.execute(
                """
            SELECT COUNT(*) AS items,
                   COALESCE(SUM(appraisal_cents), 0) AS appraisal_cents,
                   COALESCE(SUM(insurance_cents), 0) AS insurance_cents,
                   SUM(insurance_cents = 0 AND appraisal_cents > 0) AS uninsured,
                   SUM(insurance_cents < appraisal_cents) AS underinsured
              FROM archive_items WHERE status != 'deaccessioned'
            """
            ).fetchone()
        )
        or {}
    )
    rows = conn.execute(
        "SELECT id FROM archive_items WHERE status != 'deaccessioned'"
        " AND appraisal_cents > ? AND insurance_cents < appraisal_cents"
        " ORDER BY appraisal_cents DESC, accession_year, accession_seq",
        (INSURANCE_THRESHOLD_CENTS,),
    ).fetchall()
    return {
        "items": int(totals.get("items") or 0),
        "appraisal_cents": int(totals.get("appraisal_cents") or 0),
        "insurance_cents": int(totals.get("insurance_cents") or 0),
        "uninsured": int(totals.get("uninsured") or 0),
        "underinsured": int(totals.get("underinsured") or 0),
        "threshold_cents": INSURANCE_THRESHOLD_CENTS,
        "exposed": [_item_view(conn, int(row["id"])) for row in rows],
    }


def overdue_loans_report(conn: sqlite3.Connection, *, on: str) -> list[dict[str, Any]]:
    """Loans out past their due date on a day, most overdue first."""
    day = parse_date(on, "on").isoformat()
    rows = conn.execute(
        "SELECT id FROM archive_loans WHERE status = 'out' AND due_on < ?" " ORDER BY due_on, id",
        (day,),
    ).fetchall()
    return [_loan_view(conn, int(row["id"]), on=day) for row in rows]


def conservation_backlog_report(conn: sqlite3.Connection, *, on: str) -> dict[str, Any]:
    """Open treatments by status, estimated cost and oldest wait."""
    day = parse_date(on, "on")
    rows = conn.execute(
        "SELECT id FROM archive_conservation"
        " WHERE status IN ('proposed', 'approved', 'in_progress')"
        " ORDER BY proposed_on, id"
    ).fetchall()
    treatments = [_treatment_view(conn, int(row["id"])) for row in rows]
    for treatment in treatments:
        proposed = parse_date(str(treatment["proposed_on"]), "proposed_on")
        treatment["age_days"] = max(0, (day - proposed).days)
    by_status: dict[str, int] = {}
    for treatment in treatments:
        by_status[str(treatment["status"])] = by_status.get(str(treatment["status"]), 0) + 1
    fragile = conn.execute(
        "SELECT COUNT(*) AS n FROM archive_items"
        " WHERE condition_grade IN ('poor', 'fragile') AND status = 'held'"
    ).fetchone()
    return {
        "on": day.isoformat(),
        "open": len(treatments),
        "by_status": by_status,
        "estimated_cost_cents": sum(int(t["estimated_cost_cents"]) for t in treatments),
        "held_poor_or_fragile": int(fragile["n"]) if fragile else 0,
        "treatments": treatments,
    }


def digitisation_coverage_report(conn: sqlite3.Connection) -> dict[str, Any]:
    """Digitisation coverage overall and by kind (held holdings)."""
    by_kind = rows_list(
        conn.execute(
            """
            SELECT ai.kind, COUNT(*) AS items,
                   SUM(EXISTS (SELECT 1 FROM archive_digitisation d
                                WHERE d.item_id = ai.id
                                  AND d.status = 'completed')) AS digitised
              FROM archive_items ai WHERE ai.status != 'deaccessioned'
             GROUP BY ai.kind ORDER BY ai.kind
            """
        ).fetchall()
    )
    total = 0
    digitised = 0
    for row in by_kind:
        row["items"] = int(row["items"])
        row["digitised"] = int(row["digitised"] or 0)
        row["coverage_pct"] = (
            round(100.0 * row["digitised"] / row["items"], 1) if row["items"] else None
        )
        total += row["items"]
        digitised += row["digitised"]
    live = conn.execute(
        "SELECT COUNT(*) AS n FROM archive_digitisation"
        " WHERE status IN ('queued', 'in_progress')"
    ).fetchone()
    return {
        "items": total,
        "digitised": digitised,
        "coverage_pct": round(100.0 * digitised / total, 1) if total else None,
        "live_jobs": int(live["n"]) if live else 0,
        "by_kind": by_kind,
    }
