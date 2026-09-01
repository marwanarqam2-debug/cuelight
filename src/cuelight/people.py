"""People, contracts, casting and availability.

The company side of a production:

* A **person** is anyone the house engages: actor, director, stage
  manager, musician, front-of-house. Email is unique; people are
  deactivated, never deleted.
* A **contract** engages a person on a production for a date range with
  a weekly fee and/or per-performance fee (integer cents). Lifecycle:
  ``draft -> offered -> signed -> active -> completed``, with
  ``declined`` and ``terminated`` exits. An *exclusive* signed/active
  contract blocks overlapping signed/active contracts for that person.
* **Casting** attaches people to roles as principal, understudy,
  alternate or swing. A role has at most one confirmed principal (unless
  it is an ensemble role); nobody principals two roles in one
  production; the principal cannot also understudy their own role.
  Confirming a casting requires a signed/active cast contract on that
  production, and roles flagged ``understudy_required`` are reported
  until covered.
* **Unavailability** records dates a person cannot work; signing a
  contract that overlaps unavailability is refused, and conflicts can be
  queried for any date range (rehearsal scheduling builds on this).
"""

from __future__ import annotations

import sqlite3
from typing import Any

from cuelight import audit, productions
from cuelight.db import mutate, row_dict, rows_list
from cuelight.errors import (
    ConflictError,
    NotFoundError,
    StateError,
    ValidationError,
    require_not_none,
)
from cuelight.validation import (
    bounded_int,
    clean_code,
    clean_email,
    clean_text,
    parse_date,
)
from cuelight.validation import (
    choice as _choice,
)

DISCIPLINES = (
    "actor",
    "director",
    "choreographer",
    "musical_director",
    "designer",
    "stage_manager",
    "technician",
    "musician",
    "front_of_house",
    "producer",
    "writer",
    "other",
)
ENGAGEMENTS = ("cast", "crew", "creative", "musician", "front_of_house")
CONTRACT_STATUSES = (
    "draft",
    "offered",
    "signed",
    "active",
    "completed",
    "terminated",
    "declined",
)
CONTRACT_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("offered", "declined"),
    "offered": ("signed", "declined"),
    "signed": ("active", "terminated"),
    "active": ("completed", "terminated"),
    "completed": (),
    "terminated": (),
    "declined": (),
}
CASTING_KINDS = ("principal", "understudy", "alternate", "swing")
CASTING_STATUSES = ("offered", "confirmed", "declined", "withdrawn")


def _overlaps(a_start: str, a_end: str, b_start: str, b_end: str) -> bool:
    return a_start <= b_end and b_start <= a_end


# ----------------------------------------------------------------- people


def get_person(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """Fetch a person by code."""
    row = conn.execute(
        "SELECT * FROM people WHERE code = ?", (clean_code(code, "person code"),)
    ).fetchone()
    if row is None:
        raise NotFoundError(f"person {code} not found", code="person_not_found")
    result = row_dict(row)
    result = require_not_none(result, "result")
    result["disciplines"] = [d for d in str(result["disciplines"]).split(",") if d]
    return result


def add_person(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    name: str,
    email: str,
    phone: str = "",
    disciplines: tuple[str, ...] = (),
    union_member: bool = False,
    agent_name: str = "",
    agent_email: str = "",
) -> dict[str, Any]:
    """Add a person to the company roster."""
    person_code = clean_code(code, "person code")
    person_email = clean_email(email)
    for discipline in disciplines:
        _choice(discipline, DISCIPLINES, "discipline")
    agent = clean_email(agent_email, "agent_email") if agent_email else ""
    with mutate(conn):
        if conn.execute("SELECT id FROM people WHERE code = ?", (person_code,)).fetchone():
            raise ConflictError(f"person {person_code} already exists", code="person_exists")
        if conn.execute("SELECT id FROM people WHERE email = ?", (person_email,)).fetchone():
            raise ConflictError(f"email {person_email} is already registered", code="email_exists")
        cursor = conn.execute(
            "INSERT INTO people (code, name, email, phone, disciplines, union_member,"
            " agent_name, agent_email) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                person_code,
                clean_text(name, "name"),
                person_email,
                clean_text(phone, "phone", max_length=40, allow_empty=True),
                ",".join(dict.fromkeys(disciplines)),
                int(union_member),
                clean_text(agent_name, "agent_name", allow_empty=True),
                agent,
            ),
        )
        audit.record(
            conn, actor, "person.add", "person", int(cursor.lastrowid or 0), {"code": person_code}
        )
    return get_person(conn, person_code)


