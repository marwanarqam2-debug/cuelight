"""CLI commands for animal performers and welfare."""

from __future__ import annotations

import argparse
from typing import Any

from cuelight import animals
from cuelight.cli_common import Context, Result, add_command, add_group
from cuelight.render import key_values, table
from cuelight.validation import format_cents, parse_cents, parse_percent_bp


def _money(row: dict[str, Any], *keys: str) -> dict[str, Any]:
    shown = dict(row)
    for key in keys:
        if shown.get(key) is not None:
            shown[key] = format_cents(int(shown[key]))
    return shown


def _handler_text(handler: dict[str, Any]) -> str:
    return key_values(
        handler,
        [
            ("code", "Handler"),
            ("full_name", "Name"),
            ("person_code", "Person"),
            ("licence_number", "Licence"),
            ("licence_kind", "Kind"),
            ("scope", "Scope"),
            ("issued_on", "Issued"),
            ("expires_on", "Expires"),
            ("status", "Status"),
            ("animals", "Animals"),
        ],
    )


def _housing_text(housing: dict[str, Any]) -> str:
    return key_values(
        housing,
        [
            ("code", "Housing"),
            ("name", "Name"),
            ("venue_code", "Venue"),
            ("location", "Location"),
            ("status", "Status"),
            ("capacity", "Capacity"),
            ("occupants", "Occupants"),
            ("places_left", "Places left"),
            ("max_weight_grams", "Max weight g"),
            ("allowed_categories", "Categories"),
            ("last_inspected_on", "Last inspected"),
            ("inspection_due_on", "Inspection due"),
        ],
    )


def _animal_text(animal: dict[str, Any]) -> str:
    shown = _money(animal, "fees_due_cents")
    return key_values(
        shown,
        [
            ("code", "Animal"),
            ("name", "Name"),
            ("species", "Species"),
            ("category", "Category"),
            ("breed", "Breed"),
            ("sex", "Sex"),
            ("born_on", "Born"),
            ("weight_grams", "Weight g"),
            ("microchip", "Microchip"),
            ("licence_number", "Licence"),
            ("owner_name", "Owner"),
            ("agency_name", "Agency"),
            ("primary_handler_code", "Handler"),
            ("status", "Status"),
            ("housing_code", "Housed at"),
            ("venue_code", "Venue"),
            ("last_vet_outcome", "Last vet"),
            ("vet_expires_on", "Vet expires"),
            ("max_appearances_per_day", "Max/day"),
            ("max_consecutive_days", "Max run days"),
            ("min_rest_days", "Rest days"),
            ("appearances_performed", "Performed"),
            ("open_incidents", "Open incidents"),
            ("fees_due_cents", "Fees due"),
        ],
    )


def _engagement_text(engagement: dict[str, Any]) -> str:
    shown = _money(
        engagement, "fee_cents", "rehearsal_fee_cents", "fees_due_cents", "fees_scheduled_cents"
    )
    return key_values(
        shown,
        [
            ("code", "Engagement"),
            ("animal_code", "Animal"),
            ("production_code", "Production"),
            ("handler_code", "Handler"),
            ("starts_on", "Starts"),
            ("ends_on", "Ends"),
            ("status", "Status"),
            ("fee_cents", "Fee/performance"),
            ("rehearsal_fee_cents", "Rehearsal fee"),
            ("contracted_appearances", "Contracted"),
            ("exclusive", "Exclusive"),
            ("appearances_performed", "Performed"),
            ("appearances_upcoming", "Upcoming"),
            ("appearances_cancelled", "Cancelled"),
            ("fees_due_cents", "Fees due"),
            ("fees_scheduled_cents", "Fees scheduled"),
        ],
    )


def _appearance_table(rows: list[dict[str, Any]]) -> str:
    shown = [_money(r, "fee_cents", "fee_due_cents") for r in rows]
    return table(
        shown,
        [
            ("id", "ID"),
            ("animal_code", "Animal"),
            ("production_code", "Production"),
            ("starts_at", "Starts"),
            ("venue_code", "Venue"),
            ("handler_code", "Handler"),
            ("status", "Status"),
            ("fee_cents", "Fee"),
            ("fee_due_cents", "Due"),
        ],
    )


def _handler_add(ctx: Context, args: argparse.Namespace) -> Result:
    handler = animals.register_handler(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        full_name=args.full_name,
        licence_number=args.licence_number,
        issued_on=args.issued_on,
        expires_on=args.expires_on,
        licence_kind=args.licence_kind,
        scope=args.scope,
        person_code=args.person,
        notes=args.notes,
    )
    return Result(handler, _handler_text(handler))


def _handler_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = animals.list_handlers(ctx.conn, status=args.status, scope=args.scope)
    return Result(
        rows,
        table(
            rows,
            [
                ("code", "Handler"),
                ("full_name", "Name"),
                ("scope", "Scope"),
                ("licence_number", "Licence"),
                ("expires_on", "Expires"),
                ("status", "Status"),
            ],
        ),
    )


