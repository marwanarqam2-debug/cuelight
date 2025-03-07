"""CLI commands for pyrotechnics and stage effects."""

from __future__ import annotations

import argparse
from typing import Any

from cuelight import pyro
from cuelight.cli_common import Context, Result, add_command, add_group
from cuelight.render import money_rows, table
from cuelight.validation import format_cents, parse_cents


def register(subparsers: Any) -> None:
    """Register the ``pyro`` command group."""
    group = add_group(subparsers, "pyro", "Pyrotechnics, magazines, firing plans")

    tech = add_command(group, "tech-add", "Register a pyrotechnician", _tech_add)
    tech.add_argument("code")
    tech.add_argument("name")
    tech.add_argument("licence_kind", choices=pyro.LICENCE_KINDS)
    tech.add_argument("licence_number")
    tech.add_argument("licence_expires_on")
    tech.add_argument("--notes", default="")

    techs = add_command(group, "techs", "List pyrotechnicians", _tech_list)
    techs.add_argument("--licence-kind", choices=pyro.LICENCE_KINDS)
    techs.add_argument("--status", choices=pyro.TECHNICIAN_STATUSES)
    techs.add_argument("--as-of")

    tech_show = add_command(group, "tech-show", "Show one pyrotechnician", _tech_show)
    tech_show.add_argument("code")
    tech_show.add_argument("--as-of")

    tech_status = add_command(group, "tech-status", "Suspend/reinstate/mark left", _tech_status)
    tech_status.add_argument("code")
    tech_status.add_argument("status", choices=pyro.TECHNICIAN_STATUSES)
    tech_status.add_argument("--reason", default="")

    renew = add_command(group, "tech-renew", "Renew/upgrade a licence", _tech_renew)
    renew.add_argument("code")
    renew.add_argument("licence_expires_on")
    renew.add_argument("--licence-number")
    renew.add_argument("--licence-kind", choices=pyro.LICENCE_KINDS)

    effect = add_command(group, "effect-add", "Define an effect type", _effect_add)
    effect.add_argument("code")
    effect.add_argument("name")
    effect.add_argument("hazard_class", choices=pyro.HAZARD_CLASSES)
    effect.add_argument("min_distance_cm", type=int)
    effect.add_argument("--unit-cost", default="0")
    effect.add_argument("--notes", default="")

    effects = add_command(group, "effects", "List effect types", _effect_list)
    effects.add_argument("--hazard-class", choices=pyro.HAZARD_CLASSES)
    effects.add_argument("--status", choices=pyro.EFFECT_STATUSES)

    effect_show = add_command(group, "effect-show", "Show one effect type", _effect_show)
    effect_show.add_argument("code")

    effect_status = add_command(
        group, "effect-status", "Retire/reactivate an effect", _effect_status
    )
    effect_status.add_argument("code")
    effect_status.add_argument("status", choices=pyro.EFFECT_STATUSES)

    magazine = add_command(group, "magazine-add", "Open a magazine", _magazine_add)
    magazine.add_argument("code")
    magazine.add_argument("venue")
    magazine.add_argument("name")
    magazine.add_argument("--cap-14s", type=int, default=0)
    magazine.add_argument("--cap-14g", type=int, default=0)
    magazine.add_argument("--cap-13g", type=int, default=0)
    magazine.add_argument("--cap-11g", type=int, default=0)
    magazine.add_argument("--location", default="")
    magazine.add_argument("--notes", default="")

    magazines = add_command(group, "magazines", "List magazines", _magazine_list)
    magazines.add_argument("--venue")
    magazines.add_argument("--status", choices=pyro.MAGAZINE_STATUSES)

    magazine_show = add_command(group, "magazine-show", "Show one magazine", _magazine_show)
    magazine_show.add_argument("code")

    capacity = add_command(group, "magazine-capacity", "Set a hazard capacity", _magazine_capacity)
    capacity.add_argument("code")
    capacity.add_argument("hazard_class", choices=pyro.HAZARD_CLASSES)
    capacity.add_argument("capacity_units", type=int)

    magazine_close = add_command(
        group, "magazine-close", "Close an empty magazine", _magazine_close
    )
    magazine_close.add_argument("code")

    lot = add_command(group, "lot-receive", "Receive a stock lot", _lot_receive)
    lot.add_argument("code")
    lot.add_argument("magazine")
    lot.add_argument("effect")
    lot.add_argument("quantity", type=int)
    lot.add_argument("received_on")
    lot.add_argument("expires_on")
    lot.add_argument("--supplier", default="")
    lot.add_argument("--unit-cost")

    lots = add_command(group, "lots", "List stock lots", _lot_list)
    lots.add_argument("--magazine")
    lots.add_argument("--effect")
    lots.add_argument("--status", choices=pyro.LOT_STATUSES)
    lots.add_argument("--as-of")

    lot_show = add_command(group, "lot-show", "Show one stock lot", _lot_show)
    lot_show.add_argument("code")
    lot_show.add_argument("--as-of")

    quarantine = add_command(group, "lot-quarantine", "Quarantine a lot", _lot_quarantine)
    quarantine.add_argument("code")
    quarantine.add_argument("on")
    quarantine.add_argument("reason")

    release = add_command(group, "lot-release", "Release a quarantined lot", _lot_release)
    release.add_argument("code")
    release.add_argument("on")
    release.add_argument("note")

    dispose = add_command(group, "lot-dispose", "Dispose of stock", _lot_dispose)
    dispose.add_argument("code")
    dispose.add_argument("on")
    dispose.add_argument("reason")
    dispose.add_argument("--quantity", type=int)

    plan = add_command(group, "plan-add", "Draft a firing plan", _plan_add)
    plan.add_argument("code")
    plan.add_argument("performance", type=int)
    plan.add_argument("technician")
    plan.add_argument("--notes", default="")

    plans = add_command(group, "plans", "List firing plans", _plan_list)
    plans.add_argument("--status", choices=pyro.PLAN_STATUSES)
    plans.add_argument("--performance", type=int)
    plans.add_argument("--technician")

    plan_show = add_command(group, "plan-show", "Show one firing plan", _plan_show)
    plan_show.add_argument("code")

    cue = add_command(group, "cue-add", "Add a cue to a draft plan", _cue_add)
    cue.add_argument("plan")
    cue.add_argument("cue_label")
    cue.add_argument("effect")
    cue.add_argument("lot")
    cue.add_argument("quantity", type=int)
    cue.add_argument("distance_cm", type=int)
    cue.add_argument("--position", default="")
    cue.add_argument("--notes", default="")

    cue_remove = add_command(group, "cue-remove", "Remove a draft cue", _cue_remove)
    cue_remove.add_argument("plan")
    cue_remove.add_argument("cue_label")

    approve = add_command(group, "plan-approve", "Approve a plan (second person)", _plan_approve)
    approve.add_argument("code")
    approve.add_argument("on")

    cancel = add_command(group, "plan-cancel", "Cancel a plan", _plan_cancel)
    cancel.add_argument("code")
    cancel.add_argument("reason")

    fire = add_command(group, "plan-fire", "Fire an approved plan", _plan_fire)
    fire.add_argument("code")
    fire.add_argument("at")
    fire.add_argument(
        "--actual",
        action="append",
        default=[],
        metavar="CUE:FIRED:MISFIRED",
        help="actuals for one cue; repeat per cue (default: fired in full)",
    )

    reconcile = add_command(group, "reconcile", "Stock reconciliation", _reconcile)
    reconcile.add_argument("--magazine")

    expiring = add_command(group, "expiring", "Expiring licences and lots", _expiring)
    expiring.add_argument("as_of")
    expiring.add_argument("--within-days", type=int, default=30)

    misfires = add_command(group, "misfires", "Misfire report", _misfires)
    misfires.add_argument("from_on")
    misfires.add_argument("to_on")

    digest = add_command(group, "digest", "Pyrotechnics digest", _digest)
    digest.add_argument("as_of")


