"""Season, production lifecycle, script and role rules."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable

import pytest

from cuelight import productions, venues
from cuelight.errors import ConflictError, NotFoundError, StateError, ValidationError
from tests.conftest import ACTOR


def make_show(conn: sqlite3.Connection) -> None:
    venues.add_venue(conn, ACTOR, code="grand", name="Grand Theatre")
    venues.add_stage(conn, ACTOR, venue_code="GRAND", code="main", name="Main House")
    productions.add_season(
        conn,
        ACTOR,
        code="s26",
        name="2026 Season",
        starts_on="2026-09-01",
        ends_on="2027-06-30",
    )
    productions.add_production(
        conn,
        ACTOR,
        code="hamlet",
        title="Hamlet",
        season_code="S26",
        genre="tragedy",
        runtime_minutes=165,
        intervals=1,
        opens_on="2026-10-02",
        closes_on="2026-11-14",
    )


def test_season_date_range_and_uniqueness(conn: sqlite3.Connection) -> None:
    with pytest.raises(ValidationError):
        productions.add_season(
            conn,
            ACTOR,
            code="bad",
            name="Bad",
            starts_on="2026-06-01",
            ends_on="2026-01-01",
        )
    make_show(conn)
    with pytest.raises(ConflictError):
        productions.add_season(
            conn,
            ACTOR,
            code="S26",
            name="Copy",
            starts_on="2026-09-01",
            ends_on="2027-06-30",
        )
    rows = productions.list_seasons(conn)
    assert rows[0]["productions"] == 1


def test_season_status_only_advances(conn: sqlite3.Connection) -> None:
    make_show(conn)
    productions.set_season_status(conn, ACTOR, "S26", "announced")
    with pytest.raises(StateError):
        productions.set_season_status(conn, ACTOR, "S26", "planning")
    with pytest.raises(StateError):  # Hamlet still live
        productions.set_season_status(conn, ACTOR, "S26", "closed")
    productions.set_production_status(conn, ACTOR, "HAMLET", "cancelled")
    closed = productions.set_season_status(conn, ACTOR, "S26", "closed")
    assert closed["status"] == "closed"
    with pytest.raises(StateError):
        productions.add_production(conn, ACTOR, code="othello", title="Othello", season_code="S26")


def test_production_dates_inside_season(conn: sqlite3.Connection) -> None:
    productions.add_season(
        conn,
        ACTOR,
        code="s26",
        name="2026",
        starts_on="2026-09-01",
        ends_on="2027-06-30",
    )
    with pytest.raises(ValidationError):
        productions.add_production(
            conn,
            ACTOR,
            code="late",
            title="Late",
            season_code="S26",
            opens_on="2027-09-01",
        )
    with pytest.raises(ValidationError):
        productions.add_production(
            conn,
            ACTOR,
            code="backwards",
            title="B",
            opens_on="2026-10-10",
            closes_on="2026-10-01",
        )


def test_lifecycle_state_machine(conn: sqlite3.Connection) -> None:
    make_show(conn)
    with pytest.raises(StateError):  # cannot skip approval
        productions.set_production_status(conn, ACTOR, "HAMLET", "casting")
    productions.set_production_status(conn, ACTOR, "HAMLET", "approved")
    with pytest.raises(StateError):  # no roles yet
        productions.set_production_status(conn, ACTOR, "HAMLET", "casting")
    productions.add_role(
        conn, ACTOR, "HAMLET", code="hamlet", name="Hamlet", understudy_required=True
    )
    productions.set_production_status(conn, ACTOR, "HAMLET", "casting")
    productions.set_production_status(conn, ACTOR, "HAMLET", "rehearsing")
    productions.set_production_status(conn, ACTOR, "HAMLET", "tech")
    with pytest.raises(StateError):  # no stage assigned
        productions.set_production_status(conn, ACTOR, "HAMLET", "previews")
    productions.assign_stage(conn, ACTOR, "HAMLET", "GRAND", "MAIN")
    productions.set_production_status(conn, ACTOR, "HAMLET", "previews")
    productions.set_production_status(conn, ACTOR, "HAMLET", "running")
    with pytest.raises(StateError):  # stage fixed once running
        productions.assign_stage(conn, ACTOR, "HAMLET", "GRAND", "MAIN")
    with pytest.raises(StateError):  # running shows close, not cancel
        productions.set_production_status(conn, ACTOR, "HAMLET", "cancelled")
    productions.set_production_status(conn, ACTOR, "HAMLET", "closed")
    with pytest.raises(StateError):  # frozen
        productions.add_role(conn, ACTOR, "HAMLET", code="ghost", name="Ghost")


def test_assign_stage_requires_open_active(conn: sqlite3.Connection) -> None:
    make_show(conn)
    venues.set_stage_status(conn, ACTOR, "GRAND", "MAIN", "maintenance")
    with pytest.raises(StateError):
        productions.assign_stage(conn, ACTOR, "HAMLET", "GRAND", "MAIN")
    venues.set_stage_status(conn, ACTOR, "GRAND", "MAIN", "active")
    venues.set_venue_status(conn, ACTOR, "GRAND", "dark")
    with pytest.raises(StateError):
        productions.assign_stage(conn, ACTOR, "HAMLET", "GRAND", "MAIN")


def test_script_breakdown_rollups(conn: sqlite3.Connection) -> None:
    make_show(conn)
    productions.add_act(conn, ACTOR, "HAMLET", 1, title="The battlements")
    productions.add_act(conn, ACTOR, "HAMLET", 2)
    with pytest.raises(ConflictError):
        productions.add_act(conn, ACTOR, "HAMLET", 1)
    productions.add_scene(
        conn,
        ACTOR,
        "HAMLET",
        1,
        1,
        title="Elsinore",
        location="Castle platform",
        pages=6,
        est_minutes=9,
    )
    productions.add_scene(conn, ACTOR, "HAMLET", 1, 2, pages=10, est_minutes=14)
    productions.add_scene(conn, ACTOR, "HAMLET", 2, 1, pages=8, est_minutes=11)
    with pytest.raises(ConflictError):
        productions.add_scene(conn, ACTOR, "HAMLET", 1, 1)
    with pytest.raises(NotFoundError):
        productions.add_scene(conn, ACTOR, "HAMLET", 9, 1)
    breakdown = productions.script_breakdown(conn, "HAMLET")
    assert breakdown["total_pages"] == 24
    assert breakdown["script_minutes"] == 34
    assert breakdown["advertised_runtime_minutes"] == 165
    assert breakdown["acts"][0]["est_minutes"] == 23


def test_roles(conn: sqlite3.Connection) -> None:
    make_show(conn)
    role = productions.add_role(
        conn,
        ACTOR,
        "HAMLET",
        code="ophelia",
        name="Ophelia",
        age_min=18,
        age_max=30,
        requires_singing=True,
    )
    assert role["requires_singing"] == 1
    with pytest.raises(ConflictError):
        productions.add_role(conn, ACTOR, "HAMLET", code="OPHELIA", name="Copy")
    with pytest.raises(ValidationError):
        productions.add_role(conn, ACTOR, "HAMLET", code="x", name="X", age_min=40, age_max=20)
    productions.add_role(
        conn, ACTOR, "HAMLET", code="courtiers", name="Courtiers", is_ensemble=True
    )
    assert [r["code"] for r in productions.list_roles(conn, "HAMLET")] == [
        "OPHELIA",
        "COURTIERS",
    ]
    productions.cut_role(conn, ACTOR, "HAMLET", "COURTIERS")
    assert [r["code"] for r in productions.list_roles(conn, "HAMLET")] == ["OPHELIA"]
    assert len(productions.list_roles(conn, "HAMLET", include_cut=True)) == 2
    with pytest.raises(StateError):
        productions.cut_role(conn, ACTOR, "HAMLET", "COURTIERS")


def test_production_listing_filters(conn: sqlite3.Connection) -> None:
    make_show(conn)
    productions.add_production(conn, ACTOR, code="cabaret", title="Cabaret")
    assert len(productions.list_productions(conn)) == 2
    assert len(productions.list_productions(conn, season_code="S26")) == 1
    assert len(productions.list_productions(conn, status="proposed")) == 2
    assert productions.list_productions(conn, status="running") == []


def test_cli_production_flow(run: Callable[..., int], capsys: pytest.CaptureFixture[str]) -> None:
    assert run("season", "add", "s26", "2026 Season", "2026-09-01", "2027-06-30") == 0
    assert run("season", "list") == 0
    assert (
        run(
            "production",
            "add",
            "hamlet",
            "Hamlet",
            "--season",
            "S26",
            "--runtime-minutes",
            "165",
            "--intervals",
            "1",
        )
        == 0
    )
    assert run("script", "add-act", "HAMLET", "1", "--title", "Battlements") == 0
    assert (
        run(
            "script",
            "add-scene",
            "HAMLET",
            "1",
            "1",
            "--pages",
            "6",
            "--est-minutes",
            "9",
            "--location",
            "Platform",
        )
        == 0
    )
    assert run("script", "show", "HAMLET") == 0
    assert "script ~9 min" in capsys.readouterr().out
    assert run("role", "add", "HAMLET", "hamlet", "Hamlet", "--understudy-required") == 0
    assert run("role", "list", "HAMLET") == 0
    assert run("production", "list", "--season", "S26") == 0
    assert run("production", "show", "HAMLET") == 0
    assert run("production", "status", "HAMLET", "approved") == 0
    assert run("season", "status", "S26", "announced") == 0
    assert run("role", "cut", "HAMLET", "HAMLET") == 0
