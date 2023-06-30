"""CLI commands for special effects, certificates and firing logs."""

from __future__ import annotations

import argparse
from typing import Any

from cuelight import fx
from cuelight.cli_common import Context, Result, add_command, add_group
from cuelight.render import key_values, table


def _effect_text(effect: dict[str, Any]) -> str:
    return key_values(
        effect,
        [
            ("code", "Effect"),
            ("name", "Name"),
            ("production_code", "Production"),
            ("kind", "Kind"),
            ("certificate_kind", "Certificate needed"),
            ("status", "Status"),
            ("cue_reference", "Cue"),
            ("device_count", "Devices"),
            ("approver_code", "Approver"),
            ("approved_on", "Approved"),
            ("conditions", "Conditions"),
            ("firings", "Firings"),
            ("misfires", "Misfires"),
            ("open_incidents", "Open incidents"),
            ("units_in_stock", "Units in stock"),
        ],
    )


def _certificate_add(ctx: Context, args: argparse.Namespace) -> Result:
    certificate = fx.add_certificate(
        ctx.conn,
        ctx.require_actor(),
        person_code=args.person,
        kind=args.kind,
        certificate_number=args.number,
        issued_on=args.issued_on,
        expires_on=args.expires_on,
    )
    return Result(
        certificate,
        key_values(
            certificate,
            [
                ("id", "Certificate"),
                ("person_code", "Operator"),
                ("kind", "Kind"),
                ("certificate_number", "Number"),
                ("issued_on", "Issued"),
                ("expires_on", "Expires"),
            ],
        ),
    )


def _certificate_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = fx.list_certificates(
        ctx.conn, person_code=args.person, expiring_before=args.expiring_before
    )
    return Result(
        rows,
        table(
            rows,
            [
                ("person_code", "Operator"),
                ("kind", "Kind"),
                ("certificate_number", "Number"),
                ("issued_on", "Issued"),
                ("expires_on", "Expires"),
            ],
        ),
    )


def _store_add(ctx: Context, args: argparse.Namespace) -> Result:
    store = fx.add_store(
        ctx.conn,
        ctx.require_actor(),
        venue_code=args.venue,
        code=args.code,
        name=args.name,
        licence_limit_grams=args.limit_grams,
        licence_reference=args.licence,
    )
    return Result(store, _store_text(store))


def _store_text(store: dict[str, Any]) -> str:
    return key_values(
        store,
        [
            ("code", "Store"),
            ("name", "Name"),
            ("venue_code", "Venue"),
            ("licence_limit_grams", "Licence limit (g)"),
            ("stored_grams", "Stored (g)"),
            ("headroom_grams", "Headroom (g)"),
            ("batches", "Batches in stock"),
            ("licence_reference", "Licence"),
            ("status", "Status"),
        ],
    )


def _store_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = fx.list_stores(ctx.conn, venue_code=args.venue)
    return Result(
        rows,
        table(
            rows,
            [
                ("venue_code", "Venue"),
                ("code", "Store"),
                ("licence_limit_grams", "Limit (g)"),
                ("stored_grams", "Stored (g)"),
                ("headroom_grams", "Headroom (g)"),
                ("status", "Status"),
            ],
        ),
    )


def _store_status(ctx: Context, args: argparse.Namespace) -> Result:
    store = fx.set_store_status(
        ctx.conn, ctx.require_actor(), args.venue, args.code, status=args.status
    )
    return Result(store, _store_text(store))


def _effect_add(ctx: Context, args: argparse.Namespace) -> Result:
    effect = fx.add_effect(
        ctx.conn,
        ctx.require_actor(),
        production_code=args.production,
        code=args.code,
        name=args.name,
        kind=args.kind,
        cue_reference=args.cue,
        device_count=args.devices,
        notes=args.notes,
    )
    return Result(effect, _effect_text(effect))


def _effect_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = fx.list_effects(
        ctx.conn, production_code=args.production, status=args.status, kind=args.kind
    )
    return Result(
        rows,
        table(
            rows,
            [
                ("production_code", "Production"),
                ("code", "Effect"),
                ("kind", "Kind"),
                ("status", "Status"),
                ("firings", "Firings"),
                ("misfires", "Misfires"),
                ("units_in_stock", "Units"),
            ],
        ),
    )


