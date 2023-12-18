"""CLI commands for the production archive and heritage holdings."""

from __future__ import annotations

import argparse
from typing import Any

from cuelight import archive
from cuelight.cli_common import Context, Result, add_command, add_group
from cuelight.render import key_values, table
from cuelight.validation import format_cents, parse_cents


def _location_table(rows: list[dict[str, Any]]) -> str:
    return table(
        rows,
        [
            ("code", "Code"),
            ("name", "Name"),
            ("kind", "Kind"),
            ("venue_code", "Venue"),
            ("occupancy", "Held"),
            ("capacity_items", "Capacity"),
            ("free_spaces", "Free"),
            ("climate_controlled", "Climate"),
            ("status", "Status"),
        ],
    )


def _item_text(item: dict[str, Any]) -> str:
    shown = dict(item)
    shown["appraisal"] = format_cents(int(item["appraisal_cents"]))
    shown["insurance"] = format_cents(int(item["insurance_cents"]))
    return key_values(
        shown,
        [
            ("accession_number", "Accession"),
            ("title", "Title"),
            ("kind", "Kind"),
            ("status", "Status"),
            ("condition_grade", "Condition"),
            ("access_level", "Access"),
            ("location_code", "Location"),
            ("production_code", "Production"),
            ("season_code", "Season"),
            ("venue_code", "Venue"),
            ("source_kind", "Source"),
            ("donor_name", "Donor"),
            ("provenance", "Provenance"),
            ("acquired_on", "Acquired"),
            ("appraisal", "Appraisal"),
            ("insurance", "Insured for"),
            ("appraiser", "Appraiser"),
            ("digitised", "Digitised"),
            ("description", "Description"),
        ],
    )


def _item_table(rows: list[dict[str, Any]]) -> str:
    shown = [{**row, "insurance": format_cents(int(row["insurance_cents"]))} for row in rows]
    return table(
        shown,
        [
            ("accession_number", "Accession"),
            ("title", "Title"),
            ("kind", "Kind"),
            ("status", "Status"),
            ("condition_grade", "Condition"),
            ("location_code", "Location"),
            ("production_code", "Production"),
            ("insurance", "Insured for"),
            ("digitised", "Digitised"),
        ],
    )


def _treatment_table(rows: list[dict[str, Any]]) -> str:
    shown = [
        {
            **row,
            "estimated": format_cents(int(row["estimated_cost_cents"])),
            "actual": (
                format_cents(int(row["actual_cost_cents"]))
                if row["actual_cost_cents"] is not None
                else None
            ),
        }
        for row in rows
    ]
    return table(
        shown,
        [
            ("id", "ID"),
            ("accession_number", "Accession"),
            ("kind", "Kind"),
            ("status", "Status"),
            ("conservator", "Conservator"),
            ("estimated", "Estimated"),
            ("actual", "Actual"),
            ("condition_before", "Before"),
            ("condition_after", "After"),
            ("proposed_on", "Proposed"),
        ],
    )


def _loan_text(loan: dict[str, Any]) -> str:
    shown = dict(loan)
    shown["insurance"] = format_cents(int(loan["insurance_cents"]))
    shown["fee"] = format_cents(int(loan["fee_cents"]))
    return key_values(
        shown,
        [
            ("id", "Loan"),
            ("accession_number", "Accession"),
            ("borrower", "Borrower"),
            ("purpose", "Purpose"),
            ("status", "Status"),
            ("requested_on", "Requested"),
            ("planned_out_on", "Planned out"),
            ("due_on", "Due back"),
            ("out_on", "Went out"),
            ("returned_on", "Returned"),
            ("condition_out", "Condition out"),
            ("condition_in", "Condition in"),
            ("insurance", "Insurance cover"),
            ("insurance_reference", "Insurance ref"),
            ("fee", "Fee"),
            ("damage_notes", "Damage notes"),
        ],
    )


def _loan_table(rows: list[dict[str, Any]]) -> str:
    return table(
        rows,
        [
            ("id", "ID"),
            ("accession_number", "Accession"),
            ("borrower", "Borrower"),
            ("purpose", "Purpose"),
            ("status", "Status"),
            ("planned_out_on", "Out"),
            ("due_on", "Due"),
            ("returned_on", "Returned"),
            ("days_overdue", "Days overdue"),
        ],
    )


