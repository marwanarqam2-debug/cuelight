"""CLI commands for contractors and permit-to-work."""

from __future__ import annotations

import argparse
from typing import Any

from cuelight import contractors
from cuelight.cli_common import Context, Result, add_command, add_group
from cuelight.render import money_rows, table
from cuelight.validation import format_cents, parse_cents


def register(subparsers: Any) -> None:
    """Register the ``contractor`` command group."""
    group = add_group(subparsers, "contractor", "Contractors and permit-to-work")

    company = add_command(group, "company-add", "Approve a contractor company", _company_add)
    company.add_argument("code")
    company.add_argument("name")
    company.add_argument("trade", choices=contractors.TRADES)
    company.add_argument("--contact-name", default="")
    company.add_argument("--contact-email", default="")
    company.add_argument("--contact-phone", default="")
    company.add_argument("--notes", default="")

    companies = add_command(group, "companies", "List contractor companies", _company_list)
    companies.add_argument("--status", choices=contractors.COMPANY_STATUSES)
    companies.add_argument("--trade", choices=contractors.TRADES)

    company_show = add_command(group, "company-show", "Show one company", _company_show)
    company_show.add_argument("code")

    company_status = add_command(
        group, "company-status", "Suspend/reinstate/remove a company", _company_status
    )
    company_status.add_argument("code")
    company_status.add_argument("status", choices=contractors.COMPANY_STATUSES)

    document = add_command(group, "document-add", "Record a compliance document", _document_add)
    document.add_argument("code")
    document.add_argument("company")
    document.add_argument("kind", choices=contractors.DOCUMENT_KINDS)
    document.add_argument("reference")
    document.add_argument("valid_from_on")
    document.add_argument("valid_to_on")
    document.add_argument("--coverage", default="0")
    document.add_argument("--notes", default="")

    documents = add_command(group, "documents", "List compliance documents", _document_list)
    documents.add_argument("--company")
    documents.add_argument("--kind", choices=contractors.DOCUMENT_KINDS)
    documents.add_argument("--status", choices=("current", "superseded"))

    document_show = add_command(group, "document-show", "Show one document", _document_show)
    document_show.add_argument("code")

    worker = add_command(group, "worker-add", "Register a contractor worker", _worker_add)
    worker.add_argument("code")
    worker.add_argument("company")
    worker.add_argument("name")
    worker.add_argument("--role", default="")
    worker.add_argument("--card-number", default="")
    worker.add_argument("--card-expires-on")
    worker.add_argument("--induction-on")
    worker.add_argument("--induction-months", type=int, default=contractors.INDUCTION_MONTHS)

    workers = add_command(group, "workers", "List contractor workers", _worker_list)
    workers.add_argument("--company")
    workers.add_argument("--status", choices=contractors.WORKER_STATUSES)

    worker_show = add_command(group, "worker-show", "Show one worker", _worker_show)
    worker_show.add_argument("code")

    worker_status = add_command(
        group, "worker-status", "Suspend/reinstate/leave a worker", _worker_status
    )
    worker_status.add_argument("code")
    worker_status.add_argument("status", choices=contractors.WORKER_STATUSES)

    induct = add_command(group, "worker-induct", "Record a site induction", _worker_induct)
    induct.add_argument("code")
    induct.add_argument("induction_on")
    induct.add_argument("--months", type=int, default=contractors.INDUCTION_MONTHS)

    card = add_command(group, "worker-card", "Record a competency card", _worker_card)
    card.add_argument("code")
    card.add_argument("card_number")
    card.add_argument("card_expires_on")

    permit = add_command(group, "permit-add", "Draft a permit to work", _permit_add)
    permit.add_argument("code")
    permit.add_argument("company")
    permit.add_argument("area")
    permit.add_argument("kind", choices=contractors.PERMIT_KINDS)
    permit.add_argument("description")
    permit.add_argument("starts_at")
    permit.add_argument("ends_at")
    permit.add_argument("--isolations", default="")
    permit.add_argument("--precautions", default="")
    permit.add_argument("--fire-watch-minutes", type=int, default=0)

    permits = add_command(group, "permits", "List permits to work", _permit_list)
    permits.add_argument("--company")
    permits.add_argument("--status", choices=contractors.PERMIT_STATUSES)
    permits.add_argument("--kind", choices=contractors.PERMIT_KINDS)
    permits.add_argument("--area")

    permit_show = add_command(group, "permit-show", "Show one permit", _permit_show)
    permit_show.add_argument("code")

    name_worker = add_command(
        group, "permit-worker-add", "Name a worker on a draft permit", _permit_worker_add
    )
    name_worker.add_argument("permit")
    name_worker.add_argument("worker")

    strike_worker = add_command(
        group, "permit-worker-remove", "Strike a worker from a draft", _permit_worker_remove
    )
    strike_worker.add_argument("permit")
    strike_worker.add_argument("worker")

    issue = add_command(group, "permit-issue", "Issue a draft permit", _permit_issue)
    issue.add_argument("code")
    issue.add_argument("at")

    sign_in = add_command(group, "permit-sign-in", "Sign a named worker in", _sign_in)
    sign_in.add_argument("permit")
    sign_in.add_argument("worker")
    sign_in.add_argument("at")

    sign_out = add_command(group, "permit-sign-out", "Sign a worker out", _sign_out)
    sign_out.add_argument("permit")
    sign_out.add_argument("worker")
    sign_out.add_argument("at")

    no_show = add_command(group, "permit-no-show", "Mark a named worker no-show", _no_show)
    no_show.add_argument("permit")
    no_show.add_argument("worker")
    no_show.add_argument("at")

    complete = add_command(group, "permit-complete", "Complete a permit", _permit_complete)
    complete.add_argument("code")
    complete.add_argument("at")

    cancel = add_command(group, "permit-cancel", "Cancel a permit", _permit_cancel)
    cancel.add_argument("code")
    cancel.add_argument("--reason", default="")

    expire = add_command(group, "permit-expire", "Expire an unused issued permit", _permit_expire)
    expire.add_argument("code")
    expire.add_argument("at")

    expiry = add_command(group, "expiry-report", "Document/induction expiries", _expiry_report)
    expiry.add_argument("as_of")
    expiry.add_argument("--within-days", type=int, default=30)

    board = add_command(group, "board", "The day's permits at a moment", _board)
    board.add_argument("at")

    compliance = add_command(
        group, "compliance-report", "Per-company compliance", _compliance_report
    )
    compliance.add_argument("as_of")

    digest = add_command(group, "digest", "Contractor digest", _digest)
    digest.add_argument("at")


