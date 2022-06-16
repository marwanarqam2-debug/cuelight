"""CLI commands for safety and compliance."""

from __future__ import annotations

import argparse
from typing import Any

from cuelight import safety
from cuelight.cli_common import Context, Result, add_command, add_group
from cuelight.render import key_values, table


def _assessment_text(assessment: dict[str, Any]) -> str:
    return key_values(
        assessment,
        [
            ("id", "Assessment"),
            ("code", "Code"),
            ("title", "Title"),
            ("production_code", "Production"),
            ("venue_code", "Venue"),
            ("status", "Status"),
            ("assessor_name", "Assessor"),
            ("review_due_on", "Review due"),
            ("approved_on", "Approved on"),
            ("approved_by", "Approved by"),
            ("hazard_count", "Hazards"),
            ("open_hazard_count", "Open hazards"),
            ("worst_residual_band", "Worst residual band"),
            ("decision_note", "Decision note"),
        ],
    )


def _assessment_table(rows: list[dict[str, Any]]) -> str:
    return table(
        rows,
        [
            ("id", "ID"),
            ("code", "Code"),
            ("title", "Title"),
            ("production_code", "Production"),
            ("venue_code", "Venue"),
            ("status", "Status"),
            ("hazard_count", "Hazards"),
            ("open_hazard_count", "Open"),
            ("worst_residual_band", "Worst band"),
            ("review_due_on", "Review due"),
        ],
    )


def _hazard_table(rows: list[dict[str, Any]]) -> str:
    shown = []
    for hazard in rows:
        row = dict(hazard)
        row["inherent"] = f"{hazard['likelihood']}x{hazard['severity']}={hazard['inherent_score']}"
        if hazard["residual_assessed"]:
            row["residual"] = (
                f"{hazard['residual_likelihood']}x{hazard['residual_severity']}"
                f"={hazard['residual_score']}"
            )
        else:
            row["residual"] = "unassessed"
        shown.append(row)
    return table(
        shown,
        [
            ("id", "ID"),
            ("assessment_code", "Assessment"),
            ("category", "Category"),
            ("description", "Description"),
            ("inherent", "Inherent"),
            ("inherent_band", "Band"),
            ("residual", "Residual"),
            ("residual_band", "Res. band"),
            ("owner_code", "Owner"),
            ("status", "Status"),
            ("open_action_count", "Open actions"),
        ],
    )


def _action_table(rows: list[dict[str, Any]]) -> str:
    return table(
        rows,
        [
            ("id", "ID"),
            ("assessment_code", "Assessment"),
            ("hazard_id", "Hazard"),
            ("description", "Description"),
            ("assignee_code", "Assignee"),
            ("priority", "Priority"),
            ("due_on", "Due"),
            ("effective_status", "Status"),
            ("days_overdue", "Days overdue"),
            ("completed_by", "Completed by"),
            ("verified_by", "Verified by"),
        ],
    )


def _inspection_table(rows: list[dict[str, Any]]) -> str:
    return table(
        rows,
        [
            ("id", "ID"),
            ("venue_code", "Venue"),
            ("stage_code", "Stage"),
            ("kind", "Kind"),
            ("performed_on", "Performed"),
            ("next_due_on", "Next due"),
            ("result", "Result"),
            ("inspector_name", "Inspector"),
            ("note", "Note"),
        ],
    )


