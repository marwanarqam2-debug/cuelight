"""CLI commands for intimacy coordination."""

from __future__ import annotations

import argparse
from typing import Any

from cuelight import intimacy
from cuelight.cli_common import Context, Result, add_command, add_group
from cuelight.render import money_rows, table
from cuelight.validation import format_cents, parse_cents


def register(subparsers: Any) -> None:
    """Register the ``intimacy`` command group."""
    group = add_group(subparsers, "intimacy", "Intimacy coordination")

    scene = add_command(group, "scene-add", "Draft an intimacy scene", _scene_add)
    scene.add_argument("code")
    scene.add_argument("production")
    scene.add_argument("title")
    scene.add_argument("kind", choices=intimacy.SCENE_KINDS)
    scene.add_argument("--act-scene", default="")
    scene.add_argument("--coordinator")
    scene.add_argument("--nudity", choices=intimacy.NUDITY_LEVELS, default="none")
    scene.add_argument("--open-rehearsal", action="store_true")
    scene.add_argument("--notes", default="")

    scenes = add_command(group, "scenes", "List intimacy scenes", _scene_list)
    scenes.add_argument("--production")
    scenes.add_argument("--status", choices=intimacy.SCENE_STATUSES)
    scenes.add_argument("--kind", choices=intimacy.SCENE_KINDS)
    scenes.add_argument("--coordinator")

    scene_show = add_command(group, "scene-show", "Show one scene", _scene_show)
    scene_show.add_argument("code")

    coordinator = add_command(
        group, "scene-coordinator", "Assign a scene coordinator", _scene_coordinator
    )
    coordinator.add_argument("code")
    coordinator.add_argument("person")

    assess = add_command(group, "scene-assess", "Assess a draft scene", _scene_assess)
    assess.add_argument("code")

    choreograph = add_command(
        group, "scene-choreograph", "Mark a scene choreographed", _scene_choreograph
    )
    choreograph.add_argument("code")

    approve = add_command(group, "scene-approve", "Approve a scene", _scene_approve)
    approve.add_argument("code")
    approve.add_argument("--as-of")

    retire = add_command(group, "scene-retire", "Retire a scene", _scene_retire)
    retire.add_argument("code")

    participant = add_command(
        group, "participant-add", "Name a scene participant", _participant_add
    )
    participant.add_argument("scene")
    participant.add_argument("person")
    participant.add_argument("--role", default="")
    participant.add_argument("--valid-days", type=int, default=intimacy.DEFAULT_CONSENT_VALID_DAYS)
    participant.add_argument("--boundaries", default="")
    participant.add_argument("--understudy")
    participant.add_argument("--notes", default="")

    participants = add_command(group, "participants", "List participants", _participant_list)
    participants.add_argument("scene")
    participants.add_argument("--as-of")

    consent = add_command(group, "consent-record", "Record consent", _consent_record)
    consent.add_argument("scene")
    consent.add_argument("person")
    consent.add_argument("on")
    consent.add_argument("--valid-days", type=int)

    decline = add_command(group, "consent-decline", "Decline consent", _consent_decline)
    decline.add_argument("scene")
    decline.add_argument("person")

    withdraw = add_command(group, "consent-withdraw", "Withdraw consent", _consent_withdraw)
    withdraw.add_argument("scene")
    withdraw.add_argument("person")

    boundary = add_command(group, "boundary-declare", "Declare a boundary", _boundary_add)
    boundary.add_argument("code")
    boundary.add_argument("person")
    boundary.add_argument("production")
    boundary.add_argument("category", choices=intimacy.BOUNDARY_CATEGORIES)
    boundary.add_argument("level", choices=intimacy.BOUNDARY_LEVELS)
    boundary.add_argument("declared_on")
    boundary.add_argument("--notes", default="")

    boundaries = add_command(group, "boundaries", "List boundaries", _boundary_list)
    boundaries.add_argument("--person")
    boundaries.add_argument("--production")
    boundaries.add_argument("--category", choices=intimacy.BOUNDARY_CATEGORIES)
    boundaries.add_argument("--current", action="store_true")

    step = add_command(group, "step-add", "Add a choreography step", _step_add)
    step.add_argument("scene")
    step.add_argument("sequence", type=int)
    step.add_argument("description")
    step.add_argument("category", choices=intimacy.BOUNDARY_CATEGORIES)
    step.add_argument("duration_seconds", type=int)
    step.add_argument("--checkpoint", action="store_true")
    step.add_argument("--notes", default="")

    steps = add_command(group, "steps", "List choreography steps", _step_list)
    steps.add_argument("scene")

    rehearsal = add_command(group, "rehearsal-add", "Book a rehearsal", _rehearsal_add)
    rehearsal.add_argument("code")
    rehearsal.add_argument("scene")
    rehearsal.add_argument("starts_at")
    rehearsal.add_argument("ends_at")
    rehearsal.add_argument("room")
    rehearsal.add_argument("--open", action="store_true")
    rehearsal.add_argument("--closed", action="store_true")
    rehearsal.add_argument("--notes", default="")

    rehearsals = add_command(group, "rehearsals", "List rehearsals", _rehearsal_list)
    rehearsals.add_argument("--scene")
    rehearsals.add_argument("--status", choices=intimacy.REHEARSAL_STATUSES)
    rehearsals.add_argument("--room")

    attendee = add_command(
        group, "rehearsal-attendee-add", "Add a rehearsal attendee", _attendee_add
    )
    attendee.add_argument("rehearsal")
    attendee.add_argument("person")
    attendee.add_argument("--essential", action="store_true")
    attendee.add_argument("--notes", default="")

    complete = add_command(group, "rehearsal-complete", "Complete a rehearsal", _rehearsal_complete)
    complete.add_argument("code")

    cancel = add_command(group, "rehearsal-cancel", "Cancel a rehearsal", _rehearsal_cancel)
    cancel.add_argument("code")
    cancel.add_argument("reason")

    rider = add_command(group, "rider-add", "Draft an intimacy rider", _rider_add)
    rider.add_argument("code")
    rider.add_argument("production")
    rider.add_argument("person")
    rider.add_argument("version", type=int)
    rider.add_argument("terms")
    rider.add_argument("--notes", default="")

    riders = add_command(group, "riders", "List riders", _rider_list)
    riders.add_argument("--production")
    riders.add_argument("--person")
    riders.add_argument("--status", choices=intimacy.RIDER_STATUSES)

    sign = add_command(group, "rider-sign", "Sign a rider", _rider_sign)
    sign.add_argument("code")
    sign.add_argument("signed_on")

    garment = add_command(group, "garment-add", "Register garment stock", _garment_add)
    garment.add_argument("code")
    garment.add_argument("name")
    garment.add_argument("kind", choices=intimacy.GARMENT_KINDS)
    garment.add_argument("quantity", type=int)
    garment.add_argument("--size", default="")
    garment.add_argument("--unit-cost", default="0")
    garment.add_argument("--notes", default="")

    garments = add_command(group, "garments", "List garment stock", _garment_list)
    garments.add_argument("--kind", choices=intimacy.GARMENT_KINDS)
    garments.add_argument("--status", choices=intimacy.GARMENT_STATUSES)

    garment_retire = add_command(group, "garment-retire", "Retire garment stock", _garment_retire)
    garment_retire.add_argument("code")

    loan = add_command(group, "garment-loan", "Loan garments", _garment_loan)
    loan.add_argument("code")
    loan.add_argument("garment")
    loan.add_argument("person")
    loan.add_argument("quantity", type=int)
    loan.add_argument("loaned_at")
    loan.add_argument("--scene")
    loan.add_argument("--notes", default="")

    loans = add_command(group, "garment-loans", "List garment loans", _loan_list)
    loans.add_argument("--garment")
    loans.add_argument("--person")
    loans.add_argument("--scene")
    loans.add_argument("--status", choices=intimacy.LAUNDRY_STATUSES)

    garment_return = add_command(
        group, "garment-return", "Return garments to laundry", _garment_return
    )
    garment_return.add_argument("code")
    garment_return.add_argument("returned_at")

    laundry = add_command(group, "garment-laundry", "Finish laundry", _garment_laundry)
    laundry.add_argument("code")

    lost = add_command(group, "garment-lost", "Mark garments lost", _garment_lost)
    lost.add_argument("code")

    checkin = add_command(group, "checkin-add", "Record a check-in", _checkin_add)
    checkin.add_argument("code")
    checkin.add_argument("scene")
    checkin.add_argument("person")
    checkin.add_argument("kind", choices=intimacy.CHECKIN_KINDS)
    checkin.add_argument("status", choices=intimacy.CHECKIN_STATUSES)
    checkin.add_argument("checked_at")
    checkin.add_argument("--performance", type=int)
    checkin.add_argument("--notes", default="")

    checkins = add_command(group, "checkins", "List check-ins", _checkin_list)
    checkins.add_argument("--scene")
    checkins.add_argument("--person")
    checkins.add_argument("--kind", choices=intimacy.CHECKIN_KINDS)
    checkins.add_argument("--status", choices=intimacy.CHECKIN_STATUSES)

    incident = add_command(group, "incident-add", "Report an incident", _incident_add)
    incident.add_argument("code")
    incident.add_argument("scene")
    incident.add_argument("reported_by")
    incident.add_argument("severity", choices=intimacy.SEVERITIES)
    incident.add_argument("description")
    incident.add_argument("--reporter-person")
    incident.add_argument("--notes", default="")

    incidents = add_command(group, "incidents", "List incidents", _incident_list)
    incidents.add_argument("--scene")
    incidents.add_argument("--status", choices=intimacy.INCIDENT_STATUSES)
    incidents.add_argument("--severity", choices=intimacy.SEVERITIES)

    review = add_command(group, "incident-review", "Review an incident", _incident_review)
    review.add_argument("code")

    resolve = add_command(group, "incident-resolve", "Resolve an incident", _incident_resolve)
    resolve.add_argument("code")
    resolve.add_argument("resolution")

    readiness = add_command(group, "readiness", "Scene readiness gate", _readiness)
    readiness.add_argument("scene")
    readiness.add_argument("--as-of")

    consent_report = add_command(group, "consent-report", "Consent expiry report", _consent_report)
    consent_report.add_argument("as_of")
    consent_report.add_argument("--within-days", type=int, default=30)

    digest = add_command(group, "digest", "Intimacy digest", _digest)
    digest.add_argument("as_of")


