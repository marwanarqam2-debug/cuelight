"""CLI commands for privacy and data-protection governance."""

from __future__ import annotations

import argparse
from typing import Any

from cuelight import privacy
from cuelight.cli_common import Context, Result, add_command, add_group
from cuelight.render import key_values, table
from cuelight.validation import format_cents, parse_cents


def _processor_text(processor: dict[str, Any]) -> str:
    return key_values(
        processor,
        [
            ("code", "Processor"),
            ("vendor", "Vendor"),
            ("service", "Service"),
            ("status", "Status"),
            ("dpa_status", "DPA"),
            ("dpa_signed_on", "DPA signed"),
            ("dpa_expires_on", "DPA expires"),
            ("sub_processors", "Sub-processors"),
            ("review_due_on", "Review due"),
            ("last_reviewed_on", "Last reviewed"),
            ("country", "Country"),
            ("transfer_mechanism", "Transfer mechanism"),
            ("activities_active", "Active activities"),
        ],
    )


def _activity_text(activity: dict[str, Any]) -> str:
    shown = dict(activity)
    shown["categories"] = ",".join(activity["categories"])
    return key_values(
        shown,
        [
            ("code", "Activity"),
            ("name", "Name"),
            ("purpose", "Purpose"),
            ("lawful_basis", "Lawful basis"),
            ("consent_purpose", "Consent purpose"),
            ("categories", "Data categories"),
            ("special_category", "Special category"),
            ("large_scale", "Large scale"),
            ("retention_months", "Retention months"),
            ("owner", "Owner"),
            ("processor_code", "Processor"),
            ("status", "Status"),
            ("activated_on", "Activated"),
            ("latest_dpia_code", "Latest DPIA"),
            ("latest_dpia_status", "DPIA status"),
            ("dpia_review_due_on", "DPIA review due"),
            ("active_legal_holds", "Legal holds"),
        ],
    )


def _dpia_text(dpia: dict[str, Any]) -> str:
    return key_values(
        dpia,
        [
            ("code", "DPIA"),
            ("activity_code", "Activity"),
            ("author", "Author"),
            ("risk_level", "Risk"),
            ("status", "Status"),
            ("submitted_on", "Submitted"),
            ("decided_on", "Decided"),
            ("approver", "Approver"),
            ("review_due_on", "Review due"),
            ("mitigations", "Mitigations"),
        ],
    )


def _consent_text(consent: dict[str, Any]) -> str:
    return key_values(
        consent,
        [
            ("id", "Consent"),
            ("person_code", "Person"),
            ("purpose", "Purpose"),
            ("status", "Status"),
            ("source", "Source"),
            ("captured_on", "Captured"),
            ("stale_on", "Stale from"),
            ("withdrawn_on", "Withdrawn"),
        ],
    )


def _request_text(request: dict[str, Any]) -> str:
    shown = dict(request)
    shown["fee_cents"] = format_cents(int(request["fee_cents"]))
    shown["fee_outstanding_cents"] = format_cents(int(request["fee_outstanding_cents"]))
    return key_values(
        shown,
        [
            ("code", "Request"),
            ("person_code", "Person"),
            ("kind", "Kind"),
            ("status", "Status"),
            ("received_on", "Received"),
            ("due_on", "Due"),
            ("extended", "Extended"),
            ("extension_reason", "Extension reason"),
            ("identity_verified_on", "Identity verified"),
            ("identity_method", "Identity method"),
            ("hold_reason", "Retention hold"),
            ("active_legal_holds", "Legal holds"),
            ("fee_cents", "Fee"),
            ("fee_waived", "Fee waived"),
            ("fee_outstanding_cents", "Fee outstanding"),
            ("response_summary", "Response"),
            ("records_affected", "Records affected"),
            ("refusal_grounds", "Refusal grounds"),
            ("closed_on", "Closed"),
        ],
    )


def _hold_text(hold: dict[str, Any]) -> str:
    return key_values(
        hold,
        [
            ("code", "Legal hold"),
            ("person_code", "Person"),
            ("activity_code", "Activity"),
            ("reason", "Reason"),
            ("status", "Status"),
            ("placed_on", "Placed"),
            ("placed_by", "Placed by"),
            ("released_on", "Released"),
            ("release_note", "Release note"),
        ],
    )


def _breach_text(breach: dict[str, Any]) -> str:
    return key_values(
        breach,
        [
            ("code", "Breach"),
            ("summary", "Summary"),
            ("kind", "Kind"),
            ("risk", "Risk"),
            ("status", "Status"),
            ("discovered_at", "Discovered"),
            ("regulator_deadline_at", "Regulator deadline"),
            ("notified_regulator_at", "Regulator notified"),
            ("regulator_late", "Regulator late"),
            ("regulator_reference", "Regulator ref"),
            ("contained_at", "Contained"),
            ("subjects_notified_on", "Subjects notified"),
            ("affected_count", "Affected"),
            ("special_category", "Special category"),
            ("closed_at", "Closed"),
        ],
    )


