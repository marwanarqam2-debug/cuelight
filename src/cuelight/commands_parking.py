"""CLI commands for venue car-park operations."""

from __future__ import annotations

import argparse
from typing import Any

from cuelight import parking
from cuelight.cli_common import Context, Result, add_command, add_group
from cuelight.render import money_rows, table
from cuelight.validation import format_bp, format_cents, parse_cents, parse_percent_bp


def register(subparsers: Any) -> None:
    """Register the ``parking`` command group."""
    group = add_group(subparsers, "parking", "Car parks, permits, enforcement, EV")

    lot = add_command(group, "lot-add", "Register a car park", _lot_add)
    lot.add_argument("code")
    lot.add_argument("venue")
    lot.add_argument("name")
    lot.add_argument("hourly")
    lot.add_argument("--standard", type=int, default=0)
    lot.add_argument("--accessible", type=int, default=0)
    lot.add_argument("--ev", type=int, default=0)
    lot.add_argument("--coach", type=int, default=0)
    lot.add_argument("--staff", type=int, default=0)
    lot.add_argument("--daily-cap", default="0")
    lot.add_argument("--event-flat", default="0")
    lot.add_argument("--grace-minutes", type=int, default=15)
    lot.add_argument("--max-stay-minutes", type=int, default=0)
    lot.add_argument("--ev-price", default="0")
    lot.add_argument("--idle-fee-per-minute", default="0")
    lot.add_argument("--idle-grace-minutes", type=int, default=15)
    lot.add_argument("--notes", default="")

    lots = add_command(group, "lots", "List car parks", _lot_list)
    lots.add_argument("--venue")
    lots.add_argument("--status", choices=parking.LOT_STATUSES)

    lot_show = add_command(group, "lot-show", "Show one car park", _lot_show)
    lot_show.add_argument("code")

    lot_status = add_command(group, "lot-status", "Open/close a car park", _lot_status)
    lot_status.add_argument("code")
    lot_status.add_argument("status", choices=parking.LOT_STATUSES)
    lot_status.add_argument("--reason", default="")

    capacity = add_command(group, "lot-capacity", "Resize a bay type", _capacity)
    capacity.add_argument("code")
    capacity.add_argument("bay_type", choices=parking.BAY_TYPES)
    capacity.add_argument("capacity", type=int)

    permit = add_command(group, "permit-add", "Issue a permit", _permit_add)
    permit.add_argument("code")
    permit.add_argument("lot")
    permit.add_argument("plate")
    permit.add_argument("holder_name")
    permit.add_argument("kind", choices=parking.PERMIT_KINDS)
    permit.add_argument("valid_from_on")
    permit.add_argument("valid_until_on")
    permit.add_argument("--discount-percent")
    permit.add_argument("--price", default="0")
    permit.add_argument("--notes", default="")

    permits = add_command(group, "permits", "List permits", _permit_list)
    permits.add_argument("--lot")
    permits.add_argument("--kind", choices=parking.PERMIT_KINDS)
    permits.add_argument("--status", choices=parking.PERMIT_STATUSES)
    permits.add_argument("--plate")

    permit_show = add_command(group, "permit-show", "Show one permit", _permit_show)
    permit_show.add_argument("code")
    permit_show.add_argument("--as-of")

    permit_status = add_command(
        group, "permit-status", "Suspend/reinstate/revoke a permit", _permit_status
    )
    permit_status.add_argument("code")
    permit_status.add_argument("status", choices=parking.PERMIT_STATUSES)
    permit_status.add_argument("--reason", default="")

    renew = add_command(group, "permit-renew", "Renew a permit", _permit_renew)
    renew.add_argument("code")
    renew.add_argument("new_valid_until_on")

    enter = add_command(group, "enter", "Open a parking session", _enter)
    enter.add_argument("code")
    enter.add_argument("lot")
    enter.add_argument("plate")
    enter.add_argument("entered_at")
    enter.add_argument("--bay-type", default="standard", choices=parking.BAY_TYPES)
    enter.add_argument("--permit")
    enter.add_argument("--event", action="store_true")
    enter.add_argument("--event-name", default="")

    sessions = add_command(group, "sessions", "List parking sessions", _session_list)
    sessions.add_argument("--lot")
    sessions.add_argument("--status", choices=parking.SESSION_STATUSES)
    sessions.add_argument("--plate")
    sessions.add_argument("--bay-type", choices=parking.BAY_TYPES)

    session_show = add_command(group, "session-show", "Show one session", _session_show)
    session_show.add_argument("code")
    session_show.add_argument("--as-of")

    exit_cmd = add_command(group, "exit", "Close a session and price it", _exit)
    exit_cmd.add_argument("code")
    exit_cmd.add_argument("exited_at")

    pay = add_command(group, "session-pay", "Pay a closed session", _session_pay)
    pay.add_argument("code")
    pay.add_argument("amount")
    pay.add_argument("reference")
    pay.add_argument("on")

    waive = add_command(group, "session-waive", "Waive a session charge", _session_waive)
    waive.add_argument("code")
    waive.add_argument("reason")

    void = add_command(group, "session-void", "Void an open session", _session_void)
    void.add_argument("code")
    void.add_argument("reason")

    ev_start = add_command(group, "ev-start", "Start EV charging", _ev_start)
    ev_start.add_argument("code")
    ev_start.add_argument("session")
    ev_start.add_argument("started_at")

    ev_list = add_command(group, "ev-charges", "List EV charges", _ev_list)
    ev_list.add_argument("--session")
    ev_list.add_argument("--status", choices=parking.EV_STATUSES)

    ev_show = add_command(group, "ev-show", "Show one EV charge", _ev_show)
    ev_show.add_argument("code")

    ev_complete = add_command(group, "ev-complete", "Complete EV charging", _ev_complete)
    ev_complete.add_argument("code")
    ev_complete.add_argument("kwh")
    ev_complete.add_argument("completed_at")

    ev_finish = add_command(group, "ev-finish", "Unplug and settle idle fees", _ev_finish)
    ev_finish.add_argument("code")
    ev_finish.add_argument("ended_at")

    notice = add_command(group, "notice-issue", "Issue an enforcement notice", _notice_add)
    notice.add_argument("code")
    notice.add_argument("lot")
    notice.add_argument("plate")
    notice.add_argument("kind", choices=parking.NOTICE_KINDS)
    notice.add_argument("issued_at")
    notice.add_argument("--session")
    notice.add_argument("--fine")
    notice.add_argument("--detail", default="")

    notices = add_command(group, "notices", "List enforcement notices", _notice_list)
    notices.add_argument("--lot")
    notices.add_argument("--status", choices=parking.NOTICE_STATUSES)
    notices.add_argument("--plate")
    notices.add_argument("--as-of")

    notice_show = add_command(group, "notice-show", "Show one notice", _notice_show)
    notice_show.add_argument("code")
    notice_show.add_argument("--as-of")

    appeal = add_command(group, "notice-appeal", "Appeal a notice", _notice_appeal)
    appeal.add_argument("code")
    appeal.add_argument("on")
    appeal.add_argument("grounds")

    decide = add_command(group, "notice-decide", "Decide an appeal", _notice_decide)
    decide.add_argument("code")
    decide.add_argument("outcome", choices=("upheld", "cancelled"))
    decide.add_argument("on")
    decide.add_argument("reason")

    cancel = add_command(group, "notice-cancel", "Cancel a notice", _notice_cancel)
    cancel.add_argument("code")
    cancel.add_argument("on")
    cancel.add_argument("reason")

    escalate = add_command(group, "notice-escalate", "Escalate a notice", _notice_escalate)
    escalate.add_argument("code")
    escalate.add_argument("on")

    notice_pay = add_command(group, "notice-pay", "Pay a notice", _notice_pay)
    notice_pay.add_argument("code")
    notice_pay.add_argument("amount")
    notice_pay.add_argument("reference")
    notice_pay.add_argument("on")

    occupancy = add_command(group, "occupancy", "Occupancy by bay type", _occupancy)
    occupancy.add_argument("lot")

    revenue = add_command(group, "revenue", "Revenue by tariff and permit", _revenue)
    revenue.add_argument("from_on")
    revenue.add_argument("to_on")
    revenue.add_argument("--lot")

    enforcement = add_command(group, "enforcement", "Enforcement pipeline", _enforcement)
    enforcement.add_argument("as_of")

    digest = add_command(group, "digest", "Car-park digest", _digest)
    digest.add_argument("at")


