"""CLI commands for grants and funding agreements."""

from __future__ import annotations

import argparse
from typing import Any

from cuelight import grants
from cuelight.cli_common import Context, Result, add_command, add_group
from cuelight.render import key_values, table
from cuelight.validation import format_bp, format_cents, parse_cents, parse_percent_bp


def _money(row: dict[str, Any], *keys: str) -> dict[str, Any]:
    shown = dict(row)
    for key in keys:
        if shown.get(key) is not None:
            shown[key] = format_cents(int(shown[key]))
    return shown


def _funder_text(funder: dict[str, Any]) -> str:
    return key_values(
        funder,
        [
            ("code", "Funder"),
            ("name", "Name"),
            ("kind", "Kind"),
            ("status", "Status"),
            ("contact_name", "Contact"),
            ("contact_email", "Email"),
            ("programmes", "Programmes"),
            ("applications", "Applications"),
            ("awards", "Awards"),
        ],
    )


def _programme_text(programme: dict[str, Any]) -> str:
    shown = _money(programme, "min_award_cents", "max_award_cents", "live_requested_cents")
    shown["match"] = format_bp(int(programme["match_bp"]))
    return key_values(
        shown,
        [
            ("code", "Programme"),
            ("title", "Title"),
            ("funder_code", "Funder"),
            ("kind", "Kind"),
            ("status", "Status"),
            ("opens_on", "Opens"),
            ("deadline_on", "Deadline"),
            ("decision_on", "Decision"),
            ("min_award_cents", "Minimum award"),
            ("max_award_cents", "Maximum award"),
            ("match", "Match required"),
            ("min_score", "Minimum score"),
            ("applications", "Applications"),
            ("live_requested_cents", "Live requested"),
        ],
    )


def _application_text(application: dict[str, Any]) -> str:
    shown = _money(
        application,
        "requested_cents",
        "total_project_cents",
        "match_pledged_cents",
        "required_match_cents",
        "match_shortfall_cents",
        "unfunded_cents",
        "awarded_cents",
    )
    return key_values(
        shown,
        [
            ("code", "Application"),
            ("title", "Title"),
            ("programme_code", "Programme"),
            ("funder_code", "Funder"),
            ("production_code", "Production"),
            ("status", "Status"),
            ("requested_cents", "Requested"),
            ("total_project_cents", "Total project"),
            ("match_pledged_cents", "Match pledged"),
            ("required_match_cents", "Match required"),
            ("match_shortfall_cents", "Match shortfall"),
            ("unfunded_cents", "Unfunded"),
            ("submitted_on", "Submitted"),
            ("assessor", "Assessor"),
            ("score", "Score"),
            ("recommendation", "Recommendation"),
            ("award_code", "Award"),
            ("awarded_cents", "Awarded"),
        ],
    )


def _award_text(award: dict[str, Any]) -> str:
    shown = _money(
        award,
        "awarded_cents",
        "paid_cents",
        "claimed_cents",
        "scheduled_cents",
        "verified_spend_cents",
        "match_required_cents",
        "counted_match_cents",
        "match_shortfall_cents",
        "unspent_paid_cents",
        "clawback_outstanding_cents",
    )
    shown["match_rate"] = format_bp(int(award["match_bp"]))
    return key_values(
        shown,
        [
            ("code", "Award"),
            ("application_code", "Application"),
            ("programme_code", "Programme"),
            ("funder_code", "Funder"),
            ("production_code", "Production"),
            ("status", "Status"),
            ("awarded_cents", "Awarded"),
            ("paid_cents", "Paid"),
            ("claimed_cents", "Claimed"),
            ("scheduled_cents", "Scheduled"),
            ("verified_spend_cents", "Verified spend"),
            ("unspent_paid_cents", "Unspent paid"),
            ("match_rate", "Match rate"),
            ("match_required_cents", "Match required"),
            ("counted_match_cents", "Match counted"),
            ("match_shortfall_cents", "Match shortfall"),
            ("clawback_outstanding_cents", "Clawback outstanding"),
            ("starts_on", "Starts"),
            ("ends_on", "Ends"),
            ("accept_by_on", "Accept by"),
            ("conditions_pending", "Conditions pending"),
            ("reports_outstanding", "Reports outstanding"),
        ],
    )


def _split(value: str | None) -> tuple[str, ...]:
    if not value:
        return ()
    return tuple(part.strip() for part in value.split(",") if part.strip())


# ------------------------------------------------------------------- funders


def _funder_add(ctx: Context, args: argparse.Namespace) -> Result:
    funder = grants.create_funder(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        name=args.name,
        kind=args.kind,
        contact_name=args.contact_name,
        contact_email=args.contact_email,
        notes=args.notes,
    )
    return Result(funder, _funder_text(funder))


def _funder_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = grants.list_funders(ctx.conn, kind=args.kind, status=args.status)
    return Result(
        rows,
        table(
            rows,
            [
                ("code", "Funder"),
                ("name", "Name"),
                ("kind", "Kind"),
                ("status", "Status"),
                ("programmes", "Programmes"),
                ("awards", "Awards"),
            ],
        ),
    )


def _funder_show(ctx: Context, args: argparse.Namespace) -> Result:
    funder = grants.get_funder(ctx.conn, args.code)
    return Result(funder, _funder_text(funder))


def _funder_status(ctx: Context, args: argparse.Namespace) -> Result:
    funder = grants.set_funder_status(
        ctx.conn, ctx.require_actor(), args.code, args.status, on=args.on, note=args.note
    )
    return Result(funder, _funder_text(funder))