def _tech_table(rows: list[dict[str, Any]]) -> str:
    return table(
        rows,
        [
            ("code", "Tech"),
            ("name", "Name"),
            ("licence_kind", "Licence"),
            ("licence_number", "Number"),
            ("licence_expires_on", "Expires"),
            ("status", "Status"),
        ],
    )


def _tech_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = pyro.add_technician(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        name=args.name,
        licence_kind=args.licence_kind,
        licence_number=args.licence_number,
        licence_expires_on=args.licence_expires_on,
        notes=args.notes,
    )
    return Result(
        data,
        f"Pyrotechnician {data['code']} ({data['name']}, {data['licence_kind']})"
        f" licensed to {data['licence_expires_on']}; may fire"
        f" {', '.join(data['may_fire'])}.",
    )


def _tech_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = pyro.list_technicians(
        ctx.conn, licence_kind=args.licence_kind, status=args.status, as_of=args.as_of
    )
    return Result(rows, _tech_table(rows))


def _tech_show(ctx: Context, args: argparse.Namespace) -> Result:
    data = pyro.get_technician(ctx.conn, args.code, as_of=args.as_of)
    lines = [_tech_table([data]), f"May fire: {', '.join(data['may_fire'])}."]
    if args.as_of:
        state = "live" if data["licence_live"] else "EXPIRED"
        lines.append(
            f"Licence {state} as of {args.as_of}" f" ({data['licence_days_left']} day(s) left)."
        )
    return Result(data, "\n".join(lines))


