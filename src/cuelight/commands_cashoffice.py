"""CLI commands for the box-office cash office."""

from __future__ import annotations

import argparse
from typing import Any

from cuelight import cashoffice
from cuelight.cli_common import Context, Result, add_command, add_group
from cuelight.render import money_rows, table
from cuelight.validation import format_bp, format_cents, parse_cents, parse_percent_bp


def register(subparsers: Any) -> None:
    """Register the ``cashoffice`` command group."""
    group = add_group(subparsers, "cashoffice", "Tills, banking, card settlement")

    open_cmd = add_command(group, "session-open", "Open a till session", _session_open)
    open_cmd.add_argument("code")
    open_cmd.add_argument("venue")
    open_cmd.add_argument("operator_name")
    open_cmd.add_argument("till_label")
    open_cmd.add_argument("business_on")
    open_cmd.add_argument("opened_at")
    open_cmd.add_argument("--float", default="0")
    open_cmd.add_argument("--threshold", default="5.00")
    open_cmd.add_argument("--performance", type=int)
    open_cmd.add_argument("--notes", default="")

    sessions = add_command(group, "sessions", "List till sessions", _session_list)
    sessions.add_argument("--venue")
    sessions.add_argument("--status", choices=cashoffice.SESSION_STATUSES)
    sessions.add_argument("--operator")
    sessions.add_argument("--business-on")

    show = add_command(group, "session-show", "Show one till session", _session_show)
    show.add_argument("code")

    movement = add_command(group, "movement-add", "Record a cash movement", _movement_add)
    movement.add_argument("session")
    movement.add_argument("code")
    movement.add_argument("kind", choices=cashoffice.MOVEMENT_KINDS)
    movement.add_argument("amount")
    movement.add_argument("occurred_at")
    movement.add_argument("--tender", default="cash", choices=cashoffice.TENDERS)
    movement.add_argument("--reference", default="")
    movement.add_argument("--note", default="")

    movements = add_command(group, "movements", "List session movements", _movement_list)
    movements.add_argument("session")

    count = add_command(group, "session-count", "Count each tender", _session_count)
    count.add_argument("code")
    count.add_argument("counted_at")
    count.add_argument("--cash", default="0")
    count.add_argument("--card", default="0")
    count.add_argument("--voucher", default="0")
    count.add_argument("--other", default="0")
    count.add_argument("--explanation", default="")

    explain = add_command(
        group, "session-explain", "Explain an over-threshold variance", _session_explain
    )
    explain.add_argument("code")
    explain.add_argument("explanation")

    signoff = add_command(
        group, "session-signoff", "Second-person sign-off of a count", _session_signoff
    )
    signoff.add_argument("code")
    signoff.add_argument("signer_name")
    signoff.add_argument("signed_off_at")

    close = add_command(group, "session-close", "Close a counted session", _session_close)
    close.add_argument("code")
    close.add_argument("closed_at")

    void = add_command(group, "session-void", "Void an open session", _session_void)
    void.add_argument("code")
    void.add_argument("reason")

    bank = add_command(group, "bank-add", "Bank closed sessions' cash", _bank_add)
    bank.add_argument("code")
    bank.add_argument("venue")
    bank.add_argument("bank_reference")
    bank.add_argument("deposit_on")
    bank.add_argument("sessions", nargs="+")
    bank.add_argument("--notes", default="")

    banks = add_command(group, "banks", "List banking batches", _bank_list)
    banks.add_argument("--venue")

    bank_show = add_command(group, "bank-show", "Show one banking batch", _bank_show)
    bank_show.add_argument("code")

    settlement = add_command(group, "settlement-add", "Open a card settlement", _settlement_add)
    settlement.add_argument("code")
    settlement.add_argument("venue")
    settlement.add_argument("provider")
    settlement.add_argument("period_from_on")
    settlement.add_argument("period_to_on")
    settlement.add_argument("gross")
    settlement.add_argument("--fee-percent", default="0")
    settlement.add_argument("--no-chargebacks", action="store_true")
    settlement.add_argument("--notes", default="")

    settlements = add_command(group, "settlements", "List card settlements", _settlement_list)
    settlements.add_argument("--venue")
    settlements.add_argument("--status", choices=cashoffice.SETTLEMENT_STATUSES)
    settlements.add_argument("--provider")

    settlement_show = add_command(
        group, "settlement-show", "Show one card settlement", _settlement_show
    )
    settlement_show.add_argument("code")

    settle = add_command(group, "settlement-settle", "Mark a settlement paid", _settlement_settle)
    settle.add_argument("code")
    settle.add_argument("settled_on")
    settle.add_argument("reference")

    settlement_void = add_command(
        group, "settlement-void", "Void a pending settlement", _settlement_void
    )
    settlement_void.add_argument("code")
    settlement_void.add_argument("reason")

    chargeback = add_command(group, "chargeback-add", "Record a card chargeback", _chargeback_add)
    chargeback.add_argument("code")
    chargeback.add_argument("settlement")
    chargeback.add_argument("amount")
    chargeback.add_argument("received_on")
    chargeback.add_argument("reason")

    chargebacks = add_command(group, "chargebacks", "List chargebacks", _chargeback_list)
    chargebacks.add_argument("--status", choices=cashoffice.CHARGEBACK_STATUSES)
    chargebacks.add_argument("--settlement")

    chargeback_void = add_command(
        group, "chargeback-void", "Void a pending chargeback", _chargeback_void
    )
    chargeback_void.add_argument("code")
    chargeback_void.add_argument("reason")

    unbanked = add_command(group, "unbanked", "Unbanked cash by venue", _unbanked)
    unbanked.add_argument("--venue")

    variance = add_command(group, "variance", "Variance history by operator", _variance)
    variance.add_argument("from_on")
    variance.add_argument("to_on")
    variance.add_argument("--operator")

    unsettled = add_command(group, "unsettled", "Unsettled card totals", _unsettled)
    unsettled.add_argument("--venue")

    digest = add_command(group, "digest", "Cash-office digest", _digest)
    digest.add_argument("as_of")