def _processor_add(ctx: Context, args: argparse.Namespace) -> Result:
    processor = privacy.create_processor(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        vendor=args.vendor,
        service=args.service,
        country=args.country,
        transfer_mechanism=args.transfer_mechanism,
        sub_processors=args.sub_processors,
        notes=args.notes,
    )
    return Result(processor, _processor_text(processor))


def _processor_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = privacy.list_processors(ctx.conn, status=args.status)
    return Result(
        rows,
        table(
            rows,
            [
                ("code", "Processor"),
                ("vendor", "Vendor"),
                ("status", "Status"),
                ("dpa_status", "DPA"),
                ("dpa_expires_on", "DPA expires"),
                ("country", "Country"),
                ("review_due_on", "Review due"),
            ],
        ),
    )


def _processor_show(ctx: Context, args: argparse.Namespace) -> Result:
    processor = privacy.get_processor(ctx.conn, args.code)
    return Result(processor, _processor_text(processor))


def _dpa_status(ctx: Context, args: argparse.Namespace) -> Result:
    processor = privacy.set_dpa(
        ctx.conn,
        ctx.require_actor(),
        args.code,
        args.dpa_status,
        on=args.on,
        expires_on=args.expires_on,
        review_due_on=args.review_due_on,
    )
    return Result(processor, _processor_text(processor))


def _processor_status(ctx: Context, args: argparse.Namespace) -> Result:
    processor = privacy.set_processor_status(
        ctx.conn,
        ctx.require_actor(),
        args.code,
        args.status,
        on=args.on,
        note=args.note,
        transfer_mechanism=args.transfer_mechanism,
    )
    return Result(processor, _processor_text(processor))


def _processor_review(ctx: Context, args: argparse.Namespace) -> Result:
    processor = privacy.review_processor(
        ctx.conn, ctx.require_actor(), args.code, on=args.on, note=args.note
    )
    return Result(processor, _processor_text(processor))


def _activity_add(ctx: Context, args: argparse.Namespace) -> Result:
    activity = privacy.create_activity(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        name=args.name,
        purpose=args.purpose,
        lawful_basis=args.lawful_basis,
        data_categories=args.data_categories,
        retention_months=args.retention_months,
        owner=args.owner,
        special_category=args.special_category,
        large_scale=args.large_scale,
        processor_code=args.processor,
        consent_purpose=args.consent_purpose,
        notes=args.notes,
    )
    return Result(activity, _activity_text(activity))


def _activity_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = privacy.list_activities(ctx.conn, status=args.status, lawful_basis=args.lawful_basis)
    return Result(
        rows,
        table(
            rows,
            [
                ("code", "Activity"),
                ("name", "Name"),
                ("status", "Status"),
                ("lawful_basis", "Basis"),
                ("owner", "Owner"),
                ("processor_code", "Processor"),
                ("retention_months", "Retention mo"),
            ],
        ),
    )


def _activity_show(ctx: Context, args: argparse.Namespace) -> Result:
    activity = privacy.get_activity(ctx.conn, args.code)
    return Result(activity, _activity_text(activity))


def _activity_processor(ctx: Context, args: argparse.Namespace) -> Result:
    activity = privacy.link_processor(
        ctx.conn, ctx.require_actor(), args.code, None if args.clear else args.processor
    )
    return Result(activity, _activity_text(activity))


def _activity_check(ctx: Context, args: argparse.Namespace) -> Result:
    answer = privacy.check_activity(ctx.conn, args.code, on=args.on)
    if answer["ready"]:
        return Result(answer, f"{answer['activity_code']} gates pass on {answer['on']}.")
    reasons = "; ".join(str(r) for r in answer["reasons"])
    return Result(answer, f"{answer['activity_code']} gates failing: {reasons}.", exit_code=1)


def _activity_activate(ctx: Context, args: argparse.Namespace) -> Result:
    activity = privacy.activate_activity(ctx.conn, ctx.require_actor(), args.code, on=args.on)
    return Result(activity, _activity_text(activity))


def _activity_retire(ctx: Context, args: argparse.Namespace) -> Result:
    activity = privacy.retire_activity(
        ctx.conn, ctx.require_actor(), args.code, on=args.on, note=args.note
    )
    return Result(activity, _activity_text(activity))


def _retention_due_for(ctx: Context, args: argparse.Namespace) -> Result:
    answer = privacy.record_retention_due(ctx.conn, args.code, created_on=args.created_on)
    return Result(
        answer,
        f"{answer['activity_code']} record created {answer['created_on']} falls due"
        f" {answer['due_on']} ({answer['retention_months']} months).",
    )