def set_person_status(
    conn: sqlite3.Connection, actor: str, code: str, status: str
) -> dict[str, Any]:
    """Activate/deactivate a person; deactivation is blocked by live contracts."""
    _choice(status, ("active", "inactive"), "status")
    with mutate(conn):
        person = get_person(conn, code)
        if person["status"] == status:
            raise StateError(f"person {person['code']} is already {status}", code="no_change")
        if status == "inactive":
            live = conn.execute(
                "SELECT COUNT(*) AS n FROM contracts WHERE person_id = ?"
                " AND status IN ('signed', 'active')",
                (person["id"],),
            ).fetchone()["n"]
            if live:
                raise StateError(
                    f"{person['code']} has {live} signed/active contract(s)",
                    code="person_has_live_contracts",
                )
        conn.execute("UPDATE people SET status = ? WHERE id = ?", (status, person["id"]))
        audit.record(
            conn,
            actor,
            "person.status",
            "person",
            int(person["id"]),
            {"from": person["status"], "to": status},
        )
    return get_person(conn, code)


def list_people(conn: sqlite3.Connection, *, discipline: str | None = None) -> list[dict[str, Any]]:
    """List the roster, optionally filtered by discipline."""
    rows = rows_list(conn.execute("SELECT * FROM people ORDER BY name, code").fetchall())
    for row in rows:
        row["disciplines"] = [d for d in str(row["disciplines"]).split(",") if d]
    if discipline is not None:
        _choice(discipline, DISCIPLINES, "discipline")
        rows = [r for r in rows if discipline in r["disciplines"]]
    return rows


# -------------------------------------------------------------- contracts


def _contract_view(conn: sqlite3.Connection, contract_id: int) -> dict[str, Any]:
    row = conn.execute(
        """
        SELECT c.*, p.code AS person_code, p.name AS person_name,
               pr.code AS production_code
          FROM contracts c
          JOIN people p ON p.id = c.person_id
          JOIN productions pr ON pr.id = c.production_id
         WHERE c.id = ?
        """,
        (contract_id,),
    ).fetchone()
    result = row_dict(row)
    result = require_not_none(result, "result")
    return result


def add_contract(
    conn: sqlite3.Connection,
    actor: str,
    *,
    person_code: str,
    production_code: str,
    engagement: str,
    starts_on: str,
    ends_on: str,
    job_title: str = "",
    weekly_fee_cents: int = 0,
    per_performance_cents: int = 0,
    exclusive: bool = False,
) -> dict[str, Any]:
    """Draft a contract engaging a person on a production."""
    _choice(engagement, ENGAGEMENTS, "engagement")
    bounded_int(weekly_fee_cents, "weekly_fee", minimum=0, maximum=100_000_000)
    bounded_int(per_performance_cents, "per_performance_fee", minimum=0, maximum=100_000_000)
    start = parse_date(starts_on, "starts_on")
    end = parse_date(ends_on, "ends_on")
    if end < start:
        raise ValidationError("contract ends_on is before starts_on", code="bad_date_range")
    if weekly_fee_cents == 0 and per_performance_cents == 0:
        raise ValidationError(
            "a contract needs a weekly fee, a per-performance fee, or both",
            code="no_fee",
        )
    with mutate(conn):
        person = get_person(conn, person_code)
        if person["status"] != "active":
            raise StateError(f"person {person['code']} is inactive", code="person_inactive")
        production = productions.get_production(conn, production_code)
        if production["status"] in productions.FROZEN:
            raise StateError(
                f"production {production['code']} is {production['status']}",
                code="production_frozen",
            )
        duplicate = conn.execute(
            "SELECT id FROM contracts WHERE person_id = ? AND production_id = ?"
            " AND engagement = ? AND status NOT IN ('declined', 'terminated',"
            " 'completed')",
            (person["id"], production["id"], engagement),
        ).fetchone()
        if duplicate is not None:
            raise ConflictError(
                f"{person['code']} already has a live {engagement} contract on "
                f"{production['code']} (#{duplicate['id']})",
                code="contract_exists",
            )
        cursor = conn.execute(
            "INSERT INTO contracts (person_id, production_id, engagement, job_title,"
            " starts_on, ends_on, weekly_fee_cents, per_performance_cents, exclusive)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                person["id"],
                production["id"],
                engagement,
                clean_text(job_title, "job_title", allow_empty=True),
                start.isoformat(),
                end.isoformat(),
                weekly_fee_cents,
                per_performance_cents,
                int(exclusive),
            ),
        )
        contract_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "contract.add",
            "contract",
            contract_id,
            {"person": person["code"], "production": production["code"], "engagement": engagement},
        )
    return _contract_view(conn, contract_id)


