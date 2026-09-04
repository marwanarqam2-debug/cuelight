"""Orchestra: chairs, players, deputies, roster fees, music parts.

A production's pit is a set of **chairs** — instrument and chair
number, one principal per section, the doubling instruments the chair
also covers, and the money: a per-performance fee, a rehearsal fee, a
fee per doubling instrument and cartage for hauling the instrument
in. Cutting a chair removes it from future rosters without erasing
its history.

**Assignments** put a person in a chair for a date range, as the
regular player or as a deputy. A chair has at most one regular at a
time, and a player cannot hold two chairs in the same production at
once — one pair of hands, one chair.

For each performance a **roster** is built from the assignments
covering that date: regulars first, then deputies, with a deputy
premium on the base fee. A player who would land in two chairs, or a
chair with nobody assigned, comes out **vacant** rather than silently
double-booked. Individual lines can be swapped to a named deputy
before the roster is confirmed; confirming with vacancies takes an
explicit decision, and a paid roster is frozen. Line fees are
snapshotted at build/swap time, so repricing a chair never rewrites
what a past performance cost.

**Music parts** are the hired library: sets per production with a
hire fee and a replacement charge, issued to players against the
copy count, returned, or declared lost at the replacement charge.
Reports cover the pit cost per performance and production, what each
player has earned, upcoming vacancies, and parts still out.
"""

from __future__ import annotations

import sqlite3
from typing import Any

from cuelight import audit, boxoffice, people, productions, records
from cuelight.db import mutate, row_dict, rows_list
from cuelight.errors import (
    ConflictError,
    NotFoundError,
    StateError,
    ValidationError,
    require_not_none,
)
from cuelight.validation import (
    apply_bp,
    bounded_int,
    clean_code,
    clean_text,
    parse_date,
)
from cuelight.validation import (
    choice as _choice,
)

ASSIGNMENT_KINDS = ("regular", "deputy")
CHAIR_STATUSES = ("active", "cut")
ROSTER_STATUSES = ("draft", "confirmed", "paid")
MAX_FEE_CENTS = 10_000_000
DEFAULT_DEPUTY_PREMIUM_BP = 1_000  # 10%


def _instrument(value: str) -> str:
    return clean_text(value, "instrument", max_length=60).lower()


def _doubling_list(value: str) -> list[str]:
    items = [_instrument(part) for part in value.split(",") if part.strip()]
    if len(set(items)) != len(items):
        raise ValidationError("doubling instruments repeat", code="doubling_repeat")
    return items


# ------------------------------------------------------------------- chairs


def _chair_view(conn: sqlite3.Connection, chair_id: int) -> dict[str, Any]:
    row = conn.execute(
        """
        SELECT c.*, p.code AS production_code,
               (SELECT pe.code FROM orchestra_assignments a
                  JOIN people pe ON pe.id = a.person_id
                 WHERE a.chair_id = c.id AND a.kind = 'regular'
                   AND a.status = 'active'
                 ORDER BY a.starts_on DESC LIMIT 1) AS regular_code,
               (SELECT COUNT(*) FROM orchestra_assignments a
                 WHERE a.chair_id = c.id AND a.status = 'active')
                   AS assignments
          FROM orchestra_chairs c
          JOIN productions p ON p.id = c.production_id
         WHERE c.id = ?
        """,
        (chair_id,),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"orchestra chair #{chair_id} not found", code="chair_not_found")
    result = row_dict(row)
    result = require_not_none(result, "result")
    result["is_principal"] = bool(result["is_principal"])
    result["doubling"] = [d for d in str(result["doubling"]).split(",") if d]
    result["performance_cost_cents"] = (
        int(result["fee_cents"])
        + int(result["doubling_fee_cents"]) * len(result["doubling"])
        + int(result["cartage_cents"])
    )
    return result


def get_chair(
    conn: sqlite3.Connection, production_code: str, instrument: str, chair_no: int
) -> dict[str, Any]:
    """Fetch one chair by production, instrument and chair number."""
    production = productions.get_production(conn, production_code)
    row = conn.execute(
        "SELECT id FROM orchestra_chairs WHERE production_id = ?"
        " AND instrument = ? AND chair_no = ?",
        (int(production["id"]), _instrument(instrument), chair_no),
    ).fetchone()
    if row is None:
        raise NotFoundError(
            f"no {instrument} chair {chair_no} in {production['code']}",
            code="chair_not_found",
        )
    return _chair_view(conn, int(row["id"]))


