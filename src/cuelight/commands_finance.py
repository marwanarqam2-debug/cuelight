"""CLI commands for budgets and invoicing."""

from __future__ import annotations

import argparse
from typing import Any

from cuelight import finance
from cuelight.cli_common import Context, Result, add_command, add_group
from cuelight.render import key_values, money_suffix_row, table
from cuelight.validation import format_bp, format_cents, parse_cents, parse_percent_bp


def _budget_text(budget: dict[str, Any]) -> str:
    shown = money_suffix_row(
        budget,
        "planned_cents",
        "contingency_cents",
        "planned_with_contingency_cents",
        "committed_cents",
        "actual_cents",
        "remaining_cents",
    )
    shown["contingency_rate"] = format_bp(int(budget["contingency_bp"]))
    lines = [
        key_values(
            shown,
            [
                ("code", "Budget"),
                ("name", "Name"),
                ("production_code", "Production"),
                ("status", "Status"),
                ("planned", "Planned"),
                ("contingency_rate", "Contingency rate"),
                ("contingency", "Contingency"),
                ("planned_with_contingency", "Planned + contingency"),
                ("committed", "Committed"),
                ("actual", "Actual"),
                ("remaining", "Remaining"),
            ],
        )
    ]
    if budget.get("lines"):
        rows = [
            money_suffix_row(
                line, "planned_cents", "committed_cents", "actual_cents", "remaining_cents"
            )
            for line in budget["lines"]
        ]
        lines.append(
            table(
                rows,
                [
                    ("id", "ID"),
                    ("category", "Category"),
                    ("description", "Description"),
                    ("planned", "Planned"),
                    ("committed", "Committed"),
                    ("actual", "Actual"),
                    ("remaining", "Remaining"),
                    ("over_budget", "Over"),
                ],
            )
        )
    return "\n".join(lines)


def _invoice_text(invoice: dict[str, Any]) -> str:
    shown = money_suffix_row(
        invoice, "subtotal_cents", "tax_cents", "total_cents", "paid_cents", "balance_cents"
    )
    shown["tax_rate"] = format_bp(int(invoice["tax_bp"]))
    lines = [
        key_values(
            shown,
            [
                ("code", "Invoice"),
                ("payee_name", "Payee"),
                ("payee_email", "Payee email"),
                ("budget_code", "Budget"),
                ("production_code", "Production"),
                ("status", "Status"),
                ("issued_on", "Issued"),
                ("due_on", "Due"),
                ("subtotal", "Subtotal"),
                ("tax_rate", "Tax rate"),
                ("tax", "Tax"),
                ("total", "Total"),
                ("paid", "Paid"),
                ("balance", "Balance"),
            ],
        )
    ]
    if invoice.get("lines"):
        rows = [money_suffix_row(line, "unit_cents", "amount_cents") for line in invoice["lines"]]
        lines.append(
            table(
                rows,
                [
                    ("id", "ID"),
                    ("description", "Description"),
                    ("quantity", "Qty"),
                    ("unit", "Unit"),
                    ("amount", "Amount"),
                    ("budget_line_id", "Budget line"),
                ],
            )
        )
    if invoice.get("payments"):
        rows = [money_suffix_row(p, "amount_cents") for p in invoice["payments"]]
        lines.append(
            table(
                rows,
                [
                    ("paid_on", "Paid on"),
                    ("amount", "Amount"),
                    ("method", "Method"),
                    ("reference", "Reference"),
                ],
            )
        )
    return "\n".join(lines)


