"""Shared fixtures: a fresh migrated database and a CLI runner."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from pathlib import Path

import pytest

from cuelight.cli import main
from cuelight.db import connect

ACTOR = "Sam Stage"


@pytest.fixture
def conn(tmp_path: Path) -> sqlite3.Connection:
    connection = connect(tmp_path / "house.db")
    yield connection
    connection.close()


@pytest.fixture
def run(tmp_path: Path) -> Callable[..., int]:
    db = tmp_path / "cli.db"

    def _run(*argv: str, actor: str | None = ACTOR) -> int:
        args = ["--db", str(db)]
        if actor is not None:
            args += ["--actor", actor]
        return main([*args, *argv])

    return _run