def add_chair(
    conn: sqlite3.Connection,
    actor: str,
    production_code: str,
    *,
    instrument: str,
    chair_no: int,
    is_principal: bool = False,
    doubling: str = "",
    fee_cents: int = 0,
    rehearsal_fee_cents: int = 0,
    doubling_fee_cents: int = 0,
    cartage_cents: int = 0,
) -> dict[str, Any]:
    """Add a chair to a production's pit."""
    with mutate(conn):
        production = productions.get_production(conn, production_code)
        section = _instrument(instrument)
        bounded_int(chair_no, "chair number", minimum=1, maximum=200)
        for value, field in (
            (fee_cents, "fee"),
            (rehearsal_fee_cents, "rehearsal fee"),
            (doubling_fee_cents, "doubling fee"),
            (cartage_cents, "cartage"),
        ):
            bounded_int(value, field, minimum=0, maximum=MAX_FEE_CENTS)
        doubles = _doubling_list(doubling)
        if section in doubles:
            raise ValidationError(
                "a chair cannot double on its own instrument", code="doubling_self"
            )
        clash = conn.execute(
            "SELECT id FROM orchestra_chairs WHERE production_id = ?"
            " AND instrument = ? AND chair_no = ?",
            (int(production["id"]), section, chair_no),
        ).fetchone()
        if clash is not None:
            raise ConflictError(
                f"{section} chair {chair_no} already exists in {production['code']}",
                code="chair_exists",
            )
        if is_principal:
            principal = conn.execute(
                "SELECT chair_no FROM orchestra_chairs WHERE production_id = ?"
                " AND instrument = ? AND is_principal = 1 AND status = 'active'",
                (int(production["id"]), section),
            ).fetchone()
            if principal is not None:
                raise ConflictError(
                    f"{section} already has a principal (chair {principal['chair_no']})",
                    code="principal_exists",
                )
        cursor = conn.execute(
            "INSERT INTO orchestra_chairs (production_id, instrument, chair_no,"
            " is_principal, doubling, fee_cents, rehearsal_fee_cents,"
            " doubling_fee_cents, cartage_cents)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                int(production["id"]),
                section,
                chair_no,
                int(is_principal),
                ",".join(doubles),
                fee_cents,
                rehearsal_fee_cents,
                doubling_fee_cents,
                cartage_cents,
            ),
        )
        chair_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "orchestra.chair_add",
            "orchestra_chair",
            chair_id,
            {
                "production": production["code"],
                "instrument": section,
                "chair_no": chair_no,
                "fee_cents": fee_cents,
            },
        )
    return _chair_view(conn, chair_id)


def set_chair_status(
    conn: sqlite3.Connection,
    actor: str,
    production_code: str,
    instrument: str,
    chair_no: int,
    status: str,
) -> dict[str, Any]:
    """Cut a chair from future rosters, or restore it."""
    _choice(status, CHAIR_STATUSES, "status")
    with mutate(conn):
        chair = get_chair(conn, production_code, instrument, chair_no)
        conn.execute(
            "UPDATE orchestra_chairs SET status = ? WHERE id = ?",
            (status, int(chair["id"])),
        )
        audit.record(
            conn,
            actor,
            "orchestra.chair_status",
            "orchestra_chair",
            int(chair["id"]),
            {"instrument": chair["instrument"], "chair_no": chair_no, "status": status},
        )
    return _chair_view(conn, int(chair["id"]))


def list_chairs(
    conn: sqlite3.Connection, production_code: str, *, include_cut: bool = False
) -> list[dict[str, Any]]:
    """List a production's chairs by section and number."""
    production = productions.get_production(conn, production_code)
    rows = conn.execute(
        "SELECT id FROM orchestra_chairs WHERE production_id = ?"
        + ("" if include_cut else " AND status = 'active'")
        + " ORDER BY instrument, chair_no",
        (int(production["id"]),),
    ).fetchall()
    return [_chair_view(conn, int(row["id"])) for row in rows]


# -------------------------------------------------------------- assignments


def _overlaps(start_a: str, end_a: str | None, start_b: str, end_b: str | None) -> bool:
    return (end_b is None or start_a <= end_b) and (end_a is None or start_b <= end_a)


