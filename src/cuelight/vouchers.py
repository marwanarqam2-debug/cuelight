"""Gift vouchers: designs, issue, redemption, top-ups, breakage.

A **design** is what the box office sells: a fixed denomination or an
open amount inside a min/max band, a validity window in days, and two
policy flags — whether the balance may be spent in parts and whether
the voucher may change hands. Retired designs stop issuing; vouchers
already out keep working.

A **voucher** is a liability until it is spent. Issuing records what
was actually paid (a comp pays nothing, a promotion may pay less than
face), so the discount given away is always visible. Codes are either
supplied (printed stock) or generated from the design code, a serial
and a check digit, so a mistyped code is refused before lookup.

**Redemption** spends against tickets, concessions, education, hire or
anything else, optionally tied to a box-office order and/or a
performance. Partial spends need the design's permission; a
non-partial voucher must be spent to zero in one go. Reversing a
redemption restores the exact balance. **Top-ups** load more value
onto a live voucher and push its expiry out by the design's validity
when that lands later. **Voiding** is only for vouchers never spent;
**refunding** returns the unspent share of what was paid, in
proportion to the balance left. The **expiry sweep** closes lapsed
vouchers and recognises their unspent balance as breakage.

Reports cover the outstanding liability by design, period activity
(issued, paid, redeemed, refunded, breakage) and vouchers expiring
soon, so finance can see the liability coming due.
"""

from __future__ import annotations

import sqlite3
from datetime import timedelta
from typing import Any

from cuelight import audit, boxoffice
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

CHANNELS = ("box_office", "online", "phone", "comp")
PURPOSES = ("tickets", "concessions", "education", "hire", "other")
DESIGN_STATUSES = ("active", "retired")
VOUCHER_STATUSES = ("active", "redeemed", "expired", "void", "refunded")
PAYMENT_METHODS = ("cash", "card", "contactless", "comp")
MAX_VALUE_CENTS = 10_000_000


def _check_digit(serial: int) -> int:
    """Luhn-style check digit over the serial's decimal digits."""
    total = 0
    for position, char in enumerate(reversed(str(serial))):
        digit = int(char)
        if position % 2 == 0:
            digit *= 2
            if digit > 9:
                digit -= 9
        total += digit
    return (10 - total % 10) % 10


def generated_code(design_code: str, serial: int) -> str:
    """The code a generated voucher carries: ``DESIGN-000123-4``."""
    return f"{design_code}-{serial:06d}-{_check_digit(serial)}"


def _normalise_code(code: str) -> str:
    cleaned = code.strip().upper()
    if not cleaned:
        raise ValidationError("voucher code must not be empty", code="bad_code")
    # Generated codes carry a check digit; a mismatch is a typo, and
    # saying so beats a bare "not found".
    parts = cleaned.rsplit("-", 2)
    if (
        len(parts) == 3
        and parts[1].isdigit()
        and len(parts[2]) == 1
        and parts[2].isdigit()
        and _check_digit(int(parts[1])) != int(parts[2])
    ):
        raise ValidationError(
            f"voucher code {cleaned} fails its check digit", code="bad_check_digit"
        )
    return cleaned


# ------------------------------------------------------------------ designs


def _design_view(conn: sqlite3.Connection, design_id: int) -> dict[str, Any]:
    row = conn.execute(
        """
        SELECT d.*,
               (SELECT COUNT(*) FROM vouchers v WHERE v.design_id = d.id)
                   AS vouchers_issued,
               (SELECT COUNT(*) FROM vouchers v
                 WHERE v.design_id = d.id AND v.status = 'active')
                   AS vouchers_active,
               (SELECT COALESCE(SUM(balance_cents), 0) FROM vouchers v
                 WHERE v.design_id = d.id AND v.status = 'active')
                   AS outstanding_cents
          FROM voucher_designs d WHERE d.id = ?
        """,
        (design_id,),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"voucher design #{design_id} not found", code="design_not_found")
    result = row_dict(row)
    result = require_not_none(result, "result")
    result["allow_partial"] = bool(result["allow_partial"])
    result["transferable"] = bool(result["transferable"])
    result["open_amount"] = int(result["face_value_cents"]) == 0
    return result