def _handler_show(ctx: Context, args: argparse.Namespace) -> Result:
    handler = animals.get_handler(ctx.conn, args.code)
    return Result(handler, _handler_text(handler))


def _handler_renew(ctx: Context, args: argparse.Namespace) -> Result:
    handler = animals.renew_handler(
        ctx.conn,
        ctx.require_actor(),
        args.code,
        issued_on=args.issued_on,
        expires_on=args.expires_on,
        licence_number=args.licence_number,
    )
    return Result(handler, _handler_text(handler))


def _handler_status(ctx: Context, args: argparse.Namespace) -> Result:
    handler = animals.set_handler_status(
        ctx.conn, ctx.require_actor(), args.code, args.status, on=args.on, note=args.note
    )
    return Result(handler, _handler_text(handler))


def _housing_add(ctx: Context, args: argparse.Namespace) -> Result:
    housing = animals.create_housing(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        name=args.name,
        venue_code=args.venue,
        capacity=args.capacity,
        max_weight_grams=args.max_weight_grams,
        categories=tuple(args.category or ()),
        location=args.location,
        notes=args.notes,
    )
    return Result(housing, _housing_text(housing))


def _housing_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = animals.list_housing(ctx.conn, venue_code=args.venue, status=args.status)
    return Result(
        rows,
        table(
            rows,
            [
                ("code", "Housing"),
                ("name", "Name"),
                ("venue_code", "Venue"),
                ("status", "Status"),
                ("occupants", "In"),
                ("capacity", "Capacity"),
                ("inspection_due_on", "Inspection due"),
            ],
        ),
    )


def _housing_show(ctx: Context, args: argparse.Namespace) -> Result:
    housing = animals.get_housing(ctx.conn, args.code)
    return Result(housing, _housing_text(housing))


def _housing_inspect(ctx: Context, args: argparse.Namespace) -> Result:
    inspection = animals.inspect_housing(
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
        f"Housing {inspection['housing_code']} inspection {inspection['outcome']}"
        f" on {inspection['inspected_on']}.",
    )


def _housing_inspections(ctx: Context, args: argparse.Namespace) -> Result:
    rows = animals.list_housing_inspections(ctx.conn, args.code)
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


def _housing_close(ctx: Context, args: argparse.Namespace) -> Result:
    housing = animals.close_housing(
        ctx.conn, ctx.require_actor(), args.code, on=args.on, note=args.note
    )
    return Result(housing, _housing_text(housing))


def _animal_add(ctx: Context, args: argparse.Namespace) -> Result:
    animal = animals.register_animal(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        name=args.name,
        species=args.species,
        category=args.category,
        breed=args.breed,
        sex=args.sex,
        born_on=args.born_on,
        weight_grams=args.weight_grams,
        microchip=args.microchip,
        licence_number=args.licence_number,
        owner_name=args.owner,
        agency_name=args.agency,
        handler_code=args.handler_code,
        max_appearances_per_day=args.max_per_day,
        max_consecutive_days=args.max_consecutive_days,
        min_rest_days=args.min_rest_days,
        min_age_months=args.min_age_months,
        max_age_years=args.max_age_years,
        notes=args.notes,
    )
    return Result(animal, _animal_text(animal))


def _animal_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = animals.list_animals(
        ctx.conn, status=args.status, category=args.category, housing_code=args.housing
    )
    return Result(
        rows,
        table(
            rows,
            [
                ("code", "Animal"),
                ("name", "Name"),
                ("species", "Species"),
                ("category", "Category"),
                ("status", "Status"),
                ("housing_code", "Housed"),
                ("vet_expires_on", "Vet expires"),
                ("open_incidents", "Incidents"),
            ],
        ),
    )


def _animal_show(ctx: Context, args: argparse.Namespace) -> Result:
    animal = animals.get_animal(ctx.conn, args.code)
    return Result(animal, _animal_text(animal))


def _animal_weight(ctx: Context, args: argparse.Namespace) -> Result:
    animal = animals.update_weight(
        ctx.conn,
        ctx.require_actor(),
        args.code,
        weight_grams=args.weight_grams,
        on=args.on,
    )
    return Result(animal, _animal_text(animal))


def _vet_record(ctx: Context, args: argparse.Namespace) -> Result:
    check = animals.record_vet_check(
        ctx.conn,
        ctx.require_actor(),
        args.animal,
        checked_on=args.checked_on,
        vet_name=args.vet,
        outcome=args.outcome,
        kind=args.kind,
        expires_on=args.expires_on,
        conditions=args.conditions,
        cost_cents=parse_cents(args.cost, "cost"),
        notes=args.notes,
    )
    return Result(
        check,
        f"Vet check #{check['id']} on {check['animal_code']}: {check['outcome']}"
        f" (expires {check['expires_on']}).",
    )