def _dpia_add(ctx: Context, args: argparse.Namespace) -> Result:
    dpia = privacy.create_dpia(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        activity_code=args.activity,
        author=args.author,
        risk_level=args.risk_level,
        mitigations=args.mitigations,
    )
    return Result(dpia, _dpia_text(dpia))


def _dpia_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = privacy.list_dpias(ctx.conn, activity_code=args.activity, status=args.status)
    return Result(
        rows,
        table(
            rows,
            [
                ("code", "DPIA"),
                ("activity_code", "Activity"),
                ("author", "Author"),
                ("risk_level", "Risk"),
                ("status", "Status"),
                ("review_due_on", "Review due"),
            ],
        ),
    )


def _dpia_show(ctx: Context, args: argparse.Namespace) -> Result:
    dpia = privacy.get_dpia(ctx.conn, args.code)
    return Result(dpia, _dpia_text(dpia))


def _dpia_submit(ctx: Context, args: argparse.Namespace) -> Result:
    dpia = privacy.submit_dpia(
        ctx.conn, ctx.require_actor(), args.code, on=args.on, mitigations=args.mitigations
    )
    return Result(dpia, _dpia_text(dpia))


def _dpia_decide(ctx: Context, args: argparse.Namespace) -> Result:
    dpia = privacy.decide_dpia(
        ctx.conn,
        ctx.require_actor(),
        args.code,
        outcome=args.outcome,
        on=args.on,
        note=args.note,
    )
    return Result(dpia, _dpia_text(dpia))


def _consent_grant(ctx: Context, args: argparse.Namespace) -> Result:
    consent = privacy.grant_consent(
        ctx.conn,
        ctx.require_actor(),
        person_code=args.person,
        purpose=args.purpose,
        source=args.source,
        captured_on=args.captured_on,
    )
    return Result(consent, _consent_text(consent))


def _consent_withdraw(ctx: Context, args: argparse.Namespace) -> Result:
    consent = privacy.withdraw_consent(
        ctx.conn,
        ctx.require_actor(),
        person_code=args.person,
        purpose=args.purpose,
        on=args.on,
        note=args.note,
    )
    return Result(consent, _consent_text(consent))


def _consent_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = privacy.list_consents(
        ctx.conn, person_code=args.person, purpose=args.purpose, status=args.status
    )
    return Result(
        rows,
        table(
            rows,
            [
                ("id", "ID"),
                ("person_code", "Person"),
                ("purpose", "Purpose"),
                ("status", "Status"),
                ("source", "Source"),
                ("captured_on", "Captured"),
                ("stale_on", "Stale from"),
            ],
        ),
    )


def _suppression_add(ctx: Context, args: argparse.Namespace) -> Result:
    entry = privacy.add_suppression(
        ctx.conn,
        ctx.require_actor(),
        channel=args.channel,
        value=args.value,
        reason=args.reason,
        added_on=args.added_on,
        notes=args.notes,
    )
    return Result(
        entry,
        f"Suppressed {entry['value']} on {entry['channel']} ({entry['reason']}).",
    )


def _suppression_lift(ctx: Context, args: argparse.Namespace) -> Result:
    entry = privacy.lift_suppression(
        ctx.conn,
        ctx.require_actor(),
        channel=args.channel,
        value=args.value,
        on=args.on,
        note=args.note,
    )
    return Result(entry, f"Lifted suppression of {entry['value']} on {entry['channel']}.")


def _suppression_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = privacy.list_suppression(ctx.conn, channel=args.channel, status=args.status)
    return Result(
        rows,
        table(
            rows,
            [
                ("id", "ID"),
                ("channel", "Channel"),
                ("value", "Value"),
                ("reason", "Reason"),
                ("status", "Status"),
                ("added_on", "Added"),
            ],
        ),
    )


def _suppression_check(ctx: Context, args: argparse.Namespace) -> Result:
    answer = privacy.check_suppression(ctx.conn, channel=args.channel, value=args.value)
    if answer["suppressed"]:
        return Result(
            answer,
            f"{answer['value']} is suppressed on {answer['channel']}"
            f" ({answer['reason']} since {answer['added_on']}).",
            exit_code=1,
        )
    return Result(answer, f"{answer['value']} is not suppressed on {answer['channel']}.")


def _can_contact(ctx: Context, args: argparse.Namespace) -> Result:
    answer = privacy.can_contact(ctx.conn, args.person, args.purpose, on=args.on, value=args.value)
    if answer["allowed"]:
        return Result(answer, f"{answer['person_code']} may be contacted for {answer['purpose']}.")
    reasons = "; ".join(str(r) for r in answer["reasons"])
    return Result(
        answer,
        f"{answer['person_code']} may not be contacted for {answer['purpose']}: {reasons}.",
        exit_code=1,
    )