def _effect_show(ctx: Context, args: argparse.Namespace) -> Result:
    effect = fx.get_effect(ctx.conn, args.production, args.code)
    batches = [
        batch
        for batch in fx.list_batches(ctx.conn, production_code=args.production)
        if batch["effect_code"] == effect["code"]
    ]
    text = _effect_text(effect)
    if batches:
        text += "\n\n" + table(
            batches,
            [
                ("id", "Batch"),
                ("batch_code", "Code"),
                ("store_code", "Store"),
                ("quantity", "Units"),
                ("expires_on", "Expires"),
            ],
        )
    return Result({**effect, "batch_list": batches}, text)


def _effect_approve(ctx: Context, args: argparse.Namespace) -> Result:
    effect = fx.approve_effect(
        ctx.conn,
        ctx.require_actor(),
        args.production,
        args.code,
        approver_code=args.approver,
        approved_on=args.approved_on,
        conditions=args.conditions,
    )
    return Result(effect, _effect_text(effect))


def _effect_status(ctx: Context, args: argparse.Namespace) -> Result:
    effect = fx.set_effect_status(
        ctx.conn, ctx.require_actor(), args.production, args.code, status=args.status
    )
    return Result(effect, _effect_text(effect))


def _batch_add(ctx: Context, args: argparse.Namespace) -> Result:
    batch = fx.add_batch(
        ctx.conn,
        ctx.require_actor(),
        args.production,
        args.effect,
        venue_code=args.venue,
        store_code=args.store,
        batch_code=args.batch_code,
        quantity=args.quantity,
        unit_grams=args.unit_grams,
        received_on=args.received_on,
        expires_on=args.expires_on,
    )
    return Result(
        batch,
        key_values(
            batch,
            [
                ("id", "Batch"),
                ("batch_code", "Code"),
                ("production_code", "Production"),
                ("effect_code", "Effect"),
                ("store_code", "Store"),
                ("quantity", "Units"),
                ("unit_grams", "Unit grams"),
                ("total_grams", "Total grams"),
                ("expires_on", "Expires"),
            ],
        ),
    )


def _batch_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = fx.list_batches(
        ctx.conn,
        production_code=args.production,
        expiring_before=args.expiring_before,
        in_stock_only=args.in_stock,
    )
    return Result(
        rows,
        table(
            rows,
            [
                ("id", "Batch"),
                ("production_code", "Production"),
                ("effect_code", "Effect"),
                ("batch_code", "Code"),
                ("store_code", "Store"),
                ("quantity", "Units"),
                ("expires_on", "Expires"),
            ],
        ),
    )


def _firing_log(ctx: Context, args: argparse.Namespace) -> Result:
    firing = fx.log_firing(
        ctx.conn,
        ctx.require_actor(),
        args.production,
        args.effect,
        performance_id=args.performance,
        operator_code=args.operator,
        outcome=args.outcome,
        fired_at=args.fired_at,
        batch_id=args.batch,
        units_used=args.units,
        notes=args.notes,
    )
    text = key_values(
        firing,
        [
            ("id", "Firing"),
            ("production_code", "Production"),
            ("effect_code", "Effect"),
            ("performance_id", "Performance"),
            ("operator_code", "Operator"),
            ("outcome", "Outcome"),
            ("fired_at", "Fired at"),
            ("batch_code", "Batch"),
            ("units_used", "Units used"),
        ],
    )
    if firing.get("incident_id"):
        text += f"\nIncident #{firing['incident_id']} opened; the effect is blocked."
    return Result(firing, text)


def _firing_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = fx.list_firings(ctx.conn, production_code=args.production, outcome=args.outcome)
    return Result(
        rows,
        table(
            rows,
            [
                ("id", "Firing"),
                ("fired_at", "Fired at"),
                ("production_code", "Production"),
                ("effect_code", "Effect"),
                ("operator_code", "Operator"),
                ("outcome", "Outcome"),
                ("units_used", "Units"),
            ],
        ),
    )