def assign(
    conn: sqlite3.Connection,
    actor: str,
    production_code: str,
    instrument: str,
    chair_no: int,
    person_code: str,
    *,
    kind: str = "regular",
    starts_on: str,
    ends_on: str | None = None,
) -> dict[str, Any]:
    """Put a player in a chair for a date range."""
    _choice(kind, ASSIGNMENT_KINDS, "kind")
    with mutate(conn):
        chair = get_chair(conn, production_code, instrument, chair_no)
        if chair["status"] != "active":
            raise StateError(f"{chair['instrument']} chair {chair_no} is cut", code="chair_cut")
        person = people.get_person(conn, person_code)
        start = parse_date(starts_on, "starts_on")
        end = parse_date(ends_on, "ends_on") if ends_on else None
        if end is not None and end < start:
            raise ValidationError("ends_on is before starts_on", code="bad_range")
        others = conn.execute(
            """
            SELECT a.*, c.instrument, c.chair_no, pe.code AS person_code
              FROM orchestra_assignments a
              JOIN orchestra_chairs c ON c.id = a.chair_id
              JOIN people pe ON pe.id = a.person_id
             WHERE a.status = 'active' AND c.production_id = ?
               AND (a.chair_id = ? OR a.person_id = ?)
            """,
            (int(chair["production_id"]), int(chair["id"]), int(person["id"])),
        ).fetchall()
        for other in others:
            if not _overlaps(
                start.isoformat(),
                end.isoformat() if end else None,
                str(other["starts_on"]),
                other["ends_on"],
            ):
                continue
            if int(other["person_id"]) == int(person["id"]):
                raise ConflictError(
                    f"{person['code']} already holds {other['instrument']}"
                    f" chair {other['chair_no']} in this production then",
                    code="player_double_booked",
                )
            if kind == "regular" and other["kind"] == "regular":
                raise ConflictError(
                    f"{chair['instrument']} chair {chair_no} already has a regular"
                    f" ({other['person_code']}) then",
                    code="chair_has_regular",
                )
        cursor = conn.execute(
            "INSERT INTO orchestra_assignments (chair_id, person_id, kind,"
            " starts_on, ends_on) VALUES (?, ?, ?, ?, ?)",
            (
                int(chair["id"]),
                int(person["id"]),
                kind,
                start.isoformat(),
                end.isoformat() if end else None,
            ),
        )
        assignment_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "orchestra.assign",
            "orchestra_chair",
            int(chair["id"]),
            {
                "instrument": chair["instrument"],
                "chair_no": chair_no,
                "person": person["code"],
                "kind": kind,
                "starts_on": start.isoformat(),
            },
        )
    return {
        "id": assignment_id,
        "production_code": chair["production_code"],
        "instrument": chair["instrument"],
        "chair_no": chair_no,
        "person_code": person["code"],
        "kind": kind,
        "starts_on": start.isoformat(),
        "ends_on": end.isoformat() if end else None,
        "status": "active",
    }


def end_assignment(
    conn: sqlite3.Connection, actor: str, assignment_id: int, *, ends_on: str
) -> dict[str, Any]:
    """End an assignment early (the player leaves the chair)."""
    with mutate(conn):
        row = conn.execute(
            "SELECT a.*, c.instrument, c.chair_no, pe.code AS person_code"
            " FROM orchestra_assignments a"
            " JOIN orchestra_chairs c ON c.id = a.chair_id"
            " JOIN people pe ON pe.id = a.person_id WHERE a.id = ?",
            (assignment_id,),
        ).fetchone()
        if row is None:
            raise NotFoundError(
                f"assignment #{assignment_id} not found", code="assignment_not_found"
            )
        if row["status"] != "active":
            raise StateError(f"assignment #{assignment_id} is already ended", code="already_ended")
        end = parse_date(ends_on, "ends_on")
        if end.isoformat() < str(row["starts_on"]):
            raise ValidationError("ends_on is before the assignment starts", code="bad_range")
        conn.execute(
            "UPDATE orchestra_assignments SET ends_on = ?, status = 'ended' WHERE id = ?",
            (end.isoformat(), assignment_id),
        )
        audit.record(
            conn,
            actor,
            "orchestra.assignment_end",
            "orchestra_chair",
            int(row["chair_id"]),
            {"person": row["person_code"], "ends_on": end.isoformat()},
        )
    result = row_dict(row)
    result = require_not_none(result, "result")
    result["ends_on"] = end.isoformat()
    result["status"] = "ended"
    return result


def list_assignments(conn: sqlite3.Connection, production_code: str) -> list[dict[str, Any]]:
    """List a production's chair assignments, current first."""
    production = productions.get_production(conn, production_code)
    rows = conn.execute(
        """
        SELECT a.*, c.instrument, c.chair_no, pe.code AS person_code,
               pe.name AS person_name
          FROM orchestra_assignments a
          JOIN orchestra_chairs c ON c.id = a.chair_id
          JOIN people pe ON pe.id = a.person_id
         WHERE c.production_id = ?
         ORDER BY c.instrument, c.chair_no, a.starts_on, a.id
        """,
        (int(production["id"]),),
    ).fetchall()
    return rows_list(rows)


# ------------------------------------------------------------------ rosters


def _line_fees(chair: dict[str, Any], kind: str, premium_bp: int) -> dict[str, int]:
    if kind == "vacant":
        return {
            "base_fee_cents": 0,
            "doubling_fee_cents": 0,
            "cartage_cents": 0,
            "deputy_premium_cents": 0,
            "total_cents": 0,
        }
    base = int(chair["fee_cents"])
    doubling = int(chair["doubling_fee_cents"]) * len(chair["doubling"])
    cartage = int(chair["cartage_cents"])
    premium = apply_bp(base, premium_bp) if kind == "deputy" else 0
    return {
        "base_fee_cents": base,
        "doubling_fee_cents": doubling,
        "cartage_cents": cartage,
        "deputy_premium_cents": premium,
        "total_cents": base + doubling + cartage + premium,
    }