def _request_add(ctx: Context, args: argparse.Namespace) -> Result:
    request = privacy.create_request(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        person_code=args.person,
        kind=args.kind,
        received_on=args.received_on,
        hold_reason=args.hold_reason,
        notes=args.notes,
    )
    return Result(request, _request_text(request))


def _request_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = privacy.list_requests(
        ctx.conn, person_code=args.person, kind=args.kind, status=args.status
    )
    return Result(
        rows,
        table(
            rows,
            [
                ("code", "Request"),
                ("person_code", "Person"),
                ("kind", "Kind"),
                ("status", "Status"),
                ("received_on", "Received"),
                ("due_on", "Due"),
                ("extended", "Extended"),
            ],
        ),
    )


def _request_show(ctx: Context, args: argparse.Namespace) -> Result:
    request = privacy.get_request(ctx.conn, args.code)
    return Result(request, _request_text(request))


def _request_verify(ctx: Context, args: argparse.Namespace) -> Result:
    request = privacy.verify_request_identity(
        ctx.conn, ctx.require_actor(), args.code, on=args.on, method=args.method
    )
    return Result(request, _request_text(request))


def _request_start(ctx: Context, args: argparse.Namespace) -> Result:
    request = privacy.start_request(ctx.conn, ctx.require_actor(), args.code, on=args.on)
    return Result(request, _request_text(request))


def _request_extend(ctx: Context, args: argparse.Namespace) -> Result:
    request = privacy.extend_request(
        ctx.conn, ctx.require_actor(), args.code, on=args.on, reason=args.reason
    )
    return Result(request, _request_text(request))


def _request_fee(ctx: Context, args: argparse.Namespace) -> Result:
    request = privacy.set_request_fee(
        ctx.conn,
        ctx.require_actor(),
        args.code,
        fee_cents=parse_cents(args.fee, "fee"),
        manifestly_unfounded=args.manifestly_unfounded,
        waived=args.waived,
    )
    return Result(request, _request_text(request))


def _request_fee_pay(ctx: Context, args: argparse.Namespace) -> Result:
    request = privacy.pay_request_fee(ctx.conn, ctx.require_actor(), args.code, on=args.on)
    return Result(request, _request_text(request))


def _request_fulfil(ctx: Context, args: argparse.Namespace) -> Result:
    request = privacy.fulfil_request(
        ctx.conn,
        ctx.require_actor(),
        args.code,
        on=args.on,
        response_summary=args.response_summary,
        records_affected=args.records_affected,
    )
    return Result(request, _request_text(request))


def _request_refuse(ctx: Context, args: argparse.Namespace) -> Result:
    request = privacy.refuse_request(
        ctx.conn, ctx.require_actor(), args.code, on=args.on, grounds=args.grounds
    )
    return Result(request, _request_text(request))


def _request_withdraw(ctx: Context, args: argparse.Namespace) -> Result:
    request = privacy.withdraw_request(
        ctx.conn, ctx.require_actor(), args.code, on=args.on, note=args.note
    )
    return Result(request, _request_text(request))


def _hold_place(ctx: Context, args: argparse.Namespace) -> Result:
    hold = privacy.place_hold(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        reason=args.reason,
        placed_on=args.placed_on,
        person_code=args.person,
        activity_code=args.activity,
    )
    return Result(hold, _hold_text(hold))


def _hold_release(ctx: Context, args: argparse.Namespace) -> Result:
    hold = privacy.release_hold(
        ctx.conn, ctx.require_actor(), args.code, on=args.on, note=args.note
    )
    return Result(hold, _hold_text(hold))


def _hold_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = privacy.list_holds(ctx.conn, status=args.status)
    return Result(
        rows,
        table(
            rows,
            [
                ("code", "Hold"),
                ("person_code", "Person"),
                ("activity_code", "Activity"),
                ("status", "Status"),
                ("placed_on", "Placed"),
                ("reason", "Reason"),
            ],
        ),
    )


def _disposal_record(ctx: Context, args: argparse.Namespace) -> Result:
    review = privacy.record_disposal_review(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        activity_code=args.activity,
        period_label=args.period_label,
        records_due=args.records_due,
        reviewed_on=args.reviewed_on,
        action=args.action,
        reason=args.reason,
        next_review_on=args.next_review_on,
        notes=args.notes,
    )
    return Result(
        review,
        f"{review['activity_code']} {review['period_label']}: {review['action']}"
        f" ({review['records_due']} records due).",
    )


def _disposal_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = privacy.list_disposal_reviews(ctx.conn, activity_code=args.activity)
    return Result(
        rows,
        table(
            rows,
            [
                ("code", "Review"),
                ("activity_code", "Activity"),
                ("period_label", "Period"),
                ("records_due", "Records due"),
                ("reviewed_on", "Reviewed"),
                ("action", "Action"),
                ("next_review_on", "Next review"),
            ],
        ),
    )