def _lot_table(rows: list[dict[str, Any]]) -> str:
    shown = money_rows(
        rows,
        {
            "hourly_cents": "hourly",
            "daily_cap_cents": "daily_cap",
            "event_flat_cents": "event_flat",
        },
    )
    return table(
        shown,
        [
            ("code", "Car park"),
            ("name", "Name"),
            ("venue_code", "Venue"),
            ("status", "Status"),
            ("total_capacity", "Bays"),
            ("open_sessions", "Inside"),
            ("hourly", "Hourly"),
            ("daily_cap", "Daily cap"),
            ("event_flat", "Event flat"),
            ("grace_minutes", "Grace"),
            ("max_stay_minutes", "Max stay"),
        ],
    )


def _lot_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = parking.create_lot(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        venue_code=args.venue,
        name=args.name,
        capacities={
            "standard": args.standard,
            "accessible": args.accessible,
            "ev": args.ev,
            "coach": args.coach,
            "staff": args.staff,
        },
        hourly_cents=parse_cents(args.hourly, "hourly"),
        daily_cap_cents=parse_cents(args.daily_cap, "daily_cap"),
        event_flat_cents=parse_cents(args.event_flat, "event_flat"),
        grace_minutes=args.grace_minutes,
        max_stay_minutes=args.max_stay_minutes,
        ev_price_cents=parse_cents(args.ev_price, "ev_price"),
        idle_fee_cents_per_minute=parse_cents(args.idle_fee_per_minute, "idle_fee_per_minute"),
        idle_grace_minutes=args.idle_grace_minutes,
        notes=args.notes,
    )
    return Result(
        data,
        f"Car park {data['code']} at {data['venue_code']}:"
        f" {data['total_capacity']} bay(s),"
        f" {format_cents(int(data['hourly_cents']))} per hour.",
    )