def _vet_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = animals.list_vet_checks(ctx.conn, args.animal)
    shown = [_money(r, "cost_cents") for r in rows]
    return Result(
        rows,
        table(
            shown,
            [
                ("id", "ID"),
                ("kind", "Kind"),
                ("checked_on", "Checked"),
                ("expires_on", "Expires"),
                ("vet_name", "Vet"),
                ("outcome", "Outcome"),
                ("cost_cents", "Cost"),
            ],
        ),
    )


def _place(ctx: Context, args: argparse.Namespace) -> Result:
    placement = animals.place_animal(
        ctx.conn,
        ctx.require_actor(),
        args.animal,
        args.housing,
        from_on=args.from_on,
        note=args.note,
    )
    return Result(
        placement,
        f"{placement['animal_code']} housed at {placement['housing_code']}"
        f" ({placement['venue_code']}) from {placement['from_on']}.",
    )


def _unplace(ctx: Context, args: argparse.Namespace) -> Result:
    placement = animals.end_placement(
        ctx.conn, ctx.require_actor(), args.animal, to_on=args.to_on, note=args.note
    )
    return Result(
        placement,
        f"{placement['animal_code']} left {placement['housing_code']}" f" on {placement['to_on']}.",
    )


def _placement_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = animals.list_placements(
        ctx.conn,
        animal_code=args.animal,
        housing_code=args.housing,
        open_only=args.open_only,
    )
    return Result(
        rows,
        table(
            rows,
            [
                ("id", "ID"),
                ("animal_code", "Animal"),
                ("housing_code", "Housing"),
                ("venue_code", "Venue"),
                ("from_on", "From"),
                ("to_on", "To"),
            ],
        ),
    )


def _engagement_add(ctx: Context, args: argparse.Namespace) -> Result:
    engagement = animals.create_engagement(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        animal_code=args.animal,
        production_code=args.production,
        handler_code=args.handler_code,
        starts_on=args.starts_on,
        ends_on=args.ends_on,
        fee_cents=parse_cents(args.fee, "fee"),
        rehearsal_fee_cents=parse_cents(args.rehearsal_fee, "rehearsal_fee"),
        cancel_fee_bp=parse_percent_bp(args.cancel_fee_percent, "cancel_fee_percent"),
        contracted_appearances=args.contracted,
        exclusive=args.exclusive,
        notes=args.notes,
    )
    return Result(engagement, _engagement_text(engagement))


def _engagement_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = animals.list_engagements(
        ctx.conn,
        animal_code=args.animal,
        production_code=args.production,
        status=args.status,
    )
    shown = [_money(r, "fee_cents", "fees_due_cents") for r in rows]
    return Result(
        rows,
        table(
            shown,
            [
                ("code", "Engagement"),
                ("animal_code", "Animal"),
                ("production_code", "Production"),
                ("starts_on", "Starts"),
                ("ends_on", "Ends"),
                ("status", "Status"),
                ("fee_cents", "Fee"),
                ("fees_due_cents", "Due"),
            ],
        ),
    )


def _engagement_show(ctx: Context, args: argparse.Namespace) -> Result:
    engagement = animals.get_engagement(ctx.conn, args.code)
    return Result(engagement, _engagement_text(engagement))


def _engagement_action(ctx: Context, args: argparse.Namespace) -> Result:
    actor = ctx.require_actor()
    if args.action == "activate":
        engagement = animals.activate_engagement(ctx.conn, actor, args.code, on=args.on)
    elif args.action == "complete":
        engagement = animals.complete_engagement(ctx.conn, actor, args.code, on=args.on)
    else:
        engagement = animals.cancel_engagement(
            ctx.conn, actor, args.code, at=args.at, note=args.note
        )
    return Result(engagement, _engagement_text(engagement))


def _check(ctx: Context, args: argparse.Namespace) -> Result:
    verdict = animals.check_appearance(
        ctx.conn, args.engagement, args.performance_id, handler_code=args.handler_code
    )
    if verdict["ok"]:
        text = (
            f"{verdict['animal_code']} may appear in performance"
            f" #{verdict['performance_id']} at {verdict['starts_at']}."
        )
        return Result(verdict, text)
    lines = [
        f"{verdict['animal_code']} may not appear in performance" f" #{verdict['performance_id']}:"
    ]
    lines += [f"- {reason}" for reason in verdict["reasons"]]
    return Result(verdict, "\n".join(lines), exit_code=1)


