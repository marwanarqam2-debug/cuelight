"""Digital capture and streaming: filming, consents, release windows.

A **capture** is a filmed record of a production — archive, stream
or broadcast — with a rights window and territory it may be shown
in. It moves planned -> captured -> editing -> ready -> released
(with withdrawn as the emergency exit). Before anything can be
released, every recorded **consent** (cast, creative, musician,
young performer) must be granted: one refusal or one pending
consent blocks the release, and consent fees become due on release.

A **release** puts a ready capture on one platform for a window
inside the rights window, at a price, with the house's revenue
share in basis points. The same platform may not carry overlapping
windows of the same capture. **Sales** are recorded per day —
views, gross, refunds, platform fee — only inside the window and
never after a takedown; refunds may not exceed the gross taken so
far and the platform fee may not exceed what is left. Net is split
house/platform by the share, exact to the cent.

Reports cover consent gaps blocking release, rights windows about
to expire, per-capture and per-platform money, and fees due.
"""

from __future__ import annotations

import sqlite3
from datetime import timedelta
from typing import Any

from cuelight import audit, people, productions
from cuelight.coproduction import allocate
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

CAPTURE_KINDS = ("archive", "stream", "broadcast", "educational")
CAPTURE_STATUSES = ("planned", "captured", "editing", "ready", "released", "withdrawn")
CONSENT_KINDS = ("cast", "creative", "musician", "young_performer", "venue")
CONSENT_STATUSES = ("pending", "granted", "refused")
RELEASE_STATUSES = ("scheduled", "live", "ended", "takedown")
MAX_CENTS = 1_000_000_000

CAPTURE_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "planned": ("captured", "withdrawn"),
    "captured": ("editing", "withdrawn"),
    "editing": ("ready", "withdrawn"),
    "ready": ("released", "withdrawn"),
    "released": ("withdrawn",),
    "withdrawn": (),
}
RELEASE_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "scheduled": ("live", "takedown"),
    "live": ("ended", "takedown"),
    "ended": (),
    "takedown": (),
}


# ------------------------------------------------------------------- captures


def _capture_view(conn: sqlite3.Connection, capture_id: int) -> dict[str, Any]:
    row = conn.execute(
        """
        SELECT c.*, pr.code AS production_code, pr.title AS production_title,
               (SELECT COUNT(*) FROM capture_consents k
                 WHERE k.capture_id = c.id) AS consents,
               (SELECT COUNT(*) FROM capture_consents k
                 WHERE k.capture_id = c.id AND k.status = 'granted')
                   AS consents_granted,
               (SELECT COUNT(*) FROM capture_consents k
                 WHERE k.capture_id = c.id AND k.status != 'granted')
                   AS consents_blocking,
               (SELECT COALESCE(SUM(fee_cents), 0) FROM capture_consents k
                 WHERE k.capture_id = c.id AND k.status = 'granted')
                   AS consent_fees_cents,
               (SELECT COUNT(*) FROM capture_releases r
                 WHERE r.capture_id = c.id
                   AND r.status IN ('scheduled', 'live')) AS open_releases,
               (SELECT COALESCE(SUM(s.views), 0) FROM streaming_sales s
                 JOIN capture_releases r ON r.id = s.release_id
                 WHERE r.capture_id = c.id) AS views,
               (SELECT COALESCE(SUM(s.gross_cents - s.refunds_cents
                                     - s.platform_fee_cents), 0)
                  FROM streaming_sales s
                  JOIN capture_releases r ON r.id = s.release_id
                 WHERE r.capture_id = c.id) AS net_cents
          FROM captures c
          JOIN productions pr ON pr.id = c.production_id
         WHERE c.id = ?
        """,
        (capture_id,),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"capture #{capture_id} not found", code="capture_not_found")
    result = row_dict(row)
    result = require_not_none(result, "result")
    return result