def register(subparsers: Any) -> None:
    """Register the ``finance`` command group."""
    group = add_group(subparsers, "finance", "Budgets and invoicing")
    budget_add = add_command(group, "budget-add", "Open a budget", _budget_add)
    budget_add.add_argument("code")
    budget_add.add_argument("production")
    budget_add.add_argument("name")
    budget_add.add_argument("--contingency-percent", default="0")
    budget_list = add_command(group, "budget-list", "List budgets", _budget_list)
    budget_list.add_argument("--production")
    budget_list.add_argument("--status", choices=finance.BUDGET_STATUSES)
    budget_show = add_command(group, "budget-show", "Show one budget", _budget_show)
    budget_show.add_argument("code")
    budget_update = add_command(group, "budget-update", "Rename / contingency", _budget_update)
    budget_update.add_argument("code")
    budget_update.add_argument("--name")
    budget_update.add_argument("--contingency-percent")
    budget_status = add_command(group, "budget-status", "Move budget status", _budget_status)
    budget_status.add_argument("code")
    budget_status.add_argument("status", choices=finance.BUDGET_STATUSES)
    line_add = add_command(group, "budget-line-add", "Add a budget line", _budget_line_add)
    line_add.add_argument("budget")
    line_add.add_argument("category", choices=finance.BUDGET_CATEGORIES)
    line_add.add_argument("--planned", default="0")
    line_add.add_argument("--committed", default="0")
    line_add.add_argument("--actual", default="0")
    line_add.add_argument("--description", default="")
    line_update = add_command(
        group, "budget-line-update", "Update a budget line", _budget_line_update
    )
    line_update.add_argument("id", type=int)
    line_update.add_argument("--planned")
    line_update.add_argument("--committed")
    line_update.add_argument("--actual")
    line_update.add_argument("--description")
    variance = add_command(group, "budget-variance", "Budget variance report", _variance)
    variance.add_argument("code")

    invoice_add = add_command(group, "invoice-add", "Open an invoice", _invoice_add)
    invoice_add.add_argument("code")
    invoice_add.add_argument("payee")
    invoice_add.add_argument("--email", default="")
    invoice_add.add_argument("--budget")
    invoice_add.add_argument("--production")
    invoice_add.add_argument("--tax-percent", default="0")
    invoice_add.add_argument("--notes", default="")
    invoice_line = add_command(group, "invoice-line-add", "Add an invoice line", _invoice_line)
    invoice_line.add_argument("invoice")
    invoice_line.add_argument("description")
    invoice_line.add_argument("unit_price")
    invoice_line.add_argument("--quantity", type=int, default=1)
    invoice_line.add_argument("--budget-line", type=int)
    invoice_issue = add_command(group, "invoice-issue", "Issue an invoice", _invoice_issue)
    invoice_issue.add_argument("code")
    invoice_issue.add_argument("issued_on")
    invoice_issue.add_argument("--due")
    invoice_pay = add_command(group, "invoice-pay", "Pay an invoice", _invoice_pay)
    invoice_pay.add_argument("code")
    invoice_pay.add_argument("amount")
    invoice_pay.add_argument("paid_on")
    invoice_pay.add_argument("--method", choices=finance.PAYMENT_METHODS, default="transfer")
    invoice_pay.add_argument("--reference", default="")
    invoice_void = add_command(group, "invoice-void", "Void an invoice", _invoice_void)
    invoice_void.add_argument("code")
    invoice_show = add_command(group, "invoice-show", "Show one invoice", _invoice_show)
    invoice_show.add_argument("code")
    invoice_list = add_command(group, "invoice-list", "List invoices", _invoice_list)
    invoice_list.add_argument("--status", choices=finance.INVOICE_STATUSES)
    invoice_list.add_argument("--production")
    invoice_list.add_argument("--budget")
    overdue = add_command(group, "invoice-overdue", "Sweep overdue invoices", _overdue)
    overdue.add_argument("as_of")
    aging = add_command(group, "aging", "Aging report", _aging)
    aging.add_argument("as_of")
    cost = add_command(group, "production-cost", "Production cost summary", _cost)
    cost.add_argument("production")


def _budget_add(ctx: Context, args: argparse.Namespace) -> Result:
    budget = finance.add_budget(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        production_code=args.production,
        name=args.name,
        contingency_bp=parse_percent_bp(args.contingency_percent, "contingency_percent"),
    )
    return Result(budget, _budget_text(budget))


def _budget_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = finance.list_budgets(ctx.conn, production_code=args.production, status=args.status)
    shown = [money_suffix_row(r, "planned_cents", "actual_cents", "remaining_cents") for r in rows]
    text = table(
        shown,
        [
            ("code", "Budget"),
            ("production_code", "Production"),
            ("status", "Status"),
            ("planned", "Planned"),
            ("actual", "Actual"),
            ("remaining", "Remaining"),
        ],
    )
    return Result(rows, text)


def _budget_show(ctx: Context, args: argparse.Namespace) -> Result:
    budget = finance.get_budget(ctx.conn, args.code)
    return Result(budget, _budget_text(budget))


def _budget_update(ctx: Context, args: argparse.Namespace) -> Result:
    budget = finance.update_budget(
        ctx.conn,
        ctx.require_actor(),
        args.code,
        name=args.name,
        contingency_bp=(
            parse_percent_bp(args.contingency_percent, "contingency_percent")
            if args.contingency_percent is not None
            else None
        ),
    )
    return Result(budget, _budget_text(budget))