def get_design(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """Fetch one voucher design by code with liability figures."""
    row = conn.execute(
        "SELECT id FROM voucher_designs WHERE code = ?",
        (clean_code(code, "design code"),),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"voucher design {code} not found", code="design_not_found")
    return _design_view(conn, int(row["id"]))


def add_design(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    name: str,
    face_value_cents: int = 0,
    min_value_cents: int = 0,
    max_value_cents: int = 0,
    validity_days: int = 365,
    allow_partial: bool = True,
    transferable: bool = True,
) -> dict[str, Any]:
    """Add a design: fixed face value, or open amount within a band."""
    design_code = clean_code(code, "design code")
    bounded_int(face_value_cents, "face value", minimum=0, maximum=MAX_VALUE_CENTS)
    bounded_int(min_value_cents, "minimum value", minimum=0, maximum=MAX_VALUE_CENTS)
    bounded_int(max_value_cents, "maximum value", minimum=0, maximum=MAX_VALUE_CENTS)
    bounded_int(validity_days, "validity days", minimum=1, maximum=3650)
    if face_value_cents and (min_value_cents or max_value_cents):
        raise ValidationError("a fixed-value design takes no min/max band", code="design_band")
    if not face_value_cents and not max_value_cents:
        raise ValidationError("an open-amount design needs a maximum value", code="design_band")
    if max_value_cents and max_value_cents < min_value_cents:
        raise ValidationError("maximum value is below the minimum", code="design_band")
    with mutate(conn):
        clash = conn.execute(
            "SELECT id FROM voucher_designs WHERE code = ?", (design_code,)
        ).fetchone()
        if clash is not None:
            raise ConflictError(
                f"voucher design {design_code} already exists", code="design_exists"
            )
        cursor = conn.execute(
            "INSERT INTO voucher_designs (code, name, face_value_cents,"
            " min_value_cents, max_value_cents, validity_days, allow_partial,"
            " transferable) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                design_code,
                clean_text(name, "name"),
                face_value_cents,
                min_value_cents,
                max_value_cents,
                validity_days,
                int(allow_partial),
                int(transferable),
            ),
        )
        design_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "vouchers.design_add",
            "voucher_design",
            design_id,
            {"code": design_code, "face_value_cents": face_value_cents},
        )
    return _design_view(conn, design_id)


def set_design_status(
    conn: sqlite3.Connection, actor: str, code: str, status: str
) -> dict[str, Any]:
    """Retire or reactivate a design; live vouchers keep working."""
    _choice(status, DESIGN_STATUSES, "status")
    with mutate(conn):
        design = get_design(conn, code)
        conn.execute(
            "UPDATE voucher_designs SET status = ? WHERE id = ?",
            (status, int(design["id"])),
        )
        audit.record(
            conn,
            actor,
            "vouchers.design_status",
            "voucher_design",
            int(design["id"]),
            {"status": status},
        )
    return _design_view(conn, int(design["id"]))


def list_designs(conn: sqlite3.Connection, *, status: str | None = None) -> list[dict[str, Any]]:
    """List designs with issued/active counts and outstanding liability."""
    if status is not None:
        _choice(status, DESIGN_STATUSES, "status")
    rows = conn.execute(
        "SELECT id FROM voucher_designs"
        + (" WHERE status = ?" if status else "")
        + " ORDER BY code",
        (status,) if status else (),
    ).fetchall()
    return [_design_view(conn, int(row["id"])) for row in rows]


# ----------------------------------------------------------------- vouchers