def _job_table(rows: list[dict[str, Any]]) -> str:
    return table(
        rows,
        [
            ("id", "ID"),
            ("accession_number", "Accession"),
            ("format", "Format"),
            ("status", "Status"),
            ("priority", "Priority"),
            ("operator", "Operator"),
            ("queued_on", "Queued"),
            ("completed_on", "Completed"),
            ("file_bytes", "Bytes"),
            ("pages", "Pages"),
        ],
    )


def _access_table(rows: list[dict[str, Any]]) -> str:
    return table(
        rows,
        [
            ("id", "ID"),
            ("accession_number", "Accession"),
            ("researcher_name", "Researcher"),
            ("institution", "Institution"),
            ("visit_on", "Visit"),
            ("status", "Status"),
            ("supervised", "Supervised"),
        ],
    )


def _deaccession_table(rows: list[dict[str, Any]]) -> str:
    shown = [{**row, "proceeds": format_cents(int(row["proceeds_cents"]))} for row in rows]
    return table(
        shown,
        [
            ("id", "ID"),
            ("accession_number", "Accession"),
            ("reason_kind", "Reason"),
            ("status", "Status"),
            ("proposed_by", "Proposed by"),
            ("approved_by", "Approved by"),
            ("method", "Method"),
            ("recipient", "Recipient"),
            ("proceeds", "Proceeds"),
        ],
    )


def _location_add(ctx: Context, args: argparse.Namespace) -> Result:
    location = archive.add_location(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        name=args.name,
        kind=args.kind,
        capacity_items=args.capacity,
        venue_code=args.venue,
        climate_controlled=args.climate,
        notes=args.notes,
    )
    return Result(location, _location_table([location]))


def _location_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = archive.list_locations(ctx.conn, kind=args.kind, status=args.status)
    return Result(rows, _location_table(rows))


def _location_status(ctx: Context, args: argparse.Namespace) -> Result:
    location = archive.set_location_status(ctx.conn, ctx.require_actor(), args.code, args.status)
    return Result(location, f"Location {location['code']} is now {location['status']}.")


def _item_add(ctx: Context, args: argparse.Namespace) -> Result:
    item = archive.add_item(
        ctx.conn,
        ctx.require_actor(),
        title=args.title,
        kind=args.kind,
        location_code=args.location,
        acquired_on=args.acquired_on,
        source_kind=args.source,
        provenance=args.provenance,
        donor_name=args.donor,
        condition_grade=args.condition,
        access_level=args.access,
        production_code=args.production,
        season_code=args.season,
        venue_code=args.venue,
        appraisal_cents=parse_cents(args.appraisal, "appraisal"),
        insurance_cents=(
            parse_cents(args.insurance, "insurance") if args.insurance is not None else None
        ),
        appraiser=args.appraiser,
        description=args.description,
    )
    return Result(item, _item_text(item))


def _item_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = archive.list_items(
        ctx.conn,
        kind=args.kind,
        status=args.status,
        condition_grade=args.condition,
        access_level=args.access,
        production_code=args.production,
        location_code=args.location,
        digitised=True if args.digitised else None,
    )
    return Result(rows, _item_table(rows))


def _item_show(ctx: Context, args: argparse.Namespace) -> Result:
    item = archive.get_item(ctx.conn, args.accession)
    return Result(item, _item_text(item))


def _item_move(ctx: Context, args: argparse.Namespace) -> Result:
    item = archive.move_item(
        ctx.conn, ctx.require_actor(), args.accession, location_code=args.location
    )
    return Result(item, _item_text(item))


def _item_condition(ctx: Context, args: argparse.Namespace) -> Result:
    check = archive.record_condition_check(
        ctx.conn,
        ctx.require_actor(),
        args.accession,
        checked_on=args.checked_on,
        condition_grade=args.condition,
        checker=args.checker,
        notes=args.notes,
    )
    return Result(
        check,
        f"{check['accession_number']} checked {check['checked_on']}:"
        f" {check['condition_grade']} (by {check['checker']}).",
    )


