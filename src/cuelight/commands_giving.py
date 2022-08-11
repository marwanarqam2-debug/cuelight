"""CLI commands for fundraising: donors, campaigns, pledges, sponsors."""

from __future__ import annotations

import argparse
from typing import Any

from cuelight import giving
from cuelight.cli_common import Context, Result, add_command, add_group
from cuelight.errors import ValidationError
from cuelight.render import key_values, table
from cuelight.validation import format_cents, parse_cents, parse_percent_bp


def _donor_table(rows: list[dict[str, Any]]) -> str:
    shown = []
    for donor in rows:
        row = dict(donor)
        row["lifetime"] = format_cents(int(donor["lifetime_cents"]))
        row["anonymous"] = bool(donor["anonymous_default"])
        shown.append(row)
    return table(
        shown,
        [
            ("code", "Code"),
            ("name", "Name"),
            ("kind", "Kind"),
            ("tier", "Tier"),
            ("lifetime", "Lifetime"),
            ("donation_count", "Gifts"),
            ("last_gift_on", "Last gift"),
            ("anonymous", "Anon"),
        ],
    )


def _campaign_table(rows: list[dict[str, Any]]) -> str:
    shown = []
    for campaign in rows:
        row = dict(campaign)
        row["target"] = format_cents(int(campaign["target_cents"]))
        row["raised"] = format_cents(int(campaign["raised_cents"]))
        row["remaining"] = format_cents(int(campaign["remaining_cents"]))
        shown.append(row)
    return table(
        shown,
        [
            ("code", "Code"),
            ("title", "Title"),
            ("starts_on", "Starts"),
            ("ends_on", "Ends"),
            ("target", "Target"),
            ("raised", "Raised"),
            ("percent_of_target", "%"),
            ("remaining", "Remaining"),
            ("status", "Status"),
        ],
    )


def _donation_table(rows: list[dict[str, Any]]) -> str:
    shown = []
    for donation in rows:
        row = dict(donation)
        row["amount"] = format_cents(int(donation["amount_cents"]))
        row["reclaim"] = format_cents(int(donation["reclaim_cents"]))
        row["gift_aid_flag"] = bool(donation["gift_aid"])
        row["anonymous_flag"] = bool(donation["anonymous"])
        shown.append(row)
    return table(
        shown,
        [
            ("id", "ID"),
            ("donor_code", "Donor"),
            ("campaign_code", "Campaign"),
            ("production_code", "Production"),
            ("given_on", "Given"),
            ("amount", "Amount"),
            ("method", "Method"),
            ("gift_aid_flag", "Gift aid"),
            ("reclaim", "Reclaim"),
            ("anonymous_flag", "Anon"),
            ("status", "Status"),
        ],
    )


def _pledge_text(pledge: dict[str, Any]) -> str:
    shown = dict(pledge)
    shown["total"] = format_cents(int(pledge["total_cents"]))
    shown["paid"] = format_cents(int(pledge["paid_cents"]))
    shown["balance"] = format_cents(int(pledge["balance_cents"]))
    if "arrears_cents" in pledge:
        shown["arrears"] = format_cents(int(pledge["arrears_cents"]))
    lines = [
        key_values(
            shown,
            [
                ("id", "Pledge"),
                ("donor_code", "Donor"),
                ("campaign_code", "Campaign"),
                ("total", "Total"),
                ("instalments", "Instalments"),
                ("frequency", "Frequency"),
                ("starts_on", "Starts"),
                ("paid", "Paid"),
                ("balance", "Balance"),
                ("arrears", "Arrears"),
                ("status", "Status"),
            ],
        )
    ]
    schedule = []
    for entry in pledge["schedule"]:
        row = dict(entry)
        row["amount"] = format_cents(int(entry["amount_cents"]))
        schedule.append(row)
    lines.append(
        "\nSchedule:\n"
        + table(
            schedule,
            [
                ("instalment", "#"),
                ("due_on", "Due"),
                ("amount", "Amount"),
                ("covered", "Covered"),
            ],
        )
    )
    return "\n".join(lines)


def _pledge_table(rows: list[dict[str, Any]]) -> str:
    shown = []
    for pledge in rows:
        row = dict(pledge)
        row["total"] = format_cents(int(pledge["total_cents"]))
        row["paid"] = format_cents(int(pledge["paid_cents"]))
        row["balance"] = format_cents(int(pledge["balance_cents"]))
        row["arrears"] = (
            format_cents(int(pledge["arrears_cents"])) if "arrears_cents" in pledge else "-"
        )
        shown.append(row)
    return table(
        shown,
        [
            ("id", "ID"),
            ("donor_code", "Donor"),
            ("campaign_code", "Campaign"),
            ("total", "Total"),
            ("instalments", "Inst"),
            ("frequency", "Freq"),
            ("starts_on", "Starts"),
            ("paid", "Paid"),
            ("balance", "Balance"),
            ("arrears", "Arrears"),
            ("status", "Status"),
        ],
    )


