"""Surtitles: scripts, revisions, cues, translations, boards, runs."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable
from pathlib import Path

import pytest

from cuelight import boxoffice, people, portability, productions, surtitles, venues
from cuelight.db import MIGRATIONS, SCHEMA_VERSION, connect, current_version
from cuelight.errors import ConflictError, NotFoundError, StateError, ValidationError
from tests.conftest import ACTOR

CURTAIN = "2026-08-14T19:30"


@pytest.fixture
def house(conn: sqlite3.Connection) -> sqlite3.Connection:
    venues.add_venue(conn, ACTOR, code="grand", name="Grand Theatre")
    venues.add_venue(conn, ACTOR, code="studio", name="Studio")
    for venue, stage in (("GRAND", "MAIN"), ("GRAND", "ANNEX"), ("STUDIO", "ROOM")):
        venues.add_stage(
            conn, ACTOR, venue_code=venue, code=stage, name=stage, licensed_capacity=100
        )
        venues.add_section(
            conn, ACTOR, venue_code=venue, stage_code=stage, code="stalls", name="Stalls"
        )
        venues.add_seat_row(
            conn,
            ACTOR,
            venue_code=venue,
            stage_code=stage,
            section_code="STALLS",
            row_label="A",
            seats=10,
        )
    productions.add_production(
        conn, ACTOR, code="hamlet", title="Hamlet", runtime_minutes=120, intervals=1
    )
    productions.set_production_status(conn, ACTOR, "HAMLET", "approved")
    productions.add_act(conn, ACTOR, "HAMLET", 1, "Act One")
    productions.add_scene(conn, ACTOR, "HAMLET", 1, 1, title="The battlements")
    productions.add_production(conn, ACTOR, code="othello", title="Othello", runtime_minutes=90)
    productions.set_production_status(conn, ACTOR, "OTHELLO", "approved")
    for code, name in (
        ("trans1", "Tess Translator"),
        ("rev1", "Ruth Reviewer"),
        ("op1", "Ollie Operator"),
        ("op2", "Oona Operator"),
    ):
        people.add_person(conn, ACTOR, code=code, name=name, email=f"{code}@example.org")
    surtitles.add_board(
        conn,
        ACTOR,
        "GRAND",
        code="led1",
        name="Proscenium LED",
        lines=2,
        chars_per_line=42,
        stage_code="MAIN",
    )
    surtitles.add_board(
        conn, ACTOR, "GRAND", code="led2", name="Spare LED", lines=2, chars_per_line=42
    )
    surtitles.add_board(conn, ACTOR, "STUDIO", code="tab1", name="Tablets", kind="tablet")
    return conn


def performance(
    conn: sqlite3.Connection,
    starts_at: str = CURTAIN,
    stage: str = "MAIN",
    production: str = "HAMLET",
    venue: str = "GRAND",
) -> dict:
    return boxoffice.add_performance(
        conn,
        ACTOR,
        production_code=production,
        venue_code=venue,
        stage_code=stage,
        starts_at=starts_at,
    )


def script_with_cues(conn: sqlite3.Connection, cues: int = 3) -> dict:
    surtitles.add_script(conn, ACTOR, "HAMLET", code="fr", language="fr")
    revision = surtitles.add_revision(conn, ACTOR, "HAMLET", "FR")
    for index in range(1, cues + 1):
        surtitles.add_cue(
            conn,
            ACTOR,
            "HAMLET",
            "FR",
            1,
            sequence=index,
            text=f"Ligne numero {index} du texte",
            offset_seconds=index * 60,
            duration_seconds=4,
            act_number=1,
            scene_number=1,
            speaker="HAMLET",
        )
    return revision


def locked_script(conn: sqlite3.Connection, cues: int = 3) -> dict:
    script_with_cues(conn, cues)
    surtitles.set_revision_status(conn, ACTOR, "HAMLET", "FR", 1, "in_review", on="2026-08-01")
    surtitles.set_revision_status(
        conn, ACTOR, "HAMLET", "FR", 1, "approved", on="2026-08-02", reviewer="REV1"
    )
    return surtitles.set_revision_status(conn, ACTOR, "HAMLET", "FR", 1, "locked", on="2026-08-03")


def test_script_creation_and_uniqueness(house: sqlite3.Connection) -> None:
    script = surtitles.add_script(
        house, ACTOR, "HAMLET", code="fr", language="FR", title="Hamlet en français"
    )
    assert script["language"] == "fr"
    assert script["locked_revision"] is None
    assert script["revisions"]["total"] == 0
    with pytest.raises(ConflictError):
        surtitles.add_script(house, ACTOR, "HAMLET", code="fr", language="de")
    with pytest.raises(ConflictError):
        surtitles.add_script(house, ACTOR, "HAMLET", code="fr2", language="fr")
    caption = surtitles.add_script(
        house, ACTOR, "HAMLET", code="en-cap", language="en", kind="caption"
    )
    assert caption["kind"] == "caption"
    with pytest.raises(ValidationError):
        surtitles.add_script(house, ACTOR, "HAMLET", code="x", language="french!")
    with pytest.raises(ValidationError):
        surtitles.add_script(house, ACTOR, "HAMLET", code="x", language="de", kind="audio")
    with pytest.raises(NotFoundError):
        surtitles.get_script(house, "HAMLET", "ZZ")
    rows = surtitles.list_scripts(house, "HAMLET", kind="surtitle")
    assert [row["code"] for row in rows] == ["FR"]
    assert surtitles.list_scripts(house, "HAMLET", status="archived") == []


def test_cues_reading_speed_and_order(house: sqlite3.Connection) -> None:
    surtitles.add_script(house, ACTOR, "HAMLET", code="fr", language="fr")
    surtitles.add_revision(house, ACTOR, "HAMLET", "FR")
    cue = surtitles.add_cue(
        house,
        ACTOR,
        "HAMLET",
        "FR",
        1,
        sequence=1,
        text="Qui est là ?",
        offset_seconds=12,
        duration_seconds=3,
        act_number=1,
        scene_number=1,
    )
    assert cue["chars_per_second"] == 4.0
    assert cue["over_speed"] is False
    fast = surtitles.add_cue(
        house,
        ACTOR,
        "HAMLET",
        "FR",
        1,
        sequence=2,
        text="Une très longue phrase que personne ne peut lire à temps",
        offset_seconds=30,
        duration_seconds=2,
    )
    assert fast["over_speed"] is True
    assert [
        c["sequence"] for c in surtitles.list_cues(house, "HAMLET", "FR", 1, over_speed_only=True)
    ] == [2]
    with pytest.raises(ConflictError):
        surtitles.add_cue(house, ACTOR, "HAMLET", "FR", 1, sequence=2, text="dup")
    with pytest.raises(ConflictError):  # offset runs backwards
        surtitles.add_cue(
            house, ACTOR, "HAMLET", "FR", 1, sequence=3, text="tard", offset_seconds=5
        )
    with pytest.raises(NotFoundError):  # scene not in breakdown
        surtitles.add_cue(
            house,
            ACTOR,
            "HAMLET",
            "FR",
            1,
            sequence=3,
            text="x",
            offset_seconds=60,
            act_number=1,
            scene_number=9,
        )
    with pytest.raises(ValidationError):
        surtitles.add_cue(house, ACTOR, "HAMLET", "FR", 1, sequence=3, text="x", scene_number=1)
    removed = surtitles.remove_cue(house, ACTOR, "HAMLET", "FR", 1, 2)
    assert removed["removed"] == 2
    with pytest.raises(NotFoundError):
        surtitles.get_cue(house, "HAMLET", "FR", 1, 2)
    revision = surtitles.get_revision(house, "HAMLET", "FR", 1)
    assert revision["cues"] == 1
    assert revision["over_speed_cues"] == 0


def test_revision_lifecycle_and_supersede(house: sqlite3.Connection) -> None:
    surtitles.add_script(house, ACTOR, "HAMLET", code="fr", language="fr")
    surtitles.add_revision(house, ACTOR, "HAMLET", "FR")
    with pytest.raises(StateError):  # empty revision cannot go to review
        surtitles.set_revision_status(house, ACTOR, "HAMLET", "FR", 1, "in_review", on="2026-08-01")
    with pytest.raises(StateError):  # cannot skip review
        surtitles.set_revision_status(house, ACTOR, "HAMLET", "FR", 1, "locked", on="2026-08-01")
    surtitles.add_cue(house, ACTOR, "HAMLET", "FR", 1, sequence=1, text="Bonjour")
    surtitles.set_revision_status(house, ACTOR, "HAMLET", "FR", 1, "in_review", on="2026-08-01")
    with pytest.raises(ValidationError):  # approval needs a reviewer
        surtitles.set_revision_status(house, ACTOR, "HAMLET", "FR", 1, "approved", on="2026-08-02")
    surtitles.set_revision_status(
        house, ACTOR, "HAMLET", "FR", 1, "approved", on="2026-08-02", reviewer="REV1"
    )
    with pytest.raises(StateError):  # approved is immutable
        surtitles.add_cue(house, ACTOR, "HAMLET", "FR", 1, sequence=2, text="x")
    locked = surtitles.set_revision_status(
        house, ACTOR, "HAMLET", "FR", 1, "locked", on="2026-08-03"
    )
    assert locked["status"] == "locked"
    second = surtitles.add_revision(house, ACTOR, "HAMLET", "FR", copy_from=1)
    assert second["revision_number"] == 2
    assert second["cues"] == 1
    surtitles.set_revision_status(house, ACTOR, "HAMLET", "FR", 2, "in_review", on="2026-08-04")
    surtitles.set_revision_status(
        house, ACTOR, "HAMLET", "FR", 2, "approved", on="2026-08-05", reviewer="REV1"
    )
    surtitles.set_revision_status(house, ACTOR, "HAMLET", "FR", 2, "locked", on="2026-08-06")
    assert surtitles.get_revision(house, "HAMLET", "FR", 1)["status"] == "superseded"
    assert surtitles.get_script(house, "HAMLET", "FR")["locked_revision"] == 2
    assert len(surtitles.list_revisions(house, "HAMLET", "FR")) == 2
    with pytest.raises(NotFoundError):
        surtitles.get_revision(house, "HAMLET", "FR", 99)


def test_revision_back_to_draft(house: sqlite3.Connection) -> None:
    script_with_cues(house)
    surtitles.set_revision_status(house, ACTOR, "HAMLET", "FR", 1, "in_review", on="2026-08-01")
    back = surtitles.set_revision_status(house, ACTOR, "HAMLET", "FR", 1, "draft", on="2026-08-02")
    assert back["status"] == "draft"
    assert back["submitted_on"] is None


def test_translation_flow_and_separation(house: sqlite3.Connection) -> None:
    script_with_cues(house)
    job = surtitles.assign_translation(
        house,
        ACTOR,
        "HAMLET",
        "FR",
        1,
        translator="TRANS1",
        fee_cents=45_000,
        deadline_on="2026-07-20",
    )
    assert job["status"] == "assigned"
    with pytest.raises(ConflictError):
        surtitles.assign_translation(
            house,
            ACTOR,
            "HAMLET",
            "FR",
            1,
            translator="REV1",
            fee_cents=1,
            deadline_on="2026-07-20",
        )
    surtitles.set_revision_status(house, ACTOR, "HAMLET", "FR", 1, "in_review", on="2026-07-21")
    with pytest.raises(StateError):  # translator cannot approve own work
        surtitles.set_revision_status(
            house,
            ACTOR,
            "HAMLET",
            "FR",
            1,
            "approved",
            on="2026-07-22",
            reviewer="TRANS1",
        )
    delivered = surtitles.deliver_translation(
        house, ACTOR, int(job["id"]), delivered_on="2026-07-22"
    )
    assert delivered["late"] is True
    with pytest.raises(StateError):
        surtitles.deliver_translation(house, ACTOR, int(job["id"]), delivered_on="2026-07-23")
    with pytest.raises(StateError):
        surtitles.accept_translation(house, ACTOR, int(job["id"]), accepted_by="TRANS1")
    accepted = surtitles.accept_translation(house, ACTOR, int(job["id"]), accepted_by="REV1")
    assert accepted["status"] == "accepted"
    fees = surtitles.fees_report(house, "HAMLET")
    assert fees["accepted_fee_cents"] == 45_000
    assert fees["late_deliveries"] == 1
    assert fees["by_translator"][0]["translator_code"] == "TRANS1"
    assert len(surtitles.list_translations(house, status="accepted")) == 1


def test_translation_cancel_and_relet(house: sqlite3.Connection) -> None:
    script_with_cues(house)
    job = surtitles.assign_translation(
        house,
        ACTOR,
        "HAMLET",
        "FR",
        1,
        translator="TRANS1",
        fee_cents=100,
        deadline_on="2026-07-20",
    )
    surtitles.cancel_translation(house, ACTOR, int(job["id"]))
    with pytest.raises(StateError):
        surtitles.cancel_translation(house, ACTOR, int(job["id"]))
    again = surtitles.assign_translation(
        house,
        ACTOR,
        "HAMLET",
        "FR",
        1,
        translator="REV1",
        fee_cents=200,
        deadline_on="2026-07-25",
    )
    assert again["translator_code"] == "REV1"
    fees = surtitles.fees_report(house)
    assert fees["outstanding_fee_cents"] == 200
    with pytest.raises(NotFoundError):
        surtitles.get_translation(house, 999)


def test_boards_and_overflow(house: sqlite3.Connection) -> None:
    board = surtitles.get_board(house, "GRAND", "LED1")
    assert board["stage_code"] == "MAIN"
    with pytest.raises(ConflictError):
        surtitles.add_board(house, ACTOR, "GRAND", code="led1", name="dup")
    with pytest.raises(ValidationError):
        surtitles.add_board(house, ACTOR, "GRAND", code="x", name="x", lines=99)
    script_with_cues(house)
    surtitles.add_cue(
        house,
        ACTOR,
        "HAMLET",
        "FR",
        1,
        sequence=9,
        text=" ".join(["mot"] * 40),
        offset_seconds=600,
        duration_seconds=10,
    )
    check = surtitles.board_check(house, "GRAND", "LED1", "HAMLET", "FR", 1)
    assert check["fits"] is False
    assert check["overflow"][0]["sequence"] == 9
    small = surtitles.add_board(
        house, ACTOR, "GRAND", code="tiny", name="Tiny", lines=1, chars_per_line=10
    )
    assert small["lines"] == 1
    check2 = surtitles.board_check(house, "GRAND", "TINY", "HAMLET", "FR", 1)
    assert check2["overflow_cues"] >= 3
    assert len(surtitles.list_boards(house, "GRAND", status="active")) == 3
    surtitles.set_board_status(house, ACTOR, "GRAND", "LED2", "maintenance")
    with pytest.raises(StateError):
        surtitles.set_board_status(house, ACTOR, "GRAND", "LED2", "maintenance")
    surtitles.set_board_status(house, ACTOR, "GRAND", "LED2", "retired")
    with pytest.raises(StateError):
        surtitles.set_board_status(house, ACTOR, "GRAND", "LED2", "active")


def test_assignment_rules(house: sqlite3.Connection) -> None:
    perf = performance(house)
    script_with_cues(house)
    with pytest.raises(StateError):  # not locked yet
        surtitles.assign_performance(
            house,
            ACTOR,
            int(perf["id"]),
            "HAMLET",
            "FR",
            1,
            venue_code="GRAND",
            board_code="LED1",
            operator="OP1",
        )
    surtitles.set_revision_status(house, ACTOR, "HAMLET", "FR", 1, "in_review", on="2026-08-01")
    surtitles.set_revision_status(
        house, ACTOR, "HAMLET", "FR", 1, "approved", on="2026-08-02", reviewer="REV1"
    )
    surtitles.set_revision_status(house, ACTOR, "HAMLET", "FR", 1, "locked", on="2026-08-03")
    with pytest.raises(ValidationError):  # board at wrong venue
        surtitles.assign_performance(
            house,
            ACTOR,
            int(perf["id"]),
            "HAMLET",
            "FR",
            1,
            venue_code="STUDIO",
            board_code="TAB1",
            operator="OP1",
        )
    assignment = surtitles.assign_performance(
        house,
        ACTOR,
        int(perf["id"]),
        "HAMLET",
        "FR",
        1,
        venue_code="GRAND",
        board_code="LED1",
        operator="OP1",
    )
    assert assignment["language"] == "fr"
    with pytest.raises(ConflictError):  # same language/kind again
        surtitles.assign_performance(
            house,
            ACTOR,
            int(perf["id"]),
            "HAMLET",
            "FR",
            1,
            venue_code="GRAND",
            board_code="LED2",
            operator="OP2",
        )
    with pytest.raises(StateError):  # board booked, cannot go to maintenance
        surtitles.set_board_status(house, ACTOR, "GRAND", "LED1", "maintenance")
    with pytest.raises(StateError):  # script in use cannot archive
        surtitles.archive_script(house, ACTOR, "HAMLET", "FR")
    cancelled = surtitles.cancel_assignment(
        house, ACTOR, int(assignment["id"]), reason="operator ill"
    )
    assert cancelled["status"] == "cancelled"
    with pytest.raises(StateError):
        surtitles.cancel_assignment(house, ACTOR, int(assignment["id"]), reason="again")
    archived = surtitles.archive_script(house, ACTOR, "HAMLET", "FR")
    assert archived["status"] == "archived"
    assert (
        surtitles.list_assignments(house, performance_id=int(perf["id"]))[0]["id"]
        == assignment["id"]
    )


def test_assignment_operator_and_board_overlap(house: sqlite3.Connection) -> None:
    locked_script(house)
    first = performance(house)
    # Overlapping performance on another stage/production.
    surtitles.add_script(house, ACTOR, "OTHELLO", code="fr", language="fr")
    surtitles.add_revision(house, ACTOR, "OTHELLO", "FR")
    surtitles.add_cue(house, ACTOR, "OTHELLO", "FR", 1, sequence=1, text="Bonjour")
    surtitles.set_revision_status(house, ACTOR, "OTHELLO", "FR", 1, "in_review", on="2026-08-01")
    surtitles.set_revision_status(
        house, ACTOR, "OTHELLO", "FR", 1, "approved", on="2026-08-02", reviewer="REV1"
    )
    surtitles.set_revision_status(house, ACTOR, "OTHELLO", "FR", 1, "locked", on="2026-08-03")
    second = performance(house, stage="ANNEX", production="OTHELLO")
    surtitles.assign_performance(
        house,
        ACTOR,
        int(first["id"]),
        "HAMLET",
        "FR",
        1,
        venue_code="GRAND",
        board_code="LED2",
        operator="OP1",
    )
    surtitles.add_board(house, ACTOR, "GRAND", code="led3", name="Third")
    with pytest.raises(ConflictError):  # same operator, overlapping
        surtitles.assign_performance(
            house,
            ACTOR,
            int(second["id"]),
            "OTHELLO",
            "FR",
            1,
            venue_code="GRAND",
            board_code="LED3",
            operator="OP1",
        )
    with pytest.raises(ConflictError):  # same board, overlapping
        surtitles.assign_performance(
            house,
            ACTOR,
            int(second["id"]),
            "OTHELLO",
            "FR",
            1,
            venue_code="GRAND",
            board_code="LED2",
            operator="OP2",
        )
    ok = surtitles.assign_performance(
        house,
        ACTOR,
        int(second["id"]),
        "OTHELLO",
        "FR",
        1,
        venue_code="GRAND",
        board_code="LED3",
        operator="OP2",
    )
    assert ok["operator_code"] == "OP2"


def test_assignment_board_overflow_refused(house: sqlite3.Connection) -> None:
    perf = performance(house)
    script_with_cues(house)
    surtitles.add_cue(
        house,
        ACTOR,
        "HAMLET",
        "FR",
        1,
        sequence=9,
        text=" ".join(["mot"] * 40),
        offset_seconds=600,
        duration_seconds=10,
    )
    surtitles.set_revision_status(house, ACTOR, "HAMLET", "FR", 1, "in_review", on="2026-08-01")
    surtitles.set_revision_status(
        house, ACTOR, "HAMLET", "FR", 1, "approved", on="2026-08-02", reviewer="REV1"
    )
    surtitles.set_revision_status(house, ACTOR, "HAMLET", "FR", 1, "locked", on="2026-08-03")
    with pytest.raises(ConflictError):
        surtitles.assign_performance(
            house,
            ACTOR,
            int(perf["id"]),
            "HAMLET",
            "FR",
            1,
            venue_code="GRAND",
            board_code="LED1",
            operator="OP1",
        )


def test_run_lifecycle_and_incidents(house: sqlite3.Connection) -> None:
    locked_script(house, cues=3)
    perf = performance(house)
    assignment = surtitles.assign_performance(
        house,
        ACTOR,
        int(perf["id"]),
        "HAMLET",
        "FR",
        1,
        venue_code="GRAND",
        board_code="LED1",
        operator="OP1",
    )
    run = surtitles.start_run(house, ACTOR, int(assignment["id"]), started_at=CURTAIN)
    assert run["total_cues"] == 3
    with pytest.raises(ConflictError):
        surtitles.start_run(house, ACTOR, int(assignment["id"]), started_at=CURTAIN)
    advanced = surtitles.advance_run(house, ACTOR, int(run["id"]), cues_advanced=2)
    assert advanced["completion_percent"] == 66.7
    with pytest.raises(ValidationError):
        surtitles.advance_run(house, ACTOR, int(run["id"]), cues_advanced=1)
    with pytest.raises(ValidationError):
        surtitles.advance_run(house, ACTOR, int(run["id"]), cues_advanced=99)
    incident = surtitles.add_incident(
        house,
        ACTOR,
        int(run["id"]),
        kind="freeze",
        detail="Board froze",
        severity="major",
        at_offset_seconds=1800,
    )
    assert incident["kind"] == "freeze"
    with pytest.raises(ValidationError):  # finishing short needs a note
        surtitles.finish_run(house, ACTOR, int(run["id"]), ended_at="2026-08-14T22:00")
    surtitles.advance_run(house, ACTOR, int(run["id"]), cues_advanced=3)
    finished = surtitles.finish_run(house, ACTOR, int(run["id"]), ended_at="2026-08-14T22:05")
    assert finished["status"] == "completed"
    assert surtitles.get_assignment(house, int(assignment["id"]))["status"] == "completed"
    with pytest.raises(StateError):
        surtitles.advance_run(house, ACTOR, int(run["id"]), cues_advanced=3)
    report = surtitles.incident_report(house)
    assert report["by_kind"] == {"freeze": 1}
    assert report["unresolved"] == 1
    assert len(surtitles.list_runs(house, status="completed")) == 1


def test_run_abandoned_needs_note(house: sqlite3.Connection) -> None:
    locked_script(house)
    perf = performance(house)
    assignment = surtitles.assign_performance(
        house,
        ACTOR,
        int(perf["id"]),
        "HAMLET",
        "FR",
        1,
        venue_code="GRAND",
        board_code="LED1",
        operator="OP1",
    )
    run = surtitles.start_run(house, ACTOR, int(assignment["id"]), started_at=CURTAIN)
    with pytest.raises(ValidationError):
        surtitles.finish_run(
            house, ACTOR, int(run["id"]), ended_at="2026-08-14T20:00", status="abandoned"
        )
    with pytest.raises(ValidationError):
        surtitles.finish_run(
            house,
            ACTOR,
            int(run["id"]),
            ended_at="2026-08-14T19:00",
            status="abandoned",
            note="board dead",
        )
    done = surtitles.finish_run(
        house,
        ACTOR,
        int(run["id"]),
        ended_at="2026-08-14T20:00",
        status="abandoned",
        note="board dead",
    )
    assert done["status"] == "abandoned"


def test_readiness_and_coverage(house: sqlite3.Connection) -> None:
    perf = performance(house)
    script_with_cues(house)
    report = surtitles.readiness_report(house, as_of="2026-08-10T09:00", days=14)
    assert report["performances_checked"] == 1
    assert report["ready"] == 0
    assert "locked_revision" in report["problems"][0]["missing"]
    surtitles.set_revision_status(house, ACTOR, "HAMLET", "FR", 1, "in_review", on="2026-08-01")
    surtitles.set_revision_status(
        house, ACTOR, "HAMLET", "FR", 1, "approved", on="2026-08-02", reviewer="REV1"
    )
    surtitles.set_revision_status(house, ACTOR, "HAMLET", "FR", 1, "locked", on="2026-08-03")
    surtitles.assign_performance(
        house,
        ACTOR,
        int(perf["id"]),
        "HAMLET",
        "FR",
        1,
        venue_code="GRAND",
        board_code="LED1",
        operator="OP1",
    )
    ready = surtitles.readiness_report(house, as_of="2026-08-10T09:00", days=14)
    assert ready["ready"] == 1
    assert ready["problems"] == []
    coverage = surtitles.coverage_report(house, "HAMLET")
    assert coverage["locked_scripts"] == 1
    assert coverage["languages"] == ["fr"]
    assert coverage["scripts"][0]["cues"] == 3
    assert coverage["scripts"][0]["runtime_coverage_percent"] == 2.5


def test_cli_round_trip(run: Callable[..., int], capsys: pytest.CaptureFixture[str]) -> None:
    assert run("venue", "add", "grand", "Grand") == 0
    assert run("stage", "add", "GRAND", "main", "Main") == 0
    assert run("production", "add", "hamlet", "Hamlet", "--runtime-minutes", "120") == 0
    assert run("production", "status", "HAMLET", "approved") == 0
    assert run("person", "add", "rev1", "Ruth", "rev1@example.org") == 0
    assert run("person", "add", "op1", "Ollie", "op1@example.org") == 0
    capsys.readouterr()
    assert run("surtitle", "script-add", "HAMLET", "fr", "fr") == 0
    assert run("surtitle", "revision-add", "HAMLET", "FR") == 0
    assert (
        run(
            "surtitle",
            "cue-add",
            "HAMLET",
            "FR",
            "1",
            "1",
            "Bonjour le monde",
            "--offset",
            "10",
        )
        == 0
    )
    assert run("surtitle", "cues", "HAMLET", "FR", "1") == 0
    assert (
        run("surtitle", "revision-status", "HAMLET", "FR", "1", "in_review", "--on", "2026-08-01")
        == 0
    )
    assert (
        run(
            "surtitle",
            "revision-status",
            "HAMLET",
            "FR",
            "1",
            "approved",
            "--on",
            "2026-08-02",
            "--reviewer",
            "REV1",
        )
        == 0
    )
    assert (
        run("surtitle", "revision-status", "HAMLET", "FR", "1", "locked", "--on", "2026-08-03") == 0
    )
    assert run("surtitle", "board-add", "GRAND", "led1", "LED", "--stage", "MAIN") == 0
    assert run("surtitle", "boards", "GRAND") == 0
    assert run("surtitle", "board-check", "GRAND", "LED1", "HAMLET", "FR", "1") == 0
    assert run("surtitle", "scripts", "HAMLET") == 0
    assert run("surtitle", "revisions", "HAMLET", "FR") == 0
    assert run("surtitle", "coverage", "HAMLET") == 0
    assert run("surtitle", "fees") == 0
    assert run("surtitle", "incidents") == 0
    assert run("surtitle", "readiness", "--as-of", "2026-08-10T09:00") == 0
    assert run("surtitle", "translations") == 0
    assert run("surtitle", "assignments") == 0
    assert run("surtitle", "runs") == 0
    out = capsys.readouterr().out
    assert "LED1" in out
    # JSON mode and error codes.
    assert run("--json", "surtitle", "script", "HAMLET", "FR") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["locked_revision"] == 1
    assert run("surtitle", "script", "HAMLET", "ZZ") == 1
    assert run("surtitle", "script-add", "HAMLET", "x", "not-a-lang!") == 2


def test_export_round_trip(house: sqlite3.Connection, tmp_path: Path) -> None:
    locked_script(house)
    perf = performance(house)
    surtitles.assign_performance(
        house,
        ACTOR,
        int(perf["id"]),
        "HAMLET",
        "FR",
        1,
        venue_code="GRAND",
        board_code="LED1",
        operator="OP1",
    )
    document = portability.build_export(house)
    assert document["counts"]["surtitle_scripts"] == 1
    assert document["counts"]["surtitle_cues"] == 3
    assert document["counts"]["surtitle_assignments"] == 1
    other = connect(tmp_path / "fresh.db")
    try:
        result = portability.import_document(other, ACTOR, document)
        assert result["skipped_total"] == 0
        assert surtitles.get_script(other, "HAMLET", "FR")["locked_revision"] == 1
    finally:
        other.close()


def test_migration_from_schema_60(tmp_path: Path) -> None:
    path = tmp_path / "old.db"
    raw = sqlite3.connect(path, isolation_level=None)
    for number, script in MIGRATIONS:
        if number > 60:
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
        assert current_version(conn) == SCHEMA_VERSION >= 61
        tables = {
            row["name"]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            ).fetchall()
        }
        assert {
            "surtitle_scripts",
            "surtitle_revisions",
            "surtitle_cues",
            "surtitle_translations",
            "surtitle_boards",
            "surtitle_assignments",
            "surtitle_runs",
            "surtitle_incidents",
        } <= tables
        assert conn.execute("SELECT code FROM venues").fetchone()["code"] == "GRAND"
    finally:
        conn.close()