def _item_appraise(ctx: Context, args: argparse.Namespace) -> Result:
    appraisal = archive.appraise_item(
        ctx.conn,
        ctx.require_actor(),
        args.accession,
        appraised_on=args.appraised_on,
        appraiser=args.appraiser,
        value_cents=parse_cents(args.value, "value"),
        insurance_cents=(
            parse_cents(args.insurance, "insurance") if args.insurance is not None else None
        ),
        method=args.method,
        notes=args.notes,
    )
    return Result(
        appraisal,
        f"{appraisal['accession_number']} appraised at"
        f" {format_cents(int(appraisal['value_cents']))}, insured for"
        f" {format_cents(int(appraisal['insurance_cents']))}"
        f" by {appraisal['appraiser']}.",
    )


def _appraisal_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = archive.list_appraisals(ctx.conn, args.accession)
    shown = [
        {
            **row,
            "value": format_cents(int(row["value_cents"])),
            "insurance": format_cents(int(row["insurance_cents"])),
        }
        for row in rows
    ]
    return Result(
        rows,
        table(
            shown,
            [
                ("appraised_on", "Date"),
                ("appraiser", "Appraiser"),
                ("value", "Value"),
                ("insurance", "Insured for"),
                ("method", "Method"),
            ],
        ),
    )


def _treatment_propose(ctx: Context, args: argparse.Namespace) -> Result:
    treatment = archive.propose_treatment(
        ctx.conn,
        ctx.require_actor(),
        args.accession,
        kind=args.kind,
        proposed_on=args.proposed_on,
        estimated_cost_cents=parse_cents(args.estimate, "estimate"),
        conservator=args.conservator,
        notes=args.notes,
    )
    return Result(treatment, _treatment_table([treatment]))


def _treatment_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = archive.list_treatments(
        ctx.conn, accession_number=args.accession, status=args.status, kind=args.kind
    )
    return Result(rows, _treatment_table(rows))


def _treatment_approve(ctx: Context, args: argparse.Namespace) -> Result:
    treatment = archive.approve_treatment(ctx.conn, ctx.require_actor(), args.id)
    return Result(treatment, _treatment_table([treatment]))


def _treatment_start(ctx: Context, args: argparse.Namespace) -> Result:
    treatment = archive.start_treatment(
        ctx.conn,
        ctx.require_actor(),
        args.id,
        started_on=args.started_on,
        conservator=args.conservator,
    )
    return Result(treatment, _treatment_table([treatment]))


def _treatment_complete(ctx: Context, args: argparse.Namespace) -> Result:
    treatment = archive.complete_treatment(
        ctx.conn,
        ctx.require_actor(),
        args.id,
        completed_on=args.completed_on,
        actual_cost_cents=parse_cents(args.cost, "cost"),
        condition_after=args.condition_after,
        notes=args.notes,
    )
    return Result(treatment, _treatment_table([treatment]))


def _treatment_cancel(ctx: Context, args: argparse.Namespace) -> Result:
    treatment = archive.cancel_treatment(
        ctx.conn, ctx.require_actor(), args.id, cancelled_on=args.cancelled_on
    )
    return Result(treatment, _treatment_table([treatment]))


def _loan_request(ctx: Context, args: argparse.Namespace) -> Result:
    loan = archive.request_loan(
        ctx.conn,
        ctx.require_actor(),
        args.accession,
        borrower=args.borrower,
        purpose=args.purpose,
        requested_on=args.requested_on,
        planned_out_on=args.planned_out_on,
        due_on=args.due_on,
        contact_name=args.contact,
        contact_email=args.email,
        fee_cents=parse_cents(args.fee, "fee"),
    )
    return Result(loan, _loan_text(loan))


def _loan_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = archive.list_loans(
        ctx.conn, accession_number=args.accession, status=args.status, borrower=args.borrower
    )
    return Result(rows, _loan_table(rows))


def _loan_show(ctx: Context, args: argparse.Namespace) -> Result:
    loan = archive.get_loan(ctx.conn, args.id)
    return Result(loan, _loan_text(loan))