def get_capture(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """Fetch one capture by code."""
    row = conn.execute(
        "SELECT id FROM captures WHERE code = ?", (clean_code(code, "capture code"),)
    ).fetchone()
    if row is None:
        raise NotFoundError(f"capture {code} not found", code="capture_not_found")
    return _capture_view(conn, int(row["id"]))


def add_capture(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    production_code: str,
    kind: str = "stream",
    performance_id: int | None = None,
    capture_on: str | None = None,
    rights_from: str,
    rights_to: str,
    territory: str = "worldwide",
    capture_cost_cents: int = 0,
    notes: str = "",
) -> dict[str, Any]:
    """Plan a capture with its rights window."""
    _choice(kind, CAPTURE_KINDS, "kind")
    capture_code = clean_code(code, "capture code")
    with mutate(conn):
        production = productions.get_production(conn, production_code)
        start = parse_date(rights_from, "rights_from")
        end = parse_date(rights_to, "rights_to")
        if end < start:
            raise ValidationError("rights_to is before rights_from", code="bad_range")
        filmed = parse_date(capture_on, "capture_on") if capture_on else None
        if filmed and filmed > end:
            raise ValidationError("capture date is after the rights window", code="bad_dates")
        bounded_int(capture_cost_cents, "capture cost", minimum=0, maximum=MAX_CENTS)
        if performance_id is not None:
            perf = conn.execute(
                "SELECT production_id FROM performances WHERE id = ?", (performance_id,)
            ).fetchone()
            if perf is None:
                raise NotFoundError(
                    f"performance #{performance_id} not found", code="performance_not_found"
                )
            if int(perf["production_id"]) != int(production["id"]):
                raise ValidationError(
                    "performance belongs to a different production", code="wrong_production"
                )
        if conn.execute("SELECT id FROM captures WHERE code = ?", (capture_code,)).fetchone():
            raise ConflictError(f"capture {capture_code} already exists", code="capture_exists")
        cursor = conn.execute(
            "INSERT INTO captures (code, production_id, performance_id,"
            " kind, capture_on, rights_from, rights_to, territory,"
            " capture_cost_cents, notes) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                capture_code,
                int(production["id"]),
                performance_id,
                kind,
                filmed.isoformat() if filmed else None,
                start.isoformat(),
                end.isoformat(),
                clean_text(territory, "territory"),
                capture_cost_cents,
                clean_text(notes, "notes", allow_empty=True, max_length=500),
            ),
        )
        capture_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "capture.add",
            "capture",
            capture_id,
            {"code": capture_code, "production": production["code"], "kind": kind},
        )
    return _capture_view(conn, capture_id)


def set_capture_status(
    conn: sqlite3.Connection,
    actor: str,
    code: str,
    status: str,
    *,
    capture_on: str | None = None,
) -> dict[str, Any]:
    """Advance a capture; releasing needs every consent granted.

    Withdrawing a released capture takes down its open releases in
    the same transaction — a withdrawn film must not stay on sale.
    """
    _choice(status, CAPTURE_STATUSES, "status")
    with mutate(conn):
        capture = get_capture(conn, code)
        current = str(capture["status"])
        if status not in CAPTURE_TRANSITIONS[current]:
            raise StateError(f"capture cannot go from {current} to {status}", code="bad_transition")
        filmed = parse_date(capture_on, "capture_on") if capture_on else None
        if status == "captured" and filmed is None and not capture["capture_on"]:
            raise ValidationError("marking captured needs the capture date", code="date_required")
        if status == "released":
            if int(capture["consents"]) == 0:
                raise StateError(
                    "no consents recorded; nothing may be released", code="no_consents"
                )
            if int(capture["consents_blocking"]) > 0:
                raise StateError(
                    f"{capture['consents_blocking']} consent(s) are not granted",
                    code="consents_blocking",
                )
        if filmed:
            conn.execute(
                "UPDATE captures SET status = ?, capture_on = ? WHERE id = ?",
                (status, filmed.isoformat(), int(capture["id"])),
            )
        else:
            conn.execute(
                "UPDATE captures SET status = ? WHERE id = ?", (status, int(capture["id"]))
            )
        taken_down = 0
        if status == "withdrawn":
            cursor = conn.execute(
                "UPDATE capture_releases SET status = 'takedown'"
                " WHERE capture_id = ? AND status IN ('scheduled', 'live')",
                (int(capture["id"]),),
            )
            taken_down = cursor.rowcount
        audit.record(
            conn,
            actor,
            "capture.status",
            "capture",
            int(capture["id"]),
            {"code": capture["code"], "status": status, "releases_taken_down": taken_down},
        )
    return _capture_view(conn, int(capture["id"]))


