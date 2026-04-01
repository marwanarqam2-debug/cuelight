"""CLI commands for the operator registry."""

from __future__ import annotations

import argparse
from typing import Any

from cuelight import operators
from cuelight.cli_common import Context, Result, add_command, add_group
from cuelight.render import key_values, table


def _operator_text(operator: dict[str, Any]) -> str:
    return key_values(
        operator,
        [
            ("code", "Operator"),
            ("name", "Name"),
            ("role", "Role"),
            ("active", "Active"),
            ("created_at", "Created"),
            ("updated_at", "Updated"),
            ("deactivated_at", "Deactivated"),
        ],
    )


def _add(ctx: Context, args: argparse.Namespace) -> Result:
    operator = operators.add_operator(
        ctx.conn,
        ctx.require_actor(),
        code=args.code,
        name=args.name,
        role=args.role,
    )
    return Result(operator, _operator_text(operator))


def _list(ctx: Context, args: argparse.Namespace) -> Result:
    active = None
    if args.active:
        active = True
    elif args.inactive:
        active = False
    rows = operators.list_operators(ctx.conn, active=active, role=args.role)
    text = table(
        rows,
        [
            ("code", "Operator"),
            ("name", "Name"),
            ("role", "Role"),
            ("active", "Active"),
        ],
    )
    return Result(rows, text)


def _show(ctx: Context, args: argparse.Namespace) -> Result:
    operator = operators.get_operator(ctx.conn, args.code)
    return Result(operator, _operator_text(operator))


def _deactivate(ctx: Context, args: argparse.Namespace) -> Result:
    operator = operators.set_operator_active(ctx.conn, ctx.require_actor(), args.code, active=False)
    return Result(operator, _operator_text(operator))


def _activate(ctx: Context, args: argparse.Namespace) -> Result:
    operator = operators.set_operator_active(ctx.conn, ctx.require_actor(), args.code, active=True)
    return Result(operator, _operator_text(operator))


def _require_text(status: dict[str, Any]) -> str:
    state = "on" if status["require_operator"] else "off"
    return (
        f"Registered operators required: {state} "
        f"({status['active_mutators']} active mutator(s), "
        f"{status['operators']} registered)."
    )


def _require(ctx: Context, args: argparse.Namespace) -> Result:
    if args.state == "status":
        status = operators.require_status(ctx.conn)
        return Result(status, _require_text(status))
    status = operators.set_require_operator(
        ctx.conn, ctx.require_actor(), enabled=args.state == "on"
    )
    return Result(status, _require_text(status))


def register(subparsers: Any) -> None:
    """Register the ``operator`` command group."""
    group = add_group(subparsers, "operator", "Operator registry and mutation gate")

    add = add_command(group, "add", "Register an operator", _add)
    add.add_argument("code", help="operator code; used as --actor when required")
    add.add_argument("name")
    add.add_argument("--role", choices=operators.ROLES, default="operator")

    list_cmd = add_command(group, "list", "List registered operators", _list)
    list_cmd.add_argument("--active", action="store_true", help="only active operators")
    list_cmd.add_argument("--inactive", action="store_true", help="only deactivated operators")
    list_cmd.add_argument("--role", choices=operators.ROLES)

    show = add_command(group, "show", "Show one operator", _show)
    show.add_argument("code")

    deactivate = add_command(group, "deactivate", "Deactivate an operator", _deactivate)
    deactivate.add_argument("code")

    activate = add_command(group, "activate", "Reactivate an operator", _activate)
    activate.add_argument("code")

    require = add_command(
        group,
        "require",
        "Require registered operators for mutations (on/off/status)",
        _require,
    )
    require.add_argument("state", choices=("on", "off", "status"))