def _company_table(rows: list[dict[str, Any]]) -> str:
    return table(
        rows,
        [
            ("code", "Company"),
            ("name", "Name"),
            ("trade", "Trade"),
            ("contact_name", "Contact"),
            ("active_workers", "Workers"),
            ("current_documents", "Docs"),
            ("live_permits", "Live permits"),
            ("status", "Status"),
        ],
    )


def _company_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = contractors.add_company(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        name=args.name,
        trade=args.trade,
        contact_name=args.contact_name,
        contact_email=args.contact_email,
        contact_phone=args.contact_phone,
        notes=args.notes,
    )
    return Result(
        data,
        f"Contractor {data['code']} ({data['name']}, {data['trade']})"
        f" approved onto the site list.",
    )


def _company_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = contractors.list_companies(ctx.conn, status=args.status, trade=args.trade)
    return Result(rows, _company_table(rows))


def _company_show(ctx: Context, args: argparse.Namespace) -> Result:
    data = contractors.get_company(ctx.conn, args.code)
    lines = [
        _company_table([data]),
        f"Contact {data['contact_name'] or '-'}"
        f" <{data['contact_email'] or '-'}> {data['contact_phone'] or '-'};"
        f" {data['workers']} worker(s), {data['permits']} permit(s)"
        f" ({data['live_permits']} live).",
    ]
    if data["notes"]:
        lines.append(f"Notes: {data['notes']}")
    return Result(data, "\n".join(lines))


def _company_status(ctx: Context, args: argparse.Namespace) -> Result:
    data = contractors.set_company_status(ctx.conn, ctx.require_actor(), args.code, args.status)
    return Result(data, f"Contractor {data['code']} is now {data['status']}.")


def _document_table(rows: list[dict[str, Any]]) -> str:
    shown = money_rows(rows, {"coverage_cents": "coverage"})
    return table(
        shown,
        [
            ("code", "Document"),
            ("company_code", "Company"),
            ("kind", "Kind"),
            ("reference", "Reference"),
            ("valid_from_on", "From"),
            ("valid_to_on", "To"),
            ("coverage", "Cover"),
            ("status", "Status"),
        ],
    )