def _lot_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = parking.list_lots(ctx.conn, venue_code=args.venue, status=args.status)
    return Result(rows, _lot_table(rows))


def _lot_show(ctx: Context, args: argparse.Namespace) -> Result:
    data = parking.get_lot(ctx.conn, args.code)
    rows = [{"bay_type": bay, **data["occupancy"][bay]} for bay in parking.BAY_TYPES]
    lines = [
        _lot_table([data]),
        table(
            rows,
            [
                ("bay_type", "Bay type"),
                ("capacity", "Capacity"),
                ("open", "Inside"),
                ("free", "Free"),
            ],
        ),
    ]
    return Result(data, "\n".join(lines))


def _lot_status(ctx: Context, args: argparse.Namespace) -> Result:
    data = parking.set_lot_status(
        ctx.conn, ctx.require_actor(), args.code, args.status, reason=args.reason
    )
    return Result(data, f"Car park {data['code']} is now {data['status']}.")


def _capacity(ctx: Context, args: argparse.Namespace) -> Result:
    data = parking.set_capacity(
        ctx.conn, ctx.require_actor(), args.code, args.bay_type, args.capacity
    )
    return Result(
        data,
        f"Car park {data['code']} now has {args.capacity} {args.bay_type} bay(s).",
    )


def _permit_table(rows: list[dict[str, Any]]) -> str:
    shown = money_rows(rows, {"price_cents": "price"})
    shown = [{**row, "discount": format_bp(int(row["discount_bp"]))} for row in shown]
    return table(
        shown,
        [
            ("code", "Permit"),
            ("lot_code", "Car park"),
            ("plate", "Plate"),
            ("holder_name", "Holder"),
            ("kind", "Kind"),
            ("valid_from_on", "From"),
            ("valid_until_on", "Until"),
            ("discount", "Discount"),
            ("price", "Price"),
            ("status", "Status"),
        ],
    )


def _permit_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = parking.create_permit(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        lot_code=args.lot,
        plate=args.plate,
        holder_name=args.holder_name,
        kind=args.kind,
        valid_from_on=args.valid_from_on,
        valid_until_on=args.valid_until_on,
        discount_bp=(
            parse_percent_bp(args.discount_percent, "discount_percent")
            if args.discount_percent is not None
            else None
        ),
        price_cents=parse_cents(args.price, "price"),
        notes=args.notes,
    )
    return Result(
        data,
        f"Permit {data['code']} ({data['kind']}) for plate {data['plate']}"
        f" to {data['valid_until_on']},"
        f" discount {format_bp(int(data['discount_bp']))}.",
    )


