"""Shared CLI plumbing: command results and argument helpers."""

from __future__ import annotations

import argparse
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from cuelight.validation import require_actor


@dataclass
class Result:
    """What a command returns: JSON-able data plus human text."""

    data: Any
    text: str
    exit_code: int = 0


@dataclass
class Context:
    """Per-invocation state handed to every command handler."""

    conn: sqlite3.Connection
    actor: str | None
    json_output: bool = False
    _actor_checked: str | None = field(default=None, repr=False)

    def require_actor(self) -> str:
        """Return the validated actor, refusing anonymous mutations."""
        if self._actor_checked is None:
            self._actor_checked = require_actor(self.actor)
        return self._actor_checked


Handler = Callable[[Context, argparse.Namespace], Result]


def add_command(
    subparsers: Any,
    name: str,
    help_text: str,
    handler: Handler,
) -> argparse.ArgumentParser:
    """Register one leaf command and return its parser for arguments."""
    parser: argparse.ArgumentParser = subparsers.add_parser(name, help=help_text)
    parser.set_defaults(handler=handler)
    return parser


def add_group(subparsers: Any, name: str, help_text: str) -> Any:
    """Register a command group (e.g. ``venue``) and return its subparsers."""
    parser: argparse.ArgumentParser = subparsers.add_parser(name, help=help_text)
    return parser.add_subparsers(dest=f"{name}_command", metavar="COMMAND")


def money_report_handler(
    fetch: Callable[[sqlite3.Connection], dict[str, Any]],
    text: Callable[[dict[str, Any]], str],
    exit_code: Callable[[dict[str, Any]], int] | None = None,
) -> Handler:
    """A money-report command handler from a fetch and a text renderer.

    Several command modules grew the same handler skeleton -- fetch
    the domain money report, wrap it in a :class:`Result` with a
    rendered summary -- differing only in the report function, the
    summary wording and (for literary) a negative-answer exit code
    when money is outstanding. Those three are the parameters; the
    handler shape lives here once.
    """

    def handler(ctx: Context, _args: argparse.Namespace) -> Result:
        data = fetch(ctx.conn)
        return Result(data, text(data), exit_code=exit_code(data) if exit_code else 0)

    return handler
