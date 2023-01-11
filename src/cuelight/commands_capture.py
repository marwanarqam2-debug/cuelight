"""CLI commands for digital capture and streaming."""

from __future__ import annotations

import argparse
from typing import Any

from cuelight import capture
from cuelight.cli_common import Context, Result, add_command, add_group
from cuelight.errors import ValidationError
from cuelight.render import table
from cuelight.validation import format_cents, parse_cents


def _capture_table(rows: list[dict[str, Any]]) -> str:
    shown = []
    for row in rows:
        item = dict(row)
        item["net"] = format_cents(int(row["net_cents"]))
        item["fees"] = format_cents(int(row["consent_fees_cents"]))
        shown.append(item)
    return table(
        shown,
        [
            ("code", "Code"),
            ("production_code", "Production"),
            ("kind", "Kind"),
            ("status", "Status"),
            ("capture_on", "Filmed"),
            ("rights_from", "Rights from"),
            ("rights_to", "Rights to"),
            ("territory", "Territory"),
            ("consents_granted", "Consents ok"),
            ("consents_blocking", "Blocking"),
            ("open_releases", "Open releases"),
            ("views", "Views"),
            ("net", "Net"),
        ],
    )


def _consent_table(rows: list[dict[str, Any]]) -> str:
    shown = []
    for row in rows:
        item = dict(row)
        item["fee"] = format_cents(int(row["fee_cents"]))
        shown.append(item)
    return table(
        shown,
        [
            ("capture_code", "Capture"),
            ("person_code", "Person"),
            ("person_name", "Name"),
            ("kind", "Kind"),
            ("fee", "Fee"),
            ("status", "Status"),
            ("decided_on", "Decided"),
        ],
    )


def _release_table(rows: list[dict[str, Any]]) -> str:
    shown = []
    for row in rows:
        item = dict(row)
        item["price"] = format_cents(int(row["price_cents"]))
        item["gross"] = format_cents(int(row["gross_cents"]))
        item["net"] = format_cents(int(row["net_cents"]))
        item["house"] = format_cents(int(row["house_cents"]))
        shown.append(item)
    return table(
        shown,
        [
            ("id", "ID"),
            ("capture_code", "Capture"),
            ("platform", "Platform"),
            ("window_from", "From"),
            ("window_to", "To"),
            ("price", "Price"),
            ("house_share_bp", "House bp"),
            ("status", "Status"),
            ("views", "Views"),
            ("gross", "Gross"),
            ("net", "Net"),
            ("house", "House share"),
        ],
    )