def _voucher_view(conn: sqlite3.Connection, voucher_id: int) -> dict[str, Any]:
    row = conn.execute(
        """
        SELECT v.*, d.code AS design_code, d.name AS design_name,
               d.allow_partial AS design_allow_partial,
               d.transferable AS design_transferable,
               (SELECT COALESCE(SUM(amount_cents), 0)
                  FROM voucher_redemptions r
                 WHERE r.voucher_id = v.id AND r.status = 'completed')
                   AS redeemed_cents,
               (SELECT COUNT(*) FROM voucher_redemptions r
                 WHERE r.voucher_id = v.id AND r.status = 'completed')
                   AS redemptions
          FROM vouchers v
          JOIN voucher_designs d ON d.id = v.design_id
         WHERE v.id = ?
        """,
        (voucher_id,),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"voucher #{voucher_id} not found", code="voucher_not_found")
    result = row_dict(row)
    result = require_not_none(result, "result")
    result["design_allow_partial"] = bool(result["design_allow_partial"])
    result["design_transferable"] = bool(result["design_transferable"])
    result["discount_cents"] = int(result["loaded_cents"]) - int(result["paid_cents"])
    return result


def get_voucher(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """Fetch one voucher by code (check digit verified when present)."""
    row = conn.execute(
        "SELECT id FROM vouchers WHERE code = ?", (_normalise_code(code),)
    ).fetchone()
    if row is None:
        raise NotFoundError(f"voucher {code} not found", code="voucher_not_found")
    return _voucher_view(conn, int(row["id"]))


def issue(
    conn: sqlite3.Connection,
    actor: str,
    design_code: str,
    *,
    issued_on: str,
    amount_cents: int | None = None,
    paid_cents: int | None = None,
    code: str | None = None,
    channel: str = "box_office",
    purchaser_name: str = "",
    purchaser_email: str = "",
    recipient_name: str = "",
    recipient_email: str = "",
    message: str = "",
) -> dict[str, Any]:
    """Issue a voucher: face value, what was paid, expiry from validity."""
    _choice(channel, CHANNELS, "channel")
    with mutate(conn):
        design = get_design(conn, design_code)
        if design["status"] != "active":
            raise StateError(f"voucher design {design['code']} is retired", code="design_retired")
        face = int(design["face_value_cents"])
        if face:
            if amount_cents is not None and amount_cents != face:
                raise ValidationError(
                    f"design {design['code']} is fixed at {face} cents", code="fixed_value"
                )
            value = face
        else:
            if amount_cents is None:
                raise ValidationError(
                    f"design {design['code']} is open-amount: give an amount",
                    code="amount_required",
                )
            value = bounded_int(amount_cents, "amount", minimum=1, maximum=MAX_VALUE_CENTS)
            if value < int(design["min_value_cents"]) or value > int(design["max_value_cents"]):
                raise ValidationError(
                    f"amount must be between {design['min_value_cents']} and"
                    f" {design['max_value_cents']} cents for design {design['code']}",
                    code="amount_out_of_band",
                )
        if paid_cents is None:
            paid = 0 if channel == "comp" else value
        else:
            paid = bounded_int(paid_cents, "paid", minimum=0, maximum=MAX_VALUE_CENTS)
        if paid > value:
            raise ValidationError("paid more than the face value", code="overpaid")
        if channel == "comp" and paid:
            raise ValidationError("a comp voucher takes no payment", code="comp_paid")
        issued = parse_date(issued_on, "issued_on")
        expires = issued + timedelta(days=int(design["validity_days"]))
        supplied = clean_code(code, "voucher code") if code else None
        if supplied is not None:
            clash = conn.execute("SELECT id FROM vouchers WHERE code = ?", (supplied,)).fetchone()
            if clash is not None:
                raise ConflictError(f"voucher {supplied} already exists", code="voucher_exists")
            voucher_code = supplied
        else:
            serial = int(
                conn.execute("SELECT COALESCE(MAX(id), 0) + 1 AS n FROM vouchers").fetchone()["n"]
            )
            voucher_code = generated_code(str(design["code"]), serial)
            while conn.execute(
                "SELECT id FROM vouchers WHERE code = ?", (voucher_code,)
            ).fetchone():
                serial += 1
                voucher_code = generated_code(str(design["code"]), serial)
        cursor = conn.execute(
            "INSERT INTO vouchers (code, design_id, face_value_cents,"
            " loaded_cents, balance_cents, paid_cents, channel, issued_on,"
            " expires_on, purchaser_name, purchaser_email, recipient_name,"
            " recipient_email, message)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                voucher_code,
                int(design["id"]),
                value,
                value,
                value,
                paid,
                channel,
                issued.isoformat(),
                expires.isoformat(),
                clean_text(purchaser_name, "purchaser", allow_empty=True),
                clean_email(purchaser_email, "purchaser email") if purchaser_email else "",
                clean_text(recipient_name, "recipient", allow_empty=True),
                clean_email(recipient_email, "recipient email") if recipient_email else "",
                clean_text(message, "message", max_length=500, allow_empty=True),
            ),
        )
        voucher_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "vouchers.issue",
            "voucher",
            voucher_id,
            {
                "code": voucher_code,
                "design": design["code"],
                "value_cents": value,
                "paid_cents": paid,
                "channel": channel,
            },
        )
    return _voucher_view(conn, voucher_id)