def _roster_view(conn: sqlite3.Connection, roster_id: int) -> dict[str, Any]:
    row = conn.execute(
        """
        SELECT r.*, pf.starts_at, pf.production_id, pr.code AS production_code
          FROM orchestra_rosters r
          JOIN performances pf ON pf.id = r.performance_id
          JOIN productions pr ON pr.id = pf.production_id
         WHERE r.id = ?
        """,
        (roster_id,),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"roster #{roster_id} not found", code="roster_not_found")
    result = row_dict(row)
    result = require_not_none(result, "result")
    lines = conn.execute(
        """
        SELECT l.*, c.instrument, c.chair_no, c.is_principal,
               pe.code AS person_code, pe.name AS person_name
          FROM orchestra_roster_lines l
          JOIN orchestra_chairs c ON c.id = l.chair_id
          LEFT JOIN people pe ON pe.id = l.person_id
         WHERE l.roster_id = ?
         ORDER BY c.instrument, c.chair_no
        """,
        (roster_id,),
    ).fetchall()
    result["lines"] = rows_list(lines)
    for line in result["lines"]:
        line["is_principal"] = bool(line["is_principal"])
    result["chairs"] = len(result["lines"])
    result["filled"] = sum(1 for line in result["lines"] if line["kind"] != "vacant")
    result["vacant"] = result["chairs"] - result["filled"]
    result["total_cents"] = sum(int(line["total_cents"]) for line in result["lines"])
    return result


def get_roster(conn: sqlite3.Connection, performance_id: int) -> dict[str, Any]:
    """Fetch the roster built for one performance."""
    boxoffice.get_performance(conn, performance_id)
    row = conn.execute(
        "SELECT id FROM orchestra_rosters WHERE performance_id = ?", (performance_id,)
    ).fetchone()
    if row is None:
        raise NotFoundError(
            f"no orchestra roster for performance #{performance_id}",
            code="roster_not_found",
        )
    return _roster_view(conn, int(row["id"]))


def build_roster(
    conn: sqlite3.Connection,
    actor: str,
    performance_id: int,
    *,
    deputy_premium_bp: int = DEFAULT_DEPUTY_PREMIUM_BP,
) -> dict[str, Any]:
    """Build (or rebuild a draft) roster from covering assignments."""
    bounded_int(deputy_premium_bp, "deputy premium", minimum=0, maximum=10_000)
    with mutate(conn):
        performance = boxoffice.get_performance(conn, performance_id)
        if performance["status"] in ("cancelled", "postponed"):
            raise StateError(
                f"performance #{performance_id} is {performance['status']}",
                code="performance_not_playing",
            )
        day = str(performance["starts_at"])[:10]
        chairs = [
            _chair_view(conn, int(row["id"]))
            for row in conn.execute(
                "SELECT id FROM orchestra_chairs WHERE production_id = ?"
                " AND status = 'active' ORDER BY instrument, chair_no",
                (int(performance["production_id"]),),
            ).fetchall()
        ]
        if not chairs:
            raise StateError(
                f"production {performance['production_code']} has no orchestra chairs",
                code="no_chairs",
            )
        existing = conn.execute(
            "SELECT id, status FROM orchestra_rosters WHERE performance_id = ?",
            (performance_id,),
        ).fetchone()
        if existing is not None and existing["status"] != "draft":
            raise StateError(
                f"roster for performance #{performance_id} is {existing['status']};"
                " only a draft can be rebuilt",
                code="roster_locked",
            )
        seated: set[int] = set()
        planned: list[tuple[dict[str, Any], int | None, str]] = []
        for chair in chairs:
            covering = conn.execute(
                """
            SELECT a.person_id, a.kind FROM orchestra_assignments a
             WHERE a.chair_id = ? AND a.status = 'active'
               AND a.starts_on <= ? AND (a.ends_on IS NULL OR a.ends_on >= ?)
             ORDER BY CASE a.kind WHEN 'regular' THEN 0 ELSE 1 END, a.id
            """,
                (int(chair["id"]), day, day),
            ).fetchall()
            chosen: tuple[int | None, str] = (None, "vacant")
            for candidate in covering:
                if int(candidate["person_id"]) not in seated:
                    chosen = (int(candidate["person_id"]), str(candidate["kind"]))
                    break
            if chosen[0] is not None:
                seated.add(chosen[0])
            planned.append((chair, chosen[0], chosen[1]))
        if existing is not None:
            roster_id = int(existing["id"])
            conn.execute("DELETE FROM orchestra_roster_lines WHERE roster_id = ?", (roster_id,))
        else:
            cursor = conn.execute(
                "INSERT INTO orchestra_rosters (performance_id) VALUES (?)",
                (performance_id,),
            )
            roster_id = int(cursor.lastrowid or 0)
        for chair, person_id, kind in planned:
            fees = _line_fees(chair, kind, deputy_premium_bp)
            conn.execute(
                "INSERT INTO orchestra_roster_lines (roster_id, chair_id,"
                " person_id, kind, base_fee_cents, doubling_fee_cents,"
                " cartage_cents, deputy_premium_cents, total_cents)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    roster_id,
                    int(chair["id"]),
                    person_id,
                    kind,
                    fees["base_fee_cents"],
                    fees["doubling_fee_cents"],
                    fees["cartage_cents"],
                    fees["deputy_premium_cents"],
                    fees["total_cents"],
                ),
            )
        audit.record(
            conn,
            actor,
            "orchestra.roster_build",
            "orchestra_roster",
            roster_id,
            {
                "performance_id": performance_id,
                "filled": sum(1 for _c, p, _k in planned if p is not None),
                "vacant": sum(1 for _c, p, _k in planned if p is None),
            },
        )
    return _roster_view(conn, roster_id)