def list_captures(
    conn: sqlite3.Connection,
    *,
    production_code: str | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    """List captures, optionally filtered."""
    clauses: list[str] = []
    params: list[Any] = []
    if production_code is not None:
        clauses.append("production_id = ?")
        params.append(int(productions.get_production(conn, production_code)["id"]))
    if status is not None:
        clauses.append("status = ?")
        params.append(_choice(status, CAPTURE_STATUSES, "status"))
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(f"SELECT id FROM captures {where} ORDER BY code", params).fetchall()
    return [_capture_view(conn, int(row["id"])) for row in rows]


# ------------------------------------------------------------------- consents


def _consent_view(conn: sqlite3.Connection, consent_id: int) -> dict[str, Any]:
    row = conn.execute(
        """
        SELECT k.*, c.code AS capture_code, p.code AS person_code,
               p.name AS person_name
          FROM capture_consents k
          JOIN captures c ON c.id = k.capture_id
          JOIN people p ON p.id = k.person_id
         WHERE k.id = ?
        """,
        (consent_id,),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"consent #{consent_id} not found", code="consent_not_found")
    result = row_dict(row)
    result = require_not_none(result, "result")
    return result


def add_consent(
    conn: sqlite3.Connection,
    actor: str,
    capture_code: str,
    person_code: str,
    *,
    kind: str = "cast",
    fee_cents: int = 0,
) -> dict[str, Any]:
    """Record that a person's consent is needed (starts pending)."""
    _choice(kind, CONSENT_KINDS, "kind")
    with mutate(conn):
        capture = get_capture(conn, capture_code)
        if capture["status"] in ("released", "withdrawn"):
            raise StateError(
                f"capture is {capture['status']}; consents are closed", code="capture_closed"
            )
        person = people.get_person(conn, person_code)
        bounded_int(fee_cents, "fee", minimum=0, maximum=MAX_CENTS)
        if conn.execute(
            "SELECT id FROM capture_consents WHERE capture_id = ? AND person_id = ?",
            (int(capture["id"]), int(person["id"])),
        ).fetchone():
            raise ConflictError(
                f"{person['code']} already has a consent on {capture['code']}",
                code="consent_exists",
            )
        cursor = conn.execute(
            "INSERT INTO capture_consents (capture_id, person_id, kind,"
            " fee_cents) VALUES (?, ?, ?, ?)",
            (int(capture["id"]), int(person["id"]), kind, fee_cents),
        )
        consent_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "capture.consent_add",
            "capture_consent",
            consent_id,
            {"capture": capture["code"], "person": person["code"], "kind": kind},
        )
    return _consent_view(conn, consent_id)


def set_consent_status(
    conn: sqlite3.Connection,
    actor: str,
    capture_code: str,
    person_code: str,
    status: str,
    *,
    decided_on: str | None = None,
) -> dict[str, Any]:
    """Grant or refuse a consent; a refusal can be revisited, a grant
    on a released capture cannot be withdrawn here (withdraw the
    capture instead, which takes the releases down)."""
    _choice(status, CONSENT_STATUSES, "status")
    with mutate(conn):
        capture = get_capture(conn, capture_code)
        person = people.get_person(conn, person_code)
        row = conn.execute(
            "SELECT id, status FROM capture_consents WHERE capture_id = ? AND person_id = ?",
            (int(capture["id"]), int(person["id"])),
        ).fetchone()
        if row is None:
            raise NotFoundError(
                f"no consent for {person['code']} on {capture['code']}", code="consent_not_found"
            )
        if capture["status"] == "released" and status != "granted":
            raise StateError(
                "capture is released; withdraw it to stop distribution",
                code="capture_released",
            )
        day = parse_date(decided_on, "decided_on") if decided_on else None
        conn.execute(
            "UPDATE capture_consents SET status = ?, decided_on = ? WHERE id = ?",
            (status, day.isoformat() if day else None, int(row["id"])),
        )
        audit.record(
            conn,
            actor,
            "capture.consent_status",
            "capture_consent",
            int(row["id"]),
            {"capture": capture["code"], "person": person["code"], "status": status},
        )
    return _consent_view(conn, int(row["id"]))


def list_consents(conn: sqlite3.Connection, capture_code: str) -> list[dict[str, Any]]:
    """All consents on a capture, blocking ones first."""
    capture = get_capture(conn, capture_code)
    rows = conn.execute(
        "SELECT id FROM capture_consents WHERE capture_id = ?"
        " ORDER BY status = 'granted', kind, id",
        (int(capture["id"]),),
    ).fetchall()
    return [_consent_view(conn, int(row["id"])) for row in rows]