# ---------------------------------------------------------------- programmes


def _programme_add(ctx: Context, args: argparse.Namespace) -> Result:
    programme = grants.create_programme(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        funder_code=args.funder,
        title=args.title,
        kind=args.kind,
        opens_on=args.opens_on,
        deadline_on=args.deadline_on,
        min_award_cents=parse_cents(args.min_award, "min_award"),
        max_award_cents=parse_cents(args.max_award, "max_award"),
        match_bp=parse_percent_bp(args.match_percent, "match_percent"),
        min_score=args.min_score,
        decision_on=args.decision_on,
        eligibility=args.eligibility,
        notes=args.notes,
    )
    return Result(programme, _programme_text(programme))


def _programme_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = grants.list_programmes(
        ctx.conn, funder_code=args.funder, kind=args.kind, status=args.status
    )
    shown = [{**_money(r, "max_award_cents"), "match": format_bp(int(r["match_bp"]))} for r in rows]
    return Result(
        rows,
        table(
            shown,
            [
                ("code", "Programme"),
                ("title", "Title"),
                ("funder_code", "Funder"),
                ("kind", "Kind"),
                ("status", "Status"),
                ("deadline_on", "Deadline"),
                ("max_award_cents", "Maximum"),
                ("match", "Match"),
                ("applications", "Applications"),
            ],
        ),
    )


def _programme_show(ctx: Context, args: argparse.Namespace) -> Result:
    programme = grants.get_programme(ctx.conn, args.code)
    return Result(programme, _programme_text(programme))


def _programme_status(ctx: Context, args: argparse.Namespace) -> Result:
    programme = grants.set_programme_status(
        ctx.conn, ctx.require_actor(), args.code, args.status, on=args.on, note=args.note
    )
    text = _programme_text(programme)
    if programme.get("withdrawn_applications"):
        text += f"\nWithdrawn applications: {programme['withdrawn_applications']}"
    return Result(programme, text)


# --------------------------------------------------------------- applications


def _application_add(ctx: Context, args: argparse.Namespace) -> Result:
    application = grants.create_application(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        programme_code=args.programme,
        title=args.title,
        requested_cents=parse_cents(args.requested, "requested"),
        total_project_cents=parse_cents(args.total, "total"),
        match_pledged_cents=parse_cents(args.match_pledged, "match_pledged"),
        production_code=args.production,
        summary=args.summary,
        notes=args.notes,
    )
    return Result(application, _application_text(application))


def _application_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = grants.list_applications(
        ctx.conn,
        programme_code=args.programme,
        status=args.status,
        production_code=args.production,
    )
    shown = [_money(r, "requested_cents", "match_shortfall_cents") for r in rows]
    return Result(
        rows,
        table(
            shown,
            [
                ("code", "Application"),
                ("title", "Title"),
                ("programme_code", "Programme"),
                ("status", "Status"),
                ("requested_cents", "Requested"),
                ("match_shortfall_cents", "Match shortfall"),
                ("score", "Score"),
            ],
        ),
    )


def _application_show(ctx: Context, args: argparse.Namespace) -> Result:
    application = grants.get_application(ctx.conn, args.code)
    return Result(application, _application_text(application))


def _application_update(ctx: Context, args: argparse.Namespace) -> Result:
    application = grants.update_application(
        ctx.conn,
        ctx.require_actor(),
        args.code,
        requested_cents=parse_cents(args.requested, "requested") if args.requested else None,
        total_project_cents=parse_cents(args.total, "total") if args.total else None,
        match_pledged_cents=(
            parse_cents(args.match_pledged, "match_pledged") if args.match_pledged else None
        ),
        title=args.title,
        summary=args.summary,
    )
    return Result(application, _application_text(application))


def _eligibility(ctx: Context, args: argparse.Namespace) -> Result:
    answer = grants.check_eligibility(ctx.conn, args.code, on=args.on)
    if answer["eligible"]:
        text = f"{answer['application_code']} is eligible to submit on {answer['on']}."
        return Result(answer, text)
    reasons = "; ".join(str(r) for r in answer["reasons"])
    return Result(answer, f"{answer['application_code']} is not eligible: {reasons}.", exit_code=1)


def _application_action(ctx: Context, args: argparse.Namespace) -> Result:
    actor = ctx.require_actor()
    if args.action == "submit":
        application = grants.submit_application(ctx.conn, actor, args.code, on=args.on)
    elif args.action == "withdraw":
        application = grants.withdraw_application(
            ctx.conn, actor, args.code, on=args.on, note=args.note or ""
        )
    else:
        application = grants.reject_application(
            ctx.conn, actor, args.code, on=args.on, note=args.note or ""
        )
    return Result(application, _application_text(application))


def _application_assess(ctx: Context, args: argparse.Namespace) -> Result:
    application = grants.assess_application(
        ctx.conn,
        ctx.require_actor(),
        args.code,
        on=args.on,
        assessor=args.assessor,
        score=args.score,
        recommendation=args.recommendation,
        note=args.note,
    )
    return Result(application, _application_text(application))


# --------------------------------------------------------------------- awards


def _award_offer(ctx: Context, args: argparse.Namespace) -> Result:
    award = grants.award_application(
        ctx.conn,
        ctx.require_actor(),
        args.application,
        code=args.code,
        awarded_cents=parse_cents(args.amount, "amount"),
        awarded_on=args.awarded_on,
        starts_on=args.starts_on,
        ends_on=args.ends_on,
        accept_by_on=args.accept_by,
        conditions=args.conditions,
        notes=args.notes,
    )
    return Result(award, _award_text(award))