def list_vouchers(
    conn: sqlite3.Connection,
    *,
    design_code: str | None = None,
    status: str | None = None,
    recipient_email: str | None = None,
) -> list[dict[str, Any]]:
    """List vouchers, optionally filtered by design/status/recipient."""
    clauses: list[str] = []
    params: list[Any] = []
    if design_code is not None:
        clauses.append("v.design_id = ?")
        params.append(int(get_design(conn, design_code)["id"]))
    if status is not None:
        _choice(status, VOUCHER_STATUSES, "status")
        clauses.append("v.status = ?")
        params.append(status)
    if recipient_email is not None:
        clauses.append("v.recipient_email = ?")
        params.append(clean_email(recipient_email, "recipient email"))
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"SELECT v.id FROM vouchers v {where} ORDER BY v.issued_on, v.id", params
    ).fetchall()
    return [_voucher_view(conn, int(row["id"])) for row in rows]


def _require_live(voucher: dict[str, Any], on: str, action: str) -> None:
    """Refuse spending/topping a voucher that is not live on a date."""
    if voucher["status"] != "active":
        raise StateError(
            f"voucher {voucher['code']} is {voucher['status']}, cannot {action}",
            code="voucher_not_active",
        )
    day = parse_date(on, "date")
    if day.isoformat() < str(voucher["issued_on"]):
        raise ValidationError(
            f"{action} date {on} is before the voucher was issued", code="before_issue"
        )
    if day.isoformat() > str(voucher["expires_on"]):
        raise StateError(
            f"voucher {voucher['code']} expired on {voucher['expires_on']}",
            code="voucher_expired",
        )


def redeem(
    conn: sqlite3.Connection,
    actor: str,
    code: str,
    *,
    amount_cents: int,
    redeemed_on: str,
    purpose: str = "tickets",
    order_id: int | None = None,
    performance_id: int | None = None,
    note: str = "",
) -> dict[str, Any]:
    """Spend some (or all) of a voucher's balance."""
    _choice(purpose, PURPOSES, "purpose")
    amount = bounded_int(amount_cents, "amount", minimum=1, maximum=MAX_VALUE_CENTS)
    with mutate(conn):
        voucher = get_voucher(conn, code)
        _require_live(voucher, redeemed_on, "redeem")
        balance = int(voucher["balance_cents"])
        if amount > balance:
            raise StateError(
                f"voucher {voucher['code']} holds {balance} cents, cannot redeem {amount}",
                code="insufficient_balance",
            )
        if amount < balance and not voucher["design_allow_partial"]:
            raise StateError(
                f"design {voucher['design_code']} does not allow partial redemption;"
                f" redeem the full {balance} cents",
                code="partial_not_allowed",
            )
        if order_id is not None:
            boxoffice.get_order(conn, order_id)
        if performance_id is not None:
            boxoffice.get_performance(conn, performance_id)
        remaining = balance - amount
        cursor = conn.execute(
            "INSERT INTO voucher_redemptions (voucher_id, redeemed_on,"
            " amount_cents, purpose, order_id, performance_id, note)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                int(voucher["id"]),
                parse_date(redeemed_on, "redeemed_on").isoformat(),
                amount,
                purpose,
                order_id,
                performance_id,
                clean_text(note, "note", allow_empty=True),
            ),
        )
        redemption_id = int(cursor.lastrowid or 0)
        conn.execute(
            "UPDATE vouchers SET balance_cents = ?, status = ? WHERE id = ?",
            (remaining, "redeemed" if remaining == 0 else "active", int(voucher["id"])),
        )
        audit.record(
            conn,
            actor,
            "vouchers.redeem",
            "voucher",
            int(voucher["id"]),
            {
                "code": voucher["code"],
                "amount_cents": amount,
                "purpose": purpose,
                "balance_cents": remaining,
            },
        )
    result = _voucher_view(conn, int(voucher["id"]))
    result["redemption_id"] = redemption_id
    result["redeemed_now_cents"] = amount
    return result