def _appearance_schedule(ctx: Context, args: argparse.Namespace) -> Result:
    appearance = animals.schedule_appearance(
        ctx.conn,
        ctx.require_actor(),
        args.engagement,
        args.performance_id,
        handler_code=args.handler_code,
        scene_note=args.scene_note,
    )
    return Result(
        appearance,
        f"Appearance #{appearance['id']}: {appearance['animal_code']} in"
        f" {appearance['production_code']} at {appearance['starts_at']}"
        f" ({appearance['venue_code']}), fee {format_cents(int(appearance['fee_cents']))}.",
    )


def _appearance_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = animals.list_appearances(
        ctx.conn,
        animal_code=args.animal,
        engagement_code=args.engagement,
        handler_code=args.handler_code,
        status=args.status,
    )
    return Result(rows, _appearance_table(rows))


def _appearance_show(ctx: Context, args: argparse.Namespace) -> Result:
    appearance = animals.get_appearance(ctx.conn, args.appearance_id)
    return Result(appearance, _appearance_table([appearance]))


def _signoff(ctx: Context, args: argparse.Namespace) -> Result:
    signoff = animals.sign_off_appearance(
        ctx.conn,
        ctx.require_actor(),
        args.appearance_id,
        handler_code=args.handler_code,
        at=args.at,
        fed=not args.not_fed,
        watered=not args.not_watered,
        rested=not args.not_rested,
        equipment_ok=not args.equipment_not_ok,
        conditions_acknowledged=args.conditions_acknowledged,
        note=args.note,
    )
    return Result(
        signoff,
        f"Welfare sign-off #{signoff['id']} for appearance"
        f" #{signoff['appearance_id']}: {signoff['outcome']}"
        f" (appearance {signoff['appearance_status']}).",
        exit_code=0 if signoff["outcome"] == "pass" else 1,
    )


def _signoff_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = animals.list_signoffs(ctx.conn, args.appearance_id)
    return Result(
        rows,
        table(
            rows,
            [
                ("id", "ID"),
                ("checked_at", "Checked"),
                ("handler_code", "Handler"),
                ("outcome", "Outcome"),
                ("fed", "Fed"),
                ("watered", "Watered"),
                ("rested", "Rested"),
                ("equipment_ok", "Equipment"),
            ],
        ),
    )


def _perform(ctx: Context, args: argparse.Namespace) -> Result:
    appearance = animals.perform_appearance(
        ctx.conn, ctx.require_actor(), args.appearance_id, at=args.at, note=args.note
    )
    return Result(
        appearance,
        f"Appearance #{appearance['id']}: {appearance['animal_code']} performed;"
        f" fee due {format_cents(int(appearance['fee_due_cents']))}.",
    )


def _decide(ctx: Context, args: argparse.Namespace) -> Result:
    appearance = animals.decide_appearance(
        ctx.conn,
        ctx.require_actor(),
        args.appearance_id,
        args.outcome,
        at=args.at,
        note=args.note,
    )
    return Result(
        appearance,
        f"Appearance #{appearance['id']} {appearance['status']};"
        f" fee due {format_cents(int(appearance['fee_due_cents']))}.",
    )


def _incident_record(ctx: Context, args: argparse.Namespace) -> Result:
    incident = animals.record_incident(
        ctx.conn,
        ctx.require_actor(),
        args.animal,
        kind=args.kind,
        occurred_at=args.occurred_at,
        description=args.description,
        severity=args.severity,
        appearance_id=args.appearance_id,
    )
    return Result(
        incident,
        f"Incident #{incident['id']} ({incident['kind']}/{incident['severity']})"
        f" on {incident['animal_code']} is {incident['status']}; animal suspended.",
    )


def _incident_advance(ctx: Context, args: argparse.Namespace) -> Result:
    incident = animals.advance_incident(
        ctx.conn,
        ctx.require_actor(),
        args.incident_id,
        outcome=args.outcome,
        on=args.on,
        cleared_by=args.cleared_by,
        note=args.note,
    )
    return Result(incident, f"Incident #{incident['id']} is {incident['status']}.")


def _incident_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = animals.list_incidents(
        ctx.conn, animal_code=args.animal, status=args.status, kind=args.kind
    )
    return Result(
        rows,
        table(
            rows,
            [
                ("id", "ID"),
                ("animal_code", "Animal"),
                ("kind", "Kind"),
                ("severity", "Severity"),
                ("occurred_at", "Occurred"),
                ("status", "Status"),
                ("reported_by", "Reported by"),
            ],
        ),
    )


def _retire(ctx: Context, args: argparse.Namespace) -> Result:
    animal = animals.retire_animal(
        ctx.conn, ctx.require_actor(), args.code, on=args.on, note=args.note
    )
    return Result(animal, _animal_text(animal))


def _death(ctx: Context, args: argparse.Namespace) -> Result:
    animal = animals.record_death(
        ctx.conn, ctx.require_actor(), args.code, on=args.on, cause=args.cause
    )
    return Result(
        animal,
        f"{animal['code']} recorded deceased on {animal['status_on']};"
        f" {animal['appearances_cancelled']} upcoming appearance(s) cancelled.",
    )