def _incident_report(ctx: Context, args: argparse.Namespace) -> Result:
    incident = fx.report_incident(
        ctx.conn,
        ctx.require_actor(),
        args.firing,
        severity=args.severity,
        description=args.description,
        reported_on=args.reported_on,
    )
    return Result(incident, _incident_text(incident))


def _incident_text(incident: dict[str, Any]) -> str:
    return key_values(
        incident,
        [
            ("id", "Incident"),
            ("production_code", "Production"),
            ("effect_code", "Effect"),
            ("severity", "Severity"),
            ("description", "Description"),
            ("reported_on", "Reported"),
            ("resolved_on", "Resolved"),
            ("resolution", "Resolution"),
        ],
    )


def _incident_resolve(ctx: Context, args: argparse.Namespace) -> Result:
    incident = fx.resolve_incident(
        ctx.conn,
        ctx.require_actor(),
        args.incident,
        resolved_on=args.resolved_on,
        resolution=args.resolution,
    )
    return Result(incident, _incident_text(incident))


def _incident_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = fx.list_incidents(ctx.conn, open_only=args.open)
    return Result(
        rows,
        table(
            rows,
            [
                ("id", "Incident"),
                ("production_code", "Production"),
                ("effect_code", "Effect"),
                ("severity", "Severity"),
                ("reported_on", "Reported"),
                ("resolved_on", "Resolved"),
            ],
        ),
    )


def _plan(ctx: Context, args: argparse.Namespace) -> Result:
    plan = fx.production_plan(ctx.conn, args.production, as_of=args.as_of)
    lines = [
        f"Effects plan for {plan['production_code']} ({plan['title']})"
        f" as of {plan['as_of']}: {len(plan['effects'])} effect(s),"
        f" {plan['installed']} installed, {plan['misfires']} misfire(s),"
        f" {plan['open_incidents']} open incident(s),"
        f" {plan['units_in_stock']} unit(s) in stock"
    ]
    for effect in plan["effects"]:
        lines.append(
            f"  {effect['code']} [{effect['kind']}/{effect['status']}]"
            f" firings {effect['firings']}, units {effect['units_in_stock']}"
        )
    for batch in plan["expiring_batches"]:
        lines.append(
            f"Expired batch {batch['batch_code']} ({batch['effect_code']}):"
            f" {batch['quantity']} unit(s) expired {batch['expires_on']}"
        )
    for operator, kinds in sorted(plan["certified_operators"].items()):
        lines.append(f"Certified {operator}: {', '.join(kinds)}")
    return Result(plan, "\n".join(lines))


def _compliance(ctx: Context, args: argparse.Namespace) -> Result:
    report = fx.compliance_report(ctx.conn, as_of=args.as_of)
    lines = [f"Effects compliance as of {report['as_of']}:"]
    for store in report["stores"]:
        lines.append(
            f"  store {store['venue_code']}/{store['code']} [{store['status']}]:"
            f" {store['stored_grams']}g of {store['licence_limit_grams']}g licence"
        )
    lines.append(f"Certificates expiring: {len(report['certificates_expiring'])}")
    lines.append(f"Open incidents: {len(report['open_incidents'])}")
    lines.append(f"Expired batches in stock: {len(report['expired_batches_in_stock'])}")
    return Result(report, "\n".join(lines))