def _sponsorship_table(rows: list[dict[str, Any]]) -> str:
    shown = []
    for sponsorship in rows:
        row = dict(sponsorship)
        row["amount"] = format_cents(int(sponsorship["amount_cents"]))
        row["paid"] = format_cents(int(sponsorship["paid_cents"]))
        row["balance"] = format_cents(int(sponsorship["balance_cents"]))
        shown.append(row)
    return table(
        shown,
        [
            ("id", "ID"),
            ("donor_code", "Sponsor"),
            ("production_code", "Production"),
            ("amount", "Agreed"),
            ("paid", "Paid"),
            ("balance", "Balance"),
            ("starts_on", "Starts"),
            ("ends_on", "Ends"),
            ("status", "Status"),
        ],
    )


def register(subparsers: Any) -> None:
    """Register the ``giving`` command group."""
    group = add_group(subparsers, "giving", "Donors, campaigns, pledges, sponsorships")

    donor_add = add_command(group, "donor-add", "Register a donor", _donor_add)
    donor_add.add_argument("code")
    donor_add.add_argument("name")
    donor_add.add_argument("--kind", choices=giving.DONOR_KINDS, default="individual")
    donor_add.add_argument("--email", default="")
    donor_add.add_argument("--anonymous", action="store_true")
    donor_add.add_argument("--notes", default="")

    donor_list = add_command(group, "donor-list", "List donors by lifetime giving", _donor_list)
    donor_list.add_argument("--kind", choices=giving.DONOR_KINDS)
    donor_list.add_argument("--tier")

    donor_show = add_command(group, "donor-show", "Show one donor", _donor_show)
    donor_show.add_argument("code")

    campaign_add = add_command(group, "campaign-add", "Create a campaign", _campaign_add)
    campaign_add.add_argument("code")
    campaign_add.add_argument("title")
    campaign_add.add_argument("target")
    campaign_add.add_argument("starts_on")
    campaign_add.add_argument("ends_on")
    campaign_add.add_argument("--production")
    campaign_add.add_argument("--description", default="")

    campaign_status = add_command(
        group, "campaign-status", "Move a campaign through its lifecycle", _campaign_status
    )
    campaign_status.add_argument("code")
    campaign_status.add_argument("status", choices=giving.CAMPAIGN_STATUSES)

    campaign_list = add_command(group, "campaign-list", "List campaigns", _campaign_list)
    campaign_list.add_argument("--status", choices=giving.CAMPAIGN_STATUSES)

    donate = add_command(group, "donate", "Record a donation", _donate)
    donate.add_argument("donor")
    donate.add_argument("amount")
    donate.add_argument("given_on")
    donate.add_argument("--campaign")
    donate.add_argument("--production")
    donate.add_argument("--method", choices=giving.DONATION_METHODS, default="card")
    donate.add_argument("--gift-aid", action="store_true")
    donate.add_argument("--reclaim", default="25")
    donate.add_argument("--anonymous", action="store_true")
    donate.add_argument("--reference", default="")

    donation_list = add_command(group, "donation-list", "List donations", _donation_list)
    donation_list.add_argument("--donor")
    donation_list.add_argument("--campaign")
    donation_list.add_argument("--since")
    donation_list.add_argument("--until")

    donation_refund = add_command(group, "donation-refund", "Refund a donation", _donation_refund)
    donation_refund.add_argument("donation_id", type=int)
    donation_refund.add_argument("reason")

    pledge_add = add_command(group, "pledge-add", "Record a pledge", _pledge_add)
    pledge_add.add_argument("donor")
    pledge_add.add_argument("total")
    pledge_add.add_argument("instalments", type=int)
    pledge_add.add_argument("starts_on")
    pledge_add.add_argument("--frequency", choices=giving.FREQUENCIES, default="monthly")
    pledge_add.add_argument("--campaign")
    pledge_add.add_argument("--gift-aid", action="store_true")

    pledge_show = add_command(group, "pledge-show", "Show a pledge and schedule", _pledge_show)
    pledge_show.add_argument("pledge_id", type=int)
    pledge_show.add_argument("--as-of")

    pledge_list = add_command(group, "pledge-list", "List pledges", _pledge_list)
    pledge_list.add_argument("--donor")
    pledge_list.add_argument("--status", choices=("active", "fulfilled", "cancelled"))
    pledge_list.add_argument("--as-of")

    pledge_pay = add_command(group, "pledge-pay", "Take an instalment payment", _pledge_pay)
    pledge_pay.add_argument("pledge_id", type=int)
    pledge_pay.add_argument("amount")
    pledge_pay.add_argument("paid_on")
    pledge_pay.add_argument("--method", choices=giving.DONATION_METHODS, default="direct_debit")
    pledge_pay.add_argument("--reference", default="")

    pledge_cancel = add_command(group, "pledge-cancel", "Cancel a pledge", _pledge_cancel)
    pledge_cancel.add_argument("pledge_id", type=int)
    pledge_cancel.add_argument("reason")

    sponsor_add = add_command(group, "sponsor-add", "Propose a sponsorship", _sponsor_add)
    sponsor_add.add_argument("donor")
    sponsor_add.add_argument("production")
    sponsor_add.add_argument("amount")
    sponsor_add.add_argument("--benefits", default="")
    sponsor_add.add_argument("--starts-on")
    sponsor_add.add_argument("--ends-on")

    sponsor_status = add_command(
        group, "sponsor-status", "Move a sponsorship through its lifecycle", _sponsor_status
    )
    sponsor_status.add_argument("sponsorship_id", type=int)
    sponsor_status.add_argument("status", choices=giving.SPONSORSHIP_STATUSES)

    sponsor_pay = add_command(group, "sponsor-pay", "Take a sponsorship payment", _sponsor_pay)
    sponsor_pay.add_argument("sponsorship_id", type=int)
    sponsor_pay.add_argument("amount")
    sponsor_pay.add_argument("paid_on")
    sponsor_pay.add_argument("--method", choices=giving.DONATION_METHODS, default="transfer")
    sponsor_pay.add_argument("--reference", default="")

    sponsor_list = add_command(group, "sponsor-list", "List sponsorships", _sponsor_list)
    sponsor_list.add_argument("--production")
    sponsor_list.add_argument("--status", choices=giving.SPONSORSHIP_STATUSES)

    report = add_command(group, "report", "Fundraising reports", _report)
    report.add_argument("kind", choices=("reclaim", "arrears", "tiers", "top"))
    report.add_argument("--since")
    report.add_argument("--until")
    report.add_argument("--as-of")
    report.add_argument("--limit", type=int, default=10)