def _session_table(rows: list[dict[str, Any]]) -> str:
    shown = money_rows(
        rows,
        {"opening_float_cents": "float", "bankable_cash_cents": "bankable"},
    )
    for row in shown:
        variance = row.get("variance") or {}
        row["variance_total"] = format_cents(int(variance["total_cents"])) if variance else "-"
        row["expected_cash"] = format_cents(int(row["expected_cents"]["cash"]))
    return table(
        shown,
        [
            ("code", "Session"),
            ("venue_code", "Venue"),
            ("operator_name", "Operator"),
            ("till_label", "Till"),
            ("business_on", "Business"),
            ("status", "Status"),
            ("float", "Float"),
            ("expected_cash", "Expected cash"),
            ("variance_total", "Variance"),
            ("bankable", "Bankable"),
            ("banking_batch_code", "Banked in"),
        ],
    )


def _session_open(ctx: Context, args: argparse.Namespace) -> Result:
    data = cashoffice.open_session(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        venue_code=args.venue,
        operator_name=args.operator_name,
        till_label=args.till_label,
        business_on=args.business_on,
        opened_at=args.opened_at,
        opening_float_cents=parse_cents(args.float, "float"),
        variance_threshold_cents=parse_cents(args.threshold, "threshold"),
        performance_id=args.performance,
        notes=args.notes,
    )
    return Result(
        data,
        f"Till session {data['code']} open at {data['venue_code']}"
        f" for {data['operator_name']} on {data['till_label']},"
        f" float {format_cents(int(data['opening_float_cents']))}.",
    )


def _session_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = cashoffice.list_sessions(
        ctx.conn,
        venue_code=args.venue,
        status=args.status,
        operator_name=args.operator,
        business_on=args.business_on,
    )
    return Result(rows, _session_table(rows))


def _session_show(ctx: Context, args: argparse.Namespace) -> Result:
    data = cashoffice.get_session(ctx.conn, args.code)
    rows = []
    for tender in cashoffice.TENDERS:
        counted = data["counted_cents"]
        variance = data["variance"]
        rows.append(
            {
                "tender": tender,
                "expected": format_cents(int(data["expected_cents"][tender])),
                "counted": (format_cents(int(counted[tender])) if counted is not None else "-"),
                "variance": (
                    format_cents(int(variance["by_tender"][tender]))
                    if variance is not None
                    else "-"
                ),
            }
        )
    lines = [
        _session_table([data]),
        table(
            rows,
            [
                ("tender", "Tender"),
                ("expected", "Expected"),
                ("counted", "Counted"),
                ("variance", "Variance"),
            ],
        ),
    ]
    if data["boxoffice_sales_cents"] is not None:
        lines.append(
            "Box-office order money for the performance (no tender split):"
            f" {format_cents(int(data['boxoffice_sales_cents']))}."
        )
    if data["variance"] and data["variance"]["over_threshold"]:
        lines.append(
            f"Variance exceeds the {format_cents(int(data['variance_threshold_cents']))}"
            " threshold: explanation and second-person sign-off required."
        )
    return Result(data, "\n".join(lines))