def _loan_approve(ctx: Context, args: argparse.Namespace) -> Result:
    loan = archive.approve_loan(
        ctx.conn,
        ctx.require_actor(),
        args.id,
        insurance_cents=parse_cents(args.insurance, "insurance"),
        insurance_reference=args.insurance_ref,
        note=args.note,
    )
    return Result(loan, _loan_text(loan))


def _loan_reject(ctx: Context, args: argparse.Namespace) -> Result:
    loan = archive.reject_loan(ctx.conn, ctx.require_actor(), args.id, note=args.note)
    return Result(loan, _loan_text(loan))


def _loan_cancel(ctx: Context, args: argparse.Namespace) -> Result:
    loan = archive.cancel_loan(ctx.conn, ctx.require_actor(), args.id)
    return Result(loan, _loan_text(loan))


def _loan_checkout(ctx: Context, args: argparse.Namespace) -> Result:
    loan = archive.checkout_loan(
        ctx.conn,
        ctx.require_actor(),
        args.id,
        out_on=args.out_on,
        condition_out=args.condition_out,
    )
    return Result(loan, _loan_text(loan))


def _loan_return(ctx: Context, args: argparse.Namespace) -> Result:
    loan = archive.return_loan(
        ctx.conn,
        ctx.require_actor(),
        args.id,
        returned_on=args.returned_on,
        condition_in=args.condition_in,
        damage_notes=args.damage_notes,
    )
    return Result(loan, _loan_text(loan))


def _digitisation_queue(ctx: Context, args: argparse.Namespace) -> Result:
    job = archive.queue_digitisation(
        ctx.conn,
        ctx.require_actor(),
        args.accession,
        format=args.format,
        queued_on=args.queued_on,
        priority=args.priority,
        operator=args.operator,
        notes=args.notes,
    )
    return Result(job, _job_table([job]))


def _digitisation_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = archive.list_digitisation(ctx.conn, accession_number=args.accession, status=args.status)
    return Result(rows, _job_table(rows))


def _digitisation_start(ctx: Context, args: argparse.Namespace) -> Result:
    job = archive.start_digitisation(
        ctx.conn,
        ctx.require_actor(),
        args.id,
        started_on=args.started_on,
        operator=args.operator,
    )
    return Result(job, _job_table([job]))


def _digitisation_complete(ctx: Context, args: argparse.Namespace) -> Result:
    job = archive.complete_digitisation(
        ctx.conn,
        ctx.require_actor(),
        args.id,
        completed_on=args.completed_on,
        file_uri=args.file_uri,
        checksum_sha256=args.checksum,
        file_bytes=args.bytes,
        pages=args.pages,
    )
    return Result(job, _job_table([job]))


def _digitisation_fail(ctx: Context, args: argparse.Namespace) -> Result:
    job = archive.fail_digitisation(ctx.conn, ctx.require_actor(), args.id, reason=args.reason)
    return Result(job, _job_table([job]))


def _digitisation_cancel(ctx: Context, args: argparse.Namespace) -> Result:
    job = archive.cancel_digitisation(ctx.conn, ctx.require_actor(), args.id)
    return Result(job, _job_table([job]))


def _access_request(ctx: Context, args: argparse.Namespace) -> Result:
    request = archive.request_access(
        ctx.conn,
        ctx.require_actor(),
        args.accession,
        researcher_name=args.researcher,
        researcher_email=args.email,
        purpose=args.purpose,
        requested_on=args.requested_on,
        visit_on=args.visit_on,
        institution=args.institution,
        supervised=args.supervised,
    )
    return Result(request, _access_table([request]))


def _access_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = archive.list_access_requests(
        ctx.conn, accession_number=args.accession, status=args.status, visit_on=args.visit_on
    )
    return Result(rows, _access_table(rows))


def _access_approve(ctx: Context, args: argparse.Namespace) -> Result:
    request = archive.decide_access(
        ctx.conn,
        ctx.require_actor(),
        args.id,
        approved=True,
        note=args.note,
        supervised=True if args.supervised else None,
    )
    return Result(request, _access_table([request]))


def _access_deny(ctx: Context, args: argparse.Namespace) -> Result:
    request = archive.decide_access(
        ctx.conn, ctx.require_actor(), args.id, approved=False, note=args.note
    )
    return Result(request, _access_table([request]))