def register(subparsers: Any) -> None:
    """Register the ``fx`` command group."""
    group = add_group(subparsers, "fx", "Special effects, certificates and firing logs")

    certificate_add = add_command(
        group, "certificate-add", "Record an operator certificate", _certificate_add
    )
    certificate_add.add_argument("person")
    certificate_add.add_argument("kind", choices=fx.CERT_KINDS)
    certificate_add.add_argument("number")
    certificate_add.add_argument("issued_on")
    certificate_add.add_argument("expires_on")

    certificate_list = add_command(
        group, "certificate-list", "List operator certificates", _certificate_list
    )
    certificate_list.add_argument("--person")
    certificate_list.add_argument("--expiring-before", dest="expiring_before")

    store_add = add_command(group, "store-add", "Register a licensed store", _store_add)
    store_add.add_argument("venue")
    store_add.add_argument("code")
    store_add.add_argument("name")
    store_add.add_argument("limit_grams", type=int)
    store_add.add_argument("--licence", default="")

    store_list = add_command(group, "store-list", "List licensed stores", _store_list)
    store_list.add_argument("--venue")

    store_status = add_command(group, "store-status", "Set a store's status", _store_status)
    store_status.add_argument("venue")
    store_status.add_argument("code")
    store_status.add_argument("status", choices=fx.STORE_STATUSES)

    effect_add = add_command(group, "effect-add", "Design an effect", _effect_add)
    effect_add.add_argument("production")
    effect_add.add_argument("code")
    effect_add.add_argument("name")
    effect_add.add_argument("kind", choices=fx.EFFECT_KINDS)
    effect_add.add_argument("--cue", default="")
    effect_add.add_argument("--devices", type=int, default=1)
    effect_add.add_argument("--notes", default="")

    effect_list = add_command(group, "effect-list", "List effects", _effect_list)
    effect_list.add_argument("--production")
    effect_list.add_argument("--status", choices=fx.EFFECT_STATUSES)
    effect_list.add_argument("--kind", choices=fx.EFFECT_KINDS)

    effect_show = add_command(group, "effect-show", "Show one effect", _effect_show)
    effect_show.add_argument("production")
    effect_show.add_argument("code")

    effect_approve = add_command(
        group, "effect-approve", "Risk-sign-off an effect", _effect_approve
    )
    effect_approve.add_argument("production")
    effect_approve.add_argument("code")
    effect_approve.add_argument("approver")
    effect_approve.add_argument("approved_on")
    effect_approve.add_argument("--conditions", default="")

    effect_status = add_command(
        group, "effect-status", "Install or retire an effect", _effect_status
    )
    effect_status.add_argument("production")
    effect_status.add_argument("code")
    effect_status.add_argument("status", choices=fx.EFFECT_STATUSES)

    batch_add = add_command(group, "batch-add", "Receive consumables", _batch_add)
    batch_add.add_argument("production")
    batch_add.add_argument("effect")
    batch_add.add_argument("venue")
    batch_add.add_argument("store")
    batch_add.add_argument("batch_code")
    batch_add.add_argument("quantity", type=int)
    batch_add.add_argument("unit_grams", type=int)
    batch_add.add_argument("received_on")
    batch_add.add_argument("expires_on")

    batch_list = add_command(group, "batch-list", "List consumable batches", _batch_list)
    batch_list.add_argument("--production")
    batch_list.add_argument("--expiring-before", dest="expiring_before")
    batch_list.add_argument("--in-stock", action="store_true")

    firing_log = add_command(group, "firing-log", "Log an effect at a performance", _firing_log)
    firing_log.add_argument("production")
    firing_log.add_argument("effect")
    firing_log.add_argument("performance", type=int)
    firing_log.add_argument("operator")
    firing_log.add_argument("outcome", choices=fx.FIRING_OUTCOMES)
    firing_log.add_argument("fired_at")
    firing_log.add_argument("--batch", type=int)
    firing_log.add_argument("--units", type=int, default=0)
    firing_log.add_argument("--notes", default="")

    firing_list = add_command(group, "firing-list", "List firing log entries", _firing_list)
    firing_list.add_argument("--production")
    firing_list.add_argument("--outcome", choices=fx.FIRING_OUTCOMES)

    incident_report = add_command(
        group, "incident-report", "Open an incident on a firing", _incident_report
    )
    incident_report.add_argument("firing", type=int)
    incident_report.add_argument("severity", choices=fx.INCIDENT_SEVERITIES)
    incident_report.add_argument("description")
    incident_report.add_argument("reported_on")

    incident_resolve = add_command(
        group, "incident-resolve", "Resolve an incident", _incident_resolve
    )
    incident_resolve.add_argument("incident", type=int)
    incident_resolve.add_argument("resolved_on")
    incident_resolve.add_argument("resolution")

    incident_list = add_command(group, "incident-list", "List incidents", _incident_list)
    incident_list.add_argument("--open", action="store_true")

    plan = add_command(group, "plan", "A production's effects plan", _plan)
    plan.add_argument("production")
    plan.add_argument("as_of")

    compliance = add_command(group, "compliance", "Stores, certs and incidents", _compliance)
    compliance.add_argument("as_of")