def _tech_status(ctx: Context, args: argparse.Namespace) -> Result:
    data = pyro.set_technician_status(
        ctx.conn, ctx.require_actor(), args.code, args.status, reason=args.reason
    )
    return Result(data, f"Pyrotechnician {data['code']} is now {data['status']}.")


def _tech_renew(ctx: Context, args: argparse.Namespace) -> Result:
    data = pyro.renew_licence(
        ctx.conn,
        ctx.require_actor(),
        args.code,
        licence_expires_on=args.licence_expires_on,
        licence_number=args.licence_number,
        licence_kind=args.licence_kind,
    )
    return Result(
        data,
        f"{data['code']}'s {data['licence_kind']} licence now runs to"
        f" {data['licence_expires_on']}.",
    )


def _effect_table(rows: list[dict[str, Any]]) -> str:
    return table(
        money_rows(rows, {"unit_cost_cents": "unit_cost", "stock_value_cents": "value"}),
        [
            ("code", "Effect"),
            ("name", "Name"),
            ("hazard_class", "Hazard"),
            ("min_distance_cm", "Min cm"),
            ("unit_cost", "Unit"),
            ("stock_on_hand", "On hand"),
            ("stock_quarantined", "Quarantined"),
            ("value", "Value"),
            ("status", "Status"),
        ],
    )


def _effect_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = pyro.add_effect_type(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        name=args.name,
        hazard_class=args.hazard_class,
        min_distance_cm=args.min_distance_cm,
        unit_cost_cents=parse_cents(args.unit_cost, "unit_cost"),
        notes=args.notes,
    )
    return Result(
        data,
        f"Effect {data['code']} ({data['name']}, {data['hazard_class']})"
        f" needs {data['min_distance_cm']}cm from the audience.",
    )


def _effect_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = pyro.list_effect_types(ctx.conn, hazard_class=args.hazard_class, status=args.status)
    return Result(rows, _effect_table(rows))


def _effect_show(ctx: Context, args: argparse.Namespace) -> Result:
    data = pyro.get_effect_type(ctx.conn, args.code)
    return Result(data, _effect_table([data]))


def _effect_status(ctx: Context, args: argparse.Namespace) -> Result:
    data = pyro.set_effect_status(ctx.conn, ctx.require_actor(), args.code, args.status)
    return Result(data, f"Effect {data['code']} is now {data['status']}.")


def _magazine_table(rows: list[dict[str, Any]]) -> str:
    shown = []
    for row in rows:
        item = dict(row)
        item["load_text"] = ", ".join(
            f"{hazard} {bucket['held']}/{bucket['capacity']}"
            for hazard, bucket in row["load"].items()
        )
        shown.append(item)
    return table(
        shown,
        [
            ("code", "Magazine"),
            ("venue_code", "Venue"),
            ("name", "Name"),
            ("location", "Location"),
            ("load_text", "Held/capacity"),
            ("status", "Status"),
        ],
    )