def swap_player(
    conn: sqlite3.Connection,
    actor: str,
    performance_id: int,
    instrument: str,
    chair_no: int,
    person_code: str,
    *,
    kind: str = "deputy",
    deputy_premium_bp: int = DEFAULT_DEPUTY_PREMIUM_BP,
) -> dict[str, Any]:
    """Put a named player into a draft roster line (usually a deputy)."""
    _choice(kind, ASSIGNMENT_KINDS, "kind")
    bounded_int(deputy_premium_bp, "deputy premium", minimum=0, maximum=10_000)
    with mutate(conn):
        roster = get_roster(conn, performance_id)
        if roster["status"] != "draft":
            raise StateError(
                f"roster for performance #{performance_id} is {roster['status']}",
                code="roster_locked",
            )
        chair = get_chair(conn, str(roster["production_code"]), instrument, chair_no)
        person = people.get_person(conn, person_code)
        for line in roster["lines"]:
            if int(line["chair_id"]) != int(chair["id"]) and line["person_id"] == int(person["id"]):
                raise ConflictError(
                    f"{person['code']} already plays {line['instrument']}"
                    f" chair {line['chair_no']} at this performance",
                    code="player_double_booked",
                )
        fees = _line_fees(chair, kind, deputy_premium_bp)
        cursor = conn.execute(
            "UPDATE orchestra_roster_lines SET person_id = ?, kind = ?,"
            " base_fee_cents = ?, doubling_fee_cents = ?, cartage_cents = ?,"
            " deputy_premium_cents = ?, total_cents = ?"
            " WHERE roster_id = ? AND chair_id = ?",
            (
                int(person["id"]),
                kind,
                fees["base_fee_cents"],
                fees["doubling_fee_cents"],
                fees["cartage_cents"],
                fees["deputy_premium_cents"],
                fees["total_cents"],
                int(roster["id"]),
                int(chair["id"]),
            ),
        )
        if cursor.rowcount == 0:
            raise NotFoundError(
                f"{instrument} chair {chair_no} is not on this roster",
                code="line_not_found",
            )
        audit.record(
            conn,
            actor,
            "orchestra.roster_swap",
            "orchestra_roster",
            int(roster["id"]),
            {
                "instrument": chair["instrument"],
                "chair_no": chair_no,
                "person": person["code"],
                "kind": kind,
            },
        )
    return _roster_view(conn, int(roster["id"]))


def set_roster_status(
    conn: sqlite3.Connection,
    actor: str,
    performance_id: int,
    status: str,
    *,
    allow_vacant: bool = False,
    on: str | None = None,
) -> dict[str, Any]:
    """Confirm a draft roster, then mark it paid; no way back."""
    _choice(status, ROSTER_STATUSES, "status")
    with mutate(conn):
        roster = get_roster(conn, performance_id)
        current = str(roster["status"])
        allowed = {("draft", "confirmed"), ("confirmed", "paid")}
        if (current, status) not in allowed:
            raise StateError(f"roster cannot go from {current} to {status}", code="bad_transition")
        if status == "confirmed" and int(roster["vacant"]) and not allow_vacant:
            raise StateError(
                f"roster has {roster['vacant']} vacant chair(s);"
                " fill them or confirm with vacancies allowed",
                code="roster_has_vacancies",
            )
        stamp = parse_date(on, "on").isoformat() if on else None
        column = records.require_identifier(
            "confirmed_at" if status == "confirmed" else "paid_at",
            frozenset({"confirmed_at", "paid_at"}),
            "column",
        )
        if stamp:
            conn.execute(
                f"UPDATE orchestra_rosters SET status = ?, {column} = ? WHERE id = ?",
                (status, stamp, int(roster["id"])),
            )
        else:
            conn.execute(
                f"UPDATE orchestra_rosters SET status = ?,"
                f" {column} = strftime('%Y-%m-%dT%H:%M:%S', 'now') WHERE id = ?",
                (status, int(roster["id"])),
            )
        audit.record(
            conn,
            actor,
            "orchestra.roster_status",
            "orchestra_roster",
            int(roster["id"]),
            {
                "performance_id": performance_id,
                "status": status,
                "total_cents": int(roster["total_cents"]),
            },
        )
    return _roster_view(conn, int(roster["id"]))