def register(subparsers: Any) -> None:
    """Register the ``safety`` command group."""
    group = add_group(subparsers, "safety", "Risk assessments, hazards and inspections")
    add = add_command(group, "assessment-add", "Open a risk assessment", _assessment_add)
    add.add_argument("code")
    add.add_argument("title")
    add.add_argument("--production")
    add.add_argument("--venue")
    add.add_argument("--assessor", default="")
    add.add_argument("--review-due")
    listing = add_command(group, "assessment-list", "List risk assessments", _assessment_list)
    listing.add_argument("--status", choices=safety.ASSESSMENT_STATUSES)
    listing.add_argument("--production")
    listing.add_argument("--venue")
    show = add_command(group, "assessment-show", "Show one assessment", _assessment_show)
    show.add_argument("id", type=int)
    status = add_command(
        group, "assessment-status", "Move an assessment through its lifecycle", _assessment_status
    )
    status.add_argument("id", type=int)
    status.add_argument("status", choices=safety.ASSESSMENT_STATUSES)
    status.add_argument("--note", default="")
    status.add_argument("--on")

    hazard_add = add_command(group, "hazard-add", "Record a hazard", _hazard_add)
    hazard_add.add_argument("assessment_id", type=int)
    hazard_add.add_argument("category", choices=safety.HAZARD_CATEGORIES)
    hazard_add.add_argument("description")
    hazard_add.add_argument("likelihood", type=int)
    hazard_add.add_argument("severity", type=int)
    hazard_add.add_argument("--who-at-risk", default="")
    hazard_add.add_argument("--controls", default="")
    hazard_add.add_argument("--residual-likelihood", type=int)
    hazard_add.add_argument("--residual-severity", type=int)
    hazard_add.add_argument("--owner")
    hazard_list = add_command(group, "hazard-list", "List hazards", _hazard_list)
    hazard_list.add_argument("--assessment", type=int)
    hazard_list.add_argument("--status", choices=safety.HAZARD_STATUSES)
    hazard_list.add_argument("--category", choices=safety.HAZARD_CATEGORIES)
    hazard_list.add_argument("--band", choices=safety.BANDS)
    reassess = add_command(group, "hazard-reassess", "Record residual scores", _hazard_reassess)
    reassess.add_argument("id", type=int)
    reassess.add_argument("residual_likelihood", type=int)
    reassess.add_argument("residual_severity", type=int)
    reassess.add_argument("--controls")
    hazard_status = add_command(group, "hazard-status", "Move a hazard", _hazard_status)
    hazard_status.add_argument("id", type=int)
    hazard_status.add_argument("status", choices=safety.HAZARD_STATUSES)
    hazard_status.add_argument("--note", default="")

    action_add = add_command(group, "action-add", "Raise a corrective action", _action_add)
    action_add.add_argument("hazard_id", type=int)
    action_add.add_argument("description")
    action_add.add_argument("due_on")
    action_add.add_argument("--assignee")
    action_add.add_argument("--priority", choices=safety.ACTION_PRIORITIES, default="medium")
    action_list = add_command(group, "action-list", "List corrective actions", _action_list)
    action_list.add_argument("--hazard", type=int)
    action_list.add_argument("--status", choices=safety.ACTION_STATUSES)
    action_list.add_argument("--assignee")
    action_list.add_argument("--as-of")
    action_list.add_argument("--overdue", action="store_true")
    for name, help_text, handler in (
        ("action-start", "Start a corrective action", _action_start),
        ("action-verify", "Verify a completed action (not your own)", _action_verify),
    ):
        command = add_command(group, name, help_text, handler)
        command.add_argument("id", type=int)
        if name == "action-verify":
            command.add_argument("--on")
    complete = add_command(
        group, "action-complete", "Complete a corrective action", _action_complete
    )
    complete.add_argument("id", type=int)
    complete.add_argument("--note", required=True)
    complete.add_argument("--on")
    cancel = add_command(group, "action-cancel", "Cancel a corrective action", _action_cancel)
    cancel.add_argument("id", type=int)
    cancel.add_argument("--note", default="")

    inspection_add = add_command(group, "inspection-add", "Record an inspection", _inspection_add)
    inspection_add.add_argument("venue")
    inspection_add.add_argument("kind", choices=safety.INSPECTION_KINDS)
    inspection_add.add_argument("performed_on")
    inspection_add.add_argument("next_due_on")
    inspection_add.add_argument("result", choices=safety.INSPECTION_RESULTS)
    inspection_add.add_argument("--stage")
    inspection_add.add_argument("--inspector", default="")
    inspection_add.add_argument("--note", default="")
    inspection_list = add_command(group, "inspection-list", "List inspections", _inspection_list)
    inspection_list.add_argument("--venue")
    inspection_list.add_argument("--kind", choices=safety.INSPECTION_KINDS)
    inspection_list.add_argument("--result", choices=safety.INSPECTION_RESULTS)

    report = add_command(group, "report", "Compliance report as of a date", _report)
    report.add_argument("as_of")
    report.add_argument("--due-within-days", type=int, default=30)


def _assessment_add(ctx: Context, args: argparse.Namespace) -> Result:
    assessment = safety.add_assessment(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        title=args.title,
        production_code=args.production,
        venue_code=args.venue,
        assessor_name=args.assessor,
        review_due_on=args.review_due,
    )
    return Result(assessment, _assessment_text(assessment))


def _assessment_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = safety.list_assessments(
        ctx.conn, status=args.status, production_code=args.production, venue_code=args.venue
    )
    return Result(rows, _assessment_table(rows))


def _assessment_show(ctx: Context, args: argparse.Namespace) -> Result:
    assessment = safety.get_assessment(ctx.conn, args.id)
    hazards = safety.list_hazards(ctx.conn, assessment_id=args.id)
    text = _assessment_text(assessment)
    if hazards:
        text += "\n\n" + _hazard_table(hazards)
    return Result({**assessment, "hazards": hazards}, text)


def _assessment_status(ctx: Context, args: argparse.Namespace) -> Result:
    assessment = safety.set_assessment_status(
        ctx.conn, ctx.require_actor(), args.id, args.status, note=args.note, on=args.on
    )
    return Result(assessment, _assessment_text(assessment))