def _award_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = grants.list_awards(
        ctx.conn, status=args.status, funder_code=args.funder, programme_code=args.programme
    )
    shown = [_money(r, "awarded_cents", "paid_cents", "match_shortfall_cents") for r in rows]
    return Result(
        rows,
        table(
            shown,
            [
                ("code", "Award"),
                ("funder_code", "Funder"),
                ("programme_code", "Programme"),
                ("status", "Status"),
                ("awarded_cents", "Awarded"),
                ("paid_cents", "Paid"),
                ("match_shortfall_cents", "Match shortfall"),
                ("ends_on", "Ends"),
            ],
        ),
    )


def _award_show(ctx: Context, args: argparse.Namespace) -> Result:
    award = grants.get_award(ctx.conn, args.code)
    return Result(award, _award_text(award))


def _award_action(ctx: Context, args: argparse.Namespace) -> Result:
    actor = ctx.require_actor()
    if args.action == "accept":
        award = grants.accept_award(ctx.conn, actor, args.code, on=args.on)
    elif args.action == "decline":
        award = grants.decline_award(ctx.conn, actor, args.code, on=args.on, note=args.note)
    elif args.action == "close":
        award = grants.close_award(ctx.conn, actor, args.code, on=args.on, note=args.note)
    else:
        award = grants.set_award_status(
            ctx.conn, actor, args.code, args.action, on=args.on, note=args.note
        )
    return Result(award, _award_text(award))


# ------------------------------------------------------- conditions/milestones


def _condition_add(ctx: Context, args: argparse.Namespace) -> Result:
    condition = grants.add_condition(
        ctx.conn,
        ctx.require_actor(),
        args.award,
        title=args.title,
        kind=args.kind,
        due_on=args.due_on,
        notes=args.notes,
    )
    return Result(
        condition,
        f"Condition #{condition['id']} ({condition['kind']}) on {condition['award_code']}"
        f" due {condition['due_on']}: {condition['title']}",
    )


def _condition_decide(ctx: Context, args: argparse.Namespace) -> Result:
    condition = grants.decide_condition(
        ctx.conn,
        ctx.require_actor(),
        args.condition_id,
        outcome=args.outcome,
        on=args.on,
        evidence=args.evidence,
    )
    return Result(
        condition,
        f"Condition #{condition['id']} on {condition['award_code']}" f" is {condition['status']}.",
    )


def _condition_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = grants.list_conditions(ctx.conn, args.award, status=args.status)
    return Result(
        rows,
        table(
            rows,
            [
                ("id", "ID"),
                ("kind", "Kind"),
                ("title", "Condition"),
                ("due_on", "Due"),
                ("status", "Status"),
                ("decided_on", "Decided"),
            ],
        ),
    )


def _milestone_add(ctx: Context, args: argparse.Namespace) -> Result:
    milestone = grants.add_milestone(
        ctx.conn,
        ctx.require_actor(),
        args.award,
        code=args.code,
        title=args.title,
        due_on=args.due_on,
        notes=args.notes,
    )
    return Result(
        milestone,
        f"Milestone {milestone['code']} (#{milestone['id']}) on"
        f" {milestone['award_code']} due {milestone['due_on']}: {milestone['title']}",
    )


def _milestone_decide(ctx: Context, args: argparse.Namespace) -> Result:
    milestone = grants.decide_milestone(
        ctx.conn,
        ctx.require_actor(),
        args.milestone_id,
        outcome=args.outcome,
        on=args.on,
        evidence=args.evidence,
    )
    return Result(
        milestone,
        f"Milestone {milestone['code']} on {milestone['award_code']}" f" is {milestone['status']}.",
    )


def _milestone_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = grants.list_milestones(ctx.conn, args.award, status=args.status)
    return Result(
        rows,
        table(
            rows,
            [
                ("id", "ID"),
                ("code", "Milestone"),
                ("title", "Title"),
                ("due_on", "Due"),
                ("status", "Status"),
                ("decided_on", "Decided"),
            ],
        ),
    )


# ------------------------------------------------------------------- tranches


def _tranche_table(rows: list[dict[str, Any]]) -> str:
    shown = []
    for row in rows:
        entry = _money(row, "amount_cents")
        entry["share"] = format_bp(int(row["share_bp"])) if row["share_bp"] is not None else "-"
        shown.append(entry)
    return table(
        shown,
        [
            ("id", "ID"),
            ("sequence", "Seq"),
            ("label", "Tranche"),
            ("amount_cents", "Amount"),
            ("share", "Share"),
            ("milestone_code", "Milestone"),
            ("status", "Status"),
            ("claimed_on", "Claimed"),
            ("paid_on", "Paid"),
        ],
    )


def _tranches_schedule(ctx: Context, args: argparse.Namespace) -> Result:
    shares = (
        tuple(parse_percent_bp(p, "shares") for p in _split(args.shares)) if args.shares else None
    )
    amounts = (
        tuple(parse_cents(p, "amounts") for p in _split(args.amounts)) if args.amounts else None
    )
    milestones: tuple[str | None, ...] = tuple(
        None if p in ("-", "none") else p for p in _split(args.milestones)
    )
    rows = grants.schedule_tranches(
        ctx.conn,
        ctx.require_actor(),
        args.award,
        shares_bp=shares,
        amounts_cents=amounts,
        labels=_split(args.labels),
        milestone_codes=milestones,
    )
    return Result(rows, _tranche_table(rows))