def delete_roster(conn: sqlite3.Connection, actor: str, performance_id: int) -> dict[str, Any]:
    """Discard a draft roster entirely."""
    with mutate(conn):
        roster = get_roster(conn, performance_id)
        if roster["status"] != "draft":
            raise StateError(
                f"only a draft roster can be discarded (this one is {roster['status']})",
                code="roster_locked",
            )
        conn.execute("DELETE FROM orchestra_roster_lines WHERE roster_id = ?", (int(roster["id"]),))
        conn.execute("DELETE FROM orchestra_rosters WHERE id = ?", (int(roster["id"]),))
        audit.record(
            conn,
            actor,
            "orchestra.roster_delete",
            "orchestra_roster",
            int(roster["id"]),
            {"performance_id": performance_id},
        )
    return {"performance_id": performance_id, "deleted": True}


# -------------------------------------------------------------------- parts


def _part_view(conn: sqlite3.Connection, part_id: int) -> dict[str, Any]:
    row = conn.execute(
        """
        SELECT mp.*, p.code AS production_code,
               (SELECT COUNT(*) FROM music_part_issues i
                 WHERE i.part_id = mp.id AND i.status = 'out') AS out_count,
               (SELECT COUNT(*) FROM music_part_issues i
                 WHERE i.part_id = mp.id AND i.status = 'lost') AS lost_count,
               (SELECT COALESCE(SUM(charge_cents), 0) FROM music_part_issues i
                 WHERE i.part_id = mp.id) AS charges_cents
          FROM music_parts mp
          JOIN productions p ON p.id = mp.production_id
         WHERE mp.id = ?
        """,
        (part_id,),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"music part #{part_id} not found", code="part_not_found")
    result = row_dict(row)
    result = require_not_none(result, "result")
    result["available"] = (
        int(result["copies"]) - int(result["out_count"]) - int(result["lost_count"])
    )
    return result


def get_part(conn: sqlite3.Connection, production_code: str, code: str) -> dict[str, Any]:
    """Fetch one music part set by production and code."""
    production = productions.get_production(conn, production_code)
    row = conn.execute(
        "SELECT id FROM music_parts WHERE production_id = ? AND code = ?",
        (int(production["id"]), clean_code(code, "part code")),
    ).fetchone()
    if row is None:
        raise NotFoundError(
            f"music part {code} not found in {production['code']}", code="part_not_found"
        )
    return _part_view(conn, int(row["id"]))


def add_part(
    conn: sqlite3.Connection,
    actor: str,
    production_code: str,
    *,
    code: str,
    title: str,
    instrument: str = "",
    copies: int = 1,
    hire_fee_cents: int = 0,
    replacement_cents: int = 0,
) -> dict[str, Any]:
    """Register a hired music part set for a production."""
    with mutate(conn):
        production = productions.get_production(conn, production_code)
        part_code = clean_code(code, "part code")
        bounded_int(copies, "copies", minimum=1, maximum=500)
        bounded_int(hire_fee_cents, "hire fee", minimum=0, maximum=MAX_FEE_CENTS)
        bounded_int(replacement_cents, "replacement", minimum=0, maximum=MAX_FEE_CENTS)
        clash = conn.execute(
            "SELECT id FROM music_parts WHERE production_id = ? AND code = ?",
            (int(production["id"]), part_code),
        ).fetchone()
        if clash is not None:
            raise ConflictError(
                f"music part {part_code} already exists in {production['code']}",
                code="part_exists",
            )
        cursor = conn.execute(
            "INSERT INTO music_parts (production_id, code, title, instrument,"
            " copies, hire_fee_cents, replacement_cents)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                int(production["id"]),
                part_code,
                clean_text(title, "title"),
                _instrument(instrument) if instrument else "",
                copies,
                hire_fee_cents,
                replacement_cents,
            ),
        )
        part_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "orchestra.part_add",
            "music_part",
            part_id,
            {"production": production["code"], "code": part_code, "copies": copies},
        )
    return _part_view(conn, part_id)


def list_parts(conn: sqlite3.Connection, production_code: str) -> list[dict[str, Any]]:
    """List a production's music parts with availability."""
    production = productions.get_production(conn, production_code)
    rows = conn.execute(
        "SELECT id FROM music_parts WHERE production_id = ? ORDER BY code",
        (int(production["id"]),),
    ).fetchall()
    return [_part_view(conn, int(row["id"])) for row in rows]