def _access_complete(ctx: Context, args: argparse.Namespace) -> Result:
    request = archive.complete_access(
        ctx.conn,
        ctx.require_actor(),
        args.id,
        completed_on=args.completed_on,
        attended=not args.no_show,
    )
    return Result(request, _access_table([request]))


def _access_cancel(ctx: Context, args: argparse.Namespace) -> Result:
    request = archive.cancel_access(ctx.conn, ctx.require_actor(), args.id)
    return Result(request, _access_table([request]))


def _deaccession_propose(ctx: Context, args: argparse.Namespace) -> Result:
    deaccession = archive.propose_deaccession(
        ctx.conn,
        ctx.require_actor(),
        args.accession,
        reason_kind=args.reason_kind,
        reason=args.reason,
        proposed_on=args.proposed_on,
    )
    return Result(deaccession, _deaccession_table([deaccession]))


def _deaccession_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = archive.list_deaccessions(ctx.conn, status=args.status)
    return Result(rows, _deaccession_table(rows))


def _deaccession_approve(ctx: Context, args: argparse.Namespace) -> Result:
    deaccession = archive.decide_deaccession(
        ctx.conn,
        ctx.require_actor(),
        args.id,
        approved=True,
        decided_on=args.decided_on,
        note=args.note,
    )
    return Result(deaccession, _deaccession_table([deaccession]))


def _deaccession_reject(ctx: Context, args: argparse.Namespace) -> Result:
    deaccession = archive.decide_deaccession(
        ctx.conn,
        ctx.require_actor(),
        args.id,
        approved=False,
        decided_on=args.decided_on,
        note=args.note,
    )
    return Result(deaccession, _deaccession_table([deaccession]))


def _deaccession_complete(ctx: Context, args: argparse.Namespace) -> Result:
    deaccession = archive.complete_deaccession(
        ctx.conn,
        ctx.require_actor(),
        args.id,
        completed_on=args.completed_on,
        method=args.method,
        recipient=args.recipient,
        proceeds_cents=parse_cents(args.proceeds, "proceeds"),
    )
    return Result(deaccession, _deaccession_table([deaccession]))


def _holdings(ctx: Context, args: argparse.Namespace) -> Result:
    report = archive.holdings_report(ctx.conn)
    lines = [
        f"Holdings: {report['items']} item(s) ({report['held']} held,"
        f" {report['on_loan']} on loan,"
        f" {report['in_conservation']} in conservation,"
        f" {report['deaccessioned']} deaccessioned), appraised"
        f" {format_cents(int(report['appraisal_cents']))}, insured for"
        f" {format_cents(int(report['insurance_cents']))}."
    ]
    if report["by_kind"]:
        shown = [
            {**row, "insurance": format_cents(int(row["insurance_cents"]))}
            for row in report["by_kind"]
        ]
        lines.append(
            table(
                shown,
                [("kind", "Kind"), ("items", "Items"), ("insurance", "Insured for")],
            )
        )
    if report["by_production"]:
        lines.append(
            table(
                report["by_production"],
                [
                    ("production_code", "Production"),
                    ("title", "Title"),
                    ("items", "Items"),
                ],
            )
        )
    return Result(report, "\n".join(lines))


def _insurance(ctx: Context, args: argparse.Namespace) -> Result:
    report = archive.insurance_report(ctx.conn)
    lines = [
        f"Appraised {format_cents(int(report['appraisal_cents']))}, insured for"
        f" {format_cents(int(report['insurance_cents']))} across"
        f" {report['items']} item(s); {report['uninsured']} uninsured,"
        f" {report['underinsured']} underinsured."
    ]
    if report["exposed"]:
        lines.append("Valuable and underinsured:")
        lines.append(_item_table(report["exposed"]))
    return Result(report, "\n".join(lines))


def _overdue(ctx: Context, args: argparse.Namespace) -> Result:
    rows = archive.overdue_loans_report(ctx.conn, on=args.on)
    return Result(rows, _loan_table(rows))