def _transport_schedule(ctx: Context, args: argparse.Namespace) -> Result:
    transport = animals.schedule_transport(
        ctx.conn,
        ctx.require_actor(),
        args.animal,
        handler_code=args.handler_code,
        depart_at=args.depart_at,
        arrive_at=args.arrive_at,
        to_housing_code=args.to_housing,
        to_venue_code=args.to_venue,
        vehicle=args.vehicle,
        cost_cents=parse_cents(args.cost, "cost"),
        note=args.note,
    )
    return Result(
        transport,
        f"Transport #{transport['id']}: {transport['animal_code']}"
        f" {transport['depart_at']} to {transport['arrive_at']}"
        f" (destination {transport['to_housing_code'] or transport['to_venue_code']}).",
    )


def _transport_action(ctx: Context, args: argparse.Namespace) -> Result:
    actor = ctx.require_actor()
    if args.action == "depart":
        transport = animals.depart_transport(ctx.conn, actor, args.transport_id, at=args.at)
    elif args.action == "arrive":
        transport = animals.arrive_transport(ctx.conn, actor, args.transport_id, at=args.at)
    else:
        transport = animals.cancel_transport(ctx.conn, actor, args.transport_id, note=args.note)
    return Result(
        transport,
        f"Transport #{transport['id']} ({transport['animal_code']})"
        f" is {transport['status']}"
        + (f", {transport['late_minutes']}m late." if transport["late_minutes"] else "."),
    )


def _transport_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = animals.list_transports(ctx.conn, animal_code=args.animal, status=args.status)
    shown = [_money(r, "cost_cents") for r in rows]
    return Result(
        rows,
        table(
            shown,
            [
                ("id", "ID"),
                ("animal_code", "Animal"),
                ("handler_code", "Handler"),
                ("from_housing_code", "From"),
                ("to_housing_code", "To"),
                ("depart_at", "Depart"),
                ("arrive_at", "Arrive"),
                ("status", "Status"),
                ("cost_cents", "Cost"),
            ],
        ),
    )


def _horizon(ctx: Context, args: argparse.Namespace) -> Result:
    rows = animals.welfare_horizon(ctx.conn, on=args.on, within_days=args.within_days)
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


def _load(ctx: Context, args: argparse.Namespace) -> Result:
    rows = animals.load_report(ctx.conn, from_on=args.from_on, to_on=args.to_on)
    shown = [
        _money(r, "fees_earned_cents", "fees_scheduled_cents", "cancellation_fees_cents")
        for r in rows
    ]
    return Result(
        rows,
        table(
            shown,
            [
                ("animal_code", "Animal"),
                ("category", "Category"),
                ("appearances", "Appearances"),
                ("performed", "Performed"),
                ("working_days", "Days"),
                ("longest_run_days", "Longest run"),
                ("fees_earned_cents", "Earned"),
                ("fees_scheduled_cents", "Scheduled"),
                ("cancellation_fees_cents", "Cancel fees"),
            ],
        ),
    )


def _fees(ctx: Context, args: argparse.Namespace) -> Result:
    rows = animals.fee_report(ctx.conn)
    shown = [_money(r, "fees_due_cents", "fees_scheduled_cents") for r in rows]
    return Result(
        rows,
        table(
            shown,
            [
                ("production_code", "Production"),
                ("engagements", "Engagements"),
                ("animals", "Animals"),
                ("performed", "Performed"),
                ("upcoming", "Upcoming"),
                ("cancelled", "Cancelled"),
                ("fees_due_cents", "Due"),
                ("fees_scheduled_cents", "Scheduled"),
            ],
        ),
    )


def _open_incidents(ctx: Context, args: argparse.Namespace) -> Result:
    rows = animals.open_incidents_report(ctx.conn, on=args.on)
    return Result(
        rows,
        table(
            rows,
            [
                ("incident_id", "ID"),
                ("animal_code", "Animal"),
                ("kind", "Kind"),
                ("severity", "Severity"),
                ("occurred_at", "Occurred"),
                ("days_open", "Days open"),
                ("needs_vet_clearance", "Vet clearance"),
            ],
        ),
    )


def _occupancy(ctx: Context, args: argparse.Namespace) -> Result:
    rows = animals.occupancy_report(ctx.conn)
    shown = [dict(r, animals=", ".join(r["animals"])) for r in rows]
    return Result(
        rows,
        table(
            shown,
            [
                ("housing_code", "Housing"),
                ("venue_code", "Venue"),
                ("status", "Status"),
                ("occupants", "In"),
                ("capacity", "Capacity"),
                ("places_left", "Left"),
                ("animals", "Animals"),
                ("inspection_due_on", "Inspection due"),
            ],
        ),
    )


