"""CLI commands for the stage armoury and weapons custody."""

from __future__ import annotations

import argparse
from typing import Any

from cuelight import armoury
from cuelight.cli_common import Context, Result, add_command, add_group
from cuelight.render import key_values, table
from cuelight.validation import format_cents, parse_cents


def _money(row: dict[str, Any], *keys: str) -> dict[str, Any]:
    shown = dict(row)
    for key in keys:
        if shown.get(key) is not None:
            shown[key] = format_cents(int(shown[key]))
    return shown


def _store_text(store: dict[str, Any]) -> str:
    return key_values(
        store,
        [
            ("code", "Store"),
            ("name", "Name"),
            ("venue_code", "Venue"),
            ("location", "Location"),
            ("status", "Status"),
            ("capacity", "Capacity"),
            ("weapons", "Weapons held"),
            ("weapons_in_store", "In store"),
            ("weapons_issued", "Issued"),
            ("places_left", "Places left"),
            ("last_inspected_on", "Last inspected"),
            ("inspection_due_on", "Inspection due"),
        ],
    )


def _armourer_text(armourer: dict[str, Any]) -> str:
    return key_values(
        armourer,
        [
            ("code", "Armourer"),
            ("full_name", "Name"),
            ("person_code", "Person"),
            ("certificate_number", "Certificate"),
            ("certificate_kind", "Kind"),
            ("issued_on", "Issued"),
            ("expires_on", "Expires"),
            ("status", "Status"),
        ],
    )


def _weapon_text(weapon: dict[str, Any]) -> str:
    shown = _money(weapon, "purchase_cents")
    return key_values(
        shown,
        [
            ("code", "Weapon"),
            ("kind", "Kind"),
            ("make_model", "Make/model"),
            ("serial_number", "Serial"),
            ("licence_number", "Licence"),
            ("calibre", "Calibre"),
            ("store_code", "Store"),
            ("status", "Status"),
            ("holder_code", "Holder"),
            ("acquired_on", "Acquired"),
            ("proof_due_on", "Proof due"),
            ("last_maintained_on", "Last maintained"),
            ("purchase_cents", "Purchase"),
            ("custody_issues", "Issues"),
            ("blanks_fired_total", "Blanks fired"),
            ("open_incidents", "Open incidents"),
        ],
    )


def _lot_text(lot: dict[str, Any]) -> str:
    shown = _money(lot, "unit_cost_cents", "stock_value_cents")
    return key_values(
        shown,
        [
            ("code", "Blank lot"),
            ("calibre", "Calibre"),
            ("status", "Status"),
            ("quantity_received", "Received"),
            ("available", "Available"),
            ("outstanding", "Out on custody"),
            ("lost_total", "Lost"),
            ("fired_total", "Fired"),
            ("misfired_total", "Misfired"),
            ("written_off", "Written off"),
            ("supplier", "Supplier"),
            ("received_on", "Received on"),
            ("expires_on", "Expires"),
            ("unit_cost_cents", "Unit cost"),
            ("stock_value_cents", "Stock value"),
        ],
    )


def _custody_table(rows: list[dict[str, Any]]) -> str:
    return table(
        rows,
        [
            ("id", "ID"),
            ("weapon_code", "Weapon"),
            ("holder_code", "Holder"),
            ("purpose", "Purpose"),
            ("issued_at", "Issued"),
            ("due_back_at", "Due back"),
            ("returned_at", "Returned"),
            ("blanks_issued", "Blanks"),
            ("blanks_fired", "Fired"),
            ("status", "Status"),
        ],
    )


def _store_add(ctx: Context, args: argparse.Namespace) -> Result:
    store = armoury.create_store(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        name=args.name,
        venue_code=args.venue,
        capacity=args.capacity,
        location=args.location,
        notes=args.notes,
    )
    return Result(store, _store_text(store))


def _store_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = armoury.list_stores(ctx.conn, status=args.status)
    return Result(
        rows,
        table(
            rows,
            [
                ("code", "Store"),
                ("name", "Name"),
                ("venue_code", "Venue"),
                ("status", "Status"),
                ("weapons", "Weapons"),
                ("capacity", "Capacity"),
                ("inspection_due_on", "Inspection due"),
            ],
        ),
    )


