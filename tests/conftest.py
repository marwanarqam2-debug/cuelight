"""Shared fixtures: a fresh migrated database and a CLI runner.

Migrating a brand-new database replays every schema migration, which
dominates the suite's runtime as the schema grows. The fixtures
therefore migrate one template database per test session and clone it
for each test: the ``conn`` fixture clones into memory via SQLite's
backup API, and the CLI ``run`` fixture copies the template file
(the CLI opens its database by path). Every test still gets its own
isolated, fully migrated database with the same schema — just
without replaying dozens of migrations hundreds of times. Tests that
specifically exercise fresh-database creation, file modes or upgrades
build their own paths and call :func:`cuelight.db.connect` directly,
unaffected.
"""

from __future__ import annotations

import os
import shutil
import sqlite3
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

from cuelight.cli import main
from cuelight.db import connect

ACTOR = "Sam Stage"


@pytest.fixture(scope="session")
def _template_db(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """One fully migrated, empty database file to clone per test."""
    template = tmp_path_factory.mktemp("template") / "template.db"
    connection = connect(template)
    connection.close()
    return template


@pytest.fixture(scope="session")
def _template_conn(_template_db: Path) -> Iterator[sqlite3.Connection]:
    """The template kept open as the source for in-memory clones."""
    connection = connect(_template_db)
    yield connection
    connection.close()


@pytest.fixture
def conn(_template_conn: sqlite3.Connection) -> Iterator[sqlite3.Connection]:
    connection = sqlite3.connect(":memory:", isolation_level=None)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    connection.execute("PRAGMA busy_timeout = 5000")
    _template_conn.backup(connection)
    yield connection
    connection.close()


@pytest.fixture
def run(tmp_path: Path, _template_db: Path) -> Callable[..., int]:
    db = tmp_path / "cli.db"
    shutil.copyfile(_template_db, db)
    os.chmod(db, 0o600)

    def _run(*argv: str, actor: str | None = ACTOR) -> int:
        args = ["--db", str(db)]
        if actor is not None:
            args += ["--actor", actor]
        return main([*args, *argv])

    return _run