def _permit_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = parking.list_permits(
        ctx.conn, lot_code=args.lot, kind=args.kind, status=args.status, plate=args.plate
    )
    return Result(rows, _permit_table(rows))


def _permit_show(ctx: Context, args: argparse.Namespace) -> Result:
    data = parking.get_permit(ctx.conn, args.code, as_of=args.as_of)
    lines = [
        _permit_table([data]),
        f"Entitled bays: {', '.join(data['entitled_bays'])}.",
    ]
    return Result(data, "\n".join(lines))


def _permit_status(ctx: Context, args: argparse.Namespace) -> Result:
    data = parking.set_permit_status(
        ctx.conn, ctx.require_actor(), args.code, args.status, reason=args.reason
    )
    return Result(data, f"Permit {data['code']} is now {data['status']}.")


def _permit_renew(ctx: Context, args: argparse.Namespace) -> Result:
    data = parking.renew_permit(
        ctx.conn, ctx.require_actor(), args.code, new_valid_until_on=args.new_valid_until_on
    )
    return Result(data, f"Permit {data['code']} renewed to {data['valid_until_on']}.")


def _session_table(rows: list[dict[str, Any]]) -> str:
    shown = money_rows(rows, {"charge_cents": "charge", "ev_total_cents": "ev_total"})
    return table(
        shown,
        [
            ("code", "Session"),
            ("lot_code", "Car park"),
            ("plate", "Plate"),
            ("bay_type", "Bay"),
            ("permit_code", "Permit"),
            ("entered_at", "Entered"),
            ("exited_at", "Exited"),
            ("minutes", "Minutes"),
            ("tariff_kind", "Tariff"),
            ("charge", "Charge"),
            ("ev_total", "EV"),
            ("overstay", "Overstay"),
            ("status", "Status"),
            ("payment_status", "Payment"),
        ],
    )


def _enter(ctx: Context, args: argparse.Namespace) -> Result:
    data = parking.enter_session(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        lot_code=args.lot,
        plate=args.plate,
        entered_at=args.entered_at,
        bay_type=args.bay_type,
        permit_code=args.permit,
        event=args.event,
        event_name=args.event_name,
    )
    permit_text = f" on permit {data['permit_code']}" if data["permit_code"] else ""
    return Result(
        data,
        f"Session {data['code']}: plate {data['plate']} in a {data['bay_type']}"
        f" bay at {data['lot_code']}{permit_text}.",
    )


def _session_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = parking.list_sessions(
        ctx.conn,
        lot_code=args.lot,
        status=args.status,
        plate=args.plate,
        bay_type=args.bay_type,
    )
    return Result(rows, _session_table(rows))


def _session_show(ctx: Context, args: argparse.Namespace) -> Result:
    data = parking.get_session(ctx.conn, args.code, as_of=args.as_of)
    lines = [_session_table([data])]
    if data.get("charge_so_far_cents") is not None:
        lines.append(
            f"So far: {data['minutes_so_far']} minute(s),"
            f" {format_cents(int(data['charge_so_far_cents']))}."
        )
    return Result(data, "\n".join(lines))


def _exit(ctx: Context, args: argparse.Namespace) -> Result:
    data = parking.exit_session(ctx.conn, ctx.require_actor(), args.code, exited_at=args.exited_at)
    return Result(
        data,
        f"Session {data['code']} closed after {data['minutes']} minute(s):"
        f" {format_cents(int(data['charge_cents']))} ({data['tariff_kind']})"
        f"{', overstay' if data['overstay'] else ''}.",
    )


def _session_pay(ctx: Context, args: argparse.Namespace) -> Result:
    data = parking.pay_session(
        ctx.conn,
        ctx.require_actor(),
        args.code,
        amount_cents=parse_cents(args.amount, "amount"),
        reference=args.reference,
        on=args.on,
    )
    return Result(
        data,
        f"Session {data['code']} paid {format_cents(int(data['paid_cents']))}.",
    )


def _session_waive(ctx: Context, args: argparse.Namespace) -> Result:
    data = parking.waive_session(ctx.conn, ctx.require_actor(), args.code, reason=args.reason)
    return Result(data, f"Session {data['code']} charge waived.")


def _session_void(ctx: Context, args: argparse.Namespace) -> Result:
    data = parking.void_session(ctx.conn, ctx.require_actor(), args.code, reason=args.reason)
    return Result(data, f"Session {data['code']} voided.")