def _scene_table(rows: list[dict[str, Any]]) -> str:
    return table(
        rows,
        [
            ("code", "Scene"),
            ("production_code", "Production"),
            ("title", "Title"),
            ("kind", "Kind"),
            ("nudity_level", "Nudity"),
            ("status", "Status"),
            ("coordinator_code", "Coordinator"),
            ("participant_count", "People"),
            ("step_count", "Steps"),
            ("total_seconds", "Seconds"),
        ],
    )


def _scene_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = intimacy.add_scene(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        production_code=args.production,
        title=args.title,
        kind=args.kind,
        act_scene=args.act_scene,
        coordinator_code=args.coordinator,
        nudity_level=args.nudity,
        closed_rehearsal=not args.open_rehearsal,
        notes=args.notes,
    )
    return Result(data, f"Scene {data['code']} drafted for {data['production_code']}.")


def _scene_list(ctx: Context, args: argparse.Namespace) -> Result:
    data = intimacy.list_scenes(
        ctx.conn,
        production_code=args.production,
        status=args.status,
        kind=args.kind,
        coordinator_code=args.coordinator,
    )
    return Result(data, _scene_table(data))


def _scene_show(ctx: Context, args: argparse.Namespace) -> Result:
    data = intimacy.get_scene(ctx.conn, args.code)
    lines = [_scene_table([data])]
    if data["participants"]:
        lines += ["", _participant_table(data["participants"])]
    if data["steps"]:
        lines += ["", _step_table(data["steps"])]
    lines.append(
        f"{data['participant_count']} participant(s), {data['step_count']} step(s)"
        f" totalling {data['total_seconds']}s, {data['consent_checkpoints']}"
        f" checkpoint(s), {data['open_incident_count']} open incident(s)."
    )
    return Result(data, "\n".join(lines))