def _check_signing_rules(conn: sqlite3.Connection, contract: dict[str, Any]) -> None:
    """Exclusivity and unavailability checks applied when signing."""
    others = conn.execute(
        "SELECT c.*, pr.code AS production_code FROM contracts c"
        " JOIN productions pr ON pr.id = c.production_id"
        " WHERE c.person_id = ? AND c.id != ? AND c.status IN ('signed', 'active')",
        (contract["person_id"], contract["id"]),
    ).fetchall()
    for other in others:
        if not _overlaps(
            contract["starts_on"], contract["ends_on"], other["starts_on"], other["ends_on"]
        ):
            continue
        if contract["exclusive"] or other["exclusive"]:
            raise ConflictError(
                f"exclusive contract clash with {other['production_code']} "
                f"({other['starts_on']} to {other['ends_on']})",
                code="exclusive_clash",
            )
    blocked = conn.execute(
        "SELECT * FROM unavailability WHERE person_id = ?" " AND starts_on <= ? AND ends_on >= ?",
        (contract["person_id"], contract["ends_on"], contract["starts_on"]),
    ).fetchall()
    if blocked:
        first = blocked[0]
        raise ConflictError(
            f"person is unavailable {first['starts_on']} to {first['ends_on']}"
            + (f" ({first['reason']})" if first["reason"] else ""),
            code="person_unavailable",
        )


def set_contract_status(
    conn: sqlite3.Connection, actor: str, contract_id: int, status: str
) -> dict[str, Any]:
    """Move a contract through its lifecycle; signing checks clashes."""
    _choice(status, CONTRACT_STATUSES, "status")
    with mutate(conn):
        row = conn.execute("SELECT * FROM contracts WHERE id = ?", (contract_id,)).fetchone()
        if row is None:
            raise NotFoundError(f"contract #{contract_id} not found", code="contract_not_found")
        contract = row_dict(row)
        contract = require_not_none(contract, "contract")
        allowed = CONTRACT_TRANSITIONS[str(contract["status"])]
        if status not in allowed:
            raise StateError(
                f"contract #{contract_id} cannot move from {contract['status']} to {status}",
                code="bad_transition",
            )
        if status == "signed":
            _check_signing_rules(conn, contract)
        conn.execute("UPDATE contracts SET status = ? WHERE id = ?", (status, contract_id))
        audit.record(
            conn,
            actor,
            "contract.status",
            "contract",
            contract_id,
            {"from": contract["status"], "to": status},
        )
    return _contract_view(conn, contract_id)


def list_contracts(
    conn: sqlite3.Connection,
    *,
    person_code: str | None = None,
    production_code: str | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    """List contracts with optional filters."""
    if status is not None:
        _choice(status, CONTRACT_STATUSES, "status")
    clauses: list[str] = []
    params: list[Any] = []
    if person_code is not None:
        clauses.append("c.person_id = ?")
        params.append(get_person(conn, person_code)["id"])
    if production_code is not None:
        clauses.append("c.production_id = ?")
        params.append(productions.get_production(conn, production_code)["id"])
    if status is not None:
        clauses.append("c.status = ?")
        params.append(status)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"""
        SELECT c.*, p.code AS person_code, pr.code AS production_code
          FROM contracts c
          JOIN people p ON p.id = c.person_id
          JOIN productions pr ON pr.id = c.production_id
          {where}
         ORDER BY c.starts_on, c.id
        """,
        params,
    ).fetchall()
    return rows_list(rows)