# ------------------------------------------------------------------- releases


def _release_view(conn: sqlite3.Connection, release_id: int) -> dict[str, Any]:
    row = conn.execute(
        """
        SELECT r.*, c.code AS capture_code,
               (SELECT COALESCE(SUM(views), 0) FROM streaming_sales s
                 WHERE s.release_id = r.id) AS views,
               (SELECT COALESCE(SUM(gross_cents), 0) FROM streaming_sales s
                 WHERE s.release_id = r.id) AS gross_cents,
               (SELECT COALESCE(SUM(refunds_cents), 0) FROM streaming_sales s
                 WHERE s.release_id = r.id) AS refunds_cents,
               (SELECT COALESCE(SUM(platform_fee_cents), 0)
                  FROM streaming_sales s WHERE s.release_id = r.id)
                   AS platform_fees_cents,
               (SELECT COALESCE(SUM(house_cents), 0) FROM streaming_sales s
                 WHERE s.release_id = r.id) AS house_cents,
               (SELECT COALESCE(SUM(platform_cents), 0)
                  FROM streaming_sales s WHERE s.release_id = r.id)
                   AS platform_cents
          FROM capture_releases r
          JOIN captures c ON c.id = r.capture_id
         WHERE r.id = ?
        """,
        (release_id,),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"release #{release_id} not found", code="release_not_found")
    result = row_dict(row)
    result = require_not_none(result, "result")
    result["net_cents"] = (
        int(result["gross_cents"])
        - int(result["refunds_cents"])
        - int(result["platform_fees_cents"])
    )
    return result


def get_release(conn: sqlite3.Connection, release_id: int) -> dict[str, Any]:
    """Fetch one platform release."""
    return _release_view(conn, release_id)


def add_release(
    conn: sqlite3.Connection,
    actor: str,
    capture_code: str,
    *,
    platform: str,
    window_from: str,
    window_to: str,
    price_cents: int = 0,
    house_share_bp: int = 7000,
) -> dict[str, Any]:
    """Schedule a platform window inside the capture's rights window."""
    with mutate(conn):
        capture = get_capture(conn, capture_code)
        if capture["status"] not in ("ready", "released"):
            raise StateError(
                f"capture is {capture['status']}; releases need ready or released",
                code="capture_not_ready",
            )
        if int(capture["consents_blocking"]) > 0 or int(capture["consents"]) == 0:
            raise StateError("consents are not all granted", code="consents_blocking")
        start = parse_date(window_from, "window_from")
        end = parse_date(window_to, "window_to")
        if end < start:
            raise ValidationError("window_to is before window_from", code="bad_range")
        if start.isoformat() < str(capture["rights_from"]) or end.isoformat() > str(
            capture["rights_to"]
        ):
            raise ValidationError(
                "release window must sit inside the rights window"
                f" ({capture['rights_from']}..{capture['rights_to']})",
                code="outside_rights",
            )
        bounded_int(price_cents, "price", minimum=0, maximum=MAX_CENTS)
        bounded_int(house_share_bp, "house_share_bp", minimum=0, maximum=10_000)
        platform_name = clean_text(platform, "platform")
        overlap = conn.execute(
            "SELECT id FROM capture_releases WHERE capture_id = ?"
            " AND lower(platform) = lower(?)"
            " AND status IN ('scheduled', 'live')"
            " AND window_from <= ? AND window_to >= ?",
            (int(capture["id"]), platform_name, end.isoformat(), start.isoformat()),
        ).fetchone()
        if overlap is not None:
            raise ConflictError(
                f"{platform_name} already carries this capture then",
                code="release_overlap",
            )
        cursor = conn.execute(
            "INSERT INTO capture_releases (capture_id, platform,"
            " window_from, window_to, price_cents, house_share_bp)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            (
                int(capture["id"]),
                platform_name,
                start.isoformat(),
                end.isoformat(),
                price_cents,
                house_share_bp,
            ),
        )
        release_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "capture.release_add",
            "capture_release",
            release_id,
            {"capture": capture["code"], "platform": platform_name},
        )
    return _release_view(conn, release_id)