def _store_show(ctx: Context, args: argparse.Namespace) -> Result:
    store = armoury.get_store(ctx.conn, args.code)
    return Result(store, _store_text(store))


def _store_inspect(ctx: Context, args: argparse.Namespace) -> Result:
    inspection = armoury.inspect_store(
        ctx.conn,
        ctx.require_actor(),
        args.code,
        inspected_on=args.inspected_on,
        inspector=args.inspector,
        outcome=args.outcome,
        findings=args.findings,
    )
    return Result(
        inspection,
        f"Store {inspection['store_code']} inspection {inspection['outcome']}"
        f" on {inspection['inspected_on']}.",
    )


def _inspection_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = armoury.list_inspections(ctx.conn, args.code)
    return Result(
        rows,
        table(
            rows,
            [
                ("id", "ID"),
                ("inspected_on", "Inspected"),
                ("inspector", "Inspector"),
                ("outcome", "Outcome"),
                ("next_due_on", "Next due"),
            ],
        ),
    )


def _store_close(ctx: Context, args: argparse.Namespace) -> Result:
    store = armoury.close_store(
        ctx.conn, ctx.require_actor(), args.code, on=args.on, note=args.note
    )
    return Result(store, _store_text(store))


def _armourer_add(ctx: Context, args: argparse.Namespace) -> Result:
    armourer = armoury.register_armourer(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        full_name=args.full_name,
        certificate_number=args.certificate_number,
        certificate_kind=args.certificate_kind,
        issued_on=args.issued_on,
        expires_on=args.expires_on,
        person_code=args.person,
        notes=args.notes,
    )
    return Result(armourer, _armourer_text(armourer))


def _armourer_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = armoury.list_armourers(ctx.conn, status=args.status)
    return Result(
        rows,
        table(
            rows,
            [
                ("code", "Armourer"),
                ("full_name", "Name"),
                ("certificate_number", "Certificate"),
                ("expires_on", "Expires"),
                ("status", "Status"),
            ],
        ),
    )


def _armourer_show(ctx: Context, args: argparse.Namespace) -> Result:
    armourer = armoury.get_armourer(ctx.conn, args.code)
    return Result(armourer, _armourer_text(armourer))


def _armourer_renew(ctx: Context, args: argparse.Namespace) -> Result:
    armourer = armoury.renew_armourer(
        ctx.conn,
        ctx.require_actor(),
        args.code,
        issued_on=args.issued_on,
        expires_on=args.expires_on,
        certificate_number=args.certificate_number,
    )
    return Result(armourer, _armourer_text(armourer))


def _armourer_status(ctx: Context, args: argparse.Namespace) -> Result:
    armourer = armoury.set_armourer_status(
        ctx.conn,
        ctx.require_actor(),
        args.code,
        args.status,
        on=args.on,
        note=args.note,
    )
    return Result(armourer, _armourer_text(armourer))


def _weapon_add(ctx: Context, args: argparse.Namespace) -> Result:
    weapon = armoury.register_weapon(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        kind=args.kind,
        store_code=args.store,
        serial_number=args.serial,
        licence_number=args.licence_number,
        make_model=args.make_model,
        calibre=args.calibre,
        acquired_on=args.acquired_on,
        proof_due_on=args.proof_due_on,
        purchase_cents=parse_cents(args.purchase, "purchase"),
        notes=args.notes,
    )
    return Result(weapon, _weapon_text(weapon))


def _weapon_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = armoury.list_weapons(ctx.conn, store_code=args.store, kind=args.kind, status=args.status)
    return Result(
        rows,
        table(
            rows,
            [
                ("code", "Weapon"),
                ("kind", "Kind"),
                ("serial_number", "Serial"),
                ("calibre", "Calibre"),
                ("store_code", "Store"),
                ("status", "Status"),
                ("holder_code", "Holder"),
                ("proof_due_on", "Proof due"),
            ],
        ),
    )


def _weapon_show(ctx: Context, args: argparse.Namespace) -> Result:
    weapon = armoury.get_weapon(ctx.conn, args.code)
    return Result(weapon, _weapon_text(weapon))


