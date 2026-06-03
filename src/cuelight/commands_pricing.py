"""CLI commands for dynamic (yield) pricing."""

from __future__ import annotations

import argparse
import re
from typing import Any

from cuelight import pricing
from cuelight.cli_common import Context, Result, add_command, add_group
from cuelight.errors import ValidationError
from cuelight.render import table
from cuelight.validation import format_bp, format_cents, parse_cents, parse_percent_bp


def _signed_percent_bp(value: str, field: str = "adjustment") -> int:
    """Parse a signed percentage (``-12.5``, ``+20``) into basis points."""
    text = value.strip().removesuffix("%").strip()
    if not re.fullmatch(r"[+-]?\d+(\.\d{1,2})?", text):
        raise ValidationError(
            f"{field} must be a signed percentage like -12.5 or +20",
            code="bad_percent",
        )
    sign = -1 if text.startswith("-") else 1
    whole, _dot, frac = text.lstrip("+-").partition(".")
    return sign * (int(whole) * 100 + (int(frac.ljust(2, "0")) if frac else 0))


def _optional_cents(value: str | None, field: str) -> int | None:
    return parse_cents(value, field) if value is not None else None


def _policy_table(rows: list[dict[str, Any]]) -> str:
    shown = []
    for row in rows:
        item = dict(row)
        item["max_uplift"] = format_bp(int(row["max_uplift_bp"]))
        item["max_discount"] = format_bp(int(row["max_discount_bp"]))
        item["price_band"] = (
            f"{format_cents(int(row['min_price_cents']))}"
            f"..{format_cents(int(row['max_price_cents']))}"
            if row["min_price_cents"] is not None and row["max_price_cents"] is not None
            else "-"
        )
        shown.append(item)
    return table(
        shown,
        [
            ("code", "Code"),
            ("production_code", "Production"),
            ("status", "Status"),
            ("effective_from", "From"),
            ("effective_to", "To"),
            ("max_uplift", "Max uplift"),
            ("max_discount", "Max discount"),
            ("price_band", "Price band"),
            ("rules", "Rules"),
            ("applied_adjustments", "Applied"),
            ("created_by", "Created by"),
            ("approved_by", "Approved by"),
        ],
    )


def _rule_table(rows: list[dict[str, Any]]) -> str:
    shown = []
    for row in rows:
        item = dict(row)
        item["band"] = (
            f"{format_bp(int(row['min_occupancy_bp']))}"
            f"..{format_bp(int(row['max_occupancy_bp']))}"
            if row["max_occupancy_bp"] is not None
            else f"{format_bp(int(row['min_occupancy_bp']))}+"
        )
        bp = int(row["adjustment_bp"])
        item["adjustment"] = ("+" if bp > 0 else "-") + format_bp(abs(bp))
        item["scope"] = row["ticket_class_code"] or "all classes"
        item["floor"] = (
            format_cents(int(row["floor_cents"])) if row["floor_cents"] is not None else "-"
        )
        item["cap"] = format_cents(int(row["cap_cents"])) if row["cap_cents"] is not None else "-"
        shown.append(item)
    return table(
        shown,
        [
            ("id", "ID"),
            ("policy_code", "Policy"),
            ("scope", "Scope"),
            ("band", "Occupancy"),
            ("adjustment", "Adjustment"),
            ("priority", "Priority"),
            ("floor", "Floor"),
            ("cap", "Cap"),
        ],
    )


def _adjustment_table(rows: list[dict[str, Any]]) -> str:
    shown = []
    for row in rows:
        item = dict(row)
        item["base"] = format_cents(int(row["base_price_cents"]))
        item["adjusted"] = format_cents(int(row["adjusted_price_cents"]))
        change = int(row["change_cents"])
        item["change"] = ("+" if change > 0 else "") + format_cents(change)
        item["occupancy"] = format_bp(int(row["occupancy_bp"]))
        shown.append(item)
    return table(
        shown,
        [
            ("id", "ID"),
            ("policy_code", "Policy"),
            ("performance_id", "Performance"),
            ("ticket_class_code", "Class"),
            ("base", "Base"),
            ("adjusted", "Adjusted"),
            ("change", "Change"),
            ("occupancy", "Occupancy"),
            ("status", "Status"),
            ("applied_by", "Applied by"),
            ("applied_at", "Applied at"),
        ],
    )