def _scene_coordinator(ctx: Context, args: argparse.Namespace) -> Result:
    data = intimacy.set_coordinator(ctx.conn, ctx.require_actor(), args.code, args.person)
    return Result(data, f"Scene {data['code']} coordinator is {data['coordinator_code']}.")


def _scene_assess(ctx: Context, args: argparse.Namespace) -> Result:
    data = intimacy.assess_scene(ctx.conn, ctx.require_actor(), args.code)
    return Result(data, f"Scene {data['code']} assessed.")


def _scene_choreograph(ctx: Context, args: argparse.Namespace) -> Result:
    data = intimacy.choreograph_scene(ctx.conn, ctx.require_actor(), args.code)
    return Result(data, f"Scene {data['code']} choreographed.")


def _scene_approve(ctx: Context, args: argparse.Namespace) -> Result:
    data = intimacy.approve_scene(ctx.conn, ctx.require_actor(), args.code, as_of=args.as_of)
    return Result(data, f"Scene {data['code']} approved by {data['approved_by']}.")


def _scene_retire(ctx: Context, args: argparse.Namespace) -> Result:
    data = intimacy.retire_scene(ctx.conn, ctx.require_actor(), args.code)
    return Result(data, f"Scene {data['code']} retired.")


def _participant_table(rows: list[dict[str, Any]]) -> str:
    return table(
        rows,
        [
            ("scene_code", "Scene"),
            ("person_code", "Person"),
            ("role_name", "Role"),
            ("effective_consent", "Consent"),
            ("consent_on", "Given"),
            ("consent_expires_on", "Expires"),
            ("understudy_code", "Understudy"),
        ],
    )