def list_redemptions(conn: sqlite3.Connection, code: str | None = None) -> list[dict[str, Any]]:
    """List redemptions, for one voucher or across the book."""
    if code is not None:
        voucher = get_voucher(conn, code)
        rows = conn.execute(
            "SELECT r.*, v.code AS voucher_code FROM voucher_redemptions r"
            " JOIN vouchers v ON v.id = r.voucher_id"
            " WHERE r.voucher_id = ? ORDER BY r.redeemed_on, r.id",
            (int(voucher["id"]),),
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT r.*, v.code AS voucher_code FROM voucher_redemptions r"
            " JOIN vouchers v ON v.id = r.voucher_id"
            " ORDER BY r.redeemed_on, r.id"
        ).fetchall()
    return rows_list(rows)


def reverse_redemption(
    conn: sqlite3.Connection,
    actor: str,
    redemption_id: int,
    *,
    reversed_on: str,
    reason: str = "",
) -> dict[str, Any]:
    """Undo a redemption, restoring the exact balance it took."""
    with mutate(conn):
        row = conn.execute(
            "SELECT * FROM voucher_redemptions WHERE id = ?", (redemption_id,)
        ).fetchone()
        if row is None:
            raise NotFoundError(
                f"redemption #{redemption_id} not found", code="redemption_not_found"
            )
        if row["status"] != "completed":
            raise StateError(
                f"redemption #{redemption_id} is already reversed", code="already_reversed"
            )
        day = parse_date(reversed_on, "reversed_on")
        if day.isoformat() < str(row["redeemed_on"]):
            raise ValidationError("reversal is before the redemption", code="before_redemption")
        voucher = _voucher_view(conn, int(row["voucher_id"]))
        if voucher["status"] in ("void", "refunded"):
            raise StateError(
                f"voucher {voucher['code']} is {voucher['status']}; its redemptions"
                " cannot be reversed",
                code="voucher_closed",
            )
        balance = int(voucher["balance_cents"]) + int(row["amount_cents"])
        status = "expired" if day.isoformat() > str(voucher["expires_on"]) else "active"
        conn.execute(
            "UPDATE voucher_redemptions SET status = 'reversed', reversed_on = ?,"
            " reverse_reason = ? WHERE id = ?",
            (day.isoformat(), clean_text(reason, "reason", allow_empty=True), redemption_id),
        )
        conn.execute(
            "UPDATE vouchers SET balance_cents = ?, status = ? WHERE id = ?",
            (balance, status, int(voucher["id"])),
        )
        audit.record(
            conn,
            actor,
            "vouchers.reverse",
            "voucher",
            int(voucher["id"]),
            {
                "code": voucher["code"],
                "redemption_id": redemption_id,
                "amount_cents": int(row["amount_cents"]),
                "balance_cents": balance,
            },
        )
    return _voucher_view(conn, int(voucher["id"]))