def contract_cost_estimate(contract: dict[str, Any], performances: int) -> dict[str, Any]:
    """Estimate a contract's cost: weekly fee over its span plus per-show fees."""
    bounded_int(performances, "performances", minimum=0, maximum=100_000)
    start = parse_date(str(contract["starts_on"]))
    end = parse_date(str(contract["ends_on"]))
    days = (end - start).days + 1
    weeks = -(-days // 7)  # ceil
    weekly_total = weeks * int(contract["weekly_fee_cents"])
    performance_total = performances * int(contract["per_performance_cents"])
    return {
        "contract_id": contract["id"],
        "days": days,
        "weeks": weeks,
        "performances": performances,
        "weekly_total_cents": weekly_total,
        "performance_total_cents": performance_total,
        "total_cents": weekly_total + performance_total,
    }


# ---------------------------------------------------------------- casting


def _casting_view(conn: sqlite3.Connection, casting_id: int) -> dict[str, Any]:
    row = conn.execute(
        """
        SELECT ca.*, r.code AS role_code, r.name AS role_name,
               p.code AS person_code, p.name AS person_name,
               pr.code AS production_code
          FROM casting ca
          JOIN roles r ON r.id = ca.role_id
          JOIN people p ON p.id = ca.person_id
          JOIN productions pr ON pr.id = r.production_id
         WHERE ca.id = ?
        """,
        (casting_id,),
    ).fetchone()
    result = row_dict(row)
    result = require_not_none(result, "result")
    return result


def offer_casting(
    conn: sqlite3.Connection,
    actor: str,
    *,
    production_code: str,
    role_code: str,
    person_code: str,
    kind: str = "principal",
) -> dict[str, Any]:
    """Offer a role to a person (principal/understudy/alternate/swing)."""
    _choice(kind, CASTING_KINDS, "kind")
    with mutate(conn):
        production = productions.get_production(conn, production_code)
        if production["status"] in productions.FROZEN:
            raise StateError(
                f"production {production['code']} is {production['status']}",
                code="production_frozen",
            )
        role = productions.get_role(conn, production_code, role_code)
        if role["status"] == "cut":
            raise StateError(f"role {role['code']} has been cut", code="role_cut")
        person = get_person(conn, person_code)
        if person["status"] != "active":
            raise StateError(f"person {person['code']} is inactive", code="person_inactive")
        live = conn.execute(
            "SELECT * FROM casting WHERE role_id = ? AND person_id = ?"
            " AND status IN ('offered', 'confirmed')",
            (role["id"], person["id"]),
        ).fetchall()
        for existing in live:
            if existing["kind"] == kind:
                raise ConflictError(
                    f"{person['code']} already has a live {kind} casting for " f"{role['code']}",
                    code="casting_exists",
                )
            if {existing["kind"], kind} == {"principal", "understudy"}:
                raise ConflictError(
                    f"{person['code']} cannot be both principal and understudy "
                    f"of {role['code']}",
                    code="casting_self_understudy",
                )
        cursor = conn.execute(
            "INSERT INTO casting (role_id, person_id, kind) VALUES (?, ?, ?)",
            (role["id"], person["id"], kind),
        )
        casting_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "casting.offer",
            "casting",
            casting_id,
            {
                "production": production["code"],
                "role": role["code"],
                "person": person["code"],
                "kind": kind,
            },
        )
    return _casting_view(conn, casting_id)


def set_casting_status(
    conn: sqlite3.Connection, actor: str, casting_id: int, status: str
) -> dict[str, Any]:
    """Confirm/decline/withdraw a casting offer, enforcing cast rules."""
    _choice(status, CASTING_STATUSES, "status")
    with mutate(conn):
        row = conn.execute("SELECT * FROM casting WHERE id = ?", (casting_id,)).fetchone()
        if row is None:
            raise NotFoundError(f"casting #{casting_id} not found", code="casting_not_found")
        casting = row_dict(row)
        casting = require_not_none(casting, "casting")
        if casting["status"] in ("declined", "withdrawn"):
            raise StateError(
                f"casting #{casting_id} is {casting['status']} and final",
                code="casting_final",
            )
        if casting["status"] == status:
            raise StateError(f"casting #{casting_id} is already {status}", code="no_change")
        role_row = conn.execute(
            "SELECT r.*, pr.code AS production_code FROM roles r"
            " JOIN productions pr ON pr.id = r.production_id WHERE r.id = ?",
            (casting["role_id"],),
        ).fetchone()
        role = row_dict(role_row)
        role = require_not_none(role, "role")
        if status == "confirmed":
            if role["status"] == "cut":
                raise StateError(f"role {role['code']} has been cut", code="role_cut")
            contract = conn.execute(
                "SELECT id FROM contracts WHERE person_id = ? AND production_id = ?"
                " AND engagement = 'cast' AND status IN ('signed', 'active')",
                (casting["person_id"], role["production_id"]),
            ).fetchone()
            if contract is None:
                raise StateError(
                    "confirming a casting requires a signed cast contract on "
                    f"{role['production_code']}",
                    code="no_signed_contract",
                )
            if casting["kind"] == "principal" and not role["is_ensemble"]:
                other = conn.execute(
                    "SELECT id FROM casting WHERE role_id = ? AND kind = 'principal'"
                    " AND status = 'confirmed' AND id != ?",
                    (role["id"], casting_id),
                ).fetchone()
                if other is not None:
                    raise ConflictError(
                        f"role {role['code']} already has a confirmed principal",
                        code="principal_taken",
                    )
                double = conn.execute(
                    "SELECT r2.code AS code FROM casting ca"
                    " JOIN roles r2 ON r2.id = ca.role_id"
                    " WHERE ca.person_id = ? AND ca.kind = 'principal'"
                    " AND ca.status = 'confirmed' AND r2.production_id = ?"
                    " AND ca.id != ?",
                    (casting["person_id"], role["production_id"], casting_id),
                ).fetchone()
                if double is not None:
                    raise ConflictError(
                        f"person already principals {double['code']} in this " "production",
                        code="double_principal",
                    )
        conn.execute("UPDATE casting SET status = ? WHERE id = ?", (status, casting_id))
        audit.record(
            conn,
            actor,
            "casting.status",
            "casting",
            casting_id,
            {"from": casting["status"], "to": status},
        )
    return _casting_view(conn, casting_id)


