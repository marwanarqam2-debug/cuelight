"""Production notes: sessions, state machine, overdue and backlog reports."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from pathlib import Path

import pytest

from cuelight import notes, people, productions
from cuelight.db import MIGRATIONS, SCHEMA_VERSION, connect, current_version
from cuelight.errors import ConflictError, NotFoundError, StateError, ValidationError
from tests.conftest import ACTOR
from tests.test_show import add_performance, make_house


@pytest.fixture
def house(conn: sqlite3.Connection) -> sqlite3.Connection:
    make_house(conn)
    productions.add_act(conn, ACTOR, "HAMLET", act_number=1, title="Act One")
    productions.add_scene(conn, ACTOR, "HAMLET", act_number=1, scene_number=1, title="Battlements")
    productions.add_scene(conn, ACTOR, "HAMLET", act_number=1, scene_number=2, title="Court")
    people.add_person(
        conn,
        ACTOR,
        code="lx1",
        name="Lux One",
        email="lx1@example.com",
        disciplines=("technician",),
    )
    people.add_person(
        conn,
        ACTOR,
        code="dsm1",
        name="Dee Essem",
        email="dsm1@example.com",
        disciplines=("stage_manager",),
    )
    return conn


def session(conn: sqlite3.Connection, code: str = "tech-1", held_on: str = "2026-09-10") -> None:
    notes.add_session(conn, ACTOR, "HAMLET", code=code, kind="tech", held_on=held_on, led_by="DSM1")


def test_session_lifecycle_and_counts(house: sqlite3.Connection) -> None:
    session(house)
    with pytest.raises(ConflictError):
        session(house)
    with pytest.raises(StateError) as exc:
        notes.set_session_status(house, ACTOR, "HAMLET", "TECH-1", "issued")
    assert exc.value.code == "session_empty"
    note = notes.add_note(
        house,
        ACTOR,
        "HAMLET",
        "TECH-1",
        department="lighting",
        text="Act 1 blackout is late",
        severity="major",
        assignee="LX1",
        act_number=1,
        scene_number=1,
    )
    assert note["number"] == 1
    assert note["due_on"] == "2026-09-12"  # major: held + 2 days
    assert note["assignee_code"] == "LX1"
    assert note["act_number"] == 1 and note["scene_number"] == 1
    issued = notes.set_session_status(house, ACTOR, "HAMLET", "TECH-1", "issued")
    assert issued["counts"] == {
        "open": 1,
        "acknowledged": 0,
        "actioned": 0,
        "verified": 0,
        "wont_fix": 0,
        "total": 1,
        "unresolved": 1,
        "blocking": 1,
    }
    with pytest.raises(StateError) as exc:
        notes.set_session_status(house, ACTOR, "HAMLET", "TECH-1", "closed")
    assert exc.value.code == "session_blocked"
    with pytest.raises(StateError):
        notes.set_session_status(house, ACTOR, "HAMLET", "TECH-1", "open")


def test_session_performance_link_must_match(house: sqlite3.Connection) -> None:
    performance_id = add_performance(house, "2026-10-01T19:30")
    made = notes.add_session(
        house,
        ACTOR,
        "HAMLET",
        code="perf-1",
        kind="performance",
        held_on="2026-10-01",
        performance_id=performance_id,
    )
    assert made["performance_id"] == performance_id
    productions.add_production(house, ACTOR, code="othello", title="Othello")
    with pytest.raises(ValidationError) as exc:
        notes.add_session(
            house,
            ACTOR,
            "OTHELLO",
            code="perf-1",
            kind="performance",
            held_on="2026-10-01",
            performance_id=performance_id,
        )
    assert exc.value.code == "performance_mismatch"
    with pytest.raises(NotFoundError):
        notes.add_session(
            house,
            ACTOR,
            "HAMLET",
            code="perf-2",
            held_on="2026-10-02",
            performance_id=9999,
        )


def test_note_validation(house: sqlite3.Connection) -> None:
    session(house)
    with pytest.raises(ValidationError):
        notes.add_note(house, ACTOR, "HAMLET", "TECH-1", department="pyro", text="x")
    with pytest.raises(ValidationError):
        notes.add_note(
            house,
            ACTOR,
            "HAMLET",
            "TECH-1",
            department="sound",
            text="x",
            act_number=1,
        )
    with pytest.raises(NotFoundError) as exc:
        notes.add_note(
            house,
            ACTOR,
            "HAMLET",
            "TECH-1",
            department="sound",
            text="x",
            act_number=1,
            scene_number=9,
        )
    assert exc.value.code == "scene_not_found"
    with pytest.raises(ValidationError) as exc:
        notes.add_note(
            house,
            ACTOR,
            "HAMLET",
            "TECH-1",
            department="sound",
            text="x",
            due_on="2026-09-01",
        )
    assert exc.value.code == "due_before_session"
    info = notes.add_note(
        house,
        ACTOR,
        "HAMLET",
        "TECH-1",
        department="acting",
        text="Nice moment",
        severity="info",
    )
    assert info["due_on"] == "2026-09-24"  # info: held + 14 days
    stopper = notes.add_note(
        house,
        ACTOR,
        "HAMLET",
        "TECH-1",
        department="set",
        text="Trap door sticks",
        severity="show_stopper",
    )
    assert stopper["due_on"] == "2026-09-10"  # show-stopper: same day
    assert stopper["number"] == 2


def test_note_state_machine_and_separation_of_duties(house: sqlite3.Connection) -> None:
    session(house)
    notes.add_note(
        house,
        ACTOR,
        "HAMLET",
        "TECH-1",
        department="lighting",
        text="Practical flickers",
        severity="minor",
        assignee="LX1",
    )
    with pytest.raises(StateError):
        notes.set_note_status(house, ACTOR, "HAMLET", "TECH-1", 1, "actioned", on="2026-09-11")
    acked = notes.set_note_status(
        house, "Lux One", "HAMLET", "TECH-1", 1, "acknowledged", on="2026-09-11"
    )
    assert acked["acknowledged_by"] == "Lux One"
    actioned = notes.set_note_status(
        house,
        "Lux One",
        "HAMLET",
        "TECH-1",
        1,
        "actioned",
        on="2026-09-12",
        resolution="Replaced the dimmer",
    )
    assert actioned["resolution"] == "Replaced the dimmer"
    with pytest.raises(StateError) as exc:
        notes.set_note_status(house, "Lux One", "HAMLET", "TECH-1", 1, "verified", on="2026-09-12")
    assert exc.value.code == "self_verification"
    verified = notes.set_note_status(
        house, ACTOR, "HAMLET", "TECH-1", 1, "verified", on="2026-09-13"
    )
    assert verified["verified_by"] == ACTOR
    with pytest.raises(StateError):
        notes.assign_note(house, ACTOR, "HAMLET", "TECH-1", 1, "DSM1")


def test_wont_fix_needs_reason_and_close_locks(house: sqlite3.Connection) -> None:
    session(house)
    notes.add_note(
        house,
        ACTOR,
        "HAMLET",
        "TECH-1",
        department="props",
        text="Move the goblet",
        severity="major",
    )
    with pytest.raises(ValidationError) as exc:
        notes.set_note_status(house, ACTOR, "HAMLET", "TECH-1", 1, "wont_fix", on="2026-09-11")
    assert exc.value.code == "reason_required"
    notes.set_note_status(
        house,
        ACTOR,
        "HAMLET",
        "TECH-1",
        1,
        "wont_fix",
        on="2026-09-11",
        resolution="Director wants it there",
    )
    closed = notes.set_session_status(house, ACTOR, "HAMLET", "TECH-1", "closed")
    assert closed["status"] == "closed"
    with pytest.raises(StateError) as exc:
        notes.add_note(house, ACTOR, "HAMLET", "TECH-1", department="props", text="Late note")
    assert exc.value.code == "session_closed"


def test_overdue_and_production_reports(house: sqlite3.Connection) -> None:
    session(house, "tech-1", "2026-09-01")
    notes.add_note(
        house,
        ACTOR,
        "HAMLET",
        "TECH-1",
        department="lighting",
        text="Blackout late",
        severity="show_stopper",
        assignee="LX1",
        act_number=1,
        scene_number=1,
    )
    notes.add_note(
        house,
        ACTOR,
        "HAMLET",
        "TECH-1",
        department="lighting",
        text="Cyc uneven",
        severity="minor",
        assignee="LX1",
        act_number=1,
        scene_number=1,
    )
    notes.add_note(
        house,
        ACTOR,
        "HAMLET",
        "TECH-1",
        department="sound",
        text="Mic crackle",
        severity="major",
    )
    report = notes.overdue_report(house, "HAMLET", as_of="2026-09-20")
    assert report["overdue"] == 3
    assert report["show_stoppers"] == 1
    assert report["notes"][0]["severity"] == "show_stopper"
    assert report["buckets"]["over_7_days"] == 3
    backlog = notes.production_report(house, "HAMLET")
    assert backlog["unassigned_unresolved"] == 1
    assert backlog["by_department"][0]["department"] == "lighting"
    assert backlog["by_department"][0]["blocking"] == 1
    assert backlog["by_assignee"] == [{"assignee_code": "LX1", "unresolved": 2, "blocking": 1}]
    assert backlog["scene_hotspots"] == [
        {"act_number": 1, "scene_number": 1, "department": "lighting", "unresolved": 2}
    ]
    sheet = notes.session_report(house, "HAMLET", "TECH-1")
    assert len(sheet["notes"]) == 3
    assert len(notes.list_notes(house, "HAMLET", department="lighting")) == 2
    assert len(notes.list_notes(house, "HAMLET", assignee="LX1")) == 2
    assert len(notes.list_sessions(house, "HAMLET", status="open")) == 1


def test_migration_from_schema_34(tmp_path: Path) -> None:
    path = tmp_path / "old.db"
    raw = sqlite3.connect(path, isolation_level=None)
    for number, script in MIGRATIONS:
        if number > 34:
            break
        stamp = (
            "INSERT INTO schema_meta (key, value)"
            f" VALUES ('schema_version', '{number}')"
            " ON CONFLICT (key) DO UPDATE SET value = excluded.value;"
        )
        raw.executescript(f"BEGIN IMMEDIATE;\n{script}\n{stamp}\nCOMMIT;")
    raw.execute("INSERT INTO venues (code, name) VALUES ('GRAND', 'Grand')")
    raw.close()
    conn = connect(path)
    try:
        assert current_version(conn) == SCHEMA_VERSION >= 35
        tables = {
            row["name"]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            ).fetchall()
        }
        assert {"note_sessions", "production_notes"} <= tables
    finally:
        conn.close()


def test_cli_round_trip(run: Callable[..., int], capsys: pytest.CaptureFixture[str]) -> None:
    assert run("venue", "add", "GRAND", "Grand Theatre") == 0
    assert run("stage", "add", "GRAND", "MAIN", "Main House") == 0
    assert run("production", "add", "HAMLET", "Hamlet") == 0
    assert (
        run(
            "notes",
            "session",
            "HAMLET",
            "TECH-1",
            "--kind",
            "tech",
            "--held-on",
            "2026-09-10",
        )
        == 0
    )
    assert (
        run(
            "notes",
            "add",
            "HAMLET",
            "TECH-1",
            "lighting",
            "Blackout late",
            "--severity",
            "show_stopper",
        )
        == 0
    )
    assert run("notes", "sessions", "HAMLET") == 0
    assert run("notes", "list", "HAMLET") == 0
    assert run("notes", "show", "HAMLET", "TECH-1", "1") == 0
    # Overdue show-stopper is a negative answer: exit 1.
    assert run("notes", "overdue", "HAMLET", "--as-of", "2026-09-12") == 1
    assert run("notes", "report", "HAMLET") == 0
    assert run("notes", "sheet", "HAMLET", "TECH-1") == 0
    assert (
        run(
            "notes",
            "advance",
            "HAMLET",
            "TECH-1",
            "1",
            "acknowledged",
            "--on",
            "2026-09-11",
        )
        == 0
    )
    assert run("notes", "advance", "HAMLET", "TECH-1", "1", "actioned", "--on", "2026-09-11") == 0
    # Same actor actioned it; verification by the same actor is refused.
    assert run("notes", "advance", "HAMLET", "TECH-1", "1", "verified", "--on", "2026-09-11") == 1
    capsys.readouterr()