def register(subparsers: Any) -> None:
    """Register the ``capture`` command group."""
    group = add_group(subparsers, "capture", "Filming, consents, streaming releases")

    add = add_command(group, "add", "Plan a capture", _add)
    add.add_argument("code")
    add.add_argument("production")
    add.add_argument("rights_from")
    add.add_argument("rights_to")
    add.add_argument("--kind", choices=capture.CAPTURE_KINDS, default="stream")
    add.add_argument("--performance-id", type=int)
    add.add_argument("--capture-on")
    add.add_argument("--territory", default="worldwide")
    add.add_argument("--cost", default="0")
    add.add_argument("--notes", default="")

    listing = add_command(group, "list", "List captures", _list)
    listing.add_argument("--production")
    listing.add_argument("--status", choices=capture.CAPTURE_STATUSES)

    status = add_command(group, "status", "Advance/withdraw a capture", _status)
    status.add_argument("code")
    status.add_argument("status", choices=capture.CAPTURE_STATUSES)
    status.add_argument("--capture-on")

    consent_add = add_command(group, "consent-add", "Require a consent", _consent_add)
    consent_add.add_argument("code")
    consent_add.add_argument("person")
    consent_add.add_argument("--kind", choices=capture.CONSENT_KINDS, default="cast")
    consent_add.add_argument("--fee", default="0")

    consent_status = add_command(group, "consent-status", "Grant/refuse a consent", _consent_status)
    consent_status.add_argument("code")
    consent_status.add_argument("person")
    consent_status.add_argument("status", choices=capture.CONSENT_STATUSES)
    consent_status.add_argument("--decided-on")

    consent_list = add_command(group, "consent-list", "List consents", _consent_list)
    consent_list.add_argument("code")

    release_add = add_command(group, "release-add", "Schedule a platform window", _release_add)
    release_add.add_argument("code")
    release_add.add_argument("platform")
    release_add.add_argument("window_from")
    release_add.add_argument("window_to")
    release_add.add_argument("--price", default="0")
    release_add.add_argument("--house-share-bp", type=int, default=7000)

    release_status = add_command(
        group, "release-status", "Live/end/takedown a release", _release_status
    )
    release_status.add_argument("release_id", type=int)
    release_status.add_argument("status", choices=capture.RELEASE_STATUSES)

    release_list = add_command(group, "release-list", "List releases", _release_list)
    release_list.add_argument("--capture")

    sales = add_command(group, "sales", "Record a day's streaming sales", _sales)
    sales.add_argument("release_id", type=int)
    sales.add_argument("occurred_on")
    sales.add_argument("--views", type=int, default=0)
    sales.add_argument("--gross", default="0")
    sales.add_argument("--refunds", default="0")
    sales.add_argument("--platform-fee", default="0")

    sales_list = add_command(group, "sales-list", "A release's daily sales", _sales_list)
    sales_list.add_argument("release_id", type=int)

    report = add_command(group, "report", "Capture reports", _report)
    report.add_argument("kind", choices=("consents", "rights", "money", "fees"))
    report.add_argument("--as-of")
    report.add_argument("--within-days", type=int, default=90)
    report.add_argument("--since")
    report.add_argument("--until")


def _add(ctx: Context, args: argparse.Namespace) -> Result:
    row = capture.add_capture(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        production_code=args.production,
        kind=args.kind,
        performance_id=args.performance_id,
        capture_on=args.capture_on,
        rights_from=args.rights_from,
        rights_to=args.rights_to,
        territory=args.territory,
        capture_cost_cents=parse_cents(args.cost, "capture cost"),
        notes=args.notes,
    )
    return Result(row, _capture_table([row]))


def _list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = capture.list_captures(ctx.conn, production_code=args.production, status=args.status)
    return Result(rows, _capture_table(rows))


def _status(ctx: Context, args: argparse.Namespace) -> Result:
    row = capture.set_capture_status(
        ctx.conn, ctx.require_actor(), args.code, args.status, capture_on=args.capture_on
    )
    return Result(row, _capture_table([row]))


def _consent_add(ctx: Context, args: argparse.Namespace) -> Result:
    row = capture.add_consent(
        ctx.conn,
        ctx.require_actor(),
        args.code,
        args.person,
        kind=args.kind,
        fee_cents=parse_cents(args.fee, "fee"),
    )
    return Result(row, _consent_table([row]))


def _consent_status(ctx: Context, args: argparse.Namespace) -> Result:
    row = capture.set_consent_status(
        ctx.conn,
        ctx.require_actor(),
        args.code,
        args.person,
        args.status,
        decided_on=args.decided_on,
    )
    return Result(row, _consent_table([row]))


def _consent_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = capture.list_consents(ctx.conn, args.code)
    return Result(rows, _consent_table(rows))


def _release_add(ctx: Context, args: argparse.Namespace) -> Result:
    row = capture.add_release(
        ctx.conn,
        ctx.require_actor(),
        args.code,
        platform=args.platform,
        window_from=args.window_from,
        window_to=args.window_to,
        price_cents=parse_cents(args.price, "price"),
        house_share_bp=args.house_share_bp,
    )
    return Result(row, _release_table([row]))