def _movement_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = cashoffice.add_movement(
        ctx.conn,
        ctx.require_actor(),
        args.session,
        code=args.code,
        kind=args.kind,
        amount_cents=parse_cents(args.amount, "amount"),
        occurred_at=args.occurred_at,
        tender=args.tender,
        reference=args.reference,
        note=args.note,
    )
    return Result(
        data,
        f"Movement {args.code} ({args.kind} {args.tender}) recorded on"
        f" {data['code']}; expected {args.tender}"
        f" {format_cents(int(data['expected_cents'][args.tender]))}.",
    )


def _movement_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = cashoffice.list_movements(ctx.conn, args.session)
    shown = money_rows(rows, {"amount_cents": "amount"})
    return Result(
        rows,
        table(
            shown,
            [
                ("code", "Movement"),
                ("kind", "Kind"),
                ("tender", "Tender"),
                ("amount", "Amount"),
                ("reference", "Reference"),
                ("occurred_at", "When"),
            ],
        ),
    )


def _session_count(ctx: Context, args: argparse.Namespace) -> Result:
    data = cashoffice.count_session(
        ctx.conn,
        ctx.require_actor(),
        args.code,
        counted_cents={
            "cash": parse_cents(args.cash, "cash"),
            "card": parse_cents(args.card, "card"),
            "voucher": parse_cents(args.voucher, "voucher"),
            "other": parse_cents(args.other, "other"),
        },
        counted_at=args.counted_at,
        explanation=args.explanation,
    )
    variance = data["variance"] or {}
    return Result(
        data,
        f"Session {data['code']} counted: variance"
        f" {format_cents(int(variance.get('total_cents', 0)))}"
        f"{' (over threshold)' if variance.get('over_threshold') else ''}.",
    )


def _session_explain(ctx: Context, args: argparse.Namespace) -> Result:
    data = cashoffice.explain_variance(
        ctx.conn, ctx.require_actor(), args.code, explanation=args.explanation
    )
    return Result(data, f"Variance explanation recorded for session {data['code']}.")


def _session_signoff(ctx: Context, args: argparse.Namespace) -> Result:
    data = cashoffice.sign_off_session(
        ctx.conn,
        ctx.require_actor(),
        args.code,
        signer_name=args.signer_name,
        signed_off_at=args.signed_off_at,
    )
    return Result(data, f"Session {data['code']} signed off by {data['signer_name']}.")


def _session_close(ctx: Context, args: argparse.Namespace) -> Result:
    data = cashoffice.close_session(
        ctx.conn, ctx.require_actor(), args.code, closed_at=args.closed_at
    )
    variance = data["variance"] or {}
    return Result(
        data,
        f"Session {data['code']} closed: variance"
        f" {format_cents(int(variance.get('total_cents', 0)))}, bankable cash"
        f" {format_cents(int(data['bankable_cash_cents'] or 0))}.",
    )


def _session_void(ctx: Context, args: argparse.Namespace) -> Result:
    data = cashoffice.void_session(ctx.conn, ctx.require_actor(), args.code, reason=args.reason)
    return Result(data, f"Session {data['code']} voided.")


def _bank_table(rows: list[dict[str, Any]]) -> str:
    shown = money_rows(rows, {"total_cents": "total"})
    return table(
        shown,
        [
            ("code", "Batch"),
            ("venue_code", "Venue"),
            ("bank_reference", "Reference"),
            ("deposit_on", "Deposit"),
            ("session_count", "Sessions"),
            ("total", "Total"),
        ],
    )


def _bank_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = cashoffice.create_banking_batch(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        venue_code=args.venue,
        bank_reference=args.bank_reference,
        deposit_on=args.deposit_on,
        session_codes=list(args.sessions),
        notes=args.notes,
    )
    return Result(
        data,
        f"Banking batch {data['code']} ({data['bank_reference']}):"
        f" {format_cents(int(data['total_cents']))} from"
        f" {data['session_count']} session(s).",
    )