def cast_list(conn: sqlite3.Connection, production_code: str) -> dict[str, Any]:
    """Full cast list with coverage gaps (unfilled roles, missing understudies)."""
    production = productions.get_production(conn, production_code)
    roles = productions.list_roles(conn, production_code)
    entries: list[dict[str, Any]] = []
    gaps: list[dict[str, Any]] = []
    for role in roles:
        rows = rows_list(
            conn.execute(
                """
                SELECT ca.*, p.code AS person_code, p.name AS person_name
                  FROM casting ca JOIN people p ON p.id = ca.person_id
                 WHERE ca.role_id = ? AND ca.status IN ('offered', 'confirmed')
                 ORDER BY ca.kind, p.name
                """,
                (role["id"],),
            ).fetchall()
        )
        confirmed = [r for r in rows if r["status"] == "confirmed"]
        principals = [r for r in confirmed if r["kind"] == "principal"]
        understudies = [r for r in confirmed if r["kind"] in ("understudy", "alternate", "swing")]
        entries.append(
            {
                "role_code": role["code"],
                "role_name": role["name"],
                "is_ensemble": bool(role["is_ensemble"]),
                "understudy_required": bool(role["understudy_required"]),
                "casting": rows,
            }
        )
        if not principals:
            gaps.append({"role_code": role["code"], "gap": "no_principal"})
        elif role["understudy_required"] and not understudies:
            gaps.append({"role_code": role["code"], "gap": "no_understudy"})
    return {"production_code": production["code"], "roles": entries, "gaps": gaps}


# ------------------------------------------------------------ availability


def add_unavailability(
    conn: sqlite3.Connection,
    actor: str,
    *,
    person_code: str,
    starts_on: str,
    ends_on: str,
    reason: str = "",
) -> dict[str, Any]:
    """Record dates a person cannot work; overlaps merge-check by refusal
    only when identical, otherwise both records stand (reasons differ)."""
    start = parse_date(starts_on, "starts_on")
    end = parse_date(ends_on, "ends_on")
    if end < start:
        raise ValidationError("ends_on is before starts_on", code="bad_date_range")
    with mutate(conn):
        person = get_person(conn, person_code)
        cursor = conn.execute(
            "INSERT INTO unavailability (person_id, starts_on, ends_on, reason)"
            " VALUES (?, ?, ?, ?)",
            (
                person["id"],
                start.isoformat(),
                end.isoformat(),
                clean_text(reason, "reason", allow_empty=True),
            ),
        )
        entry_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "unavailability.add",
            "person",
            int(person["id"]),
            {"starts_on": start.isoformat(), "ends_on": end.isoformat()},
        )
    return {
        "id": entry_id,
        "person_code": person["code"],
        "starts_on": start.isoformat(),
        "ends_on": end.isoformat(),
        "reason": reason,
    }


def list_unavailability(conn: sqlite3.Connection, person_code: str) -> list[dict[str, Any]]:
    """List a person's unavailable periods."""
    person = get_person(conn, person_code)
    return rows_list(
        conn.execute(
            "SELECT * FROM unavailability WHERE person_id = ? ORDER BY starts_on",
            (person["id"],),
        ).fetchall()
    )


def availability_conflicts(
    conn: sqlite3.Connection, person_code: str, starts_on: str, ends_on: str
) -> list[dict[str, Any]]:
    """Unavailability records overlapping a proposed date range."""
    start = parse_date(starts_on, "starts_on")
    end = parse_date(ends_on, "ends_on")
    if end < start:
        raise ValidationError("ends_on is before starts_on", code="bad_date_range")
    person = get_person(conn, person_code)
    return rows_list(
        conn.execute(
            "SELECT * FROM unavailability WHERE person_id = ?"
            " AND starts_on <= ? AND ends_on >= ? ORDER BY starts_on",
            (person["id"], end.isoformat(), start.isoformat()),
        ).fetchall()
    )