def _donor_add(ctx: Context, args: argparse.Namespace) -> Result:
    donor = giving.add_donor(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        name=args.name,
        kind=args.kind,
        email=args.email,
        anonymous_default=args.anonymous,
        notes=args.notes,
    )
    return Result(donor, _donor_table([donor]))


def _donor_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = giving.list_donors(ctx.conn, kind=args.kind, tier=args.tier)
    return Result(rows, _donor_table(rows))


def _donor_show(ctx: Context, args: argparse.Namespace) -> Result:
    donor = giving.get_donor(ctx.conn, args.code)
    return Result(donor, _donor_table([donor]))


def _campaign_add(ctx: Context, args: argparse.Namespace) -> Result:
    campaign = giving.add_campaign(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        title=args.title,
        target_cents=parse_cents(args.target, "target"),
        starts_on=args.starts_on,
        ends_on=args.ends_on,
        production_code=args.production,
        description=args.description,
    )
    return Result(campaign, _campaign_table([campaign]))


def _campaign_status(ctx: Context, args: argparse.Namespace) -> Result:
    campaign = giving.set_campaign_status(ctx.conn, ctx.require_actor(), args.code, args.status)
    return Result(campaign, _campaign_table([campaign]))


def _campaign_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = giving.list_campaigns(ctx.conn, status=args.status)
    return Result(rows, _campaign_table(rows))


def _donate(ctx: Context, args: argparse.Namespace) -> Result:
    donation = giving.add_donation(
        ctx.conn,
        ctx.require_actor(),
        donor_code=args.donor,
        amount_cents=parse_cents(args.amount),
        given_on=args.given_on,
        campaign_code=args.campaign,
        production_code=args.production,
        method=args.method,
        gift_aid=args.gift_aid,
        reclaim_bp=parse_percent_bp(args.reclaim, "reclaim"),
        anonymous=True if args.anonymous else None,
        reference=args.reference,
    )
    return Result(donation, _donation_table([donation]))


def _donation_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = giving.list_donations(
        ctx.conn,
        donor_code=args.donor,
        campaign_code=args.campaign,
        since=args.since,
        until=args.until,
    )
    return Result(rows, _donation_table(rows))