def issue_part(
    conn: sqlite3.Connection,
    actor: str,
    production_code: str,
    code: str,
    person_code: str,
    *,
    issued_on: str,
    due_on: str | None = None,
) -> dict[str, Any]:
    """Issue one copy of a part to a player."""
    with mutate(conn):
        part = get_part(conn, production_code, code)
        if part["status"] != "held":
            raise StateError(f"music part {part['code']} has been returned", code="part_returned")
        if int(part["available"]) <= 0:
            raise StateError(
                f"all {part['copies']} copies of {part['code']} are out or lost",
                code="no_copies",
            )
        person = people.get_person(conn, person_code)
        issued = parse_date(issued_on, "issued_on")
        due = parse_date(due_on, "due_on") if due_on else None
        if due is not None and due < issued:
            raise ValidationError("due_on is before issued_on", code="bad_range")
        cursor = conn.execute(
            "INSERT INTO music_part_issues (part_id, person_id, issued_on, due_on)"
            " VALUES (?, ?, ?, ?)",
            (
                int(part["id"]),
                int(person["id"]),
                issued.isoformat(),
                due.isoformat() if due else None,
            ),
        )
        issue_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "orchestra.part_issue",
            "music_part",
            int(part["id"]),
            {"code": part["code"], "person": person["code"]},
        )
    result = _part_view(conn, int(part["id"]))
    result["issue_id"] = issue_id
    return result


def _close_issue(
    conn: sqlite3.Connection,
    actor: str,
    issue_id: int,
    *,
    status: str,
    on: str,
) -> dict[str, Any]:
    with mutate(conn):
        row = conn.execute(
            "SELECT i.*, mp.code AS part_code, mp.replacement_cents,"
            " pe.code AS person_code FROM music_part_issues i"
            " JOIN music_parts mp ON mp.id = i.part_id"
            " JOIN people pe ON pe.id = i.person_id WHERE i.id = ?",
            (issue_id,),
        ).fetchone()
        if row is None:
            raise NotFoundError(f"part issue #{issue_id} not found", code="issue_not_found")
        if row["status"] != "out":
            raise StateError(
                f"part issue #{issue_id} is already {row['status']}", code="issue_closed"
            )
        day = parse_date(on, "on")
        if day.isoformat() < str(row["issued_on"]):
            raise ValidationError("closing date is before the issue date", code="bad_range")
        charge = int(row["replacement_cents"]) if status == "lost" else 0
        conn.execute(
            "UPDATE music_part_issues SET status = ?, returned_on = ?,"
            " charge_cents = ? WHERE id = ?",
            (status, day.isoformat(), charge, issue_id),
        )
        audit.record(
            conn,
            actor,
            f"orchestra.part_{status}",
            "music_part",
            int(row["part_id"]),
            {"code": row["part_code"], "person": row["person_code"], "charge_cents": charge},
        )
    result = _part_view(conn, int(row["part_id"]))
    result["issue_id"] = issue_id
    result["charge_cents"] = charge
    return result


def return_part(
    conn: sqlite3.Connection, actor: str, issue_id: int, *, returned_on: str
) -> dict[str, Any]:
    """Take a part copy back from a player."""
    return _close_issue(conn, actor, issue_id, status="returned", on=returned_on)


def lose_part(
    conn: sqlite3.Connection, actor: str, issue_id: int, *, lost_on: str
) -> dict[str, Any]:
    """Declare a part copy lost; the replacement charge applies."""
    return _close_issue(conn, actor, issue_id, status="lost", on=lost_on)


def return_part_set(
    conn: sqlite3.Connection, actor: str, production_code: str, code: str
) -> dict[str, Any]:
    """Return the whole set to the hire library (nothing still out)."""
    with mutate(conn):
        part = get_part(conn, production_code, code)
        if part["status"] != "held":
            raise StateError(f"music part {part['code']} is already returned", code="part_returned")
        if int(part["out_count"]):
            raise StateError(
                f"{part['out_count']} copy(ies) of {part['code']} are still out",
                code="copies_out",
            )
        conn.execute("UPDATE music_parts SET status = 'returned' WHERE id = ?", (int(part["id"]),))
        audit.record(
            conn,
            actor,
            "orchestra.part_set_return",
            "music_part",
            int(part["id"]),
            {"code": part["code"], "lost": int(part["lost_count"])},
        )
    return _part_view(conn, int(part["id"]))


