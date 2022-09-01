"""CLI commands for marketing: campaigns, spend, promos, reviews."""

from __future__ import annotations

import argparse
from typing import Any

from cuelight import marketing
from cuelight.cli_common import Context, Result, add_command, add_group
from cuelight.errors import ValidationError
from cuelight.render import table
from cuelight.validation import format_bp, format_cents, parse_cents, parse_percent_bp


def _campaign_table(rows: list[dict[str, Any]]) -> str:
    shown = []
    for campaign in rows:
        row = dict(campaign)
        row["budget"] = format_cents(int(campaign["budget_cents"]))
        row["spend"] = format_cents(int(campaign["spend_cents"]))
        row["attributed"] = format_cents(int(campaign["attributed_cents"]))
        row["net"] = format_cents(int(campaign["net_cents"]))
        shown.append(row)
    return table(
        shown,
        [
            ("code", "Code"),
            ("title", "Title"),
            ("production_code", "Production"),
            ("starts_on", "Starts"),
            ("ends_on", "Ends"),
            ("budget", "Budget"),
            ("spend", "Spend"),
            ("redemptions", "Redeemed"),
            ("attributed", "Attributed"),
            ("net", "Net"),
            ("return_on_spend", "ROS"),
            ("status", "Status"),
        ],
    )


def _promo_table(rows: list[dict[str, Any]]) -> str:
    shown = []
    for promo in rows:
        row = dict(promo)
        row["discount"] = (
            format_bp(int(promo["discount_bp"]))
            if promo["discount_kind"] == "percent"
            else format_cents(int(promo["discount_cents"]))
        )
        row["cap"] = (
            format_cents(int(promo["cap_cents"])) if promo["cap_cents"] is not None else "-"
        )
        row["basket"] = format_cents(int(promo["basket_cents"]))
        row["discount_total"] = format_cents(int(promo["discount_total_cents"]))
        shown.append(row)
    return table(
        shown,
        [
            ("code", "Code"),
            ("campaign_code", "Campaign"),
            ("production_code", "Production"),
            ("discount", "Discount"),
            ("cap", "Cap"),
            ("valid_from", "From"),
            ("valid_until", "Until"),
            ("redemptions", "Used"),
            ("redemptions_remaining", "Left"),
            ("basket", "Basket"),
            ("discount_total", "Given"),
            ("status", "Status"),
        ],
    )


def _review_table(rows: list[dict[str, Any]]) -> str:
    return table(
        rows,
        [
            ("id", "ID"),
            ("production_code", "Production"),
            ("outlet", "Outlet"),
            ("critic", "Critic"),
            ("stars", "Stars"),
            ("published_on", "Published"),
            ("quote", "Quote"),
        ],
    )