def _weapon_transfer(ctx: Context, args: argparse.Namespace) -> Result:
    weapon = armoury.transfer_weapon(
        ctx.conn,
        ctx.require_actor(),
        args.code,
        to_store_code=args.to_store,
        armourer_code=args.armourer,
        on=args.on,
    )
    return Result(weapon, _weapon_text(weapon))


def _weapon_decommission(ctx: Context, args: argparse.Namespace) -> Result:
    weapon = armoury.decommission_weapon(
        ctx.conn,
        ctx.require_actor(),
        args.code,
        armourer_code=args.armourer,
        on=args.on,
        method=args.method,
        certificate=args.certificate,
    )
    return Result(weapon, _weapon_text(weapon))


def _weapon_lost(ctx: Context, args: argparse.Namespace) -> Result:
    weapon = armoury.report_weapon_lost(
        ctx.conn, ctx.require_actor(), args.code, on=args.on, note=args.note
    )
    return Result(weapon, _weapon_text(weapon))


def _weapon_maintenance_send(ctx: Context, args: argparse.Namespace) -> Result:
    weapon = armoury.send_to_maintenance(
        ctx.conn, ctx.require_actor(), args.code, on=args.on, note=args.note
    )
    return Result(weapon, _weapon_text(weapon))


def _lot_add(ctx: Context, args: argparse.Namespace) -> Result:
    lot = armoury.receive_lot(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        calibre=args.calibre,
        quantity=args.quantity,
        received_on=args.received_on,
        expires_on=args.expires_on,
        supplier=args.supplier,
        unit_cost_cents=parse_cents(args.unit_cost, "unit_cost"),
        notes=args.notes,
    )
    return Result(lot, _lot_text(lot))


def _lot_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = armoury.list_lots(ctx.conn, calibre=args.calibre, status=args.status)
    shown = [_money(r, "stock_value_cents") for r in rows]
    return Result(
        rows,
        table(
            shown,
            [
                ("code", "Lot"),
                ("calibre", "Calibre"),
                ("status", "Status"),
                ("quantity_received", "Received"),
                ("available", "Available"),
                ("outstanding", "Out"),
                ("expires_on", "Expires"),
                ("stock_value_cents", "Value"),
            ],
        ),
    )


def _lot_show(ctx: Context, args: argparse.Namespace) -> Result:
    lot = armoury.get_lot(ctx.conn, args.code)
    return Result(lot, _lot_text(lot))


def _lot_action(ctx: Context, args: argparse.Namespace) -> Result:
    actor = ctx.require_actor()
    if args.action == "write-off":
        lot = armoury.write_off_lot(
            ctx.conn,
            actor,
            args.code,
            quantity=args.quantity,
            on=args.on,
            reason=args.note,
        )
    elif args.action == "quarantine":
        lot = armoury.quarantine_lot(ctx.conn, actor, args.code, on=args.on, note=args.note)
    else:
        lot = armoury.release_lot(ctx.conn, actor, args.code, on=args.on)
    return Result(lot, _lot_text(lot))


def _issue(ctx: Context, args: argparse.Namespace) -> Result:
    custody = armoury.issue_weapon(
        ctx.conn,
        ctx.require_actor(),
        args.weapon,
        holder_code=args.holder,
        armourer_code=args.armourer,
        issued_at=args.issued_at,
        due_back_at=args.due_back_at,
        purpose=args.purpose,
        production_code=args.production,
        performance_id=args.performance_id,
        lot_code=args.lot,
        blanks=args.blanks,
        condition_out=args.condition,
        notes=args.notes,
    )
    return Result(
        custody,
        f"Custody #{custody['id']}: {custody['weapon_code']} issued to"
        f" {custody['holder_code']} with {custody['blanks_issued']} blank(s),"
        f" due back {custody['due_back_at']}.",
    )