def _participant_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = intimacy.add_participant(
        ctx.conn,
        ctx.require_actor(),
        args.scene,
        args.person,
        role_name=args.role,
        consent_valid_days=args.valid_days,
        boundaries=args.boundaries,
        understudy_code=args.understudy,
        notes=args.notes,
    )
    return Result(
        data, f"{data['person_code']} added to scene {data['scene_code']} (consent pending)."
    )


def _participant_list(ctx: Context, args: argparse.Namespace) -> Result:
    data = intimacy.list_participants(ctx.conn, args.scene, as_of=args.as_of)
    return Result(data, _participant_table(data))


def _consent_record(ctx: Context, args: argparse.Namespace) -> Result:
    data = intimacy.record_consent(
        ctx.conn,
        ctx.require_actor(),
        args.scene,
        args.person,
        on=args.on,
        valid_days=args.valid_days,
    )
    return Result(
        data,
        f"Consent recorded for {data['person_code']} on {data['scene_code']},"
        f" expires {data['consent_expires_on']}.",
    )


def _consent_decline(ctx: Context, args: argparse.Namespace) -> Result:
    data = intimacy.decline_consent(ctx.conn, ctx.require_actor(), args.scene, args.person)
    return Result(data, f"Consent declined by {data['person_code']} on {data['scene_code']}.")


def _consent_withdraw(ctx: Context, args: argparse.Namespace) -> Result:
    data = intimacy.withdraw_consent(ctx.conn, ctx.require_actor(), args.scene, args.person)
    return Result(data, f"Consent withdrawn by {data['person_code']} on {data['scene_code']}.")