def _magazine_add(ctx: Context, args: argparse.Namespace) -> Result:
    capacities = {}
    for hazard, capacity in (
        ("1.4S", args.cap_14s),
        ("1.4G", args.cap_14g),
        ("1.3G", args.cap_13g),
        ("1.1G", args.cap_11g),
    ):
        if capacity:
            capacities[hazard] = capacity
    data = pyro.add_magazine(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        venue_code=args.venue,
        name=args.name,
        capacities=capacities,
        location=args.location,
        notes=args.notes,
    )
    return Result(
        data,
        f"Magazine {data['code']} at {data['venue_code']} open with" f" capacities {capacities}.",
    )


def _magazine_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = pyro.list_magazines(ctx.conn, venue_code=args.venue, status=args.status)
    return Result(rows, _magazine_table(rows))


def _magazine_show(ctx: Context, args: argparse.Namespace) -> Result:
    data = pyro.get_magazine(ctx.conn, args.code)
    return Result(data, _magazine_table([data]))


def _magazine_capacity(ctx: Context, args: argparse.Namespace) -> Result:
    data = pyro.set_magazine_capacity(
        ctx.conn, ctx.require_actor(), args.code, args.hazard_class, args.capacity_units
    )
    return Result(
        data,
        f"Magazine {data['code']} now takes {args.capacity_units}" f" {args.hazard_class} unit(s).",
    )


def _magazine_close(ctx: Context, args: argparse.Namespace) -> Result:
    data = pyro.close_magazine(ctx.conn, ctx.require_actor(), args.code)
    return Result(data, f"Magazine {data['code']} closed.")


def _lot_table(rows: list[dict[str, Any]]) -> str:
    return table(
        money_rows(rows, {"value_cents": "value"}),
        [
            ("code", "Lot"),
            ("magazine_code", "Magazine"),
            ("effect_code", "Effect"),
            ("hazard_class", "Hazard"),
            ("quantity_on_hand", "On hand"),
            ("quantity_quarantined", "Quarantined"),
            ("reserved", "Reserved"),
            ("available", "Available"),
            ("expires_on", "Expires"),
            ("value", "Value"),
            ("status", "Status"),
        ],
    )


def _lot_receive(ctx: Context, args: argparse.Namespace) -> Result:
    data = pyro.receive_lot(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        magazine_code=args.magazine,
        effect_code=args.effect,
        quantity=args.quantity,
        received_on=args.received_on,
        expires_on=args.expires_on,
        supplier=args.supplier,
        unit_cost_cents=(parse_cents(args.unit_cost, "unit_cost") if args.unit_cost else None),
    )
    return Result(
        data,
        f"Lot {data['code']}: {data['quantity_on_hand']} x {data['effect_code']}"
        f" in {data['magazine_code']}, expires {data['expires_on']}.",
    )


def _lot_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = pyro.list_lots(
        ctx.conn,
        magazine_code=args.magazine,
        effect_code=args.effect,
        status=args.status,
        as_of=args.as_of,
    )
    return Result(rows, _lot_table(rows))


def _lot_show(ctx: Context, args: argparse.Namespace) -> Result:
    data = pyro.get_lot(ctx.conn, args.code, as_of=args.as_of)
    lines = [_lot_table([data])]
    if data["quarantine_reason"]:
        lines.append(f"Quarantine: {data['quarantine_reason']}")
    if args.as_of:
        lines.append(
            f"{'EXPIRED' if data['expired'] else 'Live'} as of {args.as_of}"
            f" ({data['days_left']} day(s) left)."
        )
    return Result(data, "\n".join(lines))


def _lot_quarantine(ctx: Context, args: argparse.Namespace) -> Result:
    data = pyro.quarantine_lot(
        ctx.conn, ctx.require_actor(), args.code, on=args.on, reason=args.reason
    )
    return Result(data, f"Lot {data['code']} quarantined ({data['quantity_quarantined']} unit(s)).")