def _tranche_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = grants.list_tranches(ctx.conn, args.award, status=args.status)
    return Result(rows, _tranche_table(rows))


def _tranche_action(ctx: Context, args: argparse.Namespace) -> Result:
    actor = ctx.require_actor()
    if args.action == "claim":
        tranche = grants.claim_tranche(ctx.conn, actor, args.tranche_id, on=args.on)
    elif args.action == "pay":
        tranche = grants.pay_tranche(
            ctx.conn, actor, args.tranche_id, on=args.on, reference=args.reference
        )
    else:
        tranche = grants.set_tranche_status(
            ctx.conn, actor, args.tranche_id, args.action, on=args.on, note=args.note
        )
    return Result(
        tranche,
        f"Tranche {tranche['sequence']} on {tranche['award_code']}"
        f" ({format_cents(int(tranche['amount_cents']))}) is {tranche['status']}.",
    )


# --------------------------------------------------------- spend and match


def _spend_add(ctx: Context, args: argparse.Namespace) -> Result:
    spend = grants.record_spend(
        ctx.conn,
        ctx.require_actor(),
        args.award,
        code=args.code,
        spent_on=args.spent_on,
        amount_cents=parse_cents(args.amount, "amount"),
        category=args.category,
        description=args.description,
        evidence_reference=args.evidence,
    )
    return Result(
        spend,
        f"Spend {spend['code']} {format_cents(int(spend['amount_cents']))}"
        f" on {spend['award_code']} submitted for verification.",
    )


def _spend_decide(ctx: Context, args: argparse.Namespace) -> Result:
    spend = grants.decide_spend(
        ctx.conn,
        ctx.require_actor(),
        args.code,
        outcome=args.outcome,
        on=args.on,
        note=args.note,
    )
    return Result(spend, f"Spend {spend['code']} is {spend['status']}.")


def _spend_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = grants.list_spend(ctx.conn, args.award, status=args.status, category=args.category)
    shown = [_money(r, "amount_cents") for r in rows]
    return Result(
        rows,
        table(
            shown,
            [
                ("code", "Spend"),
                ("spent_on", "Spent"),
                ("category", "Category"),
                ("amount_cents", "Amount"),
                ("status", "Status"),
                ("submitted_by", "By"),
            ],
        ),
    )


def _match_add(ctx: Context, args: argparse.Namespace) -> Result:
    match = grants.record_match(
        ctx.conn,
        ctx.require_actor(),
        args.award,
        code=args.code,
        source=args.source,
        kind=args.kind,
        amount_cents=parse_cents(args.amount, "amount"),
        pledged_on=args.pledged_on,
        notes=args.notes,
    )
    return Result(
        match,
        f"Match {match['code']} {format_cents(int(match['amount_cents']))}"
        f" ({match['kind']}) pledged to {match['award_code']}.",
    )


def _match_advance(ctx: Context, args: argparse.Namespace) -> Result:
    match = grants.advance_match(
        ctx.conn,
        ctx.require_actor(),
        args.code,
        outcome=args.outcome,
        on=args.on,
        note=args.note,
    )
    return Result(match, f"Match {match['code']} is {match['status']}.")


def _match_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = grants.list_match(ctx.conn, args.award, status=args.status, kind=args.kind)
    shown = [_money(r, "amount_cents") for r in rows]
    return Result(
        rows,
        table(
            shown,
            [
                ("code", "Match"),
                ("source", "Source"),
                ("kind", "Kind"),
                ("amount_cents", "Amount"),
                ("status", "Status"),
                ("pledged_on", "Pledged"),
            ],
        ),
    )


# -------------------------------------------------------------------- reports


def _report_schedule(ctx: Context, args: argparse.Namespace) -> Result:
    report = grants.schedule_report(
        ctx.conn,
        ctx.require_actor(),
        args.award,
        code=args.code,
        kind=args.kind,
        due_on=args.due_on,
        period_starts_on=args.period_starts,
        period_ends_on=args.period_ends,
        notes=args.notes,
    )
    return Result(
        report,
        f"Report {report['code']} ({report['kind']}) on {report['award_code']}"
        f" due {report['due_on']}.",
    )


def _report_action(ctx: Context, args: argparse.Namespace) -> Result:
    actor = ctx.require_actor()
    if args.action == "submit":
        report = grants.submit_report(ctx.conn, actor, args.code, on=args.on)
        late = int(report["late_days"])
        suffix = f" ({late} day(s) late)" if late else ""
        return Result(report, f"Report {report['code']} submitted{suffix}.")
    report = grants.decide_report(
        ctx.conn, actor, args.code, outcome=args.action, on=args.on, note=args.note
    )
    return Result(report, f"Report {report['code']} is {report['status']}.")


def _report_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = grants.list_reports(
        ctx.conn,
        args.award,
        status=args.status,
        kind=args.kind,
        overdue_on=args.overdue_on,
    )
    return Result(
        rows,
        table(
            rows,
            [
                ("code", "Report"),
                ("award_code", "Award"),
                ("kind", "Kind"),
                ("due_on", "Due"),
                ("status", "Status"),
                ("submitted_on", "Submitted"),
                ("late_days", "Late days"),
            ],
        ),
    )


# ----------------------------------------------------------------- variations