def register(subparsers: Any) -> None:
    """Register the ``marketing`` command group."""
    group = add_group(subparsers, "marketing", "Campaigns, spend, promo codes, reviews")

    campaign_add = add_command(group, "campaign-add", "Create a campaign", _campaign_add)
    campaign_add.add_argument("code")
    campaign_add.add_argument("title")
    campaign_add.add_argument("budget")
    campaign_add.add_argument("starts_on")
    campaign_add.add_argument("ends_on")
    campaign_add.add_argument("--production")
    campaign_add.add_argument("--objective", default="")

    campaign_status = add_command(
        group, "campaign-status", "Move a campaign through its lifecycle", _campaign_status
    )
    campaign_status.add_argument("code")
    campaign_status.add_argument("status", choices=marketing.CAMPAIGN_STATUSES)

    campaign_list = add_command(group, "campaign-list", "List campaigns", _campaign_list)
    campaign_list.add_argument("--status", choices=marketing.CAMPAIGN_STATUSES)

    spend_add = add_command(group, "spend-add", "Record channel spend", _spend_add)
    spend_add.add_argument("campaign")
    spend_add.add_argument("channel", choices=marketing.CHANNELS)
    spend_add.add_argument("amount")
    spend_add.add_argument("spent_on")
    spend_add.add_argument("--description", default="")
    spend_add.add_argument("--supplier", default="")

    spend_list = add_command(group, "spend-list", "List a campaign's spend", _spend_list)
    spend_list.add_argument("campaign")

    promo_add = add_command(group, "promo-add", "Create a promo code", _promo_add)
    promo_add.add_argument("code")
    promo_add.add_argument("--percent", help="percentage discount, e.g. 20")
    promo_add.add_argument("--fixed", help="fixed discount amount, e.g. 10.50")
    promo_add.add_argument("--cap", help="maximum discount per redemption")
    promo_add.add_argument("--campaign")
    promo_add.add_argument("--production")
    promo_add.add_argument("--valid-from")
    promo_add.add_argument("--valid-until")
    promo_add.add_argument("--max-redemptions", type=int)
    promo_add.add_argument("--min-basket", default="0")

    promo_status = add_command(group, "promo-status", "Activate/retire a promo", _promo_status)
    promo_status.add_argument("code")
    promo_status.add_argument("status", choices=("active", "retired"))

    promo_redeem = add_command(group, "promo-redeem", "Redeem a promo code", _promo_redeem)
    promo_redeem.add_argument("code")
    promo_redeem.add_argument("basket")
    promo_redeem.add_argument("redeemed_on")
    promo_redeem.add_argument("--production")
    promo_redeem.add_argument("--order-reference", default="")

    promo_list = add_command(group, "promo-list", "List promo codes", _promo_list)
    promo_list.add_argument("--campaign")

    review_add = add_command(group, "review-add", "Record a press review", _review_add)
    review_add.add_argument("production")
    review_add.add_argument("outlet")
    review_add.add_argument("stars", type=float)
    review_add.add_argument("published_on")
    review_add.add_argument("--critic", default="")
    review_add.add_argument("--quote", default="")
    review_add.add_argument("--url", default="")

    review_list = add_command(group, "review-list", "List press reviews", _review_list)
    review_list.add_argument("--production")

    review_summary = add_command(
        group, "review-summary", "Review average for a production", _review_summary
    )
    review_summary.add_argument("production")

    report = add_command(group, "report", "Marketing reports", _report)
    report.add_argument("kind", choices=("channels", "performance"))
    report.add_argument("--since")
    report.add_argument("--until")


def _campaign_add(ctx: Context, args: argparse.Namespace) -> Result:
    campaign = marketing.add_campaign(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        title=args.title,
        budget_cents=parse_cents(args.budget, "budget"),
        starts_on=args.starts_on,
        ends_on=args.ends_on,
        production_code=args.production,
        objective=args.objective,
    )
    return Result(campaign, _campaign_table([campaign]))


def _campaign_status(ctx: Context, args: argparse.Namespace) -> Result:
    campaign = marketing.set_campaign_status(ctx.conn, ctx.require_actor(), args.code, args.status)
    return Result(campaign, _campaign_table([campaign]))


def _campaign_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = marketing.list_campaigns(ctx.conn, status=args.status)
    return Result(rows, _campaign_table(rows))


def _spend_add(ctx: Context, args: argparse.Namespace) -> Result:
    campaign = marketing.add_spend(
        ctx.conn,
        ctx.require_actor(),
        args.campaign,
        channel=args.channel,
        amount_cents=parse_cents(args.amount),
        spent_on=args.spent_on,
        description=args.description,
        supplier=args.supplier,
    )
    return Result(campaign, _campaign_table([campaign]))


def _spend_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = marketing.list_spend(ctx.conn, args.campaign)
    shown = []
    for line in rows:
        row = dict(line)
        row["amount"] = format_cents(int(line["amount_cents"]))
        shown.append(row)
    text = table(
        shown,
        [
            ("id", "ID"),
            ("channel", "Channel"),
            ("amount", "Amount"),
            ("spent_on", "Spent"),
            ("description", "Description"),
            ("supplier", "Supplier"),
        ],
    )
    return Result(rows, text)