def _lot_release(ctx: Context, args: argparse.Namespace) -> Result:
    data = pyro.release_lot(ctx.conn, ctx.require_actor(), args.code, on=args.on, note=args.note)
    return Result(data, f"Lot {data['code']} released ({data['quantity_on_hand']} on hand).")


def _lot_dispose(ctx: Context, args: argparse.Namespace) -> Result:
    data = pyro.dispose_lot(
        ctx.conn,
        ctx.require_actor(),
        args.code,
        on=args.on,
        reason=args.reason,
        quantity=args.quantity,
    )
    return Result(
        data,
        f"Lot {data['code']} disposed down to {data['quantity_on_hand']} on hand,"
        f" {data['quantity_quarantined']} quarantined ({data['status']}).",
    )


def _plan_table(rows: list[dict[str, Any]]) -> str:
    return table(
        rows,
        [
            ("code", "Plan"),
            ("production_code", "Production"),
            ("venue_code", "Venue"),
            ("performance_starts_at", "Curtain"),
            ("technician_code", "Tech"),
            ("cue_count", "Cues"),
            ("planned_units", "Planned"),
            ("max_hazard_class", "Max hazard"),
            ("status", "Status"),
        ],
    )


def _plan_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = pyro.create_plan(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        performance_id=args.performance,
        technician_code=args.technician,
        notes=args.notes,
    )
    return Result(
        data,
        f"Firing plan {data['code']} drafted for {data['production_code']}"
        f" under {data['technician_code']}.",
    )


def _plan_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = pyro.list_plans(
        ctx.conn,
        status=args.status,
        performance_id=args.performance,
        technician_code=args.technician,
    )
    return Result(rows, _plan_table(rows))


def _plan_show(ctx: Context, args: argparse.Namespace) -> Result:
    data = pyro.get_plan(ctx.conn, args.code)
    lines = [_plan_table([data])]
    if data["cues"]:
        lines.append(
            table(
                data["cues"],
                [
                    ("cue_label", "Cue"),
                    ("effect_code", "Effect"),
                    ("hazard_class", "Hazard"),
                    ("lot_code", "Lot"),
                    ("quantity", "Qty"),
                    ("distance_cm", "Cm"),
                    ("position", "Position"),
                    ("fired_quantity", "Fired"),
                    ("misfire_quantity", "Misfired"),
                    ("status", "Status"),
                ],
            )
        )
    return Result(data, "\n".join(lines))


def _cue_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = pyro.add_cue(
        ctx.conn,
        ctx.require_actor(),
        args.plan,
        cue_label=args.cue_label,
        effect_code=args.effect,
        lot_code=args.lot,
        quantity=args.quantity,
        distance_cm=args.distance_cm,
        position=args.position,
        notes=args.notes,
    )
    return Result(
        data,
        f"Cue {args.cue_label} added to plan {data['code']}"
        f" ({data['cue_count']} cue(s), {data['planned_units']} unit(s)).",
    )


def _cue_remove(ctx: Context, args: argparse.Namespace) -> Result:
    data = pyro.remove_cue(ctx.conn, ctx.require_actor(), args.plan, args.cue_label)
    return Result(data, f"Cue {args.cue_label} removed from plan {data['code']}.")


def _plan_approve(ctx: Context, args: argparse.Namespace) -> Result:
    data = pyro.approve_plan(ctx.conn, ctx.require_actor(), args.code, on=args.on)
    return Result(
        data,
        f"Plan {data['code']} approved by {data['approved_by']}" f" ({data['cue_count']} cue(s)).",
    )


def _plan_cancel(ctx: Context, args: argparse.Namespace) -> Result:
    data = pyro.cancel_plan(ctx.conn, ctx.require_actor(), args.code, reason=args.reason)
    return Result(data, f"Plan {data['code']} cancelled.")