def _donation_refund(ctx: Context, args: argparse.Namespace) -> Result:
    donation = giving.refund_donation(
        ctx.conn, ctx.require_actor(), args.donation_id, reason=args.reason
    )
    return Result(donation, _donation_table([donation]))


def _pledge_add(ctx: Context, args: argparse.Namespace) -> Result:
    pledge = giving.add_pledge(
        ctx.conn,
        ctx.require_actor(),
        donor_code=args.donor,
        total_cents=parse_cents(args.total, "total"),
        instalments=args.instalments,
        starts_on=args.starts_on,
        frequency=args.frequency,
        campaign_code=args.campaign,
        gift_aid=args.gift_aid,
    )
    return Result(pledge, _pledge_text(pledge))


def _pledge_show(ctx: Context, args: argparse.Namespace) -> Result:
    pledge = giving.get_pledge(ctx.conn, args.pledge_id, as_of=args.as_of)
    return Result(pledge, _pledge_text(pledge))


def _pledge_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = giving.list_pledges(
        ctx.conn, donor_code=args.donor, status=args.status, as_of=args.as_of
    )
    return Result(rows, _pledge_table(rows))


def _pledge_pay(ctx: Context, args: argparse.Namespace) -> Result:
    pledge = giving.pay_pledge(
        ctx.conn,
        ctx.require_actor(),
        args.pledge_id,
        amount_cents=parse_cents(args.amount),
        paid_on=args.paid_on,
        method=args.method,
        reference=args.reference,
    )
    return Result(pledge, _pledge_text(pledge))


def _pledge_cancel(ctx: Context, args: argparse.Namespace) -> Result:
    pledge = giving.cancel_pledge(ctx.conn, ctx.require_actor(), args.pledge_id, reason=args.reason)
    return Result(pledge, _pledge_text(pledge))


def _sponsor_add(ctx: Context, args: argparse.Namespace) -> Result:
    sponsorship = giving.add_sponsorship(
        ctx.conn,
        ctx.require_actor(),
        donor_code=args.donor,
        production_code=args.production,
        amount_cents=parse_cents(args.amount),
        benefits=args.benefits,
        starts_on=args.starts_on,
        ends_on=args.ends_on,
    )
    return Result(sponsorship, _sponsorship_table([sponsorship]))


def _sponsor_status(ctx: Context, args: argparse.Namespace) -> Result:
    sponsorship = giving.set_sponsorship_status(
        ctx.conn, ctx.require_actor(), args.sponsorship_id, args.status
    )
    return Result(sponsorship, _sponsorship_table([sponsorship]))


def _sponsor_pay(ctx: Context, args: argparse.Namespace) -> Result:
    sponsorship = giving.pay_sponsorship(
        ctx.conn,
        ctx.require_actor(),
        args.sponsorship_id,
        amount_cents=parse_cents(args.amount),
        paid_on=args.paid_on,
        method=args.method,
        reference=args.reference,
    )
    return Result(sponsorship, _sponsorship_table([sponsorship]))


def _sponsor_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = giving.list_sponsorships(ctx.conn, production_code=args.production, status=args.status)
    return Result(rows, _sponsorship_table(rows))


def _report(ctx: Context, args: argparse.Namespace) -> Result:
    if args.kind == "reclaim":
        if not args.since or not args.until:
            raise ValidationError("reclaim needs --since and --until", code="window_required")
        report = giving.reclaim_report(ctx.conn, since=args.since, until=args.until)
        text = _donation_table(report["donations"])
        text += (
            f"\nGifted: {format_cents(int(report['gifted_cents']))}"
            f"  Reclaim: {format_cents(int(report['reclaim_cents']))}"
        )
        return Result(report, text)
    if args.kind == "arrears":
        if not args.as_of:
            raise ValidationError("arrears needs --as-of", code="as_of_required")
        report = giving.arrears_report(ctx.conn, as_of=args.as_of)
        text = _pledge_table(report["pledges"])
        text += f"\nTotal arrears: {format_cents(int(report['total_arrears_cents']))}"
        return Result(report, text)
    if args.kind == "tiers":
        report = giving.tier_report(ctx.conn)
        rows = []
        for tier in report["tiers"]:
            row = dict(tier)
            row["lifetime"] = format_cents(int(tier["lifetime_cents"]))
            rows.append(row)
        text = table(rows, [("tier", "Tier"), ("donors", "Donors"), ("lifetime", "Lifetime")])
        text += f"\nTotal lifetime giving: {format_cents(int(report['total_lifetime_cents']))}"
        return Result(report, text)
    report = giving.top_donors(ctx.conn, limit=args.limit)
    return Result(report, _donor_table(report["donors"]))