def _history(ctx: Context, args: argparse.Namespace) -> Result:
    history = animals.animal_history(ctx.conn, args.code)
    text = "\n\n".join(
        [
            _animal_text(history["animal"]),
            "Appearances:\n" + _appearance_table(history["appearances"]),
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
            "Transports:\n"
            + table(
                history["transports"],
                [
                    ("id", "ID"),
                    ("depart_at", "Depart"),
                    ("arrive_at", "Arrive"),
                    ("to_housing_code", "To"),
                    ("status", "Status"),
                ],
            ),
        ]
    )
    return Result(history, text)


def register(subparsers: Any) -> None:
    """Register the ``animals`` command group."""
    group = add_group(subparsers, "animals", "Animal performers and welfare")

    handler_add = add_command(group, "handler-add", "Register a licensed handler", _handler_add)
    handler_add.add_argument("code")
    handler_add.add_argument("full_name")
    handler_add.add_argument("licence_number")
    handler_add.add_argument("issued_on")
    handler_add.add_argument("expires_on")
    handler_add.add_argument("--licence-kind", choices=animals.LICENCE_KINDS, default="general")
    handler_add.add_argument("--scope", choices=animals.HANDLER_SCOPES, default="all")
    handler_add.add_argument("--person")
    handler_add.add_argument("--notes", default="")

    handler_list = add_command(group, "handler-list", "List handlers", _handler_list)
    handler_list.add_argument("--status", choices=animals.HANDLER_STATUSES)
    handler_list.add_argument("--scope", choices=animals.HANDLER_SCOPES)

    handler_show = add_command(group, "handler-show", "Show one handler", _handler_show)
    handler_show.add_argument("code")

    handler_renew = add_command(group, "handler-renew", "Renew a licence", _handler_renew)
    handler_renew.add_argument("code")
    handler_renew.add_argument("issued_on")
    handler_renew.add_argument("expires_on")
    handler_renew.add_argument("--licence-number")

    handler_status = add_command(
        group, "handler-status", "Suspend/reinstate/revoke a handler", _handler_status
    )
    handler_status.add_argument("code")
    handler_status.add_argument("status", choices=animals.HANDLER_STATUSES)
    handler_status.add_argument("on")
    handler_status.add_argument("--note", default="")

    housing_add = add_command(group, "housing-add", "Register animal housing", _housing_add)
    housing_add.add_argument("code")
    housing_add.add_argument("name")
    housing_add.add_argument("venue")
    housing_add.add_argument("--capacity", type=int, default=4)
    housing_add.add_argument("--max-weight-grams", type=int, default=0)
    housing_add.add_argument("--category", action="append", choices=animals.CATEGORIES)
    housing_add.add_argument("--location", default="")
    housing_add.add_argument("--notes", default="")

    housing_list = add_command(group, "housing-list", "List housing", _housing_list)
    housing_list.add_argument("--venue")
    housing_list.add_argument("--status", choices=animals.HOUSING_STATUSES)

    housing_show = add_command(group, "housing-show", "Show one housing unit", _housing_show)
    housing_show.add_argument("code")

    housing_inspect = add_command(group, "housing-inspect", "Inspect housing", _housing_inspect)
    housing_inspect.add_argument("code")
    housing_inspect.add_argument("inspected_on")
    housing_inspect.add_argument("outcome", choices=animals.INSPECTION_OUTCOMES)
    housing_inspect.add_argument("--inspector", required=True)
    housing_inspect.add_argument("--findings", default="")

    housing_inspections = add_command(
        group, "housing-inspections", "List housing inspections", _housing_inspections
    )
    housing_inspections.add_argument("code")

    housing_close = add_command(group, "housing-close", "Close empty housing", _housing_close)
    housing_close.add_argument("code")
    housing_close.add_argument("on")
    housing_close.add_argument("--note", required=True)

    animal_add = add_command(group, "animal-add", "Register an animal performer", _animal_add)
    animal_add.add_argument("code")
    animal_add.add_argument("name")
    animal_add.add_argument("species")
    animal_add.add_argument("category", choices=animals.CATEGORIES)
    animal_add.add_argument("--breed", default="")
    animal_add.add_argument("--sex", choices=animals.SEXES, default="unknown")
    animal_add.add_argument("--born-on")
    animal_add.add_argument("--weight-grams", type=int, default=0)
    animal_add.add_argument("--microchip", default="")
    animal_add.add_argument("--licence-number", default="")
    animal_add.add_argument("--owner", default="")
    animal_add.add_argument("--agency", default="")
    animal_add.add_argument("--handler", dest="handler_code")
    animal_add.add_argument("--max-per-day", type=int, default=2)
    animal_add.add_argument("--max-consecutive-days", type=int, default=4)
    animal_add.add_argument("--min-rest-days", type=int, default=1)
    animal_add.add_argument("--min-age-months", type=int, default=6)
    animal_add.add_argument("--max-age-years", type=int, default=0)
    animal_add.add_argument("--notes", default="")

    animal_list = add_command(group, "animal-list", "List animals", _animal_list)
    animal_list.add_argument("--status", choices=animals.ANIMAL_STATUSES)
    animal_list.add_argument("--category", choices=animals.CATEGORIES)
    animal_list.add_argument("--housing")

    animal_show = add_command(group, "animal-show", "Show one animal", _animal_show)
    animal_show.add_argument("code")

    animal_weight = add_command(group, "animal-weight", "Record a new weight", _animal_weight)
    animal_weight.add_argument("code")
    animal_weight.add_argument("weight_grams", type=int)
    animal_weight.add_argument("on")

    vet_record = add_command(group, "vet-record", "Record a veterinary check", _vet_record)
    vet_record.add_argument("animal")
    vet_record.add_argument("checked_on")
    vet_record.add_argument("--vet", required=True)
    vet_record.add_argument("--outcome", choices=animals.VET_OUTCOMES, default="fit")
    vet_record.add_argument("--kind", choices=animals.VET_KINDS, default="fitness")
    vet_record.add_argument("--expires-on")
    vet_record.add_argument("--conditions", default="")
    vet_record.add_argument("--cost", default="0")
    vet_record.add_argument("--notes", default="")

    vet_list = add_command(group, "vet-list", "List veterinary checks", _vet_list)
    vet_list.add_argument("animal")

    place = add_command(group, "place", "House an animal", _place)
    place.add_argument("animal")
    place.add_argument("housing")
    place.add_argument("from_on")
    place.add_argument("--note", default="")

    unplace = add_command(group, "unplace", "End a placement", _unplace)
    unplace.add_argument("animal")
    unplace.add_argument("to_on")
    unplace.add_argument("--note", default="")

    placement_list = add_command(group, "placement-list", "List placements", _placement_list)
    placement_list.add_argument("--animal")
    placement_list.add_argument("--housing")
    placement_list.add_argument("--open-only", action="store_true")

    engagement_add = add_command(
        group, "engagement-add", "Draft an animal engagement", _engagement_add
    )
    engagement_add.add_argument("code")
    engagement_add.add_argument("animal")
    engagement_add.add_argument("production")
    engagement_add.add_argument("handler_code")
    engagement_add.add_argument("starts_on")
    engagement_add.add_argument("ends_on")
    engagement_add.add_argument("--fee", default="0")
    engagement_add.add_argument("--rehearsal-fee", default="0")
    engagement_add.add_argument("--cancel-fee-percent", default="50")
    engagement_add.add_argument("--contracted", type=int, default=0)
    engagement_add.add_argument("--exclusive", action="store_true")
    engagement_add.add_argument("--notes", default="")

    engagement_list = add_command(group, "engagement-list", "List engagements", _engagement_list)
    engagement_list.add_argument("--animal")
    engagement_list.add_argument("--production")
    engagement_list.add_argument("--status", choices=animals.ENGAGEMENT_STATUSES)

    engagement_show = add_command(group, "engagement-show", "Show one engagement", _engagement_show)
    engagement_show.add_argument("code")

    for action, help_text in (
        ("engagement-activate", "Activate an engagement"),
        ("engagement-complete", "Complete an engagement"),
        ("engagement-cancel", "Cancel an engagement"),
    ):
        command = add_command(group, action, help_text, _engagement_action)
        command.add_argument("code")
        if action == "engagement-cancel":
            command.add_argument("at")
            command.add_argument("--note", required=True)
            command.set_defaults(on="")
        else:
            command.add_argument("on")
            command.set_defaults(at="", note="")
        command.set_defaults(action=action.removeprefix("engagement-"))

    check = add_command(group, "check", "Check an appearance against welfare gates", _check)
    check.add_argument("engagement")
    check.add_argument("performance_id", type=int)
    check.add_argument("--handler", dest="handler_code")

    schedule = add_command(
        group, "appearance-schedule", "Schedule an appearance", _appearance_schedule
    )
    schedule.add_argument("engagement")
    schedule.add_argument("performance_id", type=int)
    schedule.add_argument("--handler", dest="handler_code")
    schedule.add_argument("--scene-note", default="")

    appearance_list = add_command(group, "appearance-list", "List appearances", _appearance_list)
    appearance_list.add_argument("--animal")
    appearance_list.add_argument("--engagement")
    appearance_list.add_argument("--handler", dest="handler_code")
    appearance_list.add_argument("--status", choices=animals.APPEARANCE_STATUSES)

    appearance_show = add_command(group, "appearance-show", "Show one appearance", _appearance_show)
    appearance_show.add_argument("appearance_id", type=int)

    signoff = add_command(group, "signoff", "Pre-show welfare sign-off", _signoff)
    signoff.add_argument("appearance_id", type=int)
    signoff.add_argument("at")
    signoff.add_argument("--handler", dest="handler_code", required=True)
    signoff.add_argument("--not-fed", action="store_true")
    signoff.add_argument("--not-watered", action="store_true")
    signoff.add_argument("--not-rested", action="store_true")
    signoff.add_argument("--equipment-not-ok", action="store_true")
    signoff.add_argument("--conditions-acknowledged", action="store_true")
    signoff.add_argument("--note", default="")

    signoff_list = add_command(group, "signoff-list", "List sign-off attempts", _signoff_list)
    signoff_list.add_argument("appearance_id", type=int)

    perform = add_command(group, "perform", "Mark an appearance performed", _perform)
    perform.add_argument("appearance_id", type=int)
    perform.add_argument("at")
    perform.add_argument("--note", default="")

    decide = add_command(group, "appearance-decide", "Cancel/refuse/no-show an appearance", _decide)
    decide.add_argument("appearance_id", type=int)
    decide.add_argument("outcome", choices=("cancelled", "refused", "no_show"))
    decide.add_argument("at")
    decide.add_argument("--note", required=True)

    incident_record = add_command(
        group,
        "incident-record",
        "Record an incident (suspends the animal)",
        _incident_record,
    )
    incident_record.add_argument("animal")
    incident_record.add_argument("kind", choices=animals.INCIDENT_KINDS)
    incident_record.add_argument("occurred_at")
    incident_record.add_argument("--description", required=True)
    incident_record.add_argument("--severity", choices=animals.INCIDENT_SEVERITIES, default="minor")
    incident_record.add_argument("--appearance-id", type=int)

    incident_advance = add_command(
        group, "incident-advance", "Investigate/close an incident", _incident_advance
    )
    incident_advance.add_argument("incident_id", type=int)
    incident_advance.add_argument("outcome", choices=("under_investigation", "closed"))
    incident_advance.add_argument("on")
    incident_advance.add_argument("--cleared-by", default="")
    incident_advance.add_argument("--note", default="")

    incident_list = add_command(group, "incident-list", "List incidents", _incident_list)
    incident_list.add_argument("--animal")
    incident_list.add_argument("--status", choices=animals.INCIDENT_STATUSES)
    incident_list.add_argument("--kind", choices=animals.INCIDENT_KINDS)

    retire = add_command(group, "animal-retire", "Retire an animal", _retire)
    retire.add_argument("code")
    retire.add_argument("on")
    retire.add_argument("--note", required=True)

    death = add_command(group, "animal-death", "Record an animal's death", _death)
    death.add_argument("code")
    death.add_argument("on")
    death.add_argument("--cause", required=True)

    transport_schedule = add_command(
        group, "transport-schedule", "Schedule a transport movement", _transport_schedule
    )
    transport_schedule.add_argument("animal")
    transport_schedule.add_argument("depart_at")
    transport_schedule.add_argument("arrive_at")
    transport_schedule.add_argument("--handler", dest="handler_code", required=True)
    transport_schedule.add_argument("--to-housing")
    transport_schedule.add_argument("--to-venue")
    transport_schedule.add_argument("--vehicle", default="")
    transport_schedule.add_argument("--cost", default="0")
    transport_schedule.add_argument("--note", default="")

    for action, help_text in (
        ("transport-depart", "Mark a transport departed"),
        ("transport-arrive", "Mark a transport arrived (moves placement)"),
        ("transport-cancel", "Cancel a scheduled transport"),
    ):
        command = add_command(group, action, help_text, _transport_action)
        command.add_argument("transport_id", type=int)
        if action == "transport-cancel":
            command.add_argument("--note", default="")
            command.set_defaults(at="")
        else:
            command.add_argument("at")
            command.set_defaults(note="")
        command.set_defaults(action=action.removeprefix("transport-"))

    transport_list = add_command(group, "transport-list", "List transports", _transport_list)
    transport_list.add_argument("--animal")
    transport_list.add_argument("--status", choices=animals.TRANSPORT_STATUSES)

    horizon = add_command(group, "horizon", "Welfare expiry horizon", _horizon)
    horizon.add_argument("on")
    horizon.add_argument("--within-days", type=int, default=90)

    load = add_command(group, "load", "Appearance load per animal", _load)
    load.add_argument("from_on")
    load.add_argument("to_on")

    add_command(group, "fees", "Animal fees per production", _fees)

    open_incidents = add_command(
        group, "open-incidents", "Open incidents, oldest first", _open_incidents
    )
    open_incidents.add_argument("on")

    add_command(group, "occupancy", "Housing occupancy", _occupancy)

    history = add_command(group, "history", "Animal history", _history)
    history.add_argument("code")