def _document_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = contractors.add_document(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        company_code=args.company,
        kind=args.kind,
        reference=args.reference,
        valid_from_on=args.valid_from_on,
        valid_to_on=args.valid_to_on,
        coverage_cents=parse_cents(args.coverage, "coverage"),
        notes=args.notes,
    )
    cover = (
        f" covering {format_cents(int(data['coverage_cents']))}" if data["coverage_cents"] else ""
    )
    superseded = f" Supersedes {data['superseded_code']}." if data["superseded_code"] else ""
    return Result(
        data,
        f"Document {data['code']} ({data['kind']}) for {data['company_code']},"
        f" {data['valid_from_on']} to {data['valid_to_on']}{cover}.{superseded}",
    )


def _document_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = contractors.list_documents(
        ctx.conn, company_code=args.company, kind=args.kind, status=args.status
    )
    return Result(rows, _document_table(rows))


def _document_show(ctx: Context, args: argparse.Namespace) -> Result:
    data = contractors.get_document(ctx.conn, args.code)
    lines = [_document_table([data])]
    if data["minimum_cover_cents"] is not None:
        lines.append(
            f"House minimum cover {format_cents(int(data['minimum_cover_cents']))}:"
            f" {'met' if data['meets_minimum_cover'] else 'NOT met'}."
        )
    if data["notes"]:
        lines.append(f"Notes: {data['notes']}")
    return Result(data, "\n".join(lines))


def _worker_table(rows: list[dict[str, Any]]) -> str:
    return table(
        rows,
        [
            ("code", "Worker"),
            ("company_code", "Company"),
            ("name", "Name"),
            ("role", "Role"),
            ("card_number", "Card"),
            ("card_expires_on", "Card to"),
            ("induction_expires_on", "Induction to"),
            ("status", "Status"),
        ],
    )


def _worker_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = contractors.add_worker(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        company_code=args.company,
        name=args.name,
        role=args.role,
        card_number=args.card_number,
        card_expires_on=args.card_expires_on,
        induction_on=args.induction_on,
        induction_months=args.induction_months,
    )
    induction = (
        f"inducted to {data['induction_expires_on']}"
        if data["induction_expires_on"]
        else "not yet inducted"
    )
    return Result(
        data,
        f"Worker {data['code']} ({data['name']}) registered for"
        f" {data['company_code']}, {induction}.",
    )


def _worker_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = contractors.list_workers(ctx.conn, company_code=args.company, status=args.status)
    return Result(rows, _worker_table(rows))


def _worker_show(ctx: Context, args: argparse.Namespace) -> Result:
    data = contractors.get_worker(ctx.conn, args.code)
    lines = [
        _worker_table([data]),
        f"Induction {data['induction_on'] or '-'} to"
        f" {data['induction_expires_on'] or '-'}; named on"
        f" {data['permits']} permit(s).",
    ]
    return Result(data, "\n".join(lines))


def _worker_status(ctx: Context, args: argparse.Namespace) -> Result:
    data = contractors.set_worker_status(ctx.conn, ctx.require_actor(), args.code, args.status)
    return Result(data, f"Worker {data['code']} is now {data['status']}.")


def _worker_induct(ctx: Context, args: argparse.Namespace) -> Result:
    data = contractors.record_induction(
        ctx.conn,
        ctx.require_actor(),
        args.code,
        induction_on=args.induction_on,
        induction_months=args.months,
    )
    return Result(
        data,
        f"Worker {data['code']} inducted {data['induction_on']},"
        f" valid to {data['induction_expires_on']}.",
    )


def _worker_card(ctx: Context, args: argparse.Namespace) -> Result:
    data = contractors.set_worker_card(
        ctx.conn,
        ctx.require_actor(),
        args.code,
        card_number=args.card_number,
        card_expires_on=args.card_expires_on,
    )
    return Result(
        data,
        f"Worker {data['code']} card {data['card_number']}" f" valid to {data['card_expires_on']}.",
    )


def _permit_table(rows: list[dict[str, Any]]) -> str:
    return table(
        rows,
        [
            ("code", "Permit"),
            ("company_code", "Company"),
            ("area", "Area"),
            ("kind", "Kind"),
            ("starts_at", "Starts"),
            ("ends_at", "Ends"),
            ("signed_in_count", "On site"),
            ("status", "Status"),
        ],
    )


def _permit_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = contractors.add_permit(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        company_code=args.company,
        area=args.area,
        kind=args.kind,
        description=args.description,
        starts_at=args.starts_at,
        ends_at=args.ends_at,
        isolations=args.isolations,
        precautions=args.precautions,
        fire_watch_minutes=args.fire_watch_minutes,
    )
    watch = (
        f" Fire watch {data['fire_watch_minutes']} minutes." if data["fire_watch_minutes"] else ""
    )
    return Result(
        data,
        f"Permit {data['code']} drafted: {data['kind']} in {data['area']}"
        f" for {data['company_code']}, {data['starts_at']} to"
        f" {data['ends_at']}.{watch}",
    )