def _variation_request(ctx: Context, args: argparse.Namespace) -> Result:
    variation = grants.request_variation(
        ctx.conn,
        ctx.require_actor(),
        args.award,
        kind=args.kind,
        on=args.on,
        reason=args.reason,
        new_amount_cents=parse_cents(args.new_amount, "new_amount") if args.new_amount else None,
        new_ends_on=args.new_ends,
        new_match_bp=(
            parse_percent_bp(args.new_match_percent, "new_match_percent")
            if args.new_match_percent
            else None
        ),
        scope_note=args.scope_note,
    )
    return Result(
        variation,
        f"Variation #{variation['id']} ({variation['kind']}) requested"
        f" on {variation['award_code']}.",
    )


def _variation_decide(ctx: Context, args: argparse.Namespace) -> Result:
    variation = grants.decide_variation(
        ctx.conn,
        ctx.require_actor(),
        args.variation_id,
        outcome=args.outcome,
        on=args.on,
        note=args.note,
    )
    return Result(
        variation,
        f"Variation #{variation['id']} on {variation['award_code']}" f" is {variation['status']}.",
    )


def _variation_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = grants.list_variations(ctx.conn, args.award, status=args.status)
    shown = [_money(r, "old_amount_cents", "new_amount_cents") for r in rows]
    return Result(
        rows,
        table(
            shown,
            [
                ("id", "ID"),
                ("kind", "Kind"),
                ("status", "Status"),
                ("requested_on", "Requested"),
                ("old_amount_cents", "Old amount"),
                ("new_amount_cents", "New amount"),
                ("new_ends_on", "New end"),
            ],
        ),
    )


# ------------------------------------------------------------------- clawback


def _clawback_demand(ctx: Context, args: argparse.Namespace) -> Result:
    clawback = grants.demand_clawback(
        ctx.conn,
        ctx.require_actor(),
        args.award,
        code=args.code,
        amount_cents=parse_cents(args.amount, "amount"),
        reason=args.reason,
        demanded_on=args.demanded_on,
        due_on=args.due_on,
        notes=args.notes,
    )
    return Result(
        clawback,
        f"Clawback {clawback['code']} {format_cents(int(clawback['amount_cents']))}"
        f" demanded on {clawback['award_code']}, due {clawback['due_on']}.",
    )


def _clawback_repay(ctx: Context, args: argparse.Namespace) -> Result:
    clawback = grants.repay_clawback(
        ctx.conn,
        ctx.require_actor(),
        args.code,
        amount_cents=parse_cents(args.amount, "amount"),
        paid_on=args.paid_on,
        reference=args.reference,
    )
    return Result(
        clawback,
        f"Clawback {clawback['code']} is {clawback['status']};"
        f" outstanding {format_cents(int(clawback['outstanding_cents']))}.",
    )


def _clawback_settle(ctx: Context, args: argparse.Namespace) -> Result:
    clawback = grants.settle_clawback(
        ctx.conn,
        ctx.require_actor(),
        args.code,
        outcome=args.outcome,
        on=args.on,
        note=args.note,
    )
    return Result(clawback, f"Clawback {clawback['code']} is {clawback['status']}.")


def _clawback_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = grants.list_clawbacks(
        ctx.conn, args.award, status=args.status, overdue_on=args.overdue_on
    )
    shown = [_money(r, "amount_cents", "repaid_cents", "outstanding_cents") for r in rows]
    return Result(
        rows,
        table(
            shown,
            [
                ("code", "Clawback"),
                ("award_code", "Award"),
                ("reason", "Reason"),
                ("amount_cents", "Demanded"),
                ("repaid_cents", "Repaid"),
                ("outstanding_cents", "Outstanding"),
                ("status", "Status"),
                ("due_on", "Due"),
            ],
        ),
    )


# -------------------------------------------------------------------- reports


def _pipeline(ctx: Context, _args: argparse.Namespace) -> Result:
    rows = grants.pipeline_report(ctx.conn)
    shown = [_money(r, "requested_cents") for r in rows]
    return Result(
        rows,
        table(
            shown,
            [
                ("programme_code", "Programme"),
                ("funder_code", "Funder"),
                ("status", "Status"),
                ("applications", "Applications"),
                ("requested_cents", "Requested"),
                ("average_score", "Avg score"),
            ],
        ),
    )


def _portfolio(ctx: Context, _args: argparse.Namespace) -> Result:
    rows = grants.portfolio_report(ctx.conn)
    shown = [
        _money(
            r, "awarded_cents", "paid_cents", "match_shortfall_cents", "clawback_outstanding_cents"
        )
        for r in rows
    ]
    return Result(
        rows,
        table(
            shown,
            [
                ("award_code", "Award"),
                ("funder_code", "Funder"),
                ("status", "Status"),
                ("awarded_cents", "Awarded"),
                ("paid_cents", "Paid"),
                ("match_shortfall_cents", "Match shortfall"),
                ("clawback_outstanding_cents", "Clawback out"),
                ("ends_on", "Ends"),
            ],
        ),
    )


def _obligations(ctx: Context, args: argparse.Namespace) -> Result:
    rows = grants.obligations_report(ctx.conn, on=args.on, within_days=args.within_days)
    return Result(
        rows,
        table(
            rows,
            [
                ("kind", "Kind"),
                ("award_code", "Award"),
                ("label", "Obligation"),
                ("due_on", "Due"),
                ("days_until_due", "Days"),
                ("overdue", "Overdue"),
            ],
        ),
    )