def _boundary_table(rows: list[dict[str, Any]]) -> str:
    return table(
        rows,
        [
            ("code", "Code"),
            ("person_code", "Person"),
            ("production_code", "Production"),
            ("category", "Category"),
            ("level", "Level"),
            ("declared_on", "Declared"),
            ("governing", "Governs"),
        ],
    )


def _boundary_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = intimacy.declare_boundary(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        person_code=args.person,
        production_code=args.production,
        category=args.category,
        level=args.level,
        declared_on=args.declared_on,
        notes=args.notes,
    )
    return Result(
        data,
        f"Boundary {data['code']}: {data['person_code']} {data['category']}"
        f" is {data['level']} for {data['production_code']}.",
    )


def _boundary_list(ctx: Context, args: argparse.Namespace) -> Result:
    data = intimacy.list_boundaries(
        ctx.conn,
        person_code=args.person,
        production_code=args.production,
        category=args.category,
        current_only=args.current,
    )
    return Result(data, _boundary_table(data))


def _step_table(rows: list[dict[str, Any]]) -> str:
    return table(
        rows,
        [
            ("sequence", "#"),
            ("description", "Description"),
            ("contact_category", "Contact"),
            ("duration_seconds", "Seconds"),
            ("consent_checkpoint", "Checkpoint"),
        ],
    )


def _step_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = intimacy.add_step(
        ctx.conn,
        ctx.require_actor(),
        args.scene,
        sequence=args.sequence,
        description=args.description,
        contact_category=args.category,
        duration_seconds=args.duration_seconds,
        consent_checkpoint=args.checkpoint,
        notes=args.notes,
    )
    return Result(
        data,
        f"Step {data['sequence']} added to {data['scene_code']}"
        f" ({data['contact_category']}, {data['duration_seconds']}s).",
    )


def _step_list(ctx: Context, args: argparse.Namespace) -> Result:
    data = intimacy.list_steps(ctx.conn, args.scene)
    total = sum(int(row["duration_seconds"]) for row in data)
    return Result(data, f"{_step_table(data)}\n{len(data)} step(s), {total}s total.")


def _rehearsal_table(rows: list[dict[str, Any]]) -> str:
    return table(
        rows,
        [
            ("code", "Code"),
            ("scene_code", "Scene"),
            ("starts_at", "Starts"),
            ("ends_at", "Ends"),
            ("room", "Room"),
            ("closed", "Closed"),
            ("status", "Status"),
            ("attendee_count", "Attendees"),
        ],
    )


def _rehearsal_add(ctx: Context, args: argparse.Namespace) -> Result:
    closed: bool | None = None
    if args.open:
        closed = False
    elif args.closed:
        closed = True
    data = intimacy.add_rehearsal(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        scene_code=args.scene,
        starts_at=args.starts_at,
        ends_at=args.ends_at,
        room=args.room,
        closed=closed,
        notes=args.notes,
    )
    return Result(
        data,
        f"Rehearsal {data['code']} booked for {data['scene_code']}"
        f" in {data['room']} at {data['starts_at']}.",
    )


def _rehearsal_list(ctx: Context, args: argparse.Namespace) -> Result:
    data = intimacy.list_rehearsals(
        ctx.conn, scene_code=args.scene, status=args.status, room=args.room
    )
    return Result(data, _rehearsal_table(data))


def _attendee_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = intimacy.add_rehearsal_attendee(
        ctx.conn,
        ctx.require_actor(),
        args.rehearsal,
        args.person,
        essential=args.essential,
        notes=args.notes,
    )
    return Result(
        data,
        f"Rehearsal {data['code']} now has {data['attendee_count']} attendee(s).",
    )


def _rehearsal_complete(ctx: Context, args: argparse.Namespace) -> Result:
    data = intimacy.complete_rehearsal(ctx.conn, ctx.require_actor(), args.code)
    return Result(data, f"Rehearsal {data['code']} completed.")