def parts_out(conn: sqlite3.Connection, *, as_of: str | None = None) -> list[dict[str, Any]]:
    """Part copies currently out, flagging overdue ones."""
    day = parse_date(as_of, "as_of").isoformat() if as_of else None
    rows = conn.execute(
        """
        SELECT i.*, mp.code AS part_code, mp.title, pr.code AS production_code,
               pe.code AS person_code, pe.name AS person_name
          FROM music_part_issues i
          JOIN music_parts mp ON mp.id = i.part_id
          JOIN productions pr ON pr.id = mp.production_id
          JOIN people pe ON pe.id = i.person_id
         WHERE i.status = 'out'
         ORDER BY i.due_on IS NULL, i.due_on, i.id
        """
    ).fetchall()
    result = rows_list(rows)
    for row in result:
        row["overdue"] = bool(day and row["due_on"] and str(row["due_on"]) < day)
    return result


# ------------------------------------------------------------------ reports


def production_report(conn: sqlite3.Connection, production_code: str) -> dict[str, Any]:
    """Pit cost for a production: chairs, rosters, parts hire."""
    production = productions.get_production(conn, production_code)
    chairs = list_chairs(conn, production_code, include_cut=True)
    rosters = conn.execute(
        """
        SELECT r.id, r.performance_id, r.status, pf.starts_at,
               COALESCE(SUM(l.total_cents), 0) AS total_cents,
               SUM(CASE WHEN l.kind = 'vacant' THEN 1 ELSE 0 END) AS vacant,
               COUNT(l.id) AS lines
          FROM orchestra_rosters r
          JOIN performances pf ON pf.id = r.performance_id
          LEFT JOIN orchestra_roster_lines l ON l.roster_id = r.id
         WHERE pf.production_id = ?
         GROUP BY r.id ORDER BY pf.starts_at, r.id
        """,
        (int(production["id"]),),
    ).fetchall()
    parts = list_parts(conn, production_code)
    roster_rows = rows_list(rosters)
    by_status: dict[str, int] = {}
    for roster in roster_rows:
        by_status[str(roster["status"])] = by_status.get(str(roster["status"]), 0) + int(
            roster["total_cents"]
        )
    return {
        "production_code": production["code"],
        "chairs": len([c for c in chairs if c["status"] == "active"]),
        "sections": sorted({str(c["instrument"]) for c in chairs if c["status"] == "active"}),
        "full_pit_cost_cents": sum(
            int(c["performance_cost_cents"]) for c in chairs if c["status"] == "active"
        ),
        "rosters": roster_rows,
        "roster_cost_by_status": by_status,
        "parts_hire_cents": sum(int(p["hire_fee_cents"]) for p in parts),
        "parts_charges_cents": sum(int(p["charges_cents"]) for p in parts),
        "parts_out": sum(int(p["out_count"]) for p in parts),
    }


def player_statement(conn: sqlite3.Connection, person_code: str) -> dict[str, Any]:
    """What a player has earned across confirmed/paid rosters."""
    person = people.get_person(conn, person_code)
    rows = conn.execute(
        """
        SELECT l.*, c.instrument, c.chair_no, r.status AS roster_status,
               r.performance_id, pf.starts_at, pr.code AS production_code
          FROM orchestra_roster_lines l
          JOIN orchestra_chairs c ON c.id = l.chair_id
          JOIN orchestra_rosters r ON r.id = l.roster_id
          JOIN performances pf ON pf.id = r.performance_id
          JOIN productions pr ON pr.id = pf.production_id
         WHERE l.person_id = ?
         ORDER BY pf.starts_at, l.id
        """,
        (int(person["id"]),),
    ).fetchall()
    lines = rows_list(rows)
    earned = [line for line in lines if line["roster_status"] in ("confirmed", "paid")]
    return {
        "person_code": person["code"],
        "person_name": person["name"],
        "performances": len(earned),
        "as_deputy": sum(1 for line in earned if line["kind"] == "deputy"),
        "earned_cents": sum(int(line["total_cents"]) for line in earned),
        "paid_cents": sum(
            int(line["total_cents"]) for line in earned if line["roster_status"] == "paid"
        ),
        "lines": lines,
    }


def vacancy_report(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    """Vacant chairs on draft/confirmed rosters, soonest first."""
    rows = conn.execute(
        """
        SELECT r.performance_id, r.status AS roster_status, pf.starts_at,
               pr.code AS production_code, c.instrument, c.chair_no,
               c.is_principal
          FROM orchestra_roster_lines l
          JOIN orchestra_rosters r ON r.id = l.roster_id
          JOIN orchestra_chairs c ON c.id = l.chair_id
          JOIN performances pf ON pf.id = r.performance_id
          JOIN productions pr ON pr.id = pf.production_id
         WHERE l.kind = 'vacant' AND r.status IN ('draft', 'confirmed')
         ORDER BY pf.starts_at, c.instrument, c.chair_no
        """
    ).fetchall()
    result = rows_list(rows)
    for row in result:
        row["is_principal"] = bool(row["is_principal"])
    return result