def set_release_status(
    conn: sqlite3.Connection, actor: str, release_id: int, status: str
) -> dict[str, Any]:
    """Go live, end, or take down a release."""
    _choice(status, RELEASE_STATUSES, "status")
    with mutate(conn):
        release = _release_view(conn, release_id)
        current = str(release["status"])
        if status not in RELEASE_TRANSITIONS[current]:
            raise StateError(f"release cannot go from {current} to {status}", code="bad_transition")
        conn.execute("UPDATE capture_releases SET status = ? WHERE id = ?", (status, release_id))
        audit.record(
            conn,
            actor,
            "capture.release_status",
            "capture_release",
            release_id,
            {"status": status, "platform": release["platform"]},
        )
    return _release_view(conn, release_id)


def list_releases(
    conn: sqlite3.Connection, capture_code: str | None = None
) -> list[dict[str, Any]]:
    """Releases, optionally for one capture, soonest window first."""
    clauses: list[str] = []
    params: list[Any] = []
    if capture_code is not None:
        clauses.append("capture_id = ?")
        params.append(int(get_capture(conn, capture_code)["id"]))
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"SELECT id FROM capture_releases {where} ORDER BY window_from, id", params
    ).fetchall()
    return [_release_view(conn, int(row["id"])) for row in rows]


# ---------------------------------------------------------------------- sales


def record_sales(
    conn: sqlite3.Connection,
    actor: str,
    release_id: int,
    *,
    occurred_on: str,
    views: int = 0,
    gross_cents: int = 0,
    refunds_cents: int = 0,
    platform_fee_cents: int = 0,
) -> dict[str, Any]:
    """Record one day's streaming sales and split the net.

    The day must sit inside the release window, the release must be
    live or ended (never scheduled or taken down), cumulative refunds
    may not exceed cumulative gross, and the platform fee may not
    exceed what refunds leave. Net splits house/platform by share.
    """
    with mutate(conn):
        release = _release_view(conn, release_id)
        if release["status"] not in ("live", "ended"):
            raise StateError(
                f"release is {release['status']}; sales cannot be recorded",
                code="release_not_live",
            )
        day = parse_date(occurred_on, "occurred_on")
        if not (str(release["window_from"]) <= day.isoformat() <= str(release["window_to"])):
            raise ValidationError("sales date is outside the release window", code="outside_window")
        bounded_int(views, "views", minimum=0, maximum=1_000_000_000)
        bounded_int(gross_cents, "gross", minimum=0, maximum=MAX_CENTS)
        bounded_int(refunds_cents, "refunds", minimum=0, maximum=MAX_CENTS)
        bounded_int(platform_fee_cents, "platform fee", minimum=0, maximum=MAX_CENTS)
        if (
            int(release["refunds_cents"]) + refunds_cents
            > int(release["gross_cents"]) + gross_cents
        ):
            raise ValidationError("refunds would exceed gross taken", code="refunds_over_gross")
        net = gross_cents - refunds_cents - platform_fee_cents
        if net < 0:
            raise ValidationError(
                "platform fee exceeds gross after refunds for the day", code="fee_over_net"
            )
        house, platform = allocate(
            net, [int(release["house_share_bp"]), 10_000 - int(release["house_share_bp"])]
        )
        cursor = conn.execute(
            "INSERT INTO streaming_sales (release_id, occurred_on, views,"
            " gross_cents, refunds_cents, platform_fee_cents, house_cents,"
            " platform_cents) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                release_id,
                day.isoformat(),
                views,
                gross_cents,
                refunds_cents,
                platform_fee_cents,
                house,
                platform,
            ),
        )
        sale_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "capture.sales",
            "capture_release",
            release_id,
            {
                "occurred_on": day.isoformat(),
                "views": views,
                "gross_cents": gross_cents,
                "house_cents": house,
            },
        )
    row = conn.execute("SELECT * FROM streaming_sales WHERE id = ?", (sale_id,)).fetchone()
    result = row_dict(row)
    result = require_not_none(result, "result")
    result["net_cents"] = net
    return result


def list_sales(conn: sqlite3.Connection, release_id: int) -> list[dict[str, Any]]:
    """A release's daily sales rows."""
    _release_view(conn, release_id)
    rows = conn.execute(
        "SELECT * FROM streaming_sales WHERE release_id = ?" " ORDER BY occurred_on, id",
        (release_id,),
    ).fetchall()
    return rows_list(rows)


# -------------------------------------------------------------------- reports