def topup(
    conn: sqlite3.Connection,
    actor: str,
    code: str,
    *,
    amount_cents: int,
    topped_on: str,
    paid_cents: int | None = None,
    payment_method: str = "card",
) -> dict[str, Any]:
    """Load more value onto a live voucher, extending its expiry."""
    _choice(payment_method, PAYMENT_METHODS, "payment method")
    amount = bounded_int(amount_cents, "amount", minimum=1, maximum=MAX_VALUE_CENTS)
    paid = (
        amount
        if paid_cents is None
        else bounded_int(paid_cents, "paid", minimum=0, maximum=MAX_VALUE_CENTS)
    )
    if paid > amount:
        raise ValidationError("paid more than the top-up amount", code="overpaid")
    if payment_method == "comp" and paid:
        raise ValidationError("a comp top-up takes no payment", code="comp_paid")
    with mutate(conn):
        voucher = get_voucher(conn, code)
        _require_live(voucher, topped_on, "top up")
        design = get_design(conn, str(voucher["design_code"]))
        if not design["open_amount"] and int(voucher["loaded_cents"]) + amount > int(
            design["max_value_cents"] or MAX_VALUE_CENTS
        ):
            raise StateError("top-up would exceed the design maximum", code="over_design_max")
        day = parse_date(topped_on, "topped_on")
        extended = day + timedelta(days=int(design["validity_days"]))
        new_expiry = max(str(voucher["expires_on"]), extended.isoformat())
        conn.execute(
            "INSERT INTO voucher_topups (voucher_id, topped_on, amount_cents,"
            " paid_cents, payment_method, previous_expires_on, new_expires_on)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                int(voucher["id"]),
                day.isoformat(),
                amount,
                paid,
                payment_method,
                str(voucher["expires_on"]),
                new_expiry,
            ),
        )
        conn.execute(
            "UPDATE vouchers SET loaded_cents = loaded_cents + ?,"
            " balance_cents = balance_cents + ?, paid_cents = paid_cents + ?,"
            " expires_on = ? WHERE id = ?",
            (amount, amount, paid, new_expiry, int(voucher["id"])),
        )
        audit.record(
            conn,
            actor,
            "vouchers.topup",
            "voucher",
            int(voucher["id"]),
            {
                "code": voucher["code"],
                "amount_cents": amount,
                "paid_cents": paid,
                "expires_on": new_expiry,
            },
        )
    return _voucher_view(conn, int(voucher["id"]))


def transfer(
    conn: sqlite3.Connection,
    actor: str,
    code: str,
    *,
    recipient_name: str,
    recipient_email: str = "",
) -> dict[str, Any]:
    """Hand a live voucher to a new recipient, if the design allows."""
    with mutate(conn):
        voucher = get_voucher(conn, code)
        if voucher["status"] != "active":
            raise StateError(
                f"voucher {voucher['code']} is {voucher['status']}, cannot transfer",
                code="voucher_not_active",
            )
        if not voucher["design_transferable"]:
            raise StateError(
                f"design {voucher['design_code']} vouchers are not transferable",
                code="not_transferable",
            )
        conn.execute(
            "UPDATE vouchers SET recipient_name = ?, recipient_email = ?,"
            " transfers = transfers + 1 WHERE id = ?",
            (
                clean_text(recipient_name, "recipient"),
                clean_email(recipient_email, "recipient email") if recipient_email else "",
                int(voucher["id"]),
            ),
        )
        audit.record(
            conn,
            actor,
            "vouchers.transfer",
            "voucher",
            int(voucher["id"]),
            {"code": voucher["code"], "from": voucher["recipient_name"], "to": recipient_name},
        )
    return _voucher_view(conn, int(voucher["id"]))


def void(
    conn: sqlite3.Connection, actor: str, code: str, *, voided_on: str, reason: str = ""
) -> dict[str, Any]:
    """Void a voucher that has never been spent (mistakes, fraud)."""
    with mutate(conn):
        voucher = get_voucher(conn, code)
        if voucher["status"] != "active":
            raise StateError(
                f"voucher {voucher['code']} is {voucher['status']}, cannot void",
                code="voucher_not_active",
            )
        if int(voucher["redemptions"]):
            raise StateError(
                f"voucher {voucher['code']} has redemptions; refund it instead",
                code="voucher_spent",
            )
        day = parse_date(voided_on, "voided_on")
        conn.execute(
            "UPDATE vouchers SET status = 'void', balance_cents = 0,"
            " closed_on = ?, close_reason = ? WHERE id = ?",
            (day.isoformat(), clean_text(reason, "reason", allow_empty=True), int(voucher["id"])),
        )
        audit.record(
            conn,
            actor,
            "vouchers.void",
            "voucher",
            int(voucher["id"]),
            {"code": voucher["code"], "balance_cents": int(voucher["balance_cents"])},
        )
    return _voucher_view(conn, int(voucher["id"]))


