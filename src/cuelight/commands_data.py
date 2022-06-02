"""CLI commands for export, import, backup, transfer runs and digest."""

from __future__ import annotations

import argparse
from pathlib import Path
from typing import Any

from cuelight import portability
from cuelight.cli_common import Context, Result, add_command, add_group
from cuelight.render import key_values, table
from cuelight.validation import format_cents


def register(subparsers: Any) -> None:
    """Register the ``data`` command group."""
    group = add_group(subparsers, "data", "Export, import, backup and digest")
    export = add_command(group, "export", "Export all domain data as JSON", _export)
    export.add_argument("path")
    export.add_argument("--force", action="store_true", help="replace an existing file")
    import_cmd = add_command(group, "import", "Import an export JSON file", _import)
    import_cmd.add_argument("path")
    import_cmd.add_argument("--on-conflict", choices=portability.CONFLICT_POLICIES, default="skip")
    import_cmd.add_argument(
        "--dry-run", action="store_true", help="validate and count, write nothing"
    )
    backup = add_command(group, "backup", "Back up the database file", _backup)
    backup.add_argument("path")
    runs = add_command(group, "runs", "List export/import/backup runs", _runs)
    runs.add_argument("--limit", type=int, default=20)
    digest = add_command(group, "digest", "Morning digest report", _digest)
    digest.add_argument("--as-of", default=None, help="window start date (default today)")
    digest.add_argument("--days", type=int, default=14)


def _export(ctx: Context, args: argparse.Namespace) -> Result:
    result = portability.export_to_file(
        ctx.conn, ctx.require_actor(), Path(args.path), force=args.force
    )
    shown = dict(result)
    lines = [
        key_values(
            shown,
            [
                ("path", "Exported to"),
                ("total_rows", "Rows"),
                ("bytes", "Bytes"),
                ("schema_version", "Schema"),
            ],
        )
    ]
    counts = [
        {"table": name, "rows": count} for name, count in result["counts"].items() if int(count)
    ]
    if counts:
        lines.append(table(counts, [("table", "Table"), ("rows", "Rows")]))
    return Result(result, "\n".join(lines))


def _import(ctx: Context, args: argparse.Namespace) -> Result:
    result = portability.import_from_file(
        ctx.conn,
        ctx.require_actor(),
        Path(args.path),
        on_conflict=args.on_conflict,
        dry_run=args.dry_run,
    )
    verb = "Would import" if result["dry_run"] else "Imported"
    lines = [
        f"{verb} {result['inserted_total']} rows from {result['path']}"
        f" ({result['skipped_total']} skipped, policy {result['on_conflict']})."
    ]
    rows = [
        {
            "table": name,
            "inserted": result["inserted"].get(name, 0),
            "skipped": result["skipped"].get(name, 0),
        }
        for name in sorted(set(result["inserted"]) | set(result["skipped"]))
    ]
    if rows:
        lines.append(
            table(rows, [("table", "Table"), ("inserted", "Inserted"), ("skipped", "Skipped")])
        )
    return Result(result, "\n".join(lines))


def _backup(ctx: Context, args: argparse.Namespace) -> Result:
    result = portability.backup_database(ctx.conn, ctx.require_actor(), Path(args.path))
    text = key_values(
        result,
        [
            ("path", "Backup"),
            ("bytes", "Bytes"),
            ("tables", "Tables"),
            ("integrity", "Integrity"),
            ("schema_version", "Schema"),
        ],
    )
    return Result(result, text)


def _runs(ctx: Context, args: argparse.Namespace) -> Result:
    rows = portability.list_runs(ctx.conn, limit=args.limit)
    shown = []
    for row in rows:
        entry = dict(row)
        entry["rows"] = sum(int(v) for v in row["table_counts"].values())
        shown.append(entry)
    text = table(
        shown,
        [
            ("id", "ID"),
            ("created_at", "When"),
            ("kind", "Kind"),
            ("actor", "Actor"),
            ("conflict_policy", "Policy"),
            ("rows", "Rows"),
        ],
    )
    return Result(rows, text)


def _digest(ctx: Context, args: argparse.Namespace) -> Result:
    report = portability.digest(ctx.conn, as_of=args.as_of or portability.today(), days=args.days)
    counts = report["counts"]
    lines = [
        f"Digest from {report['as_of']} for {report['days']} days"
        f" (to {report['window_end']}):"
        f" {counts['performances']} performances,"
        f" {counts['understaffed_foh']} understaffed FOH,"
        f" {counts['overdue_invoices']} overdue invoices"
        f" ({format_cents(int(report['overdue_balance_cents']))}),"
        f" {counts['expiring_licences']} licences and"
        f" {counts['expiring_contracts']} contracts expiring,"
        f" {counts['tour_legs_starting']} tour legs starting."
    ]
    if report["performances"]:
        lines.append("Performances:")
        lines.append(
            table(
                report["performances"],
                [
                    ("starts_at", "Curtain"),
                    ("production_code", "Production"),
                    ("venue_code", "Venue"),
                    ("stage_code", "Stage"),
                    ("status", "Status"),
                ],
            )
        )
    if report["understaffed_foh"]:
        lines.append("Understaffed front of house:")
        lines.append(
            table(
                report["understaffed_foh"],
                [
                    ("curtain", "Curtain"),
                    ("production_code", "Production"),
                    ("needed_total", "Needed"),
                    ("confirmed_total", "Confirmed"),
                    ("shortfall_total", "Short"),
                    ("house_manager_confirmed", "House mgr"),
                ],
            )
        )
    if report["overdue_invoices"]:
        lines.append("Overdue invoices:")
        rows = [
            {**row, "balance": format_cents(int(row["balance_cents"]))}
            for row in report["overdue_invoices"]
        ]
        lines.append(
            table(
                rows,
                [
                    ("code", "Invoice"),
                    ("payee_name", "Payee"),
                    ("due_on", "Due"),
                    ("days_overdue", "Days over"),
                    ("balance", "Balance"),
                ],
            )
        )
    if report["expiring_licences"]:
        lines.append("Licences expiring:")
        lines.append(
            table(
                report["expiring_licences"],
                [
                    ("production_code", "Production"),
                    ("licensor_code", "Licensor"),
                    ("kind", "Kind"),
                    ("ends_on", "Ends"),
                    ("days_left", "Days left"),
                ],
            )
        )
    if report["expiring_contracts"]:
        lines.append("Contracts expiring:")
        lines.append(
            table(
                report["expiring_contracts"],
                [
                    ("person_code", "Person"),
                    ("production_code", "Production"),
                    ("engagement", "Engagement"),
                    ("ends_on", "Ends"),
                    ("days_left", "Days left"),
                ],
            )
        )
    if report["tour_legs_starting"]:
        lines.append("Tour legs starting:")
        lines.append(
            table(
                report["tour_legs_starting"],
                [
                    ("code", "Leg"),
                    ("production_code", "Production"),
                    ("venue_code", "Venue"),
                    ("starts_on", "Starts"),
                    ("ends_on", "Ends"),
                    ("status", "Status"),
                ],
            )
        )
    return Result(report, "\n".join(lines))
