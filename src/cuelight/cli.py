"""Command-line entry point.

Global options come before the command::

    cuelight --db house.db --actor "Sam Stage" venue add ...

Exit codes: 0 answered, 1 negative answer, 2 unusable input.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from typing import Any

from cuelight import (
    __version__,
    audit,
    commands_access,
    commands_agents,
    commands_animals,
    commands_archive,
    commands_armoury,
    commands_auditions,
    commands_automation,
    commands_boxoffice,
    commands_callsheet,
    commands_capture,
    commands_cashoffice,
    commands_childlicence,
    commands_choreo,
    commands_cloakroom,
    commands_commissioning,
    commands_concessions,
    commands_contractors,
    commands_coproduction,
    commands_cover,
    commands_cues,
    commands_data,
    commands_diary,
    commands_dressing,
    commands_drones,
    commands_education,
    commands_festival,
    commands_finance,
    commands_flying,
    commands_foh,
    commands_fx,
    commands_giving,
    commands_governance,
    commands_grants,
    commands_groups,
    commands_health,
    commands_hire,
    commands_hospitality,
    commands_immigration,
    commands_insurance,
    commands_intimacy,
    commands_lasers,
    commands_licensing,
    commands_literary,
    commands_maintenance,
    commands_makeup,
    commands_marketing,
    commands_merch,
    commands_musichire,
    commands_notes,
    commands_operators,
    commands_orchestra,
    commands_parking,
    commands_patron,
    commands_payroll,
    commands_people,
    commands_power,
    commands_press,
    commands_pricing,
    commands_privacy,
    commands_productions,
    commands_projection,
    commands_puppetry,
    commands_pyro,
    commands_rehearsals,
    commands_residency,
    commands_rf,
    commands_rig,
    commands_rights,
    commands_safety,
    commands_scenic,
    commands_security,
    commands_settlements,
    commands_show,
    commands_sound,
    commands_sponsorship,
    commands_stock,
    commands_subscriptions,
    commands_surtitles,
    commands_sustainability,
    commands_taxrelief,
    commands_touring,
    commands_travel,
    commands_venues,
    commands_volunteers,
    commands_vouchers,
    commands_waitlist,
    commands_waterfx,
    commands_weather,
    commands_wigs,
    commands_young,
)
from cuelight.cli_common import Context, Result, add_command
from cuelight.db import SCHEMA_VERSION, connect, default_db_path
from cuelight.errors import CuelightError
from cuelight.observability import configure_logging, health, log_invocation, metrics
from cuelight.render import table


def build_parser() -> argparse.ArgumentParser:
    """Build the full argument parser."""
    parser = argparse.ArgumentParser(
        prog="cuelight",
        description="Performing-arts venue and live-production operations.",
    )
    parser.add_argument("--version", action="version", version=f"cuelight {__version__}")
    parser.add_argument("--db", default=None, help="database file (default: ~/.cuelight)")
    parser.add_argument("--actor", default=None, help="who is acting (required to mutate)")
    parser.add_argument("--json", action="store_true", help="emit JSON instead of text")
    parser.add_argument(
        "--verbose",
        action="store_true",
        help="emit structured JSON-lines logs to stderr",
    )
    subparsers = parser.add_subparsers(dest="command", metavar="COMMAND")

    add_command(subparsers, "init", "Create/migrate the database and report its state", _init)
    add_command(subparsers, "doctor", "Report database integrity and schema state", _health)
    add_command(subparsers, "metrics", "Report aggregate operational counts", _metrics)
    audit_cmd = add_command(subparsers, "audit", "Show the audit trail", _audit)
    audit_cmd.add_argument("--entity")
    audit_cmd.add_argument("--entity-id", type=int)
    audit_cmd.add_argument("--actor-filter", dest="actor_filter")
    audit_cmd.add_argument("--action", help="action prefix, e.g. finance.")
    audit_cmd.add_argument("--since", help="date or datetime lower bound")
    audit_cmd.add_argument("--until", help="date or datetime upper bound")
    audit_cmd.add_argument("--limit", type=int, default=50)

    commands_venues.register(subparsers)
    commands_productions.register(subparsers)
    commands_people.register(subparsers)
    commands_rehearsals.register(subparsers)
    commands_boxoffice.register(subparsers)
    commands_stock.register(subparsers)
    commands_cues.register(subparsers)
    commands_rights.register(subparsers)
    commands_subscriptions.register(subparsers)
    commands_show.register(subparsers)
    commands_foh.register(subparsers)
    commands_finance.register(subparsers)
    commands_touring.register(subparsers)
    commands_data.register(subparsers)
    commands_safety.register(subparsers)
    commands_access.register(subparsers)
    commands_education.register(subparsers)
    commands_hire.register(subparsers)
    commands_giving.register(subparsers)
    commands_marketing.register(subparsers)
    commands_auditions.register(subparsers)
    commands_payroll.register(subparsers)
    commands_concessions.register(subparsers)
    commands_vouchers.register(subparsers)
    commands_orchestra.register(subparsers)
    commands_maintenance.register(subparsers)
    commands_young.register(subparsers)
    commands_coproduction.register(subparsers)
    commands_capture.register(subparsers)
    commands_pricing.register(subparsers)
    commands_cover.register(subparsers)
    commands_waitlist.register(subparsers)
    commands_choreo.register(subparsers)
    commands_musichire.register(subparsers)
    commands_notes.register(subparsers)
    commands_rig.register(subparsers)
    commands_travel.register(subparsers)
    commands_groups.register(subparsers)
    commands_patron.register(subparsers)
    commands_press.register(subparsers)
    commands_dressing.register(subparsers)
    commands_scenic.register(subparsers)
    commands_diary.register(subparsers)
    commands_fx.register(subparsers)
    commands_sound.register(subparsers)
    commands_projection.register(subparsers)
    commands_health.register(subparsers)
    commands_automation.register(subparsers)
    commands_sustainability.register(subparsers)
    commands_archive.register(subparsers)
    commands_licensing.register(subparsers)
    commands_insurance.register(subparsers)
    commands_volunteers.register(subparsers)
    commands_grants.register(subparsers)
    commands_immigration.register(subparsers)
    commands_privacy.register(subparsers)
    commands_armoury.register(subparsers)
    commands_animals.register(subparsers)
    commands_weather.register(subparsers)
    commands_surtitles.register(subparsers)
    commands_cloakroom.register(subparsers)
    commands_wigs.register(subparsers)
    commands_merch.register(subparsers)
    commands_literary.register(subparsers)
    commands_hospitality.register(subparsers)
    commands_sponsorship.register(subparsers)
    commands_festival.register(subparsers)
    commands_commissioning.register(subparsers)
    commands_residency.register(subparsers)
    commands_governance.register(subparsers)
    commands_parking.register(subparsers)
    commands_cashoffice.register(subparsers)
    commands_security.register(subparsers)
    commands_pyro.register(subparsers)
    commands_agents.register(subparsers)
    commands_taxrelief.register(subparsers)
    commands_settlements.register(subparsers)
    commands_childlicence.register(subparsers)
    commands_rf.register(subparsers)
    commands_contractors.register(subparsers)
    commands_callsheet.register(subparsers)
    commands_makeup.register(subparsers)
    commands_intimacy.register(subparsers)
    commands_puppetry.register(subparsers)
    commands_lasers.register(subparsers)
    commands_drones.register(subparsers)
    commands_power.register(subparsers)
    commands_waterfx.register(subparsers)
    commands_flying.register(subparsers)
    commands_operators.register(subparsers)
    return parser


def _init(ctx: Context, _args: argparse.Namespace) -> Result:
    data: dict[str, Any] = {"version": __version__, "schema_version": SCHEMA_VERSION}
    return Result(data, f"Cuelight {__version__} ready (schema {SCHEMA_VERSION}).")


def _health(ctx: Context, _args: argparse.Namespace) -> Result:
    data = health(ctx.conn)
    state = "ok" if data["ok"] else "PROBLEM"
    text = (
        f"doctor {state}: schema {data['schema_version']}/"
        f"{data['expected_schema_version']}, integrity "
        f"{', '.join(data['integrity_check'])}, foreign-key violations "
        f"{data['foreign_key_violations']}, {data['tables']} tables, "
        f"{data['audit_rows']} audit rows, {data['database_bytes']} bytes"
    )
    return Result(data, text, exit_code=0 if data["ok"] else 1)


def _metrics(ctx: Context, _args: argparse.Namespace) -> Result:
    data = metrics(ctx.conn)
    last = data["last_mutation"]
    last_text = (
        f"last mutation {last['action']} by {last['actor']} at {last['created_at']}"
        if last is not None
        else "no mutations yet"
    )
    text = (
        f"metrics: schema {data['schema_version']}, {data['tables']} tables, "
        f"{data['total_rows']} rows, {data['audit_rows']} audit rows, "
        f"{data['database_bytes']} bytes; {last_text}"
    )
    return Result(data, text)


def _audit(ctx: Context, args: argparse.Namespace) -> Result:
    rows = audit.list_audit(
        ctx.conn,
        entity=args.entity,
        entity_id=args.entity_id,
        actor=args.actor_filter,
        action=args.action,
        since=args.since,
        until=args.until,
        limit=args.limit,
    )
    text = table(
        rows,
        [
            ("id", "ID"),
            ("created_at", "When"),
            ("actor", "Actor"),
            ("action", "Action"),
            ("entity", "Entity"),
            ("entity_id", "Entity ID"),
        ],
    )
    return Result(rows, text)


_PARSER: argparse.ArgumentParser | None = None


def _cached_parser() -> argparse.ArgumentParser:
    """Return the process-wide parser, building it on first use.

    Registering every command group costs a noticeable fraction of a
    second, which a one-shot process never notices but an embedding
    caller (the test suite, a REPL, a service wrapper) pays on every
    invocation. ``argparse`` parsers are reusable across
    ``parse_args`` calls — each call builds a fresh namespace from the
    defaults — so the built parser is cached and shared.
    :func:`build_parser` still returns a fresh parser for callers
    that want their own.
    """
    global _PARSER
    if _PARSER is None:
        _PARSER = build_parser()
    return _PARSER


def main(argv: list[str] | None = None) -> int:
    """Run the CLI and return the process exit code."""
    parser = _cached_parser()
    args = parser.parse_args(argv)
    handler = getattr(args, "handler", None)
    if handler is None:
        parser.print_help()
        return 2
    configure_logging(bool(args.verbose))
    started = time.monotonic()
    command = str(getattr(args, "command", "") or "")
    db_path = Path(args.db) if args.db else default_db_path()
    try:
        conn = connect(db_path)
    except CuelightError as exc:
        log_invocation(command, args.actor, exc.exit_code, started, exc.code)
        return _report_error(exc, json_output=bool(args.json))
    try:
        ctx = Context(conn=conn, actor=args.actor, json_output=bool(args.json))
        result: Result = handler(ctx, args)
    except CuelightError as exc:
        log_invocation(command, args.actor, exc.exit_code, started, exc.code)
        return _report_error(exc, json_output=bool(args.json))
    finally:
        conn.close()
    if args.json:
        print(json.dumps(result.data, indent=2, sort_keys=True, default=str))
    else:
        print(result.text)
    log_invocation(command, args.actor, result.exit_code, started)
    return result.exit_code


def _report_error(exc: CuelightError, *, json_output: bool) -> int:
    if json_output:
        print(json.dumps(exc.as_dict(), indent=2, sort_keys=True))
    else:
        print(f"error [{exc.code}]: {exc.message}", file=sys.stderr)
    return exc.exit_code