def _breach_add(ctx: Context, args: argparse.Namespace) -> Result:
    breach = privacy.create_breach(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        summary=args.summary,
        discovered_at=args.discovered_at,
        kind=args.kind,
        affected_count=args.affected_count,
        special_category=args.special_category,
        risk=args.risk,
        notes=args.notes,
    )
    return Result(breach, _breach_text(breach))


def _breach_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = privacy.list_breaches(ctx.conn, status=args.status)
    return Result(
        rows,
        table(
            rows,
            [
                ("code", "Breach"),
                ("kind", "Kind"),
                ("risk", "Risk"),
                ("status", "Status"),
                ("discovered_at", "Discovered"),
                ("regulator_deadline_at", "Deadline"),
                ("regulator_late", "Late"),
            ],
        ),
    )


def _breach_show(ctx: Context, args: argparse.Namespace) -> Result:
    breach = privacy.get_breach(ctx.conn, args.code)
    return Result(breach, _breach_text(breach))


def _breach_contain(ctx: Context, args: argparse.Namespace) -> Result:
    breach = privacy.contain_breach(ctx.conn, ctx.require_actor(), args.code, at=args.at)
    return Result(breach, _breach_text(breach))


def _breach_notify_regulator(ctx: Context, args: argparse.Namespace) -> Result:
    breach = privacy.notify_regulator(
        ctx.conn, ctx.require_actor(), args.code, at=args.at, reference=args.reference
    )
    return Result(breach, _breach_text(breach))


def _breach_notify_subjects(ctx: Context, args: argparse.Namespace) -> Result:
    breach = privacy.notify_subjects(ctx.conn, ctx.require_actor(), args.code, on=args.on)
    return Result(breach, _breach_text(breach))


def _breach_close(ctx: Context, args: argparse.Namespace) -> Result:
    breach = privacy.close_breach(
        ctx.conn,
        ctx.require_actor(),
        args.code,
        at=args.at,
        root_cause=args.root_cause,
        lessons=args.lessons,
    )
    return Result(breach, _breach_text(breach))


def _register(ctx: Context, args: argparse.Namespace) -> Result:
    rows = privacy.activity_register(ctx.conn, on=args.on)
    shown = [dict(row, gates_failing="; ".join(row["gates_failing"]) or "-") for row in rows]
    return Result(
        rows,
        table(
            shown,
            [
                ("activity_code", "Activity"),
                ("status", "Status"),
                ("lawful_basis", "Basis"),
                ("owner", "Owner"),
                ("processor_code", "Processor"),
                ("retention_months", "Retention mo"),
                ("gates_failing", "Gates failing"),
            ],
        ),
    )


def _overdue(ctx: Context, args: argparse.Namespace) -> Result:
    rows = privacy.overdue_requests(ctx.conn, on=args.on)
    return Result(
        rows,
        table(
            rows,
            [
                ("request_code", "Request"),
                ("person_code", "Person"),
                ("kind", "Kind"),
                ("status", "Status"),
                ("due_on", "Due"),
                ("days_late", "Days late"),
                ("extended", "Extended"),
            ],
        ),
        exit_code=1 if rows else 0,
    )


def _breach_clock(ctx: Context, args: argparse.Namespace) -> Result:
    rows = privacy.breach_clock(ctx.conn, now=args.now)
    return Result(
        rows,
        table(
            rows,
            [
                ("breach_code", "Breach"),
                ("status", "Status"),
                ("risk", "Risk"),
                ("regulator_deadline_at", "Deadline"),
                ("hours_left", "Hours left"),
                ("overdue", "Overdue"),
                ("contained", "Contained"),
            ],
        ),
        exit_code=1 if any(row["overdue"] for row in rows) else 0,
    )


def _consent_summary(ctx: Context, args: argparse.Namespace) -> Result:
    rows = privacy.consent_summary(ctx.conn, on=args.on)
    return Result(
        rows,
        table(
            rows,
            [
                ("purpose", "Purpose"),
                ("granted", "Granted"),
                ("withdrawn", "Withdrawn"),
                ("stale", "Stale"),
                ("suppressed", "Suppressed"),
                ("contactable", "Contactable"),
            ],
        ),
    )


def _processor_horizon(ctx: Context, args: argparse.Namespace) -> Result:
    rows = privacy.processor_horizon(ctx.conn, on=args.on, within_days=args.within_days)
    return Result(
        rows,
        table(
            rows,
            [
                ("kind", "Kind"),
                ("processor_code", "Processor"),
                ("vendor", "Vendor"),
                ("due_on", "Due"),
                ("days_until_due", "Days"),
                ("overdue", "Overdue"),
            ],
        ),
    )