def register(subparsers: Any) -> None:
    """Register the ``pricing`` command group."""
    group = add_group(subparsers, "pricing", "Dynamic pricing policies and yield")

    add = add_command(group, "policy-add", "Draft a pricing policy", _policy_add)
    add.add_argument("code")
    add.add_argument("production")
    add.add_argument("effective_from")
    add.add_argument("effective_to")
    add.add_argument("--name", default="")
    add.add_argument("--max-uplift", default="50", help="percent, e.g. 50")
    add.add_argument("--max-discount", default="50", help="percent, e.g. 50")
    add.add_argument("--min-price")
    add.add_argument("--max-price")
    add.add_argument("--notes", default="")

    listing = add_command(group, "policy-list", "List pricing policies", _policy_list)
    listing.add_argument("--production")
    listing.add_argument("--status", choices=pricing.POLICY_STATUSES)

    status = add_command(group, "policy-status", "Approve/activate/retire", _policy_status)
    status.add_argument("code")
    status.add_argument("status", choices=pricing.POLICY_STATUSES)
    status.add_argument("--as-of")

    rule_add = add_command(group, "rule-add", "Add an occupancy-band rule", _rule_add)
    rule_add.add_argument("policy")
    rule_add.add_argument("min_occupancy", help="percent, e.g. 70")
    rule_add.add_argument("adjustment", help="signed percent, e.g. +20 or -12.5")
    rule_add.add_argument("--ticket-class")
    rule_add.add_argument("--max-occupancy", help="percent, e.g. 90")
    rule_add.add_argument("--priority", type=int, default=0)
    rule_add.add_argument("--floor")
    rule_add.add_argument("--cap")
    rule_add.add_argument("--notes", default="")

    rule_list = add_command(group, "rule-list", "List a policy's rules", _rule_list)
    rule_list.add_argument("policy")

    rule_remove = add_command(group, "rule-remove", "Remove a draft rule", _rule_remove)
    rule_remove.add_argument("rule_id", type=int)

    quote = add_command(group, "quote", "Preview a policy price", _quote)
    quote.add_argument("policy")
    quote.add_argument("performance_id", type=int)
    quote.add_argument("ticket_class")
    quote.add_argument("--now")

    apply_one = add_command(group, "apply", "Snapshot one adjusted price", _apply)
    apply_one.add_argument("policy")
    apply_one.add_argument("performance_id", type=int)
    apply_one.add_argument("ticket_class")
    apply_one.add_argument("--now")

    apply_all = add_command(group, "apply-all", "Reprice open performances", _apply_all)
    apply_all.add_argument("policy")
    apply_all.add_argument("--performance-id", type=int)
    apply_all.add_argument("--now")

    revert = add_command(group, "revert", "Drop an applied snapshot", _revert)
    revert.add_argument("adjustment_id", type=int)
    revert.add_argument("--now")

    adjustments = add_command(group, "adjustments", "List price adjustments", _adjustments)
    adjustments.add_argument("--performance-id", type=int)
    adjustments.add_argument("--policy")
    adjustments.add_argument("--status", choices=pricing.ADJUSTMENT_STATUSES)

    performance = add_command(
        group, "performance", "Base vs effective prices at a performance", _performance
    )
    performance.add_argument("performance_id", type=int)
    performance.add_argument("--now")

    report = add_command(group, "report", "Pricing reports", _report)
    report.add_argument("kind", choices=("policy", "yield"))
    report.add_argument("target", help="policy code, or production code for yield")
    report.add_argument("--now")


def _policy_add(ctx: Context, args: argparse.Namespace) -> Result:
    row = pricing.add_policy(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        production_code=args.production,
        effective_from=args.effective_from,
        effective_to=args.effective_to,
        name=args.name,
        max_uplift_bp=_signed_percent_bp(args.max_uplift, "max-uplift"),
        max_discount_bp=_signed_percent_bp(args.max_discount, "max-discount"),
        min_price_cents=_optional_cents(args.min_price, "min-price"),
        max_price_cents=_optional_cents(args.max_price, "max-price"),
        notes=args.notes,
    )
    return Result(row, _policy_table([row]))


def _policy_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = pricing.list_policies(ctx.conn, production_code=args.production, status=args.status)
    return Result(rows, _policy_table(rows))


def _policy_status(ctx: Context, args: argparse.Namespace) -> Result:
    row = pricing.set_policy_status(
        ctx.conn, ctx.require_actor(), args.code, args.status, as_of=args.as_of
    )
    return Result(row, _policy_table([row]))


def _rule_add(ctx: Context, args: argparse.Namespace) -> Result:
    row = pricing.add_rule(
        ctx.conn,
        ctx.require_actor(),
        args.policy,
        min_occupancy_bp=parse_percent_bp(args.min_occupancy, "min-occupancy"),
        max_occupancy_bp=(
            parse_percent_bp(args.max_occupancy, "max-occupancy")
            if args.max_occupancy is not None
            else None
        ),
        adjustment_bp=_signed_percent_bp(args.adjustment),
        ticket_class_code=args.ticket_class,
        priority=args.priority,
        floor_cents=_optional_cents(args.floor, "floor"),
        cap_cents=_optional_cents(args.cap, "cap"),
        notes=args.notes,
    )
    return Result(row, _rule_table([row]))


def _rule_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = pricing.list_rules(ctx.conn, args.policy)
    return Result(rows, _rule_table(rows))


def _rule_remove(ctx: Context, args: argparse.Namespace) -> Result:
    row = pricing.remove_rule(ctx.conn, ctx.require_actor(), args.rule_id)
    return Result(row, f"Removed rule #{row['id']} from {row['policy_code']}.")