def _bank_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = cashoffice.list_banking_batches(ctx.conn, venue_code=args.venue)
    return Result(rows, _bank_table(rows))


def _bank_show(ctx: Context, args: argparse.Namespace) -> Result:
    data = cashoffice.get_banking_batch(ctx.conn, args.code)
    shown = money_rows(
        data["sessions"],
        {"banked_cents": "banked", "retained_float_cents": "retained"},
    )
    lines = [
        _bank_table([data]),
        table(
            shown,
            [
                ("session_code", "Session"),
                ("operator_name", "Operator"),
                ("business_on", "Business"),
                ("banked", "Banked"),
                ("retained", "Float kept"),
            ],
        ),
    ]
    return Result(data, "\n".join(lines))


def _settlement_table(rows: list[dict[str, Any]]) -> str:
    shown = money_rows(
        rows,
        {
            "gross_cents": "gross",
            "fee_cents": "fees",
            "chargeback_cents": "chargebacks",
            "net_cents": "net",
        },
    )
    for row in shown:
        row["fee_rate"] = format_bp(int(row["fee_bp"]))
    return table(
        shown,
        [
            ("code", "Settlement"),
            ("venue_code", "Venue"),
            ("provider", "Provider"),
            ("period_from_on", "From"),
            ("period_to_on", "To"),
            ("gross", "Gross"),
            ("fee_rate", "Fee rate"),
            ("fees", "Fees"),
            ("chargebacks", "Chargebacks"),
            ("net", "Net"),
            ("status", "Status"),
        ],
    )


def _settlement_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = cashoffice.create_settlement(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        venue_code=args.venue,
        provider=args.provider,
        period_from_on=args.period_from_on,
        period_to_on=args.period_to_on,
        gross_cents=parse_cents(args.gross, "gross"),
        fee_bp=parse_percent_bp(args.fee_percent, "fee_percent"),
        apply_chargebacks=not args.no_chargebacks,
        notes=args.notes,
    )
    return Result(
        data,
        f"Settlement {data['code']} ({data['provider']}): gross"
        f" {format_cents(int(data['gross_cents']))}, fees"
        f" {format_cents(int(data['fee_cents']))}, chargebacks"
        f" {format_cents(int(data['chargeback_cents']))}, net"
        f" {format_cents(int(data['net_cents']))}.",
    )


def _settlement_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = cashoffice.list_settlements(
        ctx.conn, venue_code=args.venue, status=args.status, provider=args.provider
    )
    return Result(rows, _settlement_table(rows))


def _settlement_show(ctx: Context, args: argparse.Namespace) -> Result:
    data = cashoffice.get_settlement(ctx.conn, args.code)
    lines = [_settlement_table([data])]
    if data["chargebacks"]:
        shown = money_rows(data["chargebacks"], {"amount_cents": "amount"})
        lines.append(
            table(
                shown,
                [
                    ("code", "Chargeback"),
                    ("amount", "Amount"),
                    ("received_on", "Received"),
                    ("reason", "Reason"),
                ],
            )
        )
    return Result(data, "\n".join(lines))


def _settlement_settle(ctx: Context, args: argparse.Namespace) -> Result:
    data = cashoffice.settle_settlement(
        ctx.conn,
        ctx.require_actor(),
        args.code,
        settled_on=args.settled_on,
        reference=args.reference,
    )
    return Result(
        data,
        f"Settlement {data['code']} settled: net"
        f" {format_cents(int(data['net_cents']))} ({data['settlement_reference']}).",
    )


def _settlement_void(ctx: Context, args: argparse.Namespace) -> Result:
    data = cashoffice.void_settlement(ctx.conn, ctx.require_actor(), args.code, reason=args.reason)
    return Result(data, f"Settlement {data['code']} voided.")


def _chargeback_table(rows: list[dict[str, Any]]) -> str:
    shown = money_rows(rows, {"amount_cents": "amount"})
    return table(
        shown,
        [
            ("code", "Chargeback"),
            ("settlement_code", "Against"),
            ("provider", "Provider"),
            ("amount", "Amount"),
            ("received_on", "Received"),
            ("status", "Status"),
            ("applied_settlement_code", "Deducted in"),
        ],
    )


def _chargeback_add(ctx: Context, args: argparse.Namespace) -> Result:
    data = cashoffice.add_chargeback(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        settlement_code=args.settlement,
        amount_cents=parse_cents(args.amount, "amount"),
        reason=args.reason,
        received_on=args.received_on,
    )
    return Result(
        data,
        f"Chargeback {data['code']} of"
        f" {format_cents(int(data['amount_cents']))} against"
        f" {data['settlement_code']}, pending deduction.",
    )