def _budget_status(ctx: Context, args: argparse.Namespace) -> Result:
    budget = finance.set_budget_status(ctx.conn, ctx.require_actor(), args.code, args.status)
    return Result(budget, _budget_text(budget))


def _budget_line_add(ctx: Context, args: argparse.Namespace) -> Result:
    line = finance.add_budget_line(
        ctx.conn,
        ctx.require_actor(),
        budget_code=args.budget,
        category=args.category,
        planned_cents=parse_cents(args.planned, "planned"),
        committed_cents=parse_cents(args.committed, "committed"),
        actual_cents=parse_cents(args.actual, "actual"),
        description=args.description,
    )
    shown = money_suffix_row(
        line, "planned_cents", "committed_cents", "actual_cents", "remaining_cents"
    )
    text = table(
        [shown],
        [
            ("id", "ID"),
            ("budget_code", "Budget"),
            ("category", "Category"),
            ("planned", "Planned"),
            ("committed", "Committed"),
            ("actual", "Actual"),
            ("remaining", "Remaining"),
        ],
    )
    return Result(line, text)


def _budget_line_update(ctx: Context, args: argparse.Namespace) -> Result:
    line = finance.update_budget_line(
        ctx.conn,
        ctx.require_actor(),
        args.id,
        planned_cents=parse_cents(args.planned, "planned") if args.planned else None,
        committed_cents=parse_cents(args.committed, "committed") if args.committed else None,
        actual_cents=parse_cents(args.actual, "actual") if args.actual else None,
        description=args.description,
    )
    shown = money_suffix_row(
        line, "planned_cents", "committed_cents", "actual_cents", "remaining_cents"
    )
    text = table(
        [shown],
        [
            ("id", "ID"),
            ("budget_code", "Budget"),
            ("category", "Category"),
            ("planned", "Planned"),
            ("committed", "Committed"),
            ("actual", "Actual"),
            ("remaining", "Remaining"),
        ],
    )
    return Result(line, text)


def _variance(ctx: Context, args: argparse.Namespace) -> Result:
    report = finance.budget_variance(ctx.conn, args.code)
    rows = []
    for entry in report["categories"]:
        shown = money_suffix_row(
            entry, "planned_cents", "committed_cents", "actual_cents", "remaining_cents"
        )
        shown["spent"] = format_bp(int(entry["spent_bp"]))
        rows.append(shown)
    lines = [
        f"Budget {report['budget_code']} ({report['production_code']},"
        f" {report['status']}): planned {format_cents(int(report['planned_cents']))}"
        f" + contingency {format_cents(int(report['contingency_cents']))},"
        f" actual {format_cents(int(report['actual_cents']))}"
        f" ({format_bp(int(report['spent_bp']))} of planned),"
        f" remaining {format_cents(int(report['remaining_cents']))}.",
        table(
            rows,
            [
                ("category", "Category"),
                ("planned", "Planned"),
                ("committed", "Committed"),
                ("actual", "Actual"),
                ("remaining", "Remaining"),
                ("spent", "Spent"),
                ("over_budget", "Over"),
            ],
        ),
    ]
    if report["over_budget_categories"]:
        lines.append("Over budget: " + ", ".join(str(c) for c in report["over_budget_categories"]))
    return Result(report, "\n".join(lines))


def _invoice_add(ctx: Context, args: argparse.Namespace) -> Result:
    invoice = finance.add_invoice(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        payee_name=args.payee,
        payee_email=args.email,
        budget_code=args.budget,
        production_code=args.production,
        tax_bp=parse_percent_bp(args.tax_percent, "tax_percent"),
        notes=args.notes,
    )
    return Result(invoice, _invoice_text(invoice))


def _invoice_line(ctx: Context, args: argparse.Namespace) -> Result:
    invoice = finance.add_invoice_line(
        ctx.conn,
        ctx.require_actor(),
        invoice_code=args.invoice,
        description=args.description,
        unit_cents=parse_cents(args.unit_price, "unit_price"),
        quantity=args.quantity,
        budget_line_id=args.budget_line,
    )
    return Result(invoice, _invoice_text(invoice))


def _invoice_issue(ctx: Context, args: argparse.Namespace) -> Result:
    invoice = finance.issue_invoice(
        ctx.conn, ctx.require_actor(), args.code, issued_on=args.issued_on, due_on=args.due
    )
    return Result(invoice, _invoice_text(invoice))


