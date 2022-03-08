"""Cue sheets: numbering, triggers, locking, execution reports."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable

import pytest

from cuelight import boxoffice, cues, productions, venues
from cuelight.errors import ConflictError, NotFoundError, StateError, ValidationError
from tests.conftest import ACTOR


def make_show(conn: sqlite3.Connection) -> int:
    venues.add_venue(conn, ACTOR, code="grand", name="Grand Theatre")
    venues.add_stage(conn, ACTOR, venue_code="GRAND", code="main", name="Main House")
    venues.add_section(
        conn, ACTOR, venue_code="GRAND", stage_code="MAIN", code="stalls", name="Stalls"
    )
    venues.add_seat_row(
        conn,
        ACTOR,
        venue_code="GRAND",
        stage_code="MAIN",
        section_code="STALLS",
        row_label="A",
        seats=10,
    )
    productions.add_production(conn, ACTOR, code="hamlet", title="Hamlet", runtime_minutes=120)
    productions.add_role(conn, ACTOR, "HAMLET", code="hamlet", name="Hamlet")
    for status in ("approved", "casting", "rehearsing", "tech"):
        productions.set_production_status(conn, ACTOR, "HAMLET", status)
    boxoffice.add_ticket_class(
        conn,
        ACTOR,
        production_code="HAMLET",
        code="standard",
        name="Standard",
        price_cents=5_000,
    )
    performance = boxoffice.add_performance(
        conn,
        ACTOR,
        production_code="HAMLET",
        venue_code="GRAND",
        stage_code="MAIN",
        starts_at="2026-10-01T19:30",
    )
    boxoffice.set_performance_status(conn, ACTOR, int(performance["id"]), "on_sale")
    return int(performance["id"])


def make_list(conn: sqlite3.Connection) -> int:
    cue_list = cues.add_cue_list(
        conn, ACTOR, production_code="HAMLET", department="lighting", name="Main plot"
    )
    return int(cue_list["id"])


def test_cue_number_parsing() -> None:
    assert cues.parse_cue_number("12") == 120
    assert cues.parse_cue_number("12.5") == 125
    assert cues.parse_cue_number("0.5") == 5
    assert cues.format_cue_number(120) == "12"
    assert cues.format_cue_number(125) == "12.5"
    for bad in ("", "0", "0.0", "1.25", "LX1", "-3", "1."):
        with pytest.raises(ValidationError):
            cues.parse_cue_number(bad)


def test_list_lifecycle_and_locking_rules(conn: sqlite3.Connection) -> None:
    make_show(conn)
    list_id = make_list(conn)
    with pytest.raises(ConflictError):
        make_list(conn)
    with pytest.raises(ValidationError):
        cues.add_cue_list(conn, ACTOR, production_code="HAMLET", department="catering", name="X")
    # Empty lists cannot lock.
    with pytest.raises(StateError):
        cues.set_cue_list_status(conn, ACTOR, list_id, "locked")
    cues.add_cue(conn, ACTOR, list_id, number="1", label="House to half")
    locked = cues.set_cue_list_status(conn, ACTOR, list_id, "locked")
    assert locked["status"] == "locked"
    assert locked["revision"] == 2
    with pytest.raises(StateError):
        cues.add_cue(conn, ACTOR, list_id, number="2", label="Blackout")
    with pytest.raises(StateError):
        cues.cut_cue(conn, ACTOR, list_id, "1")
    with pytest.raises(StateError):
        cues.set_cue_list_status(conn, ACTOR, list_id, "locked")
    unlocked = cues.set_cue_list_status(conn, ACTOR, list_id, "draft")
    assert unlocked["revision"] == 3
    archived = cues.set_cue_list_status(conn, ACTOR, list_id, "archived")
    assert archived["status"] == "archived"
    with pytest.raises(StateError):
        cues.set_cue_list_status(conn, ACTOR, list_id, "draft")
    with pytest.raises(NotFoundError):
        cues.get_cue_list(conn, 999)


def test_locking_before_tech_refused(conn: sqlite3.Connection) -> None:
    productions.add_production(conn, ACTOR, code="early", title="Early")
    productions.set_production_status(conn, ACTOR, "EARLY", "approved")
    cue_list = cues.add_cue_list(
        conn, ACTOR, production_code="EARLY", department="sound", name="Main"
    )
    cues.add_cue(conn, ACTOR, int(cue_list["id"]), number="1", label="Preshow music")
    with pytest.raises(StateError):
        cues.set_cue_list_status(conn, ACTOR, int(cue_list["id"]), "locked")


def test_cue_add_rules(conn: sqlite3.Connection) -> None:
    make_show(conn)
    list_id = make_list(conn)
    first = cues.add_cue(
        conn,
        ACTOR,
        list_id,
        number="1",
        label="House out",
        act_number=1,
        scene_number=1,
        fade_seconds=5,
    )
    assert first["number"] == "1"
    with pytest.raises(ConflictError):
        cues.add_cue(conn, ACTOR, list_id, number="1", label="Duplicate")
    # Fractional insertion between neighbours.
    cues.add_cue(conn, ACTOR, list_id, number="2", label="Ghost light")
    cues.add_cue(conn, ACTOR, list_id, number="1.5", label="Half state")
    sheet = cues.cue_sheet(conn, list_id)
    assert [cue["number"] for cue in sheet["cues"]] == ["1", "1.5", "2"]
    with pytest.raises(ValidationError):
        cues.add_cue(conn, ACTOR, list_id, number="3", label="X", scene_number=2)
    with pytest.raises(ValidationError):
        cues.add_cue(
            conn,
            ACTOR,
            list_id,
            number="3",
            label="X",
            trigger_kind="auto_follow",
            follow_seconds=0,
        )
    with pytest.raises(ValidationError):
        cues.add_cue(conn, ACTOR, list_id, number="3", label="X", follow_seconds=5)
    with pytest.raises(ValidationError):
        cues.add_cue(conn, ACTOR, list_id, number="3", label="X", timecode="00:01:00:00")
    with pytest.raises(ValidationError):
        cues.add_cue(
            conn,
            ACTOR,
            list_id,
            number="3",
            label="X",
            trigger_kind="timecode",
            timecode="not-a-timecode",
        )


def test_auto_follow_and_timecode_ordering(conn: sqlite3.Connection) -> None:
    make_show(conn)
    list_id = make_list(conn)
    with pytest.raises(StateError):
        cues.add_cue(
            conn,
            ACTOR,
            list_id,
            number="1",
            label="Too early",
            trigger_kind="auto_follow",
            follow_seconds=10,
        )
    cues.add_cue(conn, ACTOR, list_id, number="1", label="Manual GO")
    cues.add_cue(
        conn,
        ACTOR,
        list_id,
        number="2",
        label="Follow",
        trigger_kind="auto_follow",
        follow_seconds=10,
    )
    cues.add_cue(
        conn,
        ACTOR,
        list_id,
        number="3",
        label="Follow again",
        trigger_kind="auto_follow",
        follow_seconds=15,
    )
    # Cutting cue 1 would strand cue 2.
    with pytest.raises(StateError):
        cues.cut_cue(conn, ACTOR, list_id, "1")
    cues.cut_cue(conn, ACTOR, list_id, "3")
    cut = cues.cut_cue(conn, ACTOR, list_id, "2")
    assert cut["status"] == "cut"
    # The freed number can be reused.
    cues.add_cue(conn, ACTOR, list_id, number="2", label="Replacement")
    with pytest.raises(NotFoundError):
        cues.cut_cue(conn, ACTOR, list_id, "99")

    sound = cues.add_cue_list(
        conn, ACTOR, production_code="HAMLET", department="sound", name="Main"
    )
    sound_id = int(sound["id"])
    cues.add_cue(
        conn,
        ACTOR,
        sound_id,
        number="1",
        label="Thunder",
        trigger_kind="timecode",
        timecode="00:10:00:00",
    )
    with pytest.raises(ConflictError):
        cues.add_cue(
            conn,
            ACTOR,
            sound_id,
            number="2",
            label="Earlier thunder",
            trigger_kind="timecode",
            timecode="00:09:00:00",
        )
    cues.add_cue(
        conn,
        ACTOR,
        sound_id,
        number="2",
        label="Rain",
        trigger_kind="timecode",
        timecode="00:12:30:15",
    )
    with pytest.raises(ConflictError):
        cues.add_cue(
            conn,
            ACTOR,
            sound_id,
            number="1.5",
            label="Out of order",
            trigger_kind="timecode",
            timecode="00:13:00:00",
        )


def test_sheet_derivations_and_renumber(conn: sqlite3.Connection) -> None:
    make_show(conn)
    list_id = make_list(conn)
    cues.add_cue(
        conn,
        ACTOR,
        list_id,
        number="1",
        label="House out",
        act_number=1,
        scene_number=1,
        fade_seconds=5,
    )
    cues.add_cue(conn, ACTOR, list_id, number="2.5", label="Unanchored", fade_seconds=3)
    cues.add_cue(
        conn,
        ACTOR,
        list_id,
        number="4",
        label="Follow",
        trigger_kind="auto_follow",
        follow_seconds=20,
        act_number=1,
        scene_number=2,
    )
    cues.add_cue(
        conn,
        ACTOR,
        list_id,
        number="5",
        label="Follow 2",
        trigger_kind="auto_follow",
        follow_seconds=25,
        act_number=1,
        scene_number=2,
    )
    sheet = cues.cue_sheet(conn, list_id)
    assert sheet["cue_count"] == 4
    assert sheet["gaps"] == [3]
    assert sheet["unanchored"] == ["2.5"]
    assert sheet["total_fade_seconds"] == 8
    assert sheet["longest_auto_chain_seconds"] == 45
    assert sheet["manual_cues"] == 2
    assert sheet["cues"][0]["anchor"] == "Act 1 scene 1"
    assert "Standby lighting cue 1" in sheet["cues"][0]["standby_line"]

    result = cues.renumber_cues(conn, ACTOR, list_id, start=10, step=5)
    assert [entry["to"] for entry in result["renumbered"]] == ["10", "15", "20", "25"]
    sheet = cues.cue_sheet(conn, list_id)
    assert [cue["number"] for cue in sheet["cues"]] == ["10", "15", "20", "25"]
    assert sheet["gaps"] == [11, 12, 13, 14, 16, 17, 18, 19, 21, 22, 23, 24]


def test_execution_recording_and_report(conn: sqlite3.Connection) -> None:
    performance_id = make_show(conn)
    list_id = make_list(conn)
    for number in ("1", "2", "3", "4"):
        cues.add_cue(conn, ACTOR, list_id, number=number, label=f"Cue {number}")
    cues.set_cue_list_status(conn, ACTOR, list_id, "locked")
    cues.record_execution(
        conn,
        ACTOR,
        performance_id=performance_id,
        list_id=list_id,
        number="1",
        executed_at="2026-10-01T19:30",
        called_by="Sam",
    )
    cues.record_execution(
        conn,
        ACTOR,
        performance_id=performance_id,
        list_id=list_id,
        number="2",
        executed_at="2026-10-01T19:32",
        result="late",
        note="operator distracted",
    )
    cues.record_execution(
        conn,
        ACTOR,
        performance_id=performance_id,
        list_id=list_id,
        number="3",
        executed_at="2026-10-01T19:35",
        result="missed",
    )
    with pytest.raises(ConflictError):
        cues.record_execution(
            conn,
            ACTOR,
            performance_id=performance_id,
            list_id=list_id,
            number="1",
            executed_at="2026-10-01T19:31",
        )
    with pytest.raises(NotFoundError):
        cues.record_execution(
            conn,
            ACTOR,
            performance_id=performance_id,
            list_id=list_id,
            number="9",
            executed_at="2026-10-01T19:36",
        )
    report = cues.execution_report(conn, performance_id)
    totals = report["totals"]
    assert totals["active_cues"] == 4
    assert totals["recorded"] == 3
    assert totals["unrecorded"] == 1
    assert totals["go_count"] == 1
    assert totals["accuracy_bp"] == 3333
    assert [p["number"] for p in report["problems"]] == ["2", "3"]


def test_execution_guards(conn: sqlite3.Connection) -> None:
    performance_id = make_show(conn)
    productions.add_production(conn, ACTOR, code="other", title="Other")
    other_list = cues.add_cue_list(
        conn, ACTOR, production_code="OTHER", department="stage", name="Main"
    )
    cues.add_cue(conn, ACTOR, int(other_list["id"]), number="1", label="Curtain")
    with pytest.raises(ConflictError):
        cues.record_execution(
            conn,
            ACTOR,
            performance_id=performance_id,
            list_id=int(other_list["id"]),
            number="1",
            executed_at="2026-10-01T19:30",
        )
    list_id = make_list(conn)
    cues.add_cue(conn, ACTOR, list_id, number="1", label="House out")
    boxoffice.set_performance_status(conn, ACTOR, performance_id, "cancelled")
    with pytest.raises(StateError):
        cues.record_execution(
            conn,
            ACTOR,
            performance_id=performance_id,
            list_id=list_id,
            number="1",
            executed_at="2026-10-01T19:30",
        )


def test_cue_cli(run: Callable[..., int], capsys: pytest.CaptureFixture[str]) -> None:
    assert run("venue", "add", "grand", "Grand Theatre") == 0
    assert run("production", "add", "hamlet", "Hamlet") == 0
    assert run("cue", "list-add", "hamlet", "lighting", "Main plot") == 0
    assert run("cue", "add", "1", "1", "House out", "--act", "1", "--scene", "1") == 0
    assert run("cue", "add", "1", "1.5", "Half state") == 0
    assert run("cue", "sheet", "1") == 0
    out = capsys.readouterr().out
    assert "House out" in out
    assert run("cue", "lists", "--production", "hamlet") == 0
    assert run("cue", "list-show", "1") == 0
    assert run("cue", "cut", "1", "1.5") == 0
    assert run("cue", "renumber", "1") == 0
    # Locking before tech is a negative answer, not a crash.
    assert run("cue", "list-status", "1", "locked") == 1
    assert run("cue", "add", "1", "bad", "Nope") == 2
    assert run("cue", "list-show", "99") == 1