def _retention_due(ctx: Context, args: argparse.Namespace) -> Result:
    rows = privacy.retention_due(ctx.conn, on=args.on)
    return Result(
        rows,
        table(
            rows,
            [
                ("activity_code", "Activity"),
                ("status", "Status"),
                ("retention_months", "Retention mo"),
                ("last_reviewed_on", "Last review"),
                ("last_action", "Last action"),
                ("next_review_on", "Next review"),
                ("never_reviewed", "Never reviewed"),
                ("days_overdue", "Days overdue"),
            ],
        ),
    )


def register(subparsers: Any) -> None:
    """Register the ``privacy`` command group."""
    group = add_group(subparsers, "privacy", "Privacy and data-protection governance")

    processor_add = add_command(group, "processor-add", "Record a processor", _processor_add)
    processor_add.add_argument("code")
    processor_add.add_argument("vendor")
    processor_add.add_argument("service")
    processor_add.add_argument("--country", default="GB")
    processor_add.add_argument(
        "--transfer-mechanism", choices=privacy.TRANSFER_MECHANISMS, default="none"
    )
    processor_add.add_argument("--sub-processors", type=int, default=0)
    processor_add.add_argument("--notes", default="")

    processor_list = add_command(group, "processor-list", "List processors", _processor_list)
    processor_list.add_argument("--status", choices=privacy.PROCESSOR_STATUSES)

    processor_show = add_command(group, "processor-show", "Show one processor", _processor_show)
    processor_show.add_argument("code")

    dpa = add_command(group, "dpa-status", "Move a processor DPA", _dpa_status)
    dpa.add_argument("code")
    dpa.add_argument("dpa_status", choices=privacy.DPA_STATUSES)
    dpa.add_argument("on")
    dpa.add_argument("--expires-on")
    dpa.add_argument("--review-due-on")

    processor_status = add_command(
        group, "processor-status", "Activate/suspend/retire a processor", _processor_status
    )
    processor_status.add_argument("code")
    processor_status.add_argument("status", choices=privacy.PROCESSOR_STATUSES)
    processor_status.add_argument("on")
    processor_status.add_argument("--note", default="")
    processor_status.add_argument("--transfer-mechanism", choices=privacy.TRANSFER_MECHANISMS)

    processor_review = add_command(
        group, "processor-review", "Record a processor review", _processor_review
    )
    processor_review.add_argument("code")
    processor_review.add_argument("on")
    processor_review.add_argument("--note", default="")

    activity_add = add_command(group, "activity-add", "Draft an activity", _activity_add)
    activity_add.add_argument("code")
    activity_add.add_argument("name")
    activity_add.add_argument("purpose")
    activity_add.add_argument("lawful_basis", choices=privacy.LAWFUL_BASES)
    activity_add.add_argument("data_categories", help="comma-separated categories")
    activity_add.add_argument("retention_months", type=int)
    activity_add.add_argument("owner")
    activity_add.add_argument("--special-category", action="store_true")
    activity_add.add_argument("--large-scale", action="store_true")
    activity_add.add_argument("--processor")
    activity_add.add_argument("--consent-purpose", choices=privacy.CONSENT_PURPOSES)
    activity_add.add_argument("--notes", default="")

    activity_list = add_command(group, "activity-list", "List activities", _activity_list)
    activity_list.add_argument("--status", choices=privacy.ACTIVITY_STATUSES)
    activity_list.add_argument("--lawful-basis", choices=privacy.LAWFUL_BASES)

    activity_show = add_command(group, "activity-show", "Show one activity", _activity_show)
    activity_show.add_argument("code")

    activity_processor = add_command(
        group, "activity-processor", "Link a draft activity to a processor", _activity_processor
    )
    activity_processor.add_argument("code")
    activity_processor.add_argument("--processor")
    activity_processor.add_argument("--clear", action="store_true")

    activity_check = add_command(
        group, "activity-check", "Do an activity's gates pass?", _activity_check
    )
    activity_check.add_argument("code")
    activity_check.add_argument("on")

    activity_activate = add_command(
        group, "activity-activate", "Activate an activity", _activity_activate
    )
    activity_activate.add_argument("code")
    activity_activate.add_argument("on")

    activity_retire = add_command(group, "activity-retire", "Retire an activity", _activity_retire)
    activity_retire.add_argument("code")
    activity_retire.add_argument("on")
    activity_retire.add_argument("--note", default="")

    retention_for = add_command(
        group, "retention-for", "When a record falls due", _retention_due_for
    )
    retention_for.add_argument("code")
    retention_for.add_argument("created_on")

    dpia_add = add_command(group, "dpia-add", "Draft a DPIA", _dpia_add)
    dpia_add.add_argument("code")
    dpia_add.add_argument("activity")
    dpia_add.add_argument("--author")
    dpia_add.add_argument("--risk-level", choices=privacy.RISK_LEVELS, default="medium")
    dpia_add.add_argument("--mitigations", default="")

    dpia_list = add_command(group, "dpia-list", "List DPIAs", _dpia_list)
    dpia_list.add_argument("--activity")
    dpia_list.add_argument("--status", choices=privacy.DPIA_STATUSES)

    dpia_show = add_command(group, "dpia-show", "Show one DPIA", _dpia_show)
    dpia_show.add_argument("code")

    dpia_submit = add_command(group, "dpia-submit", "Submit a DPIA", _dpia_submit)
    dpia_submit.add_argument("code")
    dpia_submit.add_argument("on")
    dpia_submit.add_argument("--mitigations")

    dpia_decide = add_command(group, "dpia-decide", "Approve/reject a DPIA", _dpia_decide)
    dpia_decide.add_argument("code")
    dpia_decide.add_argument("outcome", choices=("approved", "rejected"))
    dpia_decide.add_argument("on")
    dpia_decide.add_argument("--note", default="")

    consent_grant = add_command(group, "consent-grant", "Grant/refresh consent", _consent_grant)
    consent_grant.add_argument("person")
    consent_grant.add_argument("purpose", choices=privacy.CONSENT_PURPOSES)
    consent_grant.add_argument("source")
    consent_grant.add_argument("captured_on")

    consent_withdraw = add_command(group, "consent-withdraw", "Withdraw consent", _consent_withdraw)
    consent_withdraw.add_argument("person")
    consent_withdraw.add_argument("purpose", choices=privacy.CONSENT_PURPOSES)
    consent_withdraw.add_argument("on")
    consent_withdraw.add_argument("--note", default="")

    consent_list = add_command(group, "consent-list", "List consents", _consent_list)
    consent_list.add_argument("--person")
    consent_list.add_argument("--purpose", choices=privacy.CONSENT_PURPOSES)
    consent_list.add_argument("--status", choices=privacy.CONSENT_STATUSES)

    suppression_add = add_command(
        group, "suppression-add", "Suppress a contact value", _suppression_add
    )
    suppression_add.add_argument("channel", choices=privacy.SUPPRESSION_CHANNELS)
    suppression_add.add_argument("value")
    suppression_add.add_argument("reason", choices=privacy.SUPPRESSION_REASONS)
    suppression_add.add_argument("added_on")
    suppression_add.add_argument("--notes", default="")

    suppression_lift = add_command(
        group, "suppression-lift", "Lift a suppression entry", _suppression_lift
    )
    suppression_lift.add_argument("channel", choices=privacy.SUPPRESSION_CHANNELS)
    suppression_lift.add_argument("value")
    suppression_lift.add_argument("on")
    suppression_lift.add_argument("--note", required=True)

    suppression_list = add_command(
        group, "suppression-list", "List suppression entries", _suppression_list
    )
    suppression_list.add_argument("--channel", choices=privacy.SUPPRESSION_CHANNELS)
    suppression_list.add_argument("--status", choices=("active", "lifted"))

    suppression_check = add_command(
        group, "suppression-check", "Is a value suppressed?", _suppression_check
    )
    suppression_check.add_argument("channel", choices=privacy.SUPPRESSION_CHANNELS)
    suppression_check.add_argument("value")

    can_contact = add_command(group, "can-contact", "May we contact a person?", _can_contact)
    can_contact.add_argument("person")
    can_contact.add_argument("purpose", choices=privacy.CONSENT_PURPOSES)
    can_contact.add_argument("on")
    can_contact.add_argument("--value")

    request_add = add_command(group, "request-add", "Log a subject request", _request_add)
    request_add.add_argument("code")
    request_add.add_argument("person")
    request_add.add_argument("kind", choices=privacy.REQUEST_KINDS)
    request_add.add_argument("received_on")
    request_add.add_argument("--hold-reason", default="")
    request_add.add_argument("--notes", default="")

    request_list = add_command(group, "request-list", "List subject requests", _request_list)
    request_list.add_argument("--person")
    request_list.add_argument("--kind", choices=privacy.REQUEST_KINDS)
    request_list.add_argument("--status", choices=privacy.REQUEST_STATUSES)

    request_show = add_command(group, "request-show", "Show one request", _request_show)
    request_show.add_argument("code")

    request_verify = add_command(
        group, "request-verify", "Verify requester identity", _request_verify
    )
    request_verify.add_argument("code")
    request_verify.add_argument("on")
    request_verify.add_argument("method")

    request_start = add_command(group, "request-start", "Start a request", _request_start)
    request_start.add_argument("code")
    request_start.add_argument("on")

    request_extend = add_command(
        group, "request-extend", "Extend a request by 60 days", _request_extend
    )
    request_extend.add_argument("code")
    request_extend.add_argument("on")
    request_extend.add_argument("--reason", required=True)

    request_fee = add_command(group, "request-fee", "Charge/waive a request fee", _request_fee)
    request_fee.add_argument("code")
    request_fee.add_argument("fee")
    request_fee.add_argument("--manifestly-unfounded", action="store_true")
    request_fee.add_argument("--waived", action="store_true")

    request_fee_pay = add_command(group, "request-fee-pay", "Record fee payment", _request_fee_pay)
    request_fee_pay.add_argument("code")
    request_fee_pay.add_argument("on")

    request_fulfil = add_command(group, "request-fulfil", "Fulfil a request", _request_fulfil)
    request_fulfil.add_argument("code")
    request_fulfil.add_argument("on")
    request_fulfil.add_argument("response_summary")
    request_fulfil.add_argument("--records-affected", type=int, default=0)

    request_refuse = add_command(group, "request-refuse", "Refuse a request", _request_refuse)
    request_refuse.add_argument("code")
    request_refuse.add_argument("on")
    request_refuse.add_argument("--grounds", required=True)

    request_withdraw = add_command(
        group, "request-withdraw", "Withdraw a request", _request_withdraw
    )
    request_withdraw.add_argument("code")
    request_withdraw.add_argument("on")
    request_withdraw.add_argument("--note", default="")

    hold_place = add_command(group, "hold-place", "Place a legal hold", _hold_place)
    hold_place.add_argument("code")
    hold_place.add_argument("reason")
    hold_place.add_argument("placed_on")
    hold_place.add_argument("--person")
    hold_place.add_argument("--activity")

    hold_release = add_command(group, "hold-release", "Release a legal hold", _hold_release)
    hold_release.add_argument("code")
    hold_release.add_argument("on")
    hold_release.add_argument("--note", required=True)

    hold_list = add_command(group, "hold-list", "List legal holds", _hold_list)
    hold_list.add_argument("--status", choices=privacy.HOLD_STATUSES)

    disposal = add_command(group, "disposal-record", "Record a disposal review", _disposal_record)
    disposal.add_argument("code")
    disposal.add_argument("activity")
    disposal.add_argument("period_label")
    disposal.add_argument("records_due", type=int)
    disposal.add_argument("reviewed_on")
    disposal.add_argument("action", choices=privacy.DISPOSAL_ACTIONS)
    disposal.add_argument("--reason", default="")
    disposal.add_argument("--next-review-on")
    disposal.add_argument("--notes", default="")

    disposal_list = add_command(group, "disposal-list", "List disposal reviews", _disposal_list)
    disposal_list.add_argument("--activity")

    breach_add = add_command(group, "breach-add", "Open a breach record", _breach_add)
    breach_add.add_argument("code")
    breach_add.add_argument("summary")
    breach_add.add_argument("discovered_at")
    breach_add.add_argument("kind", choices=privacy.BREACH_KINDS)
    breach_add.add_argument("--affected-count", type=int, default=0)
    breach_add.add_argument("--special-category", action="store_true")
    breach_add.add_argument("--risk", choices=privacy.RISK_LEVELS, default="medium")
    breach_add.add_argument("--notes", default="")

    breach_list = add_command(group, "breach-list", "List breaches", _breach_list)
    breach_list.add_argument("--status", choices=privacy.BREACH_STATUSES)

    breach_show = add_command(group, "breach-show", "Show one breach", _breach_show)
    breach_show.add_argument("code")

    breach_contain = add_command(group, "breach-contain", "Contain a breach", _breach_contain)
    breach_contain.add_argument("code")
    breach_contain.add_argument("at")

    breach_notify = add_command(
        group, "breach-notify-regulator", "Notify the regulator", _breach_notify_regulator
    )
    breach_notify.add_argument("code")
    breach_notify.add_argument("at")
    breach_notify.add_argument("--reference", default="")

    breach_subjects = add_command(
        group, "breach-notify-subjects", "Tell affected people", _breach_notify_subjects
    )
    breach_subjects.add_argument("code")
    breach_subjects.add_argument("on")

    breach_close = add_command(group, "breach-close", "Close a breach", _breach_close)
    breach_close.add_argument("code")
    breach_close.add_argument("at")
    breach_close.add_argument("--root-cause", required=True)
    breach_close.add_argument("--lessons", required=True)

    register_cmd = add_command(group, "register", "Record of processing", _register)
    register_cmd.add_argument("on")

    overdue = add_command(group, "overdue-requests", "Overdue subject requests", _overdue)
    overdue.add_argument("on")

    clock = add_command(group, "breach-clock", "Breach regulator clock", _breach_clock)
    clock.add_argument("now")

    summary = add_command(group, "consent-summary", "Consent summary by purpose", _consent_summary)
    summary.add_argument("on")

    horizon = add_command(group, "processor-horizon", "DPA/review horizon", _processor_horizon)
    horizon.add_argument("on")
    horizon.add_argument("--within-days", type=int, default=90)

    retention = add_command(group, "retention-due", "Disposal reviews due", _retention_due)
    retention.add_argument("on")