def _return(ctx: Context, args: argparse.Namespace) -> Result:
    custody = armoury.return_weapon(
        ctx.conn,
        ctx.require_actor(),
        args.custody_id,
        armourer_code=args.armourer,
        returned_at=args.returned_at,
        blanks_fired=args.fired,
        blanks_returned=args.returned,
        blanks_misfired=args.misfired,
        condition_in=args.condition,
        discrepancy_note=args.discrepancy_note,
        damage_note=args.damage_note,
    )
    return Result(
        custody,
        f"Custody #{custody['id']}: {custody['weapon_code']} returned"
        f" (fired {custody['blanks_fired']}, back {custody['blanks_returned']},"
        f" misfired {custody['blanks_misfired']},"
        f" shortfall {custody['shortfall']}, late {custody['late_minutes']}m).",
    )


def _custody_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = armoury.list_custody(
        ctx.conn,
        weapon_code=args.weapon,
        holder_code=args.holder,
        status=args.status,
        overdue_at=args.overdue_at,
    )
    return Result(rows, _custody_table(rows))


def _incident_record(ctx: Context, args: argparse.Namespace) -> Result:
    incident = armoury.record_incident(
        ctx.conn,
        ctx.require_actor(),
        args.weapon,
        kind=args.kind,
        occurred_at=args.occurred_at,
        description=args.description,
        custody_id=args.custody_id,
    )
    return Result(
        incident,
        f"Incident #{incident['id']} ({incident['kind']}) on"
        f" {incident['weapon_code']} is {incident['status']}.",
    )


def _incident_advance(ctx: Context, args: argparse.Namespace) -> Result:
    incident = armoury.advance_incident(
        ctx.conn,
        ctx.require_actor(),
        args.incident_id,
        outcome=args.outcome,
        on=args.on,
        armourer_code=args.armourer,
        note=args.note,
    )
    return Result(incident, f"Incident #{incident['id']} is {incident['status']}.")


def _incident_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = armoury.list_incidents(
        ctx.conn, weapon_code=args.weapon, status=args.status, kind=args.kind
    )
    return Result(
        rows,
        table(
            rows,
            [
                ("id", "ID"),
                ("weapon_code", "Weapon"),
                ("kind", "Kind"),
                ("occurred_at", "Occurred"),
                ("status", "Status"),
                ("reported_by", "Reported by"),
            ],
        ),
    )


def _maintenance_record(ctx: Context, args: argparse.Namespace) -> Result:
    record = armoury.record_maintenance(
        ctx.conn,
        ctx.require_actor(),
        args.weapon,
        kind=args.kind,
        on=args.on,
        performed_by=args.performed_by,
        outcome=args.outcome,
        cost_cents=parse_cents(args.cost, "cost"),
        notes=args.notes,
    )
    return Result(
        record,
        f"Maintenance #{record['id']} ({record['kind']}) on"
        f" {record['weapon_code']}: {record['outcome']}"
        + (f", next due {record['next_due_on']}." if record["next_due_on"] else "."),
    )


def _maintenance_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = armoury.list_maintenance(ctx.conn, args.weapon)
    shown = [_money(r, "cost_cents") for r in rows]
    return Result(
        rows,
        table(
            shown,
            [
                ("id", "ID"),
                ("kind", "Kind"),
                ("performed_on", "On"),
                ("performed_by", "By"),
                ("outcome", "Outcome"),
                ("cost_cents", "Cost"),
                ("next_due_on", "Next due"),
            ],
        ),
    )


def _stock(ctx: Context, args: argparse.Namespace) -> Result:
    if args.by_calibre:
        rows = armoury.calibre_report(ctx.conn)
        shown = [_money(r, "stock_value_cents") for r in rows]
        return Result(
            rows,
            table(
                shown,
                [
                    ("calibre", "Calibre"),
                    ("lots", "Lots"),
                    ("received", "Received"),
                    ("fired_total", "Fired"),
                    ("misfired_total", "Misfired"),
                    ("outstanding", "Out"),
                    ("lost_total", "Lost"),
                    ("written_off", "Written off"),
                    ("available", "Available"),
                    ("stock_value_cents", "Value"),
                ],
            ),
        )
    rows = armoury.stock_report(ctx.conn)
    shown = [_money(r, "stock_value_cents") for r in rows]
    return Result(
        rows,
        table(
            shown,
            [
                ("lot_code", "Lot"),
                ("calibre", "Calibre"),
                ("status", "Status"),
                ("received", "Received"),
                ("fired_total", "Fired"),
                ("misfired_total", "Misfired"),
                ("outstanding", "Out"),
                ("lost_total", "Lost"),
                ("written_off", "Written off"),
                ("available", "Available"),
                ("stock_value_cents", "Value"),
            ],
        ),
    )


