"""CLI commands for subscriptions, flex passes and memberships."""

from __future__ import annotations

import argparse
from typing import Any

from cuelight import subscriptions
from cuelight.cli_common import Context, Result, add_command, add_group
from cuelight.render import key_values, table
from cuelight.validation import format_bp, format_cents, parse_cents, parse_percent_bp


def _plan_text(plan: dict[str, Any]) -> str:
    shown = dict(plan)
    shown["price"] = format_cents(int(plan["price_cents"]))
    shown["discount"] = format_bp(int(plan["discount_bp"]))
    shown["transferable"] = "yes" if plan["transferable"] else "no"
    return key_values(
        shown,
        [
            ("code", "Code"),
            ("name", "Name"),
            ("kind", "Kind"),
            ("season_code", "Season"),
            ("price", "Price"),
            ("credits", "Credits"),
            ("discount", "Member discount"),
            ("max_per_performance", "Max / performance"),
            ("valid_from", "Valid from"),
            ("valid_to", "Valid to"),
            ("transferable", "Transferable"),
            ("status", "Status"),
            ("active_subscribers", "Active subscribers"),
        ],
    )


def _subscriber_text(subscriber: dict[str, Any]) -> str:
    shown = dict(subscriber)
    shown["paid"] = format_cents(int(subscriber["paid_cents"]))
    shown["discount"] = format_bp(int(subscriber["discount_bp"]))
    return key_values(
        shown,
        [
            ("code", "Code"),
            ("name", "Name"),
            ("email", "Email"),
            ("plan_code", "Plan"),
            ("plan_kind", "Kind"),
            ("status", "Status"),
            ("starts_on", "Starts"),
            ("ends_on", "Ends"),
            ("credits_total", "Credits total"),
            ("credits_used", "Credits used"),
            ("credits_remaining", "Credits left"),
            ("discount", "Member discount"),
            ("paid", "Paid"),
            ("renewals", "Renewals"),
        ],
    )


def register(subparsers: Any) -> None:
    """Register the ``subs`` command group."""
    group = add_group(subparsers, "subs", "Subscriptions and memberships")
    plan_add = add_command(group, "plan-add", "Define a plan", _plan_add)
    plan_add.add_argument("code")
    plan_add.add_argument("name")
    plan_add.add_argument("kind", choices=subscriptions.PLAN_KINDS)
    plan_add.add_argument("price")
    plan_add.add_argument("valid_from")
    plan_add.add_argument("valid_to")
    plan_add.add_argument("--season")
    plan_add.add_argument("--credits", type=int, default=0)
    plan_add.add_argument("--discount-percent", default="0")
    plan_add.add_argument("--max-per-performance", type=int, default=0)
    plan_add.add_argument("--transferable", action="store_true")
    plans = add_command(group, "plans", "List plans", _plans)
    plans.add_argument("--status", choices=subscriptions.PLAN_STATUSES)
    plan_show = add_command(group, "plan-show", "Show one plan", _plan_show)
    plan_show.add_argument("code")
    plan_status = add_command(group, "plan-status", "Retire / reactivate", _plan_status)
    plan_status.add_argument("code")
    plan_status.add_argument("status", choices=subscriptions.PLAN_STATUSES)
    subscribe = add_command(group, "subscribe", "Sell a plan to a patron", _subscribe)
    subscribe.add_argument("code")
    subscribe.add_argument("plan")
    subscribe.add_argument("name")
    subscribe.add_argument("email")
    subscribe.add_argument("starts_on")
    subscribers = add_command(group, "subscribers", "List subscribers", _subscribers)
    subscribers.add_argument("--plan")
    subscribers.add_argument("--status", choices=subscriptions.SUBSCRIBER_STATUSES)
    show = add_command(group, "show", "Show one subscriber", _show)
    show.add_argument("code")
    status = add_command(group, "status", "Suspend / reinstate / expire / cancel", _status)
    status.add_argument("code")
    status.add_argument("status", choices=subscriptions.SUBSCRIBER_STATUSES)
    price = add_command(group, "member-price", "Quote a member price", _member_price)
    price.add_argument("code")
    price.add_argument("price")
    redeem = add_command(group, "redeem", "Spend credits on a performance", _redeem)
    redeem.add_argument("code")
    redeem.add_argument("performance_id", type=int)
    redeem.add_argument("seats", type=int)
    redeem.add_argument("redeemed_at")
    redeem.add_argument("--order", type=int)
    redeem.add_argument("--note", default="")
    cancel = add_command(group, "cancel-redemption", "Return redeemed credits", _cancel)
    cancel.add_argument("id", type=int)
    cancel.add_argument("now")
    redemptions = add_command(group, "redemptions", "List redemptions", _redemptions)
    redemptions.add_argument("--subscriber")
    redemptions.add_argument("--performance", type=int)
    renew = add_command(group, "renew", "Renew a subscription", _renew)
    renew.add_argument("code")
    renew.add_argument("renewed_on")
    report = add_command(group, "report", "Credit liability report", _report)
    report.add_argument("as_of")
    report.add_argument("--expiring-days", type=int, default=30)


def _plan_add(ctx: Context, args: argparse.Namespace) -> Result:
    plan = subscriptions.add_plan(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        name=args.name,
        kind=args.kind,
        price_cents=parse_cents(args.price, "price"),
        valid_from=args.valid_from,
        valid_to=args.valid_to,
        season_code=args.season,
        credits=args.credits,
        discount_bp=parse_percent_bp(args.discount_percent, "discount_percent"),
        max_per_performance=args.max_per_performance,
        transferable=args.transferable,
    )
    return Result(plan, _plan_text(plan))