def _invoice_pay(ctx: Context, args: argparse.Namespace) -> Result:
    invoice = finance.pay_invoice(
        ctx.conn,
        ctx.require_actor(),
        args.code,
        amount_cents=parse_cents(args.amount, "amount"),
        paid_on=args.paid_on,
        method=args.method,
        reference=args.reference,
    )
    return Result(invoice, _invoice_text(invoice))


def _invoice_void(ctx: Context, args: argparse.Namespace) -> Result:
    invoice = finance.void_invoice(ctx.conn, ctx.require_actor(), args.code)
    return Result(invoice, _invoice_text(invoice))


def _invoice_show(ctx: Context, args: argparse.Namespace) -> Result:
    invoice = finance.get_invoice(ctx.conn, args.code)
    return Result(invoice, _invoice_text(invoice))


def _invoice_list(ctx: Context, args: argparse.Namespace) -> Result:
    rows = finance.list_invoices(
        ctx.conn, status=args.status, production_code=args.production, budget_code=args.budget
    )
    shown = [money_suffix_row(r, "total_cents", "paid_cents", "balance_cents") for r in rows]
    text = table(
        shown,
        [
            ("code", "Invoice"),
            ("payee_name", "Payee"),
            ("production_code", "Production"),
            ("status", "Status"),
            ("due_on", "Due"),
            ("total", "Total"),
            ("paid", "Paid"),
            ("balance", "Balance"),
        ],
    )
    return Result(rows, text)


def _overdue(ctx: Context, args: argparse.Namespace) -> Result:
    rows = finance.mark_overdue(ctx.conn, ctx.require_actor(), as_of=args.as_of)
    shown = [money_suffix_row(r, "balance_cents") for r in rows]
    text = f"{len(rows)} invoice(s) swept to overdue as of {args.as_of}.\n" + table(
        shown,
        [
            ("code", "Invoice"),
            ("payee_name", "Payee"),
            ("due_on", "Due"),
            ("balance", "Balance"),
        ],
    )
    return Result(rows, text)


def _aging(ctx: Context, args: argparse.Namespace) -> Result:
    report = finance.aging_report(ctx.conn, as_of=args.as_of)
    bucket_rows = [money_suffix_row(b, "balance_cents") for b in report["buckets"]]
    lines = [
        f"Aging as of {report['as_of']}: outstanding"
        f" {format_cents(int(report['outstanding_cents']))}.",
        table(
            bucket_rows,
            [("bucket", "Bucket"), ("invoices", "Invoices"), ("balance", "Balance")],
        ),
    ]
    if report["invoices"]:
        rows = [money_suffix_row(i, "balance_cents") for i in report["invoices"]]
        lines.append(
            table(
                rows,
                [
                    ("code", "Invoice"),
                    ("payee_name", "Payee"),
                    ("status", "Status"),
                    ("due_on", "Due"),
                    ("days_overdue", "Days over"),
                    ("bucket", "Bucket"),
                    ("balance", "Balance"),
                ],
            )
        )
    return Result(report, "\n".join(lines))


def _cost(ctx: Context, args: argparse.Namespace) -> Result:
    report = finance.production_cost(ctx.conn, args.production)
    lines = [
        f"Production cost components for {report['production_code']}"
        f" ({report['performed_performances']} performed performance(s)):"
        " components may overlap and are not summed into one total.",
        f"Budget planned {format_cents(int(report['budget_planned_cents']))},"
        f" actual {format_cents(int(report['budget_actual_cents']))}",
        f"Invoices paid {format_cents(int(report['invoices_paid_cents']))},"
        f" outstanding {format_cents(int(report['invoices_outstanding_cents']))}",
        f"Royalties due {format_cents(int(report['royalty_due_cents']))},"
        f" paid {format_cents(int(report['royalty_paid_cents']))},"
        f" balance {format_cents(int(report['royalty_balance_cents']))}",
        f"Contract fee estimate {format_cents(int(report['contract_estimate_cents']))}",
        f"FOH payroll {format_cents(int(report['foh_payroll_cents']))}"
        f" ({report['foh_completed_shifts']} shift(s),"
        f" {report['foh_worked_minutes']} minute(s))",
        f"Outstanding (invoices + royalties):" f" {format_cents(int(report['outstanding_cents']))}",
    ]
    return Result(report, "\n".join(lines))