def _rehearsal_cancel(ctx: Context, args: argparse.Namespace) -> Result:
    data = intimacy.cancel_rehearsal(ctx.conn, ctx.require_actor(), args.code, reason=args.reason)
    return Result(data, f"Rehearsal {data['code']} cancelled: {data['cancel_reason']}.")


def _rider_table(rows: list[dict[str, Any]]) -> str:
    return table(
        rows,
        [
            ("code", "Code"),
            ("production_code", "Production"),
            ("person_code", "Person"),
            ("version", "Version"),
            ("status", "Status"),
            ("signed_on", "Signed"),
        ],
    )


def _rider_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = intimacy.add_rider(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        production_code=args.production,
        person_code=args.person,
        version=args.version,
        terms=args.terms,
        notes=args.notes,
    )
    return Result(
        data,
        f"Rider {data['code']} v{data['version']} drafted for {data['person_code']}.",
    )


def _rider_list(ctx: Context, args: argparse.Namespace) -> Result:
    data = intimacy.list_riders(
        ctx.conn,
        production_code=args.production,
        person_code=args.person,
        status=args.status,
    )
    return Result(data, _rider_table(data))


def _rider_sign(ctx: Context, args: argparse.Namespace) -> Result:
    data = intimacy.sign_rider(ctx.conn, ctx.require_actor(), args.code, signed_on=args.signed_on)
    return Result(data, f"Rider {data['code']} signed on {data['signed_on']}.")


def _garment_table(rows: list[dict[str, Any]]) -> str:
    shown = money_rows(rows, {"stock_value_cents": "stock_value"})
    return table(
        shown,
        [
            ("code", "Code"),
            ("name", "Name"),
            ("kind", "Kind"),
            ("size", "Size"),
            ("quantity", "Qty"),
            ("available_quantity", "Available"),
            ("out_quantity", "Out"),
            ("in_laundry_quantity", "Laundry"),
            ("lost_quantity", "Lost"),
            ("stock_value", "Value"),
            ("status", "Status"),
        ],
    )


def _garment_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = intimacy.add_garment(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        name=args.name,
        kind=args.kind,
        quantity=args.quantity,
        size=args.size,
        unit_cost_cents=parse_cents(args.unit_cost, "unit_cost"),
        notes=args.notes,
    )
    return Result(
        data,
        f"Garment {data['code']} registered: {data['quantity']} at"
        f" {format_cents(int(data['unit_cost_cents']))} each.",
    )


def _garment_list(ctx: Context, args: argparse.Namespace) -> Result:
    data = intimacy.list_garments(ctx.conn, kind=args.kind, status=args.status)
    total = sum(int(row["stock_value_cents"]) for row in data)
    return Result(data, f"{_garment_table(data)}\nStock value {format_cents(total)}.")


def _garment_retire(ctx: Context, args: argparse.Namespace) -> Result:
    data = intimacy.retire_garment(ctx.conn, ctx.require_actor(), args.code)
    return Result(data, f"Garment {data['code']} retired.")


def _loan_table(rows: list[dict[str, Any]]) -> str:
    shown = money_rows(rows, {"value_cents": "value"})
    return table(
        shown,
        [
            ("code", "Code"),
            ("garment_code", "Garment"),
            ("person_code", "Person"),
            ("scene_code", "Scene"),
            ("quantity", "Qty"),
            ("loaned_at", "Loaned"),
            ("returned_at", "Returned"),
            ("laundry_status", "State"),
            ("value", "Value"),
        ],
    )


def _garment_loan(ctx: Context, args: argparse.Namespace) -> Result:
    data = intimacy.loan_garment(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        garment_code=args.garment,
        person_code=args.person,
        quantity=args.quantity,
        loaned_at=args.loaned_at,
        scene_code=args.scene,
        notes=args.notes,
    )
    return Result(
        data,
        f"Loan {data['code']}: {data['quantity']} x {data['garment_code']}"
        f" to {data['person_code']} ({format_cents(int(data['value_cents']))}).",
    )