def _permit_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = contractors.list_permits(
        ctx.conn,
        company_code=args.company,
        status=args.status,
        kind=args.kind,
        area=args.area,
    )
    return Result(rows, _permit_table(rows))


def _permit_show(ctx: Context, args: argparse.Namespace) -> Result:
    data = contractors.get_permit(ctx.conn, args.code)
    lines = [
        _permit_table([data]),
        f"{data['description']}",
        f"Isolations: {data['isolations'] or '-'};"
        f" precautions: {data['precautions'] or '-'};"
        f" fire watch {data['fire_watch_minutes']} minute(s).",
        table(
            data["workers"],
            [
                ("worker_code", "Worker"),
                ("worker_name", "Name"),
                ("attendance", "Attendance"),
                ("signed_in_at", "In"),
                ("signed_out_at", "Out"),
            ],
        ),
    ]
    if data["status"] == "completed":
        overrun = (
            f", overrun {data['overrun_minutes']} minute(s)" if data["overrun_minutes"] else ""
        )
        lines.append(
            f"Completed {data['completed_at']}; actual end"
            f" {data['actual_ends_at']}"
            f"{' (early finish)' if data['early_finish'] else ''}{overrun}."
        )
    if data["cancel_reason"]:
        lines.append(f"Cancel reason: {data['cancel_reason']}")
    return Result(data, "\n".join(lines))


def _permit_worker_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = contractors.add_permit_worker(ctx.conn, ctx.require_actor(), args.permit, args.worker)
    return Result(
        data,
        f"Worker {args.worker.upper()} named on permit {data['code']}"
        f" ({len(data['workers'])} named).",
    )


def _permit_worker_remove(ctx: Context, args: argparse.Namespace) -> Result:
    data = contractors.remove_permit_worker(ctx.conn, ctx.require_actor(), args.permit, args.worker)
    return Result(
        data,
        f"Worker {args.worker.upper()} struck from permit {data['code']}"
        f" ({len(data['workers'])} named).",
    )


def _permit_issue(ctx: Context, args: argparse.Namespace) -> Result:
    data = contractors.issue_permit(ctx.conn, ctx.require_actor(), args.code, at=args.at)
    return Result(
        data,
        f"Permit {data['code']} issued by {data['issued_by']} at"
        f" {data['issued_at']} for {len(data['workers'])} worker(s).",
    )


def _sign_in(ctx: Context, args: argparse.Namespace) -> Result:
    data = contractors.sign_in(ctx.conn, ctx.require_actor(), args.permit, args.worker, at=args.at)
    return Result(
        data,
        f"Worker {args.worker.upper()} signed in on permit {data['code']}"
        f" ({data['signed_in_count']} on site; permit {data['status']}).",
    )


def _sign_out(ctx: Context, args: argparse.Namespace) -> Result:
    data = contractors.sign_out(ctx.conn, ctx.require_actor(), args.permit, args.worker, at=args.at)
    return Result(
        data,
        f"Worker {args.worker.upper()} signed out of permit {data['code']}"
        f" ({data['signed_in_count']} still on site).",
    )


def _no_show(ctx: Context, args: argparse.Namespace) -> Result:
    data = contractors.mark_no_show(
        ctx.conn, ctx.require_actor(), args.permit, args.worker, at=args.at
    )
    return Result(data, f"Worker {args.worker.upper()} marked no-show on permit {data['code']}.")


def _permit_complete(ctx: Context, args: argparse.Namespace) -> Result:
    data = contractors.complete_permit(ctx.conn, ctx.require_actor(), args.code, at=args.at)
    return Result(
        data,
        f"Permit {data['code']} completed at {data['completed_at']}"
        f" (actual end {data['actual_ends_at']}).",
    )


def _permit_cancel(ctx: Context, args: argparse.Namespace) -> Result:
    data = contractors.cancel_permit(ctx.conn, ctx.require_actor(), args.code, reason=args.reason)
    return Result(data, f"Permit {data['code']} cancelled.")


def _permit_expire(ctx: Context, args: argparse.Namespace) -> Result:
    data = contractors.expire_permit(ctx.conn, ctx.require_actor(), args.code, at=args.at)
    return Result(data, f"Permit {data['code']} expired unused.")