def _backlog(ctx: Context, args: argparse.Namespace) -> Result:
    report = archive.conservation_backlog_report(ctx.conn, on=args.on)
    lines = [
        f"Conservation backlog on {report['on']}: {report['open']} open"
        f" treatment(s), estimated"
        f" {format_cents(int(report['estimated_cost_cents']))};"
        f" {report['held_poor_or_fragile']} held item(s) poor or fragile."
    ]
    if report["treatments"]:
        lines.append(_treatment_table(report["treatments"]))
    return Result(report, "\n".join(lines))


def _coverage(ctx: Context, args: argparse.Namespace) -> Result:
    report = archive.digitisation_coverage_report(ctx.conn)
    lines = [
        f"Digitised {report['digitised']}/{report['items']} item(s)"
        f" ({report['coverage_pct']}%), {report['live_jobs']} live job(s)."
    ]
    if report["by_kind"]:
        lines.append(
            table(
                report["by_kind"],
                [
                    ("kind", "Kind"),
                    ("items", "Items"),
                    ("digitised", "Digitised"),
                    ("coverage_pct", "Coverage %"),
                ],
            )
        )
    return Result(report, "\n".join(lines))


def register(subparsers: Any) -> None:
    """Register the ``archive`` command group."""
    group = add_group(subparsers, "archive", "Production archive and heritage")

    add = add_command(group, "location-add", "Register a storage location", _location_add)
    add.add_argument("code")
    add.add_argument("name")
    add.add_argument("capacity", type=int)
    add.add_argument("--kind", choices=archive.LOCATION_KINDS, default="store")
    add.add_argument("--venue")
    add.add_argument("--climate", action="store_true")
    add.add_argument("--notes", default="")

    listing = add_command(group, "location-list", "List storage locations", _location_list)
    listing.add_argument("--kind", choices=archive.LOCATION_KINDS)
    listing.add_argument("--status", choices=archive.LOCATION_STATUSES)

    status = add_command(group, "location-status", "Close/reopen a location", _location_status)
    status.add_argument("code")
    status.add_argument("status", choices=archive.LOCATION_STATUSES)

    item_add = add_command(group, "item-add", "Accession an archive item", _item_add)
    item_add.add_argument("title")
    item_add.add_argument("kind", choices=archive.ITEM_KINDS)
    item_add.add_argument("location")
    item_add.add_argument("acquired_on")
    item_add.add_argument("--source", choices=archive.SOURCE_KINDS, default="company_creation")
    item_add.add_argument("--provenance", default="")
    item_add.add_argument("--donor", default="")
    item_add.add_argument("--condition", choices=archive.CONDITION_GRADES, default="good")
    item_add.add_argument("--access", choices=archive.ACCESS_LEVELS, default="open")
    item_add.add_argument("--production")
    item_add.add_argument("--season")
    item_add.add_argument("--venue")
    item_add.add_argument("--appraisal", default="0")
    item_add.add_argument("--insurance")
    item_add.add_argument("--appraiser", default="")
    item_add.add_argument("--description", default="")

    item_list = add_command(group, "item-list", "List archive items", _item_list)
    item_list.add_argument("--kind", choices=archive.ITEM_KINDS)
    item_list.add_argument("--status", choices=archive.ITEM_STATUSES)
    item_list.add_argument("--condition", choices=archive.CONDITION_GRADES)
    item_list.add_argument("--access", choices=archive.ACCESS_LEVELS)
    item_list.add_argument("--production")
    item_list.add_argument("--location")
    item_list.add_argument("--digitised", action="store_true")

    for name, help_text, handler in (
        ("item-show", "Show one item", _item_show),
        ("appraisal-list", "Appraisal history for an item", _appraisal_list),
    ):
        command = add_command(group, name, help_text, handler)
        command.add_argument("accession")

    move = add_command(group, "item-move", "Move an item to another location", _item_move)
    move.add_argument("accession")
    move.add_argument("location")

    condition = add_command(group, "item-condition", "Record a condition check", _item_condition)
    condition.add_argument("accession")
    condition.add_argument("checked_on")
    condition.add_argument("condition", choices=archive.CONDITION_GRADES)
    condition.add_argument("checker")
    condition.add_argument("--notes", default="")

    appraise = add_command(group, "item-appraise", "Record a fresh appraisal", _item_appraise)
    appraise.add_argument("accession")
    appraise.add_argument("appraised_on")
    appraise.add_argument("appraiser")
    appraise.add_argument("value")
    appraise.add_argument("--insurance")
    appraise.add_argument("--method", default="")
    appraise.add_argument("--notes", default="")

    propose = add_command(group, "treatment-propose", "Propose conservation", _treatment_propose)
    propose.add_argument("accession")
    propose.add_argument("kind", choices=archive.TREATMENT_KINDS)
    propose.add_argument("proposed_on")
    propose.add_argument("--estimate", default="0")
    propose.add_argument("--conservator", default="")
    propose.add_argument("--notes", default="")

    treatments = add_command(group, "treatment-list", "List treatments", _treatment_list)
    treatments.add_argument("--accession")
    treatments.add_argument("--status", choices=archive.TREATMENT_STATUSES)
    treatments.add_argument("--kind", choices=archive.TREATMENT_KINDS)

    approve = add_command(group, "treatment-approve", "Approve a treatment", _treatment_approve)
    approve.add_argument("id", type=int)

    start = add_command(group, "treatment-start", "Start a treatment", _treatment_start)
    start.add_argument("id", type=int)
    start.add_argument("started_on")
    start.add_argument("--conservator", default="")

    complete = add_command(group, "treatment-complete", "Complete a treatment", _treatment_complete)
    complete.add_argument("id", type=int)
    complete.add_argument("completed_on")
    complete.add_argument("cost")
    complete.add_argument("condition_after", choices=archive.CONDITION_GRADES)
    complete.add_argument("--notes", default="")

    cancel = add_command(group, "treatment-cancel", "Cancel a treatment", _treatment_cancel)
    cancel.add_argument("id", type=int)
    cancel.add_argument("cancelled_on")

    loan = add_command(group, "loan-request", "Request a loan out", _loan_request)
    loan.add_argument("accession")
    loan.add_argument("borrower")
    loan.add_argument("purpose", choices=archive.LOAN_PURPOSES)
    loan.add_argument("requested_on")
    loan.add_argument("planned_out_on")
    loan.add_argument("due_on")
    loan.add_argument("--contact", default="")
    loan.add_argument("--email", default="")
    loan.add_argument("--fee", default="0")

    loans = add_command(group, "loan-list", "List loans", _loan_list)
    loans.add_argument("--accession")
    loans.add_argument("--status", choices=archive.LOAN_STATUSES)
    loans.add_argument("--borrower")

    show = add_command(group, "loan-show", "Show one loan", _loan_show)
    show.add_argument("id", type=int)

    loan_approve = add_command(group, "loan-approve", "Approve a loan", _loan_approve)
    loan_approve.add_argument("id", type=int)
    loan_approve.add_argument("--insurance", default="0")
    loan_approve.add_argument("--insurance-ref", default="")
    loan_approve.add_argument("--note", default="")

    loan_reject = add_command(group, "loan-reject", "Reject a loan", _loan_reject)
    loan_reject.add_argument("id", type=int)
    loan_reject.add_argument("--note", required=True)

    for name, help_text, handler in (
        ("loan-cancel", "Cancel a loan", _loan_cancel),
        ("digitisation-cancel", "Cancel a digitisation job", _digitisation_cancel),
        ("access-cancel", "Cancel an access request", _access_cancel),
    ):
        command = add_command(group, name, help_text, handler)
        command.add_argument("id", type=int)

    checkout = add_command(group, "loan-checkout", "Send a loan out", _loan_checkout)
    checkout.add_argument("id", type=int)
    checkout.add_argument("out_on")
    checkout.add_argument("--condition-out", choices=archive.CONDITION_GRADES)

    loan_return = add_command(group, "loan-return", "Take a loan back", _loan_return)
    loan_return.add_argument("id", type=int)
    loan_return.add_argument("returned_on")
    loan_return.add_argument("condition_in", choices=archive.CONDITION_GRADES)
    loan_return.add_argument("--damage-notes", default="")

    queue = add_command(group, "digitisation-queue", "Queue digitisation", _digitisation_queue)
    queue.add_argument("accession")
    queue.add_argument("format", choices=archive.DIGITISATION_FORMATS)
    queue.add_argument("queued_on")
    queue.add_argument("--priority", type=int, default=3)
    queue.add_argument("--operator", default="")
    queue.add_argument("--notes", default="")

    jobs = add_command(group, "digitisation-list", "List digitisation jobs", _digitisation_list)
    jobs.add_argument("--accession")
    jobs.add_argument("--status", choices=archive.DIGITISATION_STATUSES)

    job_start = add_command(group, "digitisation-start", "Start a job", _digitisation_start)
    job_start.add_argument("id", type=int)
    job_start.add_argument("started_on")
    job_start.add_argument("--operator", default="")

    job_complete = add_command(
        group, "digitisation-complete", "Complete a job", _digitisation_complete
    )
    job_complete.add_argument("id", type=int)
    job_complete.add_argument("completed_on")
    job_complete.add_argument("file_uri")
    job_complete.add_argument("checksum")
    job_complete.add_argument("bytes", type=int)
    job_complete.add_argument("--pages", type=int)

    job_fail = add_command(group, "digitisation-fail", "Fail a job", _digitisation_fail)
    job_fail.add_argument("id", type=int)
    job_fail.add_argument("--reason", required=True)

    access = add_command(group, "access-request", "Request a researcher visit", _access_request)
    access.add_argument("accession")
    access.add_argument("researcher")
    access.add_argument("email")
    access.add_argument("purpose")
    access.add_argument("requested_on")
    access.add_argument("visit_on")
    access.add_argument("--institution", default="")
    access.add_argument("--supervised", action="store_true")

    access_list = add_command(group, "access-list", "List access requests", _access_list)
    access_list.add_argument("--accession")
    access_list.add_argument("--status", choices=archive.ACCESS_STATUSES)
    access_list.add_argument("--visit-on")

    access_approve = add_command(
        group, "access-approve", "Approve a researcher visit", _access_approve
    )
    access_approve.add_argument("id", type=int)
    access_approve.add_argument("--supervised", action="store_true")
    access_approve.add_argument("--note", default="")

    access_deny = add_command(group, "access-deny", "Deny a researcher visit", _access_deny)
    access_deny.add_argument("id", type=int)
    access_deny.add_argument("--note", default="")

    access_complete = add_command(
        group, "access-complete", "Close a researcher visit", _access_complete
    )
    access_complete.add_argument("id", type=int)
    access_complete.add_argument("completed_on")
    access_complete.add_argument("--no-show", action="store_true")

    deaccession = add_command(
        group, "deaccession-propose", "Propose deaccession", _deaccession_propose
    )
    deaccession.add_argument("accession")
    deaccession.add_argument("reason_kind", choices=archive.DEACCESSION_REASONS)
    deaccession.add_argument("reason")
    deaccession.add_argument("proposed_on")

    deaccessions = add_command(group, "deaccession-list", "List deaccessions", _deaccession_list)
    deaccessions.add_argument("--status", choices=archive.DEACCESSION_STATUSES)

    for name, help_text, handler in (
        ("deaccession-approve", "Approve a deaccession", _deaccession_approve),
        ("deaccession-reject", "Reject a deaccession", _deaccession_reject),
    ):
        command = add_command(group, name, help_text, handler)
        command.add_argument("id", type=int)
        command.add_argument("decided_on")
        command.add_argument("--note", default="")

    deaccession_complete = add_command(
        group, "deaccession-complete", "Complete a deaccession", _deaccession_complete
    )
    deaccession_complete.add_argument("id", type=int)
    deaccession_complete.add_argument("completed_on")
    deaccession_complete.add_argument("method", choices=archive.DEACCESSION_METHODS)
    deaccession_complete.add_argument("--recipient", default="")
    deaccession_complete.add_argument("--proceeds", default="0")

    add_command(group, "holdings", "Holdings by kind and production", _holdings)
    add_command(group, "insurance", "Insurance totals and exposure", _insurance)

    overdue = add_command(group, "overdue-loans", "Loans out past due", _overdue)
    overdue.add_argument("on")

    backlog = add_command(group, "conservation-backlog", "Open treatments", _backlog)
    backlog.add_argument("on")

    add_command(group, "digitisation-coverage", "Digitisation coverage", _coverage)
