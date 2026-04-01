"""Operator registry: CRUD, the require gate, and its bootstrap rules."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from pathlib import Path

import pytest

from cuelight import operators, venues
from cuelight.db import MIGRATIONS, SCHEMA_VERSION, connect, current_version, migrate
from cuelight.errors import ConflictError, NotFoundError, StateError, ValidationError


def test_registry_crud(conn: sqlite3.Connection) -> None:
    sam = operators.add_operator(conn, "Sam Stage", code="sam", name="Sam Stage")
    assert sam["code"] == "SAM"
    assert sam["role"] == "operator"
    assert sam["active"] is True
    assert sam["deactivated_at"] is None
    operators.add_operator(conn, "SAM", code="ada", name="Ada Admin", role="admin")
    operators.add_operator(conn, "SAM", code="vic", name="Vic Viewer", role="viewer")

    assert [op["code"] for op in operators.list_operators(conn)] == ["ADA", "SAM", "VIC"]
    assert [op["code"] for op in operators.list_operators(conn, role="viewer")] == ["VIC"]
    assert operators.get_operator(conn, "ada")["name"] == "Ada Admin"

    with pytest.raises(ConflictError) as exc:
        operators.add_operator(conn, "SAM", code="SAM", name="Sam Again")
    assert exc.value.code == "operator_exists"
    with pytest.raises(NotFoundError) as exc:
        operators.get_operator(conn, "NOPE")
    assert exc.value.code == "operator_not_found"
    with pytest.raises(ValidationError):
        operators.add_operator(conn, "SAM", code="bad code!", name="Bad")
    with pytest.raises(ValidationError):
        operators.add_operator(conn, "SAM", code="ok", name="Ok", role="superuser")

    off = operators.set_operator_active(conn, "ADA", "VIC", active=False)
    assert off["active"] is False
    assert off["deactivated_at"] is not None
    assert [op["code"] for op in operators.list_operators(conn, active=False)] == ["VIC"]
    assert [op["code"] for op in operators.list_operators(conn, active=True)] == [
        "ADA",
        "SAM",
    ]
    with pytest.raises(StateError) as exc:
        operators.set_operator_active(conn, "ADA", "VIC", active=False)
    assert exc.value.code == "no_change"
    back = operators.set_operator_active(conn, "ADA", "VIC", active=True)
    assert back["active"] is True
    assert back["deactivated_at"] is None


def test_require_off_by_default_any_actor_mutates(conn: sqlite3.Connection) -> None:
    status = operators.require_status(conn)
    assert status == {
        "require_operator": False,
        "operators": 0,
        "active_operators": 0,
        "active_mutators": 0,
    }
    # Historical behaviour: a self-declared actor mutates freely.
    venues.add_venue(conn, "Anybody At All", code="grand", name="Grand Theatre")


def test_bootstrap_enabling_requires_registered_actor(conn: sqlite3.Connection) -> None:
    with pytest.raises(StateError) as exc:
        operators.set_require_operator(conn, "Sam Stage", enabled=True)
    assert exc.value.code == "operator_not_registered"
    assert operators.require_status(conn)["require_operator"] is False

    # A viewer cannot be the bootstrap actor either.
    operators.add_operator(conn, "Sam Stage", code="vic", name="Vic", role="viewer")
    with pytest.raises(StateError) as exc:
        operators.set_require_operator(conn, "VIC", enabled=True)
    assert exc.value.code == "operator_not_registered"

    # Nor can a deactivated operator.
    operators.add_operator(conn, "Sam Stage", code="sam", name="Sam Stage")
    operators.set_operator_active(conn, "Sam Stage", "SAM", active=False)
    with pytest.raises(StateError):
        operators.set_require_operator(conn, "SAM", enabled=True)
    operators.set_operator_active(conn, "Sam Stage", "SAM", active=True)

    status = operators.set_require_operator(conn, "sam", enabled=True)
    assert status["require_operator"] is True
    assert status["active_mutators"] == 1
    with pytest.raises(StateError) as exc:
        operators.set_require_operator(conn, "SAM", enabled=True)
    assert exc.value.code == "no_change"


def test_require_on_refuses_unregistered_inactive_and_viewer(
    conn: sqlite3.Connection,
) -> None:
    operators.add_operator(conn, "bootstrap", code="sam", name="Sam Stage")
    operators.add_operator(conn, "bootstrap", code="vic", name="Vic", role="viewer")
    operators.add_operator(conn, "bootstrap", code="ada", name="Ada")
    operators.set_require_operator(conn, "SAM", enabled=True)

    # A registered active operator mutates (actor matched by code).
    venues.add_venue(conn, "sam", code="grand", name="Grand Theatre")

    # An unregistered actor is refused and the change rolls back.
    with pytest.raises(StateError) as exc:
        venues.add_venue(conn, "Mallory", code="evil", name="Evil Theatre")
    assert exc.value.code == "operator_not_registered"
    assert conn.execute("SELECT id FROM venues WHERE code = 'EVIL'").fetchone() is None

    # A viewer is read-only.
    with pytest.raises(StateError) as exc:
        venues.add_venue(conn, "VIC", code="view", name="View Theatre")
    assert exc.value.code == "operator_read_only"

    # A deactivated operator is refused.
    operators.set_operator_active(conn, "SAM", "ADA", active=False)
    with pytest.raises(StateError) as exc:
        venues.add_venue(conn, "ADA", code="ada", name="Ada Theatre")
    assert exc.value.code == "operator_inactive"

    # Registry changes themselves need a registered actor while on.
    with pytest.raises(StateError) as exc:
        operators.add_operator(conn, "Mallory", code="mal", name="Mallory")
    assert exc.value.code == "operator_not_registered"
    operators.add_operator(conn, "SAM", code="bea", name="Bea")

    # Self-deactivation rolls back at the audit chokepoint.
    with pytest.raises(StateError) as exc:
        operators.set_operator_active(conn, "SAM", "SAM", active=False)
    assert exc.value.code == "operator_inactive"
    assert operators.get_operator(conn, "SAM")["active"] is True

    # Turning require off needs a passing actor; then anyone may mutate.
    with pytest.raises(StateError) as exc:
        operators.set_require_operator(conn, "Mallory", enabled=False)
    assert exc.value.code == "operator_not_registered"
    assert operators.set_require_operator(conn, "SAM", enabled=False)["require_operator"] is False
    venues.add_venue(conn, "Mallory", code="evil", name="Evil Theatre")


def test_operator_cli(run: Callable[..., int], capsys: pytest.CaptureFixture[str]) -> None:
    assert run("operator", "require", "status") == 0
    assert "required: off" in capsys.readouterr().out
    # Bootstrap refusal through the CLI: exit 1, nothing flipped.
    assert run("operator", "require", "on") == 1
    capsys.readouterr()
    assert run("operator", "add", "sam", "Sam Stage", "--role", "admin") == 0
    assert run("operator", "add", "vic", "Vic Viewer", "--role", "viewer") == 0
    assert run("operator", "list") == 0
    out = capsys.readouterr().out
    assert "SAM" in out and "VIC" in out
    assert run("operator", "show", "sam") == 0
    assert "Sam Stage" in capsys.readouterr().out
    assert run("operator", "show", "nope") == 1
    capsys.readouterr()

    assert run("operator", "require", "on", actor="SAM") == 0
    assert "required: on" in capsys.readouterr().out
    # The default fixture actor is not a registered code now.
    assert run("venue", "add", "grand", "Grand Theatre") == 1
    capsys.readouterr()
    assert run("venue", "add", "grand", "Grand Theatre", actor="sam") == 0
    assert run("operator", "deactivate", "vic", actor="SAM") == 0
    assert run("operator", "list", "--inactive") == 0
    assert "VIC" in capsys.readouterr().out
    assert run("operator", "activate", "vic", actor="SAM") == 0
    # Mutations still require an actor at all.
    assert run("operator", "add", "bea", "Bea", actor=None) == 2
    capsys.readouterr()
    assert run("operator", "require", "off", actor="SAM") == 0
    assert run("venue", "add", "regal", "Regal Theatre") == 0


def test_upgrade_from_schema_90_adds_registry(tmp_path: Path) -> None:
    """A v1.0.0 database (schema 90) upgrades in place, gate off."""
    path = tmp_path / "house.db"
    stepped = sqlite3.connect(path, isolation_level=None)
    stepped.row_factory = sqlite3.Row
    try:
        for number, script in MIGRATIONS:
            if number > 90:
                continue
            stamp = (
                "INSERT INTO schema_meta (key, value) "
                f"VALUES ('schema_version', '{number}') "
                "ON CONFLICT (key) DO UPDATE SET value = excluded.value;"
            )
            stepped.executescript(f"BEGIN IMMEDIATE;\n{script}\n{stamp}\nCOMMIT;")
        assert current_version(stepped) == 90
        assert migrate(stepped) == SCHEMA_VERSION == 91
        assert operators.require_status(stepped)["require_operator"] is False
        venues.add_venue(stepped, "Anybody", code="grand", name="Grand Theatre")
    finally:
        stepped.close()
    conn = connect(path)
    try:
        assert current_version(conn) == 91
    finally:
        conn.close()