def _overdue(ctx: Context, args: argparse.Namespace) -> Result:
    rows = armoury.overdue_report(ctx.conn, at=args.at)
    return Result(
        rows,
        table(
            rows,
            [
                ("custody_id", "Custody"),
                ("weapon_code", "Weapon"),
                ("holder_code", "Holder"),
                ("due_back_at", "Due back"),
                ("overdue_minutes", "Overdue min"),
                ("blanks_issued", "Blanks"),
            ],
        ),
    )


def _horizon(ctx: Context, args: argparse.Namespace) -> Result:
    rows = armoury.expiry_horizon(ctx.conn, on=args.on, within_days=args.within_days)
    return Result(
        rows,
        table(
            rows,
            [
                ("kind", "Kind"),
                ("label", "Item"),
                ("expires_on", "Expires"),
                ("days_until_expiry", "Days"),
                ("expired", "Expired"),
            ],
        ),
    )


def _history(ctx: Context, args: argparse.Namespace) -> Result:
    history = armoury.weapon_history(ctx.conn, args.code)
    text = "\n\n".join(
        [
            _weapon_text(history["weapon"]),
            "Custody:\n" + _custody_table(history["custody"]),
            "Incidents:\n"
            + table(
                history["incidents"],
                [
                    ("id", "ID"),
                    ("kind", "Kind"),
                    ("occurred_at", "Occurred"),
                    ("status", "Status"),
                ],
            ),
            "Maintenance:\n"
            + table(
                history["maintenance"],
                [
                    ("id", "ID"),
                    ("kind", "Kind"),
                    ("performed_on", "On"),
                    ("outcome", "Outcome"),
                ],
            ),
        ]
    )
    return Result(history, text)