def refund(
    conn: sqlite3.Connection, actor: str, code: str, *, refunded_on: str, reason: str = ""
) -> dict[str, Any]:
    """Refund the unspent share of what was paid, pro rata to balance."""
    with mutate(conn):
        voucher = get_voucher(conn, code)
        if voucher["status"] != "active":
            raise StateError(
                f"voucher {voucher['code']} is {voucher['status']}, cannot refund",
                code="voucher_not_active",
            )
        loaded = int(voucher["loaded_cents"])
        balance = int(voucher["balance_cents"])
        paid = int(voucher["paid_cents"])
        # Pro rata, rounded half up: spend half the value, get half the
        # money back; a comp voucher refunds nothing.
        refund_cents = (paid * balance * 2 + loaded) // (2 * loaded) if loaded else 0
        day = parse_date(refunded_on, "refunded_on")
        conn.execute(
            "UPDATE vouchers SET status = 'refunded', balance_cents = 0,"
            " refunded_cents = ?, closed_on = ?, close_reason = ? WHERE id = ?",
            (
                refund_cents,
                day.isoformat(),
                clean_text(reason, "reason", allow_empty=True),
                int(voucher["id"]),
            ),
        )
        audit.record(
            conn,
            actor,
            "vouchers.refund",
            "voucher",
            int(voucher["id"]),
            {"code": voucher["code"], "balance_cents": balance, "refund_cents": refund_cents},
        )
    result = _voucher_view(conn, int(voucher["id"]))
    result["refund_cents"] = refund_cents
    return result


def expire_sweep(conn: sqlite3.Connection, actor: str, *, as_of: str) -> dict[str, Any]:
    """Close lapsed vouchers, recognising unspent balance as breakage."""
    day = parse_date(as_of, "as_of")
    with mutate(conn):
        rows = conn.execute(
            "SELECT id, code, balance_cents FROM vouchers"
            " WHERE status = 'active' AND expires_on < ? ORDER BY expires_on, id",
            (day.isoformat(),),
        ).fetchall()
        breakage = sum(int(row["balance_cents"]) for row in rows)
        for row in rows:
            conn.execute(
                "UPDATE vouchers SET status = 'expired', closed_on = ? WHERE id = ?",
                (day.isoformat(), int(row["id"])),
            )
            audit.record(
                conn,
                actor,
                "vouchers.expire",
                "voucher",
                int(row["id"]),
                {"code": row["code"], "breakage_cents": int(row["balance_cents"])},
            )
    return {
        "as_of": day.isoformat(),
        "expired": len(rows),
        "breakage_cents": breakage,
        "codes": [str(row["code"]) for row in rows],
    }


# ------------------------------------------------------------------ reports


def liability_report(conn: sqlite3.Connection) -> dict[str, Any]:
    """Outstanding voucher liability, by design and in total."""
    designs = list_designs(conn)
    totals = conn.execute(
        """
        SELECT
          (SELECT COUNT(*) FROM vouchers WHERE status = 'active') AS active,
          (SELECT COALESCE(SUM(balance_cents), 0) FROM vouchers
            WHERE status = 'active') AS outstanding_cents,
          (SELECT COALESCE(SUM(loaded_cents), 0) FROM vouchers) AS loaded_cents,
          (SELECT COALESCE(SUM(paid_cents), 0) FROM vouchers) AS paid_cents,
          (SELECT COALESCE(SUM(amount_cents), 0) FROM voucher_redemptions
            WHERE status = 'completed') AS redeemed_cents,
          (SELECT COALESCE(SUM(balance_cents), 0) FROM vouchers
            WHERE status = 'expired') AS breakage_cents,
          (SELECT COALESCE(SUM(refunded_cents), 0) FROM vouchers)
            AS refunded_cents
        """
    ).fetchone()
    summary = row_dict(totals)
    summary = require_not_none(summary, "summary")
    summary["designs"] = designs
    return summary