def _hazard_add(ctx: Context, args: argparse.Namespace) -> Result:
    hazard = safety.add_hazard(
        ctx.conn,
        ctx.require_actor(),
        assessment_id=args.assessment_id,
        category=args.category,
        description=args.description,
        likelihood=args.likelihood,
        severity=args.severity,
        who_at_risk=args.who_at_risk,
        controls=args.controls,
        residual_likelihood=args.residual_likelihood,
        residual_severity=args.residual_severity,
        owner_code=args.owner,
    )
    return Result(hazard, _hazard_table([hazard]))


def _hazard_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = safety.list_hazards(
        ctx.conn,
        assessment_id=args.assessment,
        status=args.status,
        category=args.category,
        band=args.band,
    )
    return Result(rows, _hazard_table(rows))


def _hazard_reassess(ctx: Context, args: argparse.Namespace) -> Result:
    hazard = safety.reassess_hazard(
        ctx.conn,
        ctx.require_actor(),
        args.id,
        residual_likelihood=args.residual_likelihood,
        residual_severity=args.residual_severity,
        controls=args.controls,
    )
    return Result(hazard, _hazard_table([hazard]))


def _hazard_status(ctx: Context, args: argparse.Namespace) -> Result:
    hazard = safety.set_hazard_status(
        ctx.conn, ctx.require_actor(), args.id, args.status, note=args.note
    )
    return Result(hazard, _hazard_table([hazard]))


def _action_add(ctx: Context, args: argparse.Namespace) -> Result:
    action = safety.add_action(
        ctx.conn,
        ctx.require_actor(),
        hazard_id=args.hazard_id,
        description=args.description,
        due_on=args.due_on,
        assignee_code=args.assignee,
        priority=args.priority,
    )
    return Result(action, _action_table([action]))


def _action_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = safety.list_actions(
        ctx.conn,
        hazard_id=args.hazard,
        status=args.status,
        assignee_code=args.assignee,
        as_of=args.as_of,
        overdue_only=args.overdue,
    )
    return Result(rows, _action_table(rows))


def _action_start(ctx: Context, args: argparse.Namespace) -> Result:
    action = safety.start_action(ctx.conn, ctx.require_actor(), args.id)
    return Result(action, _action_table([action]))


def _action_complete(ctx: Context, args: argparse.Namespace) -> Result:
    action = safety.complete_action(
        ctx.conn, ctx.require_actor(), args.id, note=args.note, on=args.on
    )
    return Result(action, _action_table([action]))


def _action_verify(ctx: Context, args: argparse.Namespace) -> Result:
    action = safety.verify_action(ctx.conn, ctx.require_actor(), args.id, on=args.on)
    return Result(action, _action_table([action]))


def _action_cancel(ctx: Context, args: argparse.Namespace) -> Result:
    action = safety.cancel_action(ctx.conn, ctx.require_actor(), args.id, note=args.note)
    return Result(action, _action_table([action]))


def _inspection_add(ctx: Context, args: argparse.Namespace) -> Result:
    inspection = safety.add_inspection(
        ctx.conn,
        ctx.require_actor(),
        venue_code=args.venue,
        kind=args.kind,
        performed_on=args.performed_on,
        next_due_on=args.next_due_on,
        result=args.result,
        stage_code=args.stage,
        inspector_name=args.inspector,
        note=args.note,
    )
    return Result(inspection, _inspection_table([inspection]))


def _inspection_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = safety.list_inspections(
        ctx.conn, venue_code=args.venue, kind=args.kind, result=args.result
    )
    return Result(rows, _inspection_table(rows))


def _report(ctx: Context, args: argparse.Namespace) -> Result:
    report = safety.compliance_report(
        ctx.conn, as_of=args.as_of, due_within_days=args.due_within_days
    )
    lines = [
        f"Safety compliance as of {report['as_of']}:",
        "Assessments: "
        + ", ".join(
            f"{status} {count}" for status, count in report["assessments_by_status"].items()
        ),
        "Open hazards by residual band: "
        + ", ".join(f"{band} {count}" for band, count in report["open_hazards_by_band"].items()),
        f"Overdue corrective actions: {len(report['overdue_actions'])}",
    ]
    if report["overdue_actions"]:
        lines.append(_action_table(report["overdue_actions"]))
    lines.append(f"Inspections overdue: {len(report['inspections_overdue'])}")
    if report["inspections_overdue"]:
        lines.append(_inspection_table(report["inspections_overdue"]))
    lines.append(
        f"Inspections due within {report['due_within_days']} day(s):"
        f" {len(report['inspections_due_soon'])}"
    )
    if report["inspections_due_soon"]:
        lines.append(_inspection_table(report["inspections_due_soon"]))
    lines.append(
        f"Approved assessments past review date:" f" {len(report['assessments_review_overdue'])}"
    )
    if report["assessments_review_overdue"]:
        lines.append(_assessment_table(report["assessments_review_overdue"]))
    lines.append(
        "Venues without a current passing inspection: "
        + (
            ", ".join(str(venue["venue_code"]) for venue in report["venues_without_current_pass"])
            or "none"
        )
    )
    return Result(report, "\n".join(lines))