def _ev_table(rows: list[dict[str, Any]]) -> str:
    shown = money_rows(
        rows,
        {"energy_cents": "energy", "idle_cents": "idle", "total_cents": "total"},
    )
    return table(
        shown,
        [
            ("code", "Charge"),
            ("session_code", "Session"),
            ("plate", "Plate"),
            ("started_at", "Started"),
            ("completed_at", "Completed"),
            ("ended_at", "Unplugged"),
            ("kwh", "Energy used"),
            ("energy", "Energy"),
            ("idle_minutes", "Idle min"),
            ("idle", "Idle fee"),
            ("total", "Total"),
            ("status", "Status"),
        ],
    )


def _ev_start(ctx: Context, args: argparse.Namespace) -> Result:
    data = parking.start_ev_charge(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        session_code=args.session,
        started_at=args.started_at,
    )
    return Result(data, f"EV charge {data['code']} started for session {data['session_code']}.")


def _ev_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = parking.list_ev_charges(ctx.conn, session_code=args.session, status=args.status)
    return Result(rows, _ev_table(rows))


def _ev_show(ctx: Context, args: argparse.Namespace) -> Result:
    data = parking.get_ev_charge(ctx.conn, args.code)
    return Result(data, _ev_table([data]))


def _ev_complete(ctx: Context, args: argparse.Namespace) -> Result:
    data = parking.complete_ev_charge(
        ctx.conn,
        ctx.require_actor(),
        args.code,
        kwh_milli=parking.parse_kwh_milli(args.kwh),
        completed_at=args.completed_at,
    )
    return Result(
        data,
        f"EV charge {data['code']} complete: {data['kwh']},"
        f" {format_cents(int(data['energy_cents']))}.",
    )


def _ev_finish(ctx: Context, args: argparse.Namespace) -> Result:
    data = parking.finish_ev_charge(
        ctx.conn, ctx.require_actor(), args.code, ended_at=args.ended_at
    )
    return Result(
        data,
        f"EV charge {data['code']} finished: energy"
        f" {format_cents(int(data['energy_cents']))}, idle"
        f" {format_cents(int(data['idle_cents']))}"
        f" ({data['idle_minutes']} minute(s)), total"
        f" {format_cents(int(data['total_cents']))}.",
    )


def _notice_table(rows: list[dict[str, Any]]) -> str:
    shown = money_rows(
        rows, {"fine_cents": "fine", "amount_due_cents": "due", "paid_cents": "paid"}
    )
    return table(
        shown,
        [
            ("code", "Notice"),
            ("lot_code", "Car park"),
            ("plate", "Plate"),
            ("kind", "Kind"),
            ("session_code", "Session"),
            ("issued_at", "Issued"),
            ("fine", "Fine"),
            ("due", "Due"),
            ("paid", "Paid"),
            ("status", "Status"),
        ],
    )


def _notice_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = parking.issue_notice(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        lot_code=args.lot,
        plate=args.plate,
        kind=args.kind,
        issued_at=args.issued_at,
        session_code=args.session,
        fine_cents=parse_cents(args.fine, "fine") if args.fine is not None else None,
        detail=args.detail,
    )
    return Result(
        data,
        f"Notice {data['code']} ({data['kind']}) issued to plate {data['plate']}:"
        f" fine {format_cents(int(data['fine_cents']))}.",
    )


def _notice_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = parking.list_notices(
        ctx.conn, lot_code=args.lot, status=args.status, plate=args.plate, as_of=args.as_of
    )
    return Result(rows, _notice_table(rows))


def _notice_show(ctx: Context, args: argparse.Namespace) -> Result:
    data = parking.get_notice(ctx.conn, args.code, as_of=args.as_of)
    lines = [
        _notice_table([data]),
        f"Early payment until {data['early_payment_until']},"
        f" appeal until {data['appeal_until']}.",
    ]
    return Result(data, "\n".join(lines))


def _notice_appeal(ctx: Context, args: argparse.Namespace) -> Result:
    data = parking.appeal_notice(
        ctx.conn, ctx.require_actor(), args.code, on=args.on, grounds=args.grounds
    )
    return Result(data, f"Notice {data['code']} appealed.")


def _notice_decide(ctx: Context, args: argparse.Namespace) -> Result:
    data = parking.decide_appeal(
        ctx.conn,
        ctx.require_actor(),
        args.code,
        args.outcome,
        on=args.on,
        reason=args.reason,
    )
    return Result(data, f"Notice {data['code']} appeal decided: {data['status']}.")