def period_report(conn: sqlite3.Connection, *, since: str, until: str) -> dict[str, Any]:
    """Voucher activity in a window: issued, redeemed, broken, refunded."""
    start = parse_date(since, "since")
    end = parse_date(until, "until")
    if end < start:
        raise ValidationError("until is before since", code="bad_window")
    issued = conn.execute(
        "SELECT COUNT(*) AS n, COALESCE(SUM(face_value_cents), 0) AS face,"
        " COALESCE(SUM(paid_cents), 0) AS paid FROM vouchers"
        " WHERE issued_on BETWEEN ? AND ?",
        (start.isoformat(), end.isoformat()),
    ).fetchone()
    topups = conn.execute(
        "SELECT COUNT(*) AS n, COALESCE(SUM(amount_cents), 0) AS amount,"
        " COALESCE(SUM(paid_cents), 0) AS paid FROM voucher_topups"
        " WHERE topped_on BETWEEN ? AND ?",
        (start.isoformat(), end.isoformat()),
    ).fetchone()
    redeemed = conn.execute(
        "SELECT purpose, COUNT(*) AS n, COALESCE(SUM(amount_cents), 0) AS amount"
        " FROM voucher_redemptions WHERE status = 'completed'"
        " AND redeemed_on BETWEEN ? AND ? GROUP BY purpose ORDER BY purpose",
        (start.isoformat(), end.isoformat()),
    ).fetchall()
    closed = conn.execute(
        "SELECT status, COUNT(*) AS n,"
        " COALESCE(SUM(balance_cents), 0) AS balance,"
        " COALESCE(SUM(refunded_cents), 0) AS refunded FROM vouchers"
        " WHERE closed_on BETWEEN ? AND ? GROUP BY status ORDER BY status",
        (start.isoformat(), end.isoformat()),
    ).fetchall()
    by_purpose = {str(row["purpose"]): int(row["amount"]) for row in redeemed}
    closed_map = {str(row["status"]): row for row in closed}
    return {
        "since": start.isoformat(),
        "until": end.isoformat(),
        "issued_count": int(issued["n"]),
        "issued_face_cents": int(issued["face"]),
        "issued_paid_cents": int(issued["paid"]),
        "topup_count": int(topups["n"]),
        "topup_cents": int(topups["amount"]),
        "topup_paid_cents": int(topups["paid"]),
        "redeemed_count": sum(int(row["n"]) for row in redeemed),
        "redeemed_cents": sum(by_purpose.values()),
        "redeemed_by_purpose": by_purpose,
        "breakage_cents": int(closed_map["expired"]["balance"]) if "expired" in closed_map else 0,
        "refunded_cents": int(closed_map["refunded"]["refunded"])
        if "refunded" in closed_map
        else 0,
        "voided_count": int(closed_map["void"]["n"]) if "void" in closed_map else 0,
    }


def expiring_report(
    conn: sqlite3.Connection, *, as_of: str, within_days: int = 30
) -> dict[str, Any]:
    """Live vouchers expiring within a window, soonest first."""
    day = parse_date(as_of, "as_of")
    bounded_int(within_days, "within_days", minimum=0, maximum=3650)
    horizon = day + timedelta(days=within_days)
    rows = conn.execute(
        "SELECT id FROM vouchers WHERE status = 'active'"
        " AND expires_on BETWEEN ? AND ? ORDER BY expires_on, id",
        (day.isoformat(), horizon.isoformat()),
    ).fetchall()
    vouchers = [_voucher_view(conn, int(row["id"])) for row in rows]
    return {
        "as_of": day.isoformat(),
        "within_days": within_days,
        "count": len(vouchers),
        "balance_cents": sum(int(v["balance_cents"]) for v in vouchers),
        "vouchers": vouchers,
    }