def _plan_fire(ctx: Context, args: argparse.Namespace) -> Result:
    from cuelight.errors import ValidationError

    actuals: dict[str, tuple[int, int]] = {}
    for item in args.actual:
        parts = item.split(":")
        if len(parts) != 3:
            raise ValidationError(
                f"--actual must be CUE:FIRED:MISFIRED, not {item}", code="bad_actual"
            )
        label, fired, misfired = parts
        try:
            actuals[label] = (int(fired), int(misfired))
        except ValueError:
            raise ValidationError(
                f"--actual counts must be integers, not {item}", code="bad_actual"
            ) from None
    data = pyro.fire_plan(
        ctx.conn, ctx.require_actor(), args.code, at=args.at, actuals=actuals or None
    )
    return Result(
        data,
        f"Plan {data['code']} fired: {data['fired_units']} unit(s) fired,"
        f" {data['misfire_units']} misfired.",
    )


def _reconcile(ctx: Context, args: argparse.Namespace) -> Result:
    data = pyro.reconciliation_report(ctx.conn, magazine_code=args.magazine)
    lines = [
        f"{data['lot_count']} lot(s): {data['units_on_hand']} on hand"
        f" ({format_cents(data['value_cents'])}),"
        f" {data['units_quarantined']} quarantined,"
        f" {data['units_fired']} fired, {data['units_misfired']} misfired,"
        f" {data['variance_count']} variance lot(s).",
        table(
            money_rows(data["lots"], {"value_cents": "value"}),
            [
                ("lot_code", "Lot"),
                ("effect_code", "Effect"),
                ("received", "Received"),
                ("fired", "Fired"),
                ("misfired", "Misfired"),
                ("disposed", "Disposed"),
                ("on_hand", "On hand"),
                ("quarantined", "Quarantined"),
                ("variance", "Variance"),
                ("value", "Value"),
            ],
        ),
    ]
    return Result(data, "\n".join(lines), exit_code=1 if data["variance_count"] else 0)


def _expiring(ctx: Context, args: argparse.Namespace) -> Result:
    data = pyro.expiring_report(ctx.conn, as_of=args.as_of, within_days=args.within_days)
    lines = [
        f"As of {data['as_of']}: {data['licence_count']} licence(s)"
        f" ({data['expired_licences']} expired) and {data['lot_count']} lot(s)"
        f" ({data['expired_lots']} expired, {data['units_at_risk']} unit(s))"
        f" expire within {data['within_days']} day(s).",
        _tech_table(data["licences"]),
        _lot_table(data["lots"]),
    ]
    attention = data["expired_licences"] + data["expired_lots"]
    return Result(data, "\n".join(lines), exit_code=1 if attention else 0)


def _misfires(ctx: Context, args: argparse.Namespace) -> Result:
    data = pyro.misfire_report(ctx.conn, from_on=args.from_on, to_on=args.to_on)
    text = (
        f"Misfires {data['from_on']} to {data['to_on']}:"
        f" {data['misfire_units']} of {data['planned_units']} planned unit(s)"
        f" ({data['misfire_rate_bp'] / 100:.2f}%),"
        f" by effect {data['by_effect'] or 'none'},"
        f" by technician {data['by_technician'] or 'none'}."
    )
    return Result(data, text, exit_code=1 if data["misfire_units"] else 0)


def _digest(ctx: Context, args: argparse.Namespace) -> Result:
    data = pyro.digest(ctx.conn, as_of=args.as_of)
    text = (
        f"As of {data['as_of']}: {data['active_technicians']} active"
        f" pyrotechnician(s) ({data['expired_licences']} expired licence(s)),"
        f" {data['units_on_hand']} unit(s) on hand"
        f" ({format_cents(data['stock_value_cents'])}),"
        f" {data['units_quarantined']} quarantined in"
        f" {data['quarantined_lots']} lot(s),"
        f" {data['expired_lots']} expired lot(s),"
        f" {data['draft_plans']} draft plan(s),"
        f" {data['approved_upcoming_plans']} approved upcoming,"
        f" {data['attention_count']} item(s) needing attention."
    )
    return Result(data, text, exit_code=1 if data["attention_count"] else 0)