def _funders_report(ctx: Context, _args: argparse.Namespace) -> Result:
    rows = grants.funder_summary(ctx.conn)
    shown = [_money(r, "awarded_cents", "paid_cents", "clawback_outstanding_cents") for r in rows]
    return Result(
        rows,
        table(
            shown,
            [
                ("funder_code", "Funder"),
                ("name", "Name"),
                ("status", "Status"),
                ("programmes", "Programmes"),
                ("applications", "Applications"),
                ("awards", "Awards"),
                ("awarded_cents", "Awarded"),
                ("paid_cents", "Paid"),
            ],
        ),
    )


def register(subparsers: Any) -> None:
    """Register the ``grant`` command group."""
    group = add_group(subparsers, "grant", "Grants and funding agreements")

    funder_add = add_command(group, "funder-add", "Register a funder", _funder_add)
    funder_add.add_argument("code")
    funder_add.add_argument("name")
    funder_add.add_argument("kind", choices=grants.FUNDER_KINDS)
    funder_add.add_argument("--contact-name", default="")
    funder_add.add_argument("--contact-email", default="")
    funder_add.add_argument("--notes", default="")

    funder_list = add_command(group, "funder-list", "List funders", _funder_list)
    funder_list.add_argument("--kind", choices=grants.FUNDER_KINDS)
    funder_list.add_argument("--status", choices=grants.FUNDER_STATUSES)

    funder_show = add_command(group, "funder-show", "Show one funder", _funder_show)
    funder_show.add_argument("code")

    funder_status = add_command(group, "funder-status", "Suspend/close a funder", _funder_status)
    funder_status.add_argument("code")
    funder_status.add_argument("status", choices=grants.FUNDER_STATUSES)
    funder_status.add_argument("on")
    funder_status.add_argument("--note", default="")

    programme_add = add_command(group, "programme-add", "Draft a programme", _programme_add)
    programme_add.add_argument("code")
    programme_add.add_argument("funder")
    programme_add.add_argument("title")
    programme_add.add_argument("kind", choices=grants.PROGRAMME_KINDS)
    programme_add.add_argument("opens_on")
    programme_add.add_argument("deadline_on")
    programme_add.add_argument("min_award")
    programme_add.add_argument("max_award")
    programme_add.add_argument("--match-percent", default="0")
    programme_add.add_argument("--min-score", type=int, default=60)
    programme_add.add_argument("--decision-on")
    programme_add.add_argument("--eligibility", default="")
    programme_add.add_argument("--notes", default="")

    programme_list = add_command(group, "programme-list", "List programmes", _programme_list)
    programme_list.add_argument("--funder")
    programme_list.add_argument("--kind", choices=grants.PROGRAMME_KINDS)
    programme_list.add_argument("--status", choices=grants.PROGRAMME_STATUSES)

    programme_show = add_command(group, "programme-show", "Show one programme", _programme_show)
    programme_show.add_argument("code")

    programme_status = add_command(
        group, "programme-status", "Open/close/cancel a programme", _programme_status
    )
    programme_status.add_argument("code")
    programme_status.add_argument("status", choices=grants.PROGRAMME_STATUSES)
    programme_status.add_argument("on")
    programme_status.add_argument("--note", default="")

    application_add = add_command(
        group, "application-add", "Draft an application", _application_add
    )
    application_add.add_argument("code")
    application_add.add_argument("programme")
    application_add.add_argument("title")
    application_add.add_argument("requested")
    application_add.add_argument("total")
    application_add.add_argument("--match-pledged", default="0")
    application_add.add_argument("--production")
    application_add.add_argument("--summary", default="")
    application_add.add_argument("--notes", default="")

    application_list = add_command(
        group, "application-list", "List applications", _application_list
    )
    application_list.add_argument("--programme")
    application_list.add_argument("--status", choices=grants.APPLICATION_STATUSES)
    application_list.add_argument("--production")

    application_show = add_command(
        group, "application-show", "Show one application", _application_show
    )
    application_show.add_argument("code")

    application_update = add_command(
        group, "application-update", "Revise a draft application", _application_update
    )
    application_update.add_argument("code")
    application_update.add_argument("--requested")
    application_update.add_argument("--total")
    application_update.add_argument("--match-pledged")
    application_update.add_argument("--title")
    application_update.add_argument("--summary")

    eligibility = add_command(group, "eligibility", "May an application submit?", _eligibility)
    eligibility.add_argument("code")
    eligibility.add_argument("on")

    for action, help_text in (
        ("application-submit", "Submit an application"),
        ("application-withdraw", "Withdraw an application"),
        ("application-reject", "Reject an application"),
    ):
        command = add_command(group, action, help_text, _application_action)
        command.add_argument("code")
        command.add_argument("on")
        if action == "application-submit":
            command.set_defaults(note=None)
        elif action == "application-reject":
            command.add_argument("--note", required=True)
        else:
            command.add_argument("--note", default="")
        command.set_defaults(action=action.removeprefix("application-"))

    assess = add_command(group, "application-assess", "Score an application", _application_assess)
    assess.add_argument("code")
    assess.add_argument("on")
    assess.add_argument("--assessor", required=True)
    assess.add_argument("--score", type=int, required=True)
    assess.add_argument("--recommendation", choices=grants.RECOMMENDATIONS, required=True)
    assess.add_argument("--note", default="")

    award_offer = add_command(group, "award-offer", "Offer an award", _award_offer)
    award_offer.add_argument("application")
    award_offer.add_argument("code")
    award_offer.add_argument("amount")
    award_offer.add_argument("awarded_on")
    award_offer.add_argument("starts_on")
    award_offer.add_argument("ends_on")
    award_offer.add_argument("--accept-by", required=True)
    award_offer.add_argument("--conditions", default="")
    award_offer.add_argument("--notes", default="")

    award_list = add_command(group, "award-list", "List awards", _award_list)
    award_list.add_argument("--status", choices=grants.AWARD_STATUSES)
    award_list.add_argument("--funder")
    award_list.add_argument("--programme")

    award_show = add_command(group, "award-show", "Show one award", _award_show)
    award_show.add_argument("code")

    for action, help_text in (
        ("award-accept", "Accept an offered award"),
        ("award-decline", "Decline an offered award"),
        ("award-suspend", "Suspend an active award"),
        ("award-reinstate", "Reinstate a suspended award"),
        ("award-complete", "Complete an award"),
        ("award-terminate", "Terminate an award"),
        ("award-close", "Close a completed/terminated award"),
    ):
        command = add_command(group, action, help_text, _award_action)
        command.add_argument("code")
        command.add_argument("on")
        if action in ("award-decline", "award-suspend", "award-terminate"):
            command.add_argument("--note", required=True)
        else:
            command.add_argument("--note", default="")
        mapped = {
            "award-reinstate": "active",
            "award-suspend": "suspended",
            "award-complete": "completed",
            "award-terminate": "terminated",
        }
        command.set_defaults(action=mapped.get(action, action.removeprefix("award-")))

    condition_add = add_command(group, "condition-add", "Add an award condition", _condition_add)
    condition_add.add_argument("award")
    condition_add.add_argument("title")
    condition_add.add_argument("kind", choices=grants.CONDITION_KINDS)
    condition_add.add_argument("due_on")
    condition_add.add_argument("--notes", default="")

    condition_decide = add_command(
        group, "condition-decide", "Decide a condition", _condition_decide
    )
    condition_decide.add_argument("condition_id", type=int)
    condition_decide.add_argument("outcome", choices=("met", "waived", "breached"))
    condition_decide.add_argument("on")
    condition_decide.add_argument("--evidence", default="")

    condition_list = add_command(group, "condition-list", "List conditions", _condition_list)
    condition_list.add_argument("award")
    condition_list.add_argument("--status", choices=grants.CONDITION_STATUSES)

    milestone_add = add_command(group, "milestone-add", "Add a milestone", _milestone_add)
    milestone_add.add_argument("award")
    milestone_add.add_argument("code")
    milestone_add.add_argument("title")
    milestone_add.add_argument("due_on")
    milestone_add.add_argument("--notes", default="")

    milestone_decide = add_command(
        group, "milestone-decide", "Decide a milestone", _milestone_decide
    )
    milestone_decide.add_argument("milestone_id", type=int)
    milestone_decide.add_argument("outcome", choices=("achieved", "missed", "waived"))
    milestone_decide.add_argument("on")
    milestone_decide.add_argument("--evidence", default="")

    milestone_list = add_command(group, "milestone-list", "List milestones", _milestone_list)
    milestone_list.add_argument("award")
    milestone_list.add_argument("--status", choices=grants.MILESTONE_STATUSES)

    schedule = add_command(
        group, "tranches-schedule", "Schedule drawdown tranches", _tranches_schedule
    )
    schedule.add_argument("award")
    schedule.add_argument("--shares", help="comma-separated percents summing to 100")
    schedule.add_argument("--amounts", help="comma-separated amounts summing to the award")
    schedule.add_argument("--labels", help="comma-separated labels")
    schedule.add_argument("--milestones", help="comma-separated milestone codes or none")

    tranche_list = add_command(group, "tranche-list", "List tranches", _tranche_list)
    tranche_list.add_argument("award")
    tranche_list.add_argument("--status", choices=grants.TRANCHE_STATUSES)

    for action, help_text in (
        ("tranche-claim", "Claim a tranche"),
        ("tranche-pay", "Pay a claimed tranche"),
        ("tranche-withhold", "Withhold a tranche"),
        ("tranche-release", "Release a withheld tranche"),
        ("tranche-cancel", "Cancel a tranche"),
    ):
        command = add_command(group, action, help_text, _tranche_action)
        command.add_argument("tranche_id", type=int)
        command.add_argument("on")
        if action == "tranche-pay":
            command.add_argument("--reference", default="")
            command.set_defaults(note="")
        elif action in ("tranche-withhold", "tranche-cancel"):
            command.add_argument("--note", required=True)
            command.set_defaults(reference="")
        else:
            command.set_defaults(note="", reference="")
        mapped = {
            "tranche-withhold": "withheld",
            "tranche-release": "scheduled",
            "tranche-cancel": "cancelled",
        }
        command.set_defaults(action=mapped.get(action, action.removeprefix("tranche-")))

    spend_add = add_command(group, "spend-add", "Record evidenced spend", _spend_add)
    spend_add.add_argument("award")
    spend_add.add_argument("code")
    spend_add.add_argument("spent_on")
    spend_add.add_argument("amount")
    spend_add.add_argument("category", choices=grants.SPEND_CATEGORIES)
    spend_add.add_argument("--description", default="")
    spend_add.add_argument("--evidence", default="")

    spend_decide = add_command(group, "spend-decide", "Verify/reject spend", _spend_decide)
    spend_decide.add_argument("code")
    spend_decide.add_argument("outcome", choices=("verified", "rejected"))
    spend_decide.add_argument("on")
    spend_decide.add_argument("--note", default="")

    spend_list = add_command(group, "spend-list", "List spend", _spend_list)
    spend_list.add_argument("award")
    spend_list.add_argument("--status", choices=grants.EVIDENCE_STATUSES)
    spend_list.add_argument("--category", choices=grants.SPEND_CATEGORIES)

    match_add = add_command(group, "match-add", "Pledge match funding", _match_add)
    match_add.add_argument("award")
    match_add.add_argument("code")
    match_add.add_argument("source")
    match_add.add_argument("kind", choices=grants.MATCH_KINDS)
    match_add.add_argument("amount")
    match_add.add_argument("pledged_on")
    match_add.add_argument("--notes", default="")

    match_advance = add_command(
        group, "match-advance", "Receive/verify/reject match", _match_advance
    )
    match_advance.add_argument("code")
    match_advance.add_argument("outcome", choices=("received", "verified", "rejected"))
    match_advance.add_argument("on")
    match_advance.add_argument("--note", default="")

    match_list = add_command(group, "match-list", "List match contributions", _match_list)
    match_list.add_argument("award")
    match_list.add_argument("--status", choices=grants.MATCH_STATUSES)
    match_list.add_argument("--kind", choices=grants.MATCH_KINDS)

    report_schedule = add_command(group, "report-schedule", "Schedule a report", _report_schedule)
    report_schedule.add_argument("award")
    report_schedule.add_argument("code")
    report_schedule.add_argument("kind", choices=grants.REPORT_KINDS)
    report_schedule.add_argument("due_on")
    report_schedule.add_argument("--period-starts")
    report_schedule.add_argument("--period-ends")
    report_schedule.add_argument("--notes", default="")

    for action, help_text in (
        ("report-submit", "Submit a report"),
        ("report-accept", "Accept a submitted report"),
        ("report-return", "Return a submitted report"),
    ):
        command = add_command(group, action, help_text, _report_action)
        command.add_argument("code")
        command.add_argument("on")
        if action == "report-return":
            command.add_argument("--note", required=True)
        elif action == "report-accept":
            command.add_argument("--note", default="")
        else:
            command.set_defaults(note="")
        mapped = {"report-accept": "accepted", "report-return": "returned"}
        command.set_defaults(action=mapped.get(action, "submit"))

    report_list = add_command(group, "report-list", "List reports", _report_list)
    report_list.add_argument("--award")
    report_list.add_argument("--status", choices=grants.REPORT_STATUSES)
    report_list.add_argument("--kind", choices=grants.REPORT_KINDS)
    report_list.add_argument("--overdue-on")

    variation_request = add_command(
        group, "variation-request", "Request a variation", _variation_request
    )
    variation_request.add_argument("award")
    variation_request.add_argument("kind", choices=grants.VARIATION_KINDS)
    variation_request.add_argument("on")
    variation_request.add_argument("--reason", required=True)
    variation_request.add_argument("--new-amount")
    variation_request.add_argument("--new-ends")
    variation_request.add_argument("--new-match-percent")
    variation_request.add_argument("--scope-note", default="")

    variation_decide = add_command(
        group, "variation-decide", "Decide a variation", _variation_decide
    )
    variation_decide.add_argument("variation_id", type=int)
    variation_decide.add_argument("outcome", choices=("approved", "rejected"))
    variation_decide.add_argument("on")
    variation_decide.add_argument("--note", default="")

    variation_list = add_command(group, "variation-list", "List variations", _variation_list)
    variation_list.add_argument("award")
    variation_list.add_argument("--status", choices=grants.VARIATION_STATUSES)

    clawback_demand = add_command(group, "clawback-demand", "Demand clawback", _clawback_demand)
    clawback_demand.add_argument("award")
    clawback_demand.add_argument("code")
    clawback_demand.add_argument("amount")
    clawback_demand.add_argument("reason", choices=grants.CLAWBACK_REASONS)
    clawback_demand.add_argument("demanded_on")
    clawback_demand.add_argument("due_on")
    clawback_demand.add_argument("--notes", default="")

    clawback_repay = add_command(group, "clawback-repay", "Repay clawback", _clawback_repay)
    clawback_repay.add_argument("code")
    clawback_repay.add_argument("amount")
    clawback_repay.add_argument("paid_on")
    clawback_repay.add_argument("--reference", default="")

    clawback_settle = add_command(
        group, "clawback-settle", "Waive/write off clawback", _clawback_settle
    )
    clawback_settle.add_argument("code")
    clawback_settle.add_argument("outcome", choices=("waived", "written_off"))
    clawback_settle.add_argument("on")
    clawback_settle.add_argument("--note", required=True)

    clawback_list = add_command(group, "clawback-list", "List clawbacks", _clawback_list)
    clawback_list.add_argument("--award")
    clawback_list.add_argument("--status", choices=grants.CLAWBACK_STATUSES)
    clawback_list.add_argument("--overdue-on")

    add_command(group, "pipeline", "Application pipeline report", _pipeline)
    add_command(group, "portfolio", "Award portfolio report", _portfolio)

    obligations = add_command(group, "obligations", "Obligations falling due", _obligations)
    obligations.add_argument("on")
    obligations.add_argument("--within-days", type=int, default=90)

    add_command(group, "funders", "Per-funder summary", _funders_report)