def _expiry_report(ctx: Context, args: argparse.Namespace) -> Result:
    data = contractors.expiry_report(ctx.conn, as_of=args.as_of, within_days=args.within_days)
    lines = [
        f"As of {data['as_of']}, within {data['within_days']} day(s):"
        f" {data['document_count']} document(s) expiring"
        f" ({data['expired_documents']} already expired),"
        f" {data['induction_count']} induction(s) needing attention.",
        table(
            data["documents"],
            [
                ("code", "Document"),
                ("company_code", "Company"),
                ("kind", "Kind"),
                ("valid_to_on", "Expires"),
                ("days_left", "Days left"),
                ("expired", "Expired"),
            ],
        ),
        table(
            data["inductions"],
            [
                ("code", "Worker"),
                ("company_code", "Company"),
                ("name", "Name"),
                ("induction_expires_on", "Induction to"),
                ("days_left", "Days left"),
                ("expired", "Expired"),
            ],
        ),
    ]
    attention = int(data["document_count"]) + int(data["induction_count"])
    return Result(data, "\n".join(lines), exit_code=1 if attention else 0)


def _board(ctx: Context, args: argparse.Namespace) -> Result:
    data = contractors.permit_board(ctx.conn, at=args.at)
    rows = []
    for item in data["permits"]:
        row = dict(item)
        row["conflicts"] = ",".join(item["conflicts_with"]) or "-"
        rows.append(row)
    lines = [
        f"{data['on']} at {data['at']}: {data['permit_count']} permit(s),"
        f" {data['live_now']} live now, {data['workers_on_site']} worker(s)"
        f" on site, {data['overdue']} overdue, {data['never_signed_in']}"
        f" never signed into, {data['area_conflicts']} area conflict(s).",
        table(
            rows,
            [
                ("code", "Permit"),
                ("company_code", "Company"),
                ("area", "Area"),
                ("kind", "Kind"),
                ("starts_at", "Starts"),
                ("ends_at", "Ends"),
                ("signed_in_count", "On site"),
                ("conflicts", "Conflicts"),
                ("status", "Status"),
            ],
        ),
    ]
    return Result(
        data, "\n".join(lines), exit_code=1 if data["area_conflicts"] or data["overdue"] else 0
    )


def _compliance_report(ctx: Context, args: argparse.Namespace) -> Result:
    data = contractors.compliance_report(ctx.conn, as_of=args.as_of)
    rows = []
    for item in data["companies"]:
        row = dict(item)
        row["problems"] = (
            ",".join(
                [f"missing:{kind}" for kind in item["missing_kinds"]]
                + [f"expired:{kind}" for kind in item["expired_kinds"]]
                + [f"underinsured:{kind}" for kind in item["underinsured_kinds"]]
            )
            or "-"
        )
        rows.append(row)
    lines = [
        f"As of {data['as_of']}: {data['compliant_count']} of"
        f" {data['company_count']} company(ies) compliant;"
        f" {data['noncompliant_approved']} approved but non-compliant.",
        table(
            rows,
            [
                ("company_code", "Company"),
                ("trade", "Trade"),
                ("status", "Status"),
                ("compliant", "Compliant"),
                ("problems", "Problems"),
                ("licence_state", "Licence"),
                ("inducted_workers", "Inducted"),
                ("active_workers", "Workers"),
                ("live_permits", "Live permits"),
            ],
        ),
    ]
    return Result(data, "\n".join(lines), exit_code=1 if data["noncompliant_approved"] else 0)


def _digest(ctx: Context, args: argparse.Namespace) -> Result:
    data = contractors.digest(ctx.conn, at=args.at)
    text = (
        f"At {data['at']}: {data['approved_companies']} approved"
        f" company(ies) ({data['suspended_companies']} suspended),"
        f" {data['live_permits']} live permit(s),"
        f" {data['workers_on_site']} worker(s) on site;"
        f" {data['expiring_documents']} document(s) expiring within"
        f" 30 days ({data['expired_documents']} expired),"
        f" {data['induction_attention']} induction(s) needing attention,"
        f" {data['noncompliant_approved']} approved but non-compliant,"
        f" {data['suspended_live_permits']} live permit(s) under"
        f" suspended companies, {data['never_signed_in']} issued but"
        f" never signed into, {data['overdue_active']} overdue active,"
        f" {data['attention_count']} item(s) needing attention."
    )
    return Result(data, text, exit_code=1 if data["attention_count"] else 0)