def _loan_list(ctx: Context, args: argparse.Namespace) -> Result:
    data = intimacy.list_garment_loans(
        ctx.conn,
        garment_code=args.garment,
        person_code=args.person,
        scene_code=args.scene,
        laundry_status=args.status,
    )
    return Result(data, _loan_table(data))


def _garment_return(ctx: Context, args: argparse.Namespace) -> Result:
    data = intimacy.return_garment(
        ctx.conn, ctx.require_actor(), args.code, returned_at=args.returned_at
    )
    return Result(data, f"Loan {data['code']} returned to laundry.")


def _garment_laundry(ctx: Context, args: argparse.Namespace) -> Result:
    data = intimacy.laundry_done(ctx.conn, ctx.require_actor(), args.code)
    return Result(data, f"Loan {data['code']} laundry done; stock available again.")


def _garment_lost(ctx: Context, args: argparse.Namespace) -> Result:
    data = intimacy.mark_garment_lost(ctx.conn, ctx.require_actor(), args.code)
    return Result(
        data,
        f"Loan {data['code']} marked lost ({data['quantity']} x"
        f" {data['garment_code']}, {format_cents(int(data['value_cents']))}).",
    )


def _checkin_table(rows: list[dict[str, Any]]) -> str:
    return table(
        rows,
        [
            ("code", "Code"),
            ("scene_code", "Scene"),
            ("person_code", "Person"),
            ("kind", "Kind"),
            ("status", "Status"),
            ("checked_at", "Checked"),
            ("performance_id", "Performance"),
        ],
    )


def _checkin_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = intimacy.add_checkin(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        scene_code=args.scene,
        person_code=args.person,
        kind=args.kind,
        status=args.status,
        checked_at=args.checked_at,
        performance_id=args.performance,
        notes=args.notes,
    )
    return Result(
        data,
        f"Check-in {data['code']}: {data['person_code']} {data['status']}"
        f" on {data['scene_code']}.",
    )


def _checkin_list(ctx: Context, args: argparse.Namespace) -> Result:
    data = intimacy.list_checkins(
        ctx.conn,
        scene_code=args.scene,
        person_code=args.person,
        kind=args.kind,
        status=args.status,
    )
    return Result(data, _checkin_table(data))


def _incident_table(rows: list[dict[str, Any]]) -> str:
    return table(
        rows,
        [
            ("code", "Code"),
            ("scene_code", "Scene"),
            ("severity", "Severity"),
            ("status", "Status"),
            ("reported_by", "Reported by"),
            ("resolved_by", "Resolved by"),
        ],
    )


def _incident_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = intimacy.add_incident(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        scene_code=args.scene,
        reported_by=args.reported_by,
        severity=args.severity,
        description=args.description,
        reported_by_person_code=args.reporter_person,
        notes=args.notes,
    )
    return Result(
        data,
        f"Incident {data['code']} ({data['severity']}) opened on {data['scene_code']}.",
    )


def _incident_list(ctx: Context, args: argparse.Namespace) -> Result:
    data = intimacy.list_incidents(
        ctx.conn, scene_code=args.scene, status=args.status, severity=args.severity
    )
    return Result(data, _incident_table(data))


def _incident_review(ctx: Context, args: argparse.Namespace) -> Result:
    data = intimacy.review_incident(ctx.conn, ctx.require_actor(), args.code)
    return Result(data, f"Incident {data['code']} under review.")


def _incident_resolve(ctx: Context, args: argparse.Namespace) -> Result:
    data = intimacy.resolve_incident(
        ctx.conn, ctx.require_actor(), args.code, resolution=args.resolution
    )
    return Result(data, f"Incident {data['code']} resolved by {data['resolved_by']}.")