def _notice_cancel(ctx: Context, args: argparse.Namespace) -> Result:
    data = parking.cancel_notice(
        ctx.conn, ctx.require_actor(), args.code, on=args.on, reason=args.reason
    )
    return Result(data, f"Notice {data['code']} cancelled.")


def _notice_escalate(ctx: Context, args: argparse.Namespace) -> Result:
    data = parking.escalate_notice(ctx.conn, ctx.require_actor(), args.code, on=args.on)
    return Result(
        data,
        f"Notice {data['code']} escalated: now due"
        f" {format_cents(int(data['amount_due_cents']))}.",
    )


def _notice_pay(ctx: Context, args: argparse.Namespace) -> Result:
    data = parking.pay_notice(
        ctx.conn,
        ctx.require_actor(),
        args.code,
        amount_cents=parse_cents(args.amount, "amount"),
        reference=args.reference,
        on=args.on,
    )
    return Result(data, f"Notice {data['code']} paid {format_cents(int(data['paid_cents']))}.")


def _occupancy(ctx: Context, args: argparse.Namespace) -> Result:
    data = parking.occupancy_report(ctx.conn, args.lot)
    shown = [
        {**row, "occupancy": format_bp(int(row["occupancy_bp"]))} for row in data["by_bay_type"]
    ]
    lines = [
        f"Car park {data['lot_code']} ({data['status']}):"
        f" {data['open_sessions']} of {data['total_capacity']} bay(s) occupied.",
        table(
            shown,
            [
                ("bay_type", "Bay type"),
                ("capacity", "Capacity"),
                ("open", "Inside"),
                ("free", "Free"),
                ("occupancy", "Occupancy"),
            ],
        ),
    ]
    return Result(data, "\n".join(lines))


def _revenue(ctx: Context, args: argparse.Namespace) -> Result:
    data = parking.revenue_report(
        ctx.conn, from_on=args.from_on, to_on=args.to_on, lot_code=args.lot
    )
    rows = [
        {
            "tariff_kind": kind,
            "sessions": values["sessions"],
            "charge": format_cents(int(values["charge_cents"])),
            "discount": format_cents(int(values["discount_cents"])),
        }
        for kind, values in sorted(data["by_tariff"].items())
    ]
    lines = [
        f"Revenue {data['from_on']} to {data['to_on']}: sessions"
        f" {format_cents(int(data['session_charge_cents']))}, notices"
        f" {format_cents(int(data['notice_cents']))}, EV"
        f" {format_cents(int(data['ev_total_cents']))}, permits"
        f" {format_cents(int(data['permit_cents']))}, total"
        f" {format_cents(int(data['total_cents']))}; unpaid"
        f" {format_cents(int(data['unpaid_cents']))}"
        f" across {data['unpaid_sessions']} session(s).",
        table(
            rows,
            [
                ("tariff_kind", "Tariff"),
                ("sessions", "Sessions"),
                ("charge", "Charge"),
                ("discount", "Discount"),
            ],
        ),
    ]
    return Result(data, "\n".join(lines))


def _enforcement(ctx: Context, args: argparse.Namespace) -> Result:
    data = parking.enforcement_report(ctx.conn, as_of=args.as_of)
    text = (
        f"As of {data['as_of']}: notices {data['by_status'] or 'none'},"
        f" {data['live_notices']} live,"
        f" {format_cents(int(data['outstanding_cents']))} outstanding,"
        f" {data['appeal_overdue_count']} past the appeal deadline,"
        f" {format_cents(int(data['paid_cents']))} paid."
    )
    return Result(data, text, exit_code=1 if data["appeal_overdue_count"] else 0)


def _digest(ctx: Context, args: argparse.Namespace) -> Result:
    data = parking.digest(ctx.conn, at=args.at)
    text = (
        f"At {data['at']}: {data['open_sessions']} session(s) open across"
        f" {len(data['lots'])} car park(s), {data['overstay_count']} overstay(s),"
        f" {data['enforcement']['live_notices']} live notice(s),"
        f" revenue today {format_cents(int(data['revenue_today_cents']))},"
        f" {data['attention_count']} item(s) needing attention."
    )
    return Result(data, text, exit_code=1 if data["attention_count"] else 0)