def _quote(ctx: Context, args: argparse.Namespace) -> Result:
    row = pricing.quote(ctx.conn, args.policy, args.performance_id, args.ticket_class, now=args.now)
    if row["rule_id"] is None:
        text = (
            f"{row['ticket_class_code']} at performance #{row['performance_id']}:"
            f" occupancy {format_bp(int(row['occupancy_bp']))} matches no rule;"
            f" price stays {format_cents(int(row['base_price_cents']))}"
        )
    else:
        text = (
            f"{row['ticket_class_code']} at performance #{row['performance_id']}:"
            f" occupancy {format_bp(int(row['occupancy_bp']))},"
            f" {format_cents(int(row['base_price_cents']))} ->"
            f" {format_cents(int(row['adjusted_price_cents']))}"
            f" (rule #{row['rule_id']}" + (", clamped" if row["clamped"] else "") + ")"
        )
    return Result(row, text)


def _apply(ctx: Context, args: argparse.Namespace) -> Result:
    row = pricing.apply_price(
        ctx.conn,
        ctx.require_actor(),
        args.policy,
        args.performance_id,
        args.ticket_class,
        now=args.now,
    )
    return Result(row, _adjustment_table([row]))


def _apply_all(ctx: Context, args: argparse.Namespace) -> Result:
    report = pricing.apply_policy(
        ctx.conn,
        ctx.require_actor(),
        args.policy,
        performance_id=args.performance_id,
        now=args.now,
    )
    text = (
        f"{report['policy_code']}: applied {report['applied_count']} price(s)"
        f" across {report['performances']} performance(s),"
        f" skipped {report['skipped']},"
        f" excluded {len(report['excluded_performances'])} performance(s)"
    )
    for excluded in report["excluded_performances"]:
        text += (
            f"\nexcluded performance {excluded['performance_id']}:"
            f" {excluded['reason_code']} ({excluded['reason']})"
        )
    for skipped in report["skipped_details"]:
        text += (
            f"\nskipped {skipped['ticket_class_code']}"
            f" at performance {skipped['performance_id']}: {skipped['reason_code']}"
        )
    if report["applied"]:
        text += "\n" + _adjustment_table(report["applied"])
    return Result(report, text)


def _revert(ctx: Context, args: argparse.Namespace) -> Result:
    row = pricing.revert_adjustment(ctx.conn, ctx.require_actor(), args.adjustment_id, now=args.now)
    return Result(row, _adjustment_table([row]))


def _adjustments(ctx: Context, args: argparse.Namespace) -> Result:
    rows = pricing.list_adjustments(
        ctx.conn,
        performance_id=args.performance_id,
        policy_code=args.policy,
        status=args.status,
    )
    return Result(rows, _adjustment_table(rows))


def _performance(ctx: Context, args: argparse.Namespace) -> Result:
    report = pricing.performance_pricing(ctx.conn, args.performance_id, now=args.now)
    shown = []
    for klass in report["classes"]:
        item = dict(klass)
        item["base"] = format_cents(int(klass["base_price_cents"]))
        item["effective"] = format_cents(int(klass["effective_price_cents"]))
        change = int(klass["change_cents"])
        item["change"] = ("+" if change > 0 else "") + format_cents(change)
        item["source"] = klass["policy_code"] or "class price"
        shown.append(item)
    occupancy = report["occupancy_bp"]
    header = (
        f"Performance #{report['performance_id']} ({report['production_code']},"
        f" {report['starts_at']}): {report['sold']} sold, {report['held']} held"
        f" of {report['capacity']}"
        + (f" ({format_bp(int(occupancy))})" if occupancy is not None else "")
    )
    text = (
        header
        + "\n"
        + table(
            shown,
            [
                ("ticket_class_code", "Class"),
                ("base", "Base"),
                ("effective", "Effective"),
                ("change", "Change"),
                ("source", "Source"),
            ],
        )
    )
    return Result(report, text)


def _report(ctx: Context, args: argparse.Namespace) -> Result:
    if args.kind == "policy":
        report = pricing.policy_report(ctx.conn, args.target)
        policy = report["policy"]
        text = (
            f"{policy['code']} [{policy['status']}]: {len(report['rules'])} rule(s),"
            f" {report['applied']} applied / {report['superseded']} superseded /"
            f" {report['reverted']} reverted adjustment(s) across"
            f" {report['performances_priced']} performance(s); average change"
            f" {format_cents(int(report['average_change_cents']))}, largest uplift"
            f" {format_cents(int(report['largest_uplift_cents']))}, largest discount"
            f" {format_cents(int(report['largest_discount_cents']))}"
        )
        return Result(report, text)
    report = pricing.yield_report(ctx.conn, args.target, now=args.now)
    active = ", ".join(report["active_policies"]) or "none"
    lines = [
        f"{report['production_code']}: active policy {active},"
        f" {report['open_performances']} open performance(s),"
        f" {report['priced_classes']} class price(s) adjusted, remaining uplift"
        f" {format_cents(int(report['remaining_uplift_cents']))}"
    ]
    for house in report["performances"]:
        occupancy = house["occupancy_bp"]
        lines.append(
            f"  #{house['performance_id']} {house['starts_at']}:"
            f" {house['sold']}/{house['capacity']} sold"
            + (f" ({format_bp(int(occupancy))})" if occupancy is not None else "")
        )
    return Result(report, "\n".join(lines))