def _release_status(ctx: Context, args: argparse.Namespace) -> Result:
    row = capture.set_release_status(ctx.conn, ctx.require_actor(), args.release_id, args.status)
    return Result(row, _release_table([row]))


def _release_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = capture.list_releases(ctx.conn, args.capture)
    return Result(rows, _release_table(rows))


def _sales(ctx: Context, args: argparse.Namespace) -> Result:
    row = capture.record_sales(
        ctx.conn,
        ctx.require_actor(),
        args.release_id,
        occurred_on=args.occurred_on,
        views=args.views,
        gross_cents=parse_cents(args.gross, "gross"),
        refunds_cents=parse_cents(args.refunds, "refunds"),
        platform_fee_cents=parse_cents(args.platform_fee, "platform fee"),
    )
    text = (
        f"{row['occurred_on']}: {row['views']} view(s), gross"
        f" {format_cents(int(row['gross_cents']))}, net"
        f" {format_cents(int(row['net_cents']))} — house"
        f" {format_cents(int(row['house_cents']))}, platform"
        f" {format_cents(int(row['platform_cents']))}"
    )
    return Result(row, text)


def _sales_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = capture.list_sales(ctx.conn, args.release_id)
    shown = []
    for row in rows:
        item = dict(row)
        item["gross"] = format_cents(int(row["gross_cents"]))
        item["house"] = format_cents(int(row["house_cents"]))
        shown.append(item)
    text = table(
        shown,
        [
            ("occurred_on", "On"),
            ("views", "Views"),
            ("gross", "Gross"),
            ("house", "House share"),
        ],
    )
    return Result(rows, text)


def _report(ctx: Context, args: argparse.Namespace) -> Result:
    if args.kind == "consents":
        report = capture.consent_gap_report(ctx.conn)
        lines = [f"{report['blocked_captures']} capture(s) blocked by consents"]
        for item in report["captures"]:
            blockers = ", ".join(f"{b['person_code']} ({b['status']})" for b in item["blocking"])
            lines.append(
                f"{item['capture_code']} [{item['status']}]: {blockers or 'no consents recorded'}"
            )
        return Result(report, "\n".join(lines))
    if args.kind == "rights":
        if not args.as_of:
            raise ValidationError("rights report needs --as-of", code="date_required")
        report = capture.rights_report(ctx.conn, as_of=args.as_of, within_days=args.within_days)
        text = (
            f"As of {report['as_of']}: {len(report['rights_expiring'])} rights"
            f" window(s) expiring within {report['within_days']}d,"
            f" {len(report['open_releases_past_window'])} open release(s)"
            " past their window"
        )
        if report["rights_expiring"]:
            text += "\n" + _capture_table(report["rights_expiring"])
        return Result(report, text)
    if args.kind == "fees":
        report = capture.fees_due_report(ctx.conn)
        lines = [f"Consent fees due: {format_cents(int(report['total_cents']))}"]
        for person, amount in report["by_person"].items():
            lines.append(f"{person}: {format_cents(int(amount))}")
        return Result(report, "\n".join(lines))
    if not args.since or not args.until:
        raise ValidationError("money report needs --since and --until", code="window_required")
    report = capture.money_report(ctx.conn, since=args.since, until=args.until)
    platforms = ", ".join(
        f"{name} house {format_cents(int(bucket['house_cents']))}"
        for name, bucket in report["by_platform"].items()
    )
    text = (
        f"{report['since']}..{report['until']}: {report['views']} view(s),"
        f" gross {format_cents(int(report['gross_cents']))}, refunds"
        f" {format_cents(int(report['refunds_cents']))}, fees"
        f" {format_cents(int(report['platform_fees_cents']))} — house"
        f" {format_cents(int(report['house_cents']))}, platform"
        f" {format_cents(int(report['platform_cents']))}"
    )
    if platforms:
        text += f"\nBy platform: {platforms}"
    return Result(report, text)