def _plans(ctx: Context, args: argparse.Namespace) -> Result:
    rows = subscriptions.list_plans(ctx.conn, status=args.status)
    shown = []
    for plan in rows:
        row = dict(plan)
        row["price"] = format_cents(int(plan["price_cents"]))
        shown.append(row)
    text = table(
        shown,
        [
            ("code", "Code"),
            ("name", "Name"),
            ("kind", "Kind"),
            ("price", "Price"),
            ("credits", "Credits"),
            ("status", "Status"),
            ("active_subscribers", "Subscribers"),
        ],
    )
    return Result(rows, text)


def _plan_show(ctx: Context, args: argparse.Namespace) -> Result:
    plan = subscriptions.get_plan(ctx.conn, args.code)
    return Result(plan, _plan_text(plan))


def _plan_status(ctx: Context, args: argparse.Namespace) -> Result:
    plan = subscriptions.set_plan_status(ctx.conn, ctx.require_actor(), args.code, args.status)
    return Result(plan, _plan_text(plan))


def _subscribe(ctx: Context, args: argparse.Namespace) -> Result:
    subscriber = subscriptions.subscribe(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        plan_code=args.plan,
        name=args.name,
        email=args.email,
        starts_on=args.starts_on,
    )
    return Result(subscriber, _subscriber_text(subscriber))


def _subscribers(ctx: Context, args: argparse.Namespace) -> Result:
    rows = subscriptions.list_subscribers(ctx.conn, plan_code=args.plan, status=args.status)
    text = table(
        rows,
        [
            ("code", "Code"),
            ("name", "Name"),
            ("plan_code", "Plan"),
            ("status", "Status"),
            ("ends_on", "Ends"),
            ("credits_remaining", "Credits left"),
        ],
    )
    return Result(rows, text)


def _show(ctx: Context, args: argparse.Namespace) -> Result:
    subscriber = subscriptions.get_subscriber(ctx.conn, args.code)
    return Result(subscriber, _subscriber_text(subscriber))


def _status(ctx: Context, args: argparse.Namespace) -> Result:
    subscriber = subscriptions.set_subscriber_status(
        ctx.conn, ctx.require_actor(), args.code, args.status
    )
    return Result(subscriber, _subscriber_text(subscriber))


def _member_price(ctx: Context, args: argparse.Namespace) -> Result:
    quote = subscriptions.member_price_cents(ctx.conn, args.code, parse_cents(args.price, "price"))
    text = (
        f"{quote['subscriber_code']}: {format_cents(int(quote['price_cents']))}"
        f" less {format_bp(int(quote['discount_bp']))}"
        f" ({format_cents(int(quote['discount_cents']))})"
        f" = {format_cents(int(quote['member_price_cents']))}"
    )
    return Result(quote, text)


def _redeem(ctx: Context, args: argparse.Namespace) -> Result:
    redemption = subscriptions.redeem(
        ctx.conn,
        ctx.require_actor(),
        subscriber_code=args.code,
        performance_id=args.performance_id,
        seats=args.seats,
        redeemed_at=args.redeemed_at,
        order_id=args.order,
        note=args.note,
    )
    return Result(
        redemption,
        f"Redeemed {redemption['seats']} credit(s) for {redemption['production_code']}"
        f" on {redemption['curtain']} (redemption {redemption['id']}).",
    )


def _cancel(ctx: Context, args: argparse.Namespace) -> Result:
    redemption = subscriptions.cancel_redemption(
        ctx.conn, ctx.require_actor(), args.id, now=args.now
    )
    return Result(
        redemption,
        f"Redemption {redemption['id']} cancelled;" f" {redemption['seats']} credit(s) returned.",
    )


def _redemptions(ctx: Context, args: argparse.Namespace) -> Result:
    rows = subscriptions.list_redemptions(
        ctx.conn, subscriber_code=args.subscriber, performance_id=args.performance
    )
    text = table(
        rows,
        [
            ("id", "ID"),
            ("subscriber_code", "Subscriber"),
            ("production_code", "Production"),
            ("curtain", "Curtain"),
            ("seats", "Seats"),
            ("status", "Status"),
        ],
    )
    return Result(rows, text)


def _renew(ctx: Context, args: argparse.Namespace) -> Result:
    subscriber = subscriptions.renew(
        ctx.conn, ctx.require_actor(), args.code, renewed_on=args.renewed_on
    )
    return Result(subscriber, _subscriber_text(subscriber))


def _report(ctx: Context, args: argparse.Namespace) -> Result:
    report = subscriptions.subscription_report(
        ctx.conn, as_of=args.as_of, expiring_days=args.expiring_days
    )
    lines = [
        f"Subscriptions as of {report['as_of']}: {report['plans']} plan(s),"
        f" {report['active_subscribers']} active subscriber(s)",
        f"Credits sold {report['credits_sold']}, redeemed"
        f" {report['credits_redeemed']}"
        f" ({format_bp(int(report['redemption_rate_bp']))}),"
        f" outstanding liability {report['credits_outstanding']}",
        f"Revenue: {format_cents(int(report['revenue_cents']))}",
    ]
    if report["expiring"]:
        lines.append("Expiring soon:")
        lines.append(
            table(
                report["expiring"],
                [
                    ("code", "Subscriber"),
                    ("plan_code", "Plan"),
                    ("ends_on", "Ends"),
                    ("credits_remaining", "Credits left"),
                ],
            )
        )
    return Result(report, "\n".join(lines))