def _readiness(ctx: Context, args: argparse.Namespace) -> Result:
    data = intimacy.readiness(ctx.conn, args.scene, as_of=args.as_of)
    lines = [
        f"Scene {data['scene_code']} ({data['status']}) as of {data['as_of']}:"
        f" {'READY' if data['ready'] else 'NOT READY'}",
        f"{data['participant_count']} participant(s), {data['steps_count']} step(s)"
        f" totalling {data['total_seconds']}s, {data['consent_checkpoints']}"
        f" checkpoint(s), {data['open_incident_count']} open incident(s),"
        f" {data['completed_rehearsals']} completed rehearsal(s).",
    ]
    lines += [f"BLOCKER: {blocker}" for blocker in data["blockers"]]
    lines += [f"Warning: {warning}" for warning in data["warnings"]]
    return Result(data, "\n".join(lines), exit_code=0 if data["ready"] else 1)


def _consent_report(ctx: Context, args: argparse.Namespace) -> Result:
    data = intimacy.consent_report(ctx.conn, as_of=args.as_of, within_days=args.within_days)
    rows = (
        [{**row, "state": "expiring"} for row in data["expiring"]]
        + [{**row, "state": "expired"} for row in data["expired"]]
        + [{**row, "state": "declined"} for row in data["declined"]]
        + [{**row, "state": "withdrawn"} for row in data["withdrawn"]]
        + [{**row, "state": "pending"} for row in data["pending"]]
    )
    text = table(
        rows,
        [
            ("scene_code", "Scene"),
            ("person_code", "Person"),
            ("production_code", "Production"),
            ("consent_expires_on", "Expires"),
            ("state", "State"),
        ],
    )
    text += (
        f"\n{data['expiring_count']} expiring, {data['expired_count']} expired,"
        f" {data['declined_count']} declined, {data['withdrawn_count']} withdrawn,"
        f" {data['pending_count']} pending as of {data['as_of']}."
    )
    return Result(data, text, exit_code=1 if data["has_blockers"] else 0)


def _digest(ctx: Context, args: argparse.Namespace) -> Result:
    data = intimacy.digest(ctx.conn, as_of=args.as_of)
    by_status = data["scenes_by_status"]
    by_severity = data["open_incidents_by_severity"]
    lines = [
        f"Scenes: {by_status['draft']} draft, {by_status['assessed']} assessed,"
        f" {by_status['choreographed']} choreographed, {by_status['approved']}"
        f" approved, {by_status['retired']} retired; {data['ready_count']} ready,"
        f" {data['not_ready_count']} not ready ({data['blocker_count']} blocker(s)).",
        f"Open incidents: {data['open_incident_count']} (low {by_severity['low']},"
        f" medium {by_severity['medium']}, high {by_severity['high']},"
        f" critical {by_severity['critical']}).",
        f"Garments: {data['garments_out_quantity']} out"
        f" ({format_cents(int(data['garments_out_value_cents']))}),"
        f" {data['garments_in_laundry_quantity']} in laundry"
        f" ({format_cents(int(data['garments_in_laundry_value_cents']))}),"
        f" {data['garments_lost_quantity']} lost"
        f" ({format_cents(int(data['garments_lost_value_cents']))});"
        f" stock value {format_cents(int(data['garment_stock_value_cents']))}.",
        f"{data['upcoming_rehearsal_count']} rehearsal(s) in the next 30 days;"
        f" consent {data['expiring_consent_count']} expiring,"
        f" {data['expired_consent_count']} expired,"
        f" {data['pending_consent_count']} pending.",
    ]
    if data["not_ready"]:
        lines += [
            "",
            table(
                data["not_ready"],
                [
                    ("scene_code", "Scene"),
                    ("production_code", "Production"),
                    ("status", "Status"),
                    ("blocker_count", "Blockers"),
                ],
            ),
        ]
    return Result(data, "\n".join(lines), exit_code=1 if data["has_blockers"] else 0)