def register(subparsers: Any) -> None:
    """Register the ``armoury`` command group."""
    group = add_group(subparsers, "armoury", "Stage armoury and weapons custody")

    store_add = add_command(group, "store-add", "Register a secure store", _store_add)
    store_add.add_argument("code")
    store_add.add_argument("name")
    store_add.add_argument("--venue")
    store_add.add_argument("--capacity", type=int, default=20)
    store_add.add_argument("--location", default="")
    store_add.add_argument("--notes", default="")

    store_list = add_command(group, "store-list", "List stores", _store_list)
    store_list.add_argument("--status", choices=armoury.STORE_STATUSES)

    store_show = add_command(group, "store-show", "Show one store", _store_show)
    store_show.add_argument("code")

    store_inspect = add_command(group, "store-inspect", "Inspect a store", _store_inspect)
    store_inspect.add_argument("code")
    store_inspect.add_argument("inspected_on")
    store_inspect.add_argument("outcome", choices=armoury.INSPECTION_OUTCOMES)
    store_inspect.add_argument("--inspector", required=True)
    store_inspect.add_argument("--findings", default="")

    inspection_list = add_command(group, "inspection-list", "List inspections", _inspection_list)
    inspection_list.add_argument("code")

    store_close = add_command(group, "store-close", "Close an empty store", _store_close)
    store_close.add_argument("code")
    store_close.add_argument("on")
    store_close.add_argument("--note", required=True)

    armourer_add = add_command(group, "armourer-add", "Register an armourer", _armourer_add)
    armourer_add.add_argument("code")
    armourer_add.add_argument("full_name")
    armourer_add.add_argument("certificate_number")
    armourer_add.add_argument("issued_on")
    armourer_add.add_argument("expires_on")
    armourer_add.add_argument(
        "--certificate-kind", choices=armoury.CERTIFICATE_KINDS, default="stage_armourer"
    )
    armourer_add.add_argument("--person")
    armourer_add.add_argument("--notes", default="")

    armourer_list = add_command(group, "armourer-list", "List armourers", _armourer_list)
    armourer_list.add_argument("--status", choices=armoury.ARMOURER_STATUSES)

    armourer_show = add_command(group, "armourer-show", "Show one armourer", _armourer_show)
    armourer_show.add_argument("code")

    armourer_renew = add_command(group, "armourer-renew", "Renew a certificate", _armourer_renew)
    armourer_renew.add_argument("code")
    armourer_renew.add_argument("issued_on")
    armourer_renew.add_argument("expires_on")
    armourer_renew.add_argument("--certificate-number")

    armourer_status = add_command(
        group, "armourer-status", "Suspend/reinstate/revoke an armourer", _armourer_status
    )
    armourer_status.add_argument("code")
    armourer_status.add_argument("status", choices=armoury.ARMOURER_STATUSES)
    armourer_status.add_argument("on")
    armourer_status.add_argument("--note", default="")

    weapon_add = add_command(group, "weapon-add", "Register a weapon", _weapon_add)
    weapon_add.add_argument("code")
    weapon_add.add_argument("kind", choices=armoury.WEAPON_KINDS)
    weapon_add.add_argument("store")
    weapon_add.add_argument("serial")
    weapon_add.add_argument("--licence-number", default="")
    weapon_add.add_argument("--make-model", default="")
    weapon_add.add_argument("--calibre", default="")
    weapon_add.add_argument("--acquired-on")
    weapon_add.add_argument("--proof-due-on")
    weapon_add.add_argument("--purchase", default="0")
    weapon_add.add_argument("--notes", default="")

    weapon_list = add_command(group, "weapon-list", "List weapons", _weapon_list)
    weapon_list.add_argument("--store")
    weapon_list.add_argument("--kind", choices=armoury.WEAPON_KINDS)
    weapon_list.add_argument("--status", choices=armoury.WEAPON_STATUSES)

    weapon_show = add_command(group, "weapon-show", "Show one weapon", _weapon_show)
    weapon_show.add_argument("code")

    weapon_transfer = add_command(group, "weapon-transfer", "Transfer a weapon", _weapon_transfer)
    weapon_transfer.add_argument("code")
    weapon_transfer.add_argument("to_store")
    weapon_transfer.add_argument("on")
    weapon_transfer.add_argument("--armourer", required=True)

    weapon_decommission = add_command(
        group, "weapon-decommission", "Decommission a weapon", _weapon_decommission
    )
    weapon_decommission.add_argument("code")
    weapon_decommission.add_argument("on")
    weapon_decommission.add_argument("method", choices=armoury.DECOMMISSION_METHODS)
    weapon_decommission.add_argument("--armourer", required=True)
    weapon_decommission.add_argument("--certificate", required=True)

    weapon_lost = add_command(group, "weapon-lost", "Report a weapon lost", _weapon_lost)
    weapon_lost.add_argument("code")
    weapon_lost.add_argument("on")
    weapon_lost.add_argument("--note", required=True)

    maintenance_send = add_command(
        group, "weapon-maintenance", "Send a weapon to maintenance", _weapon_maintenance_send
    )
    maintenance_send.add_argument("code")
    maintenance_send.add_argument("on")
    maintenance_send.add_argument("--note", default="")

    lot_add = add_command(group, "lot-add", "Receive a blank lot", _lot_add)
    lot_add.add_argument("code")
    lot_add.add_argument("calibre")
    lot_add.add_argument("quantity", type=int)
    lot_add.add_argument("received_on")
    lot_add.add_argument("expires_on")
    lot_add.add_argument("--supplier", default="")
    lot_add.add_argument("--unit-cost", default="0")
    lot_add.add_argument("--notes", default="")

    lot_list = add_command(group, "lot-list", "List blank lots", _lot_list)
    lot_list.add_argument("--calibre")
    lot_list.add_argument("--status", choices=armoury.LOT_STATUSES)

    lot_show = add_command(group, "lot-show", "Show one blank lot", _lot_show)
    lot_show.add_argument("code")

    for action, help_text in (
        ("lot-write-off", "Write off blanks"),
        ("lot-quarantine", "Quarantine a blank lot"),
        ("lot-release", "Release a quarantined lot"),
    ):
        command = add_command(group, action, help_text, _lot_action)
        command.add_argument("code")
        command.add_argument("on")
        if action == "lot-write-off":
            command.add_argument("--quantity", type=int, required=True)
            command.add_argument("--note", required=True, help="write-off reason")
        elif action == "lot-quarantine":
            command.add_argument("--note", required=True)
            command.set_defaults(quantity=0)
        else:
            command.set_defaults(quantity=0, note="")
        command.set_defaults(action=action.removeprefix("lot-"))

    issue = add_command(group, "issue", "Issue a weapon to a holder", _issue)
    issue.add_argument("weapon")
    issue.add_argument("holder")
    issue.add_argument("issued_at")
    issue.add_argument("due_back_at")
    issue.add_argument("--armourer", required=True)
    issue.add_argument("--purpose", choices=armoury.CUSTODY_PURPOSES, default="performance")
    issue.add_argument("--production")
    issue.add_argument("--performance-id", type=int)
    issue.add_argument("--lot")
    issue.add_argument("--blanks", type=int, default=0)
    issue.add_argument("--condition", default="")
    issue.add_argument("--notes", default="")

    return_cmd = add_command(group, "return", "Return a weapon", _return)
    return_cmd.add_argument("custody_id", type=int)
    return_cmd.add_argument("returned_at")
    return_cmd.add_argument("--armourer", required=True)
    return_cmd.add_argument("--fired", type=int, default=0)
    return_cmd.add_argument("--returned", type=int, default=0)
    return_cmd.add_argument("--misfired", type=int, default=0)
    return_cmd.add_argument("--condition", default="")
    return_cmd.add_argument("--discrepancy-note", default="")
    return_cmd.add_argument("--damage-note", default="")

    custody_list = add_command(group, "custody-list", "List custody records", _custody_list)
    custody_list.add_argument("--weapon")
    custody_list.add_argument("--holder")
    custody_list.add_argument("--status", choices=armoury.CUSTODY_STATUSES)
    custody_list.add_argument("--overdue-at")

    incident_record = add_command(group, "incident-record", "Record an incident", _incident_record)
    incident_record.add_argument("weapon")
    incident_record.add_argument("kind", choices=armoury.INCIDENT_KINDS)
    incident_record.add_argument("occurred_at")
    incident_record.add_argument("--description", required=True)
    incident_record.add_argument("--custody-id", type=int)

    incident_advance = add_command(
        group, "incident-advance", "Investigate/close an incident", _incident_advance
    )
    incident_advance.add_argument("incident_id", type=int)
    incident_advance.add_argument("outcome", choices=("under_investigation", "closed"))
    incident_advance.add_argument("on")
    incident_advance.add_argument("--armourer")
    incident_advance.add_argument("--note", default="")

    incident_list = add_command(group, "incident-list", "List incidents", _incident_list)
    incident_list.add_argument("--weapon")
    incident_list.add_argument("--status", choices=armoury.INCIDENT_STATUSES)
    incident_list.add_argument("--kind", choices=armoury.INCIDENT_KINDS)

    maintenance_record = add_command(
        group, "maintenance-record", "Record maintenance/proof", _maintenance_record
    )
    maintenance_record.add_argument("weapon")
    maintenance_record.add_argument("kind", choices=armoury.MAINTENANCE_KINDS)
    maintenance_record.add_argument("on")
    maintenance_record.add_argument("--performed-by", required=True)
    maintenance_record.add_argument(
        "--outcome", choices=armoury.MAINTENANCE_OUTCOMES, default="returned_to_service"
    )
    maintenance_record.add_argument("--cost", default="0")
    maintenance_record.add_argument("--notes", default="")

    maintenance_list = add_command(
        group, "maintenance-list", "List maintenance history", _maintenance_list
    )
    maintenance_list.add_argument("weapon")

    stock = add_command(group, "stock", "Blank stock reconciliation", _stock)
    stock.add_argument(
        "--by-calibre", action="store_true", help="total per calibre instead of per lot"
    )

    overdue = add_command(group, "overdue", "Overdue custody report", _overdue)
    overdue.add_argument("at")

    horizon = add_command(group, "horizon", "Expiry horizon", _horizon)
    horizon.add_argument("on")
    horizon.add_argument("--within-days", type=int, default=180)

    history = add_command(group, "history", "Weapon history", _history)
    history.add_argument("code")