def consent_gap_report(conn: sqlite3.Connection) -> dict[str, Any]:
    """Captures blocked from release by pending/refused consents."""
    captures = [
        c
        for c in list_captures(conn)
        if c["status"] not in ("released", "withdrawn")
        and (int(c["consents"]) == 0 or int(c["consents_blocking"]) > 0)
    ]
    detail = []
    for capture in captures:
        blocking = [
            k for k in list_consents(conn, str(capture["code"])) if k["status"] != "granted"
        ]
        detail.append(
            {
                "capture_code": capture["code"],
                "production_code": capture["production_code"],
                "status": capture["status"],
                "consents": capture["consents"],
                "blocking": blocking,
            }
        )
    return {"blocked_captures": len(detail), "captures": detail}


def rights_report(conn: sqlite3.Connection, *, as_of: str, within_days: int = 90) -> dict[str, Any]:
    """Rights windows expiring soon and releases still open past them."""
    day = parse_date(as_of, "as_of")
    bounded_int(within_days, "within_days", minimum=0, maximum=3650)
    horizon = (day + timedelta(days=within_days)).isoformat()
    expiring = [
        c
        for c in list_captures(conn)
        if c["status"] != "withdrawn" and day.isoformat() <= str(c["rights_to"]) <= horizon
    ]
    expired_open = [
        r
        for r in list_releases(conn)
        if r["status"] in ("scheduled", "live") and str(r["window_to"]) < day.isoformat()
    ]
    return {
        "as_of": day.isoformat(),
        "within_days": within_days,
        "rights_expiring": expiring,
        "open_releases_past_window": expired_open,
    }


def money_report(conn: sqlite3.Connection, *, since: str, until: str) -> dict[str, Any]:
    """Streaming money in a window, by platform and by capture."""
    start = parse_date(since, "since")
    end = parse_date(until, "until")
    if end < start:
        raise ValidationError("until is before since", code="bad_window")
    rows = conn.execute(
        """
        SELECT r.platform, c.code AS capture_code,
               SUM(s.views) AS views, SUM(s.gross_cents) AS gross,
               SUM(s.refunds_cents) AS refunds,
               SUM(s.platform_fee_cents) AS fees,
               SUM(s.house_cents) AS house, SUM(s.platform_cents) AS platform_share
          FROM streaming_sales s
          JOIN capture_releases r ON r.id = s.release_id
          JOIN captures c ON c.id = r.capture_id
         WHERE s.occurred_on BETWEEN ? AND ?
         GROUP BY r.platform, c.code ORDER BY r.platform, c.code
        """,
        (start.isoformat(), end.isoformat()),
    ).fetchall()
    detail = rows_list(rows)
    by_platform: dict[str, dict[str, int]] = {}
    for row in detail:
        bucket = by_platform.setdefault(
            str(row["platform"]), {"views": 0, "gross_cents": 0, "house_cents": 0}
        )
        bucket["views"] += int(row["views"] or 0)
        bucket["gross_cents"] += int(row["gross"] or 0)
        bucket["house_cents"] += int(row["house"] or 0)
    return {
        "since": start.isoformat(),
        "until": end.isoformat(),
        "views": sum(int(r["views"] or 0) for r in detail),
        "gross_cents": sum(int(r["gross"] or 0) for r in detail),
        "refunds_cents": sum(int(r["refunds"] or 0) for r in detail),
        "platform_fees_cents": sum(int(r["fees"] or 0) for r in detail),
        "house_cents": sum(int(r["house"] or 0) for r in detail),
        "platform_cents": sum(int(r["platform_share"] or 0) for r in detail),
        "by_platform": by_platform,
        "detail": detail,
    }


def fees_due_report(conn: sqlite3.Connection) -> dict[str, Any]:
    """Consent fees due on released captures, by person."""
    rows = conn.execute(
        """
        SELECT p.code AS person_code, p.name AS person_name, k.kind,
               c.code AS capture_code, k.fee_cents
          FROM capture_consents k
          JOIN captures c ON c.id = k.capture_id
          JOIN people p ON p.id = k.person_id
         WHERE c.status = 'released' AND k.status = 'granted'
           AND k.fee_cents > 0
         ORDER BY p.code, c.code
        """
    ).fetchall()
    detail = rows_list(rows)
    by_person: dict[str, int] = {}
    for row in detail:
        by_person[str(row["person_code"])] = by_person.get(str(row["person_code"]), 0) + int(
            row["fee_cents"]
        )
    return {
        "total_cents": sum(by_person.values()),
        "by_person": by_person,
        "detail": detail,
    }