def _chargeback_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = cashoffice.list_chargebacks(
        ctx.conn, status=args.status, settlement_code=args.settlement
    )
    return Result(rows, _chargeback_table(rows))


def _chargeback_void(ctx: Context, args: argparse.Namespace) -> Result:
    data = cashoffice.void_chargeback(ctx.conn, ctx.require_actor(), args.code, reason=args.reason)
    return Result(data, f"Chargeback {data['code']} voided.")


def _unbanked(ctx: Context, args: argparse.Namespace) -> Result:
    data = cashoffice.unbanked_report(ctx.conn, venue_code=args.venue)
    shown = money_rows(
        data["by_venue"],
        {
            "unbanked_cash_cents": "unbanked",
            "live_expected_cash_cents": "live_cash",
        },
    )
    lines = [
        f"Unbanked cash {format_cents(int(data['unbanked_cash_cents']))} across"
        f" {data['unbanked_sessions']} closed session(s);"
        f" {data['live_sessions']} live till(s) holding expected"
        f" {format_cents(int(data['live_expected_cash_cents']))}.",
        table(
            shown,
            [
                ("venue_code", "Venue"),
                ("unbanked_sessions", "Unbanked sessions"),
                ("unbanked", "Unbanked cash"),
                ("oldest_business_on", "Oldest"),
                ("live_sessions", "Live tills"),
                ("live_cash", "Live expected"),
            ],
        ),
    ]
    return Result(data, "\n".join(lines), exit_code=1 if data["unbanked_sessions"] else 0)


def _variance(ctx: Context, args: argparse.Namespace) -> Result:
    data = cashoffice.variance_report(
        ctx.conn, from_on=args.from_on, to_on=args.to_on, operator_name=args.operator
    )
    shown = money_rows(
        data["by_operator"],
        {
            "net_variance_cents": "net",
            "absolute_variance_cents": "absolute",
            "worst_variance_cents": "worst",
        },
    )
    lines = [
        f"Variance {data['from_on']} to {data['to_on']}:"
        f" {data['sessions']} counted session(s), net"
        f" {format_cents(int(data['net_variance_cents']))},"
        f" {data['over_threshold']} over threshold.",
        table(
            shown,
            [
                ("operator_name", "Operator"),
                ("sessions", "Sessions"),
                ("net", "Net variance"),
                ("absolute", "Absolute"),
                ("over_threshold", "Over threshold"),
                ("worst_session", "Worst session"),
                ("worst", "Worst variance"),
            ],
        ),
    ]
    return Result(data, "\n".join(lines))


def _unsettled(ctx: Context, args: argparse.Namespace) -> Result:
    data = cashoffice.unsettled_report(ctx.conn, venue_code=args.venue)
    shown = money_rows(
        data["by_provider"],
        {"gross_cents": "gross", "fee_cents": "fees", "net_cents": "net"},
    )
    lines = [
        f"{data['pending_settlements']} pending settlement(s): gross"
        f" {format_cents(int(data['gross_cents']))}, fees"
        f" {format_cents(int(data['fee_cents']))}, net"
        f" {format_cents(int(data['net_cents']))};"
        f" {data['pending_chargebacks']} pending chargeback(s) of"
        f" {format_cents(int(data['pending_chargeback_cents']))}.",
        table(
            shown,
            [
                ("venue_code", "Venue"),
                ("provider", "Provider"),
                ("settlements", "Settlements"),
                ("gross", "Gross"),
                ("fees", "Fees"),
                ("net", "Net"),
            ],
        ),
    ]
    return Result(data, "\n".join(lines))


def _digest(ctx: Context, args: argparse.Namespace) -> Result:
    data = cashoffice.digest(ctx.conn, as_of=args.as_of)
    text = (
        f"As of {data['as_of']}: {data['live_sessions']} live till(s),"
        f" {data['stale_count']} open past their performance date,"
        f" unbanked {format_cents(int(data['unbanked']['unbanked_cash_cents']))},"
        f" unsettled net {format_cents(int(data['unsettled']['net_cents']))},"
        f" {data['attention_count']} item(s) needing attention."
    )
    return Result(data, text, exit_code=1 if data["attention_count"] else 0)