def _promo_add(ctx: Context, args: argparse.Namespace) -> Result:
    if bool(args.percent) == bool(args.fixed):
        raise ValidationError("give exactly one of --percent or --fixed", code="discount_required")
    promo = marketing.add_promo(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        discount_kind="percent" if args.percent else "fixed",
        discount_bp=parse_percent_bp(args.percent, "discount") if args.percent else 0,
        discount_cents=parse_cents(args.fixed, "discount") if args.fixed else 0,
        cap_cents=parse_cents(args.cap, "cap") if args.cap else None,
        campaign_code=args.campaign,
        production_code=args.production,
        valid_from=args.valid_from,
        valid_until=args.valid_until,
        max_redemptions=args.max_redemptions,
        min_basket_cents=parse_cents(args.min_basket, "minimum basket"),
    )
    return Result(promo, _promo_table([promo]))


def _promo_status(ctx: Context, args: argparse.Namespace) -> Result:
    promo = marketing.set_promo_status(ctx.conn, ctx.require_actor(), args.code, args.status)
    return Result(promo, _promo_table([promo]))


def _promo_redeem(ctx: Context, args: argparse.Namespace) -> Result:
    result = marketing.redeem_promo(
        ctx.conn,
        ctx.require_actor(),
        args.code,
        basket_cents=parse_cents(args.basket, "basket"),
        redeemed_on=args.redeemed_on,
        production_code=args.production,
        order_reference=args.order_reference,
    )
    text = (
        f"Discount {format_cents(int(result['discount_cents']))};"
        f" payable {format_cents(int(result['payable_cents']))}"
        f" (redemption #{result['redemption_id']})"
    )
    return Result(result, text)


def _promo_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = marketing.list_promos(ctx.conn, campaign_code=args.campaign)
    return Result(rows, _promo_table(rows))


def _review_add(ctx: Context, args: argparse.Namespace) -> Result:
    review = marketing.add_review(
        ctx.conn,
        ctx.require_actor(),
        production_code=args.production,
        outlet=args.outlet,
        stars=args.stars,
        published_on=args.published_on,
        critic=args.critic,
        quote=args.quote,
        url=args.url,
    )
    return Result(review, _review_table([review]))


def _review_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = marketing.list_reviews(ctx.conn, production_code=args.production)
    return Result(rows, _review_table(rows))


def _review_summary(ctx: Context, args: argparse.Namespace) -> Result:
    summary = marketing.review_summary(ctx.conn, args.production)
    text = (
        f"{summary['production_code']}: {summary['reviews']} review(s),"
        f" average {summary['average_stars']} stars,"
        f" {summary['four_star_percent']}% four-star-plus"
    )
    return Result(summary, text)


def _report(ctx: Context, args: argparse.Namespace) -> Result:
    if args.kind == "channels":
        if not args.since or not args.until:
            raise ValidationError("channels needs --since and --until", code="window_required")
        report = marketing.channel_report(ctx.conn, since=args.since, until=args.until)
        rows = []
        for channel in report["channels"]:
            row = dict(channel)
            row["spend"] = format_cents(int(channel["spend_cents"]))
            rows.append(row)
        text = table(
            rows,
            [
                ("channel", "Channel"),
                ("lines", "Lines"),
                ("spend", "Spend"),
                ("share_percent", "Share %"),
            ],
        )
        text += f"\nTotal spend: {format_cents(int(report['total_spend_cents']))}"
        return Result(report, text)
    report = marketing.performance_report(ctx.conn)
    text = _campaign_table(report["campaigns"])
    text += (
        f"\nSpend {format_cents(int(report['total_spend_cents']))};"
        f" attributed {format_cents(int(report['total_attributed_cents']))};"
        f" net {format_cents(int(report['total_net_cents']))}"
    )
    return Result(report, text)
