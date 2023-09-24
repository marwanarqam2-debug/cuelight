"""Projection: surfaces, versioned assets, outputs, cues, calibration."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from pathlib import Path

import pytest

from cuelight import people, projection
from cuelight.db import MIGRATIONS, SCHEMA_VERSION, connect, current_version
from cuelight.errors import ConflictError, NotFoundError, StateError, ValidationError
from tests.conftest import ACTOR
from tests.test_show import add_performance, make_house

CHECKSUM_A = "a" * 64
CHECKSUM_B = "b" * 64


@pytest.fixture
def house(conn: sqlite3.Connection) -> sqlite3.Connection:
    make_house(conn)
    for code in ("vera", "sue"):
        people.add_person(
            conn,
            ACTOR,
            code=code,
            name=code.title(),
            email=f"{code}@example.com",
            disciplines=("technician",),
        )
    # 800x450 cm cyclorama: 36 m2, needs 10,800 lumens.
    projection.add_surface(
        conn,
        ACTOR,
        venue_code="GRAND",
        stage_code="MAIN",
        code="cyc",
        name="Cyclorama",
        kind="cyclorama",
        width_cm=800,
        height_cm=450,
    )
    projection.add_surface(
        conn,
        ACTOR,
        venue_code="GRAND",
        stage_code="MAIN",
        code="gauze",
        name="Front gauze",
        kind="gauze",
        width_cm=800,
        height_cm=450,
    )
    projection.add_server(
        conn,
        ACTOR,
        venue_code="GRAND",
        code="pb1",
        name="Playback 1",
        output_capacity=2,
        hire_cents_per_week=25_000,
    )
    return conn


def approved_asset(
    conn: sqlite3.Connection,
    code: str = "storm",
    *,
    checksum: str = CHECKSUM_A,
    width_px: int = 1920,
    height_px: int = 1080,
    rights_until: str = "2027-06-01",
) -> dict:
    projection.add_asset(
        conn,
        ACTOR,
        production_code="HAMLET",
        code=code,
        title="Storm clouds",
        kind="video",
        checksum=checksum,
        width_px=width_px,
        height_px=height_px,
        duration_seconds=120,
        rights_from="2026-09-01",
        rights_until=rights_until,
        licence_cents=75_000,
    )
    return projection.approve_asset(
        conn, ACTOR, "HAMLET", code, approver_code="SUE", approved_on="2026-09-15"
    )


def mapped_output(conn: sqlite3.Connection, code: str = "cyc-out") -> dict:
    return projection.add_output(
        conn,
        ACTOR,
        production_code="HAMLET",
        code=code,
        venue_code="GRAND",
        stage_code="MAIN",
        surface_code="CYC",
        server_code="PB1",
        output_number=1,
        projector_lumens=12_000,
    )


def calibrated(conn: sqlite3.Connection, code: str = "cyc-out") -> dict:
    return projection.record_calibration(
        conn,
        ACTOR,
        "HAMLET",
        code,
        calibrated_by_code="VERA",
        calibrated_at="2026-10-01T17:00",
        result="pass",
        brightness_percent=92,
        focus_percent=95,
        alignment_percent=90,
    )


def test_surface_and_server_rules(house: sqlite3.Connection) -> None:
    surface = projection.get_surface(house, "GRAND", "MAIN", "CYC")
    assert surface["required_lumens"] == 10_800
    with pytest.raises(ConflictError):
        projection.add_surface(
            house,
            ACTOR,
            venue_code="GRAND",
            stage_code="MAIN",
            code="cyc",
            name="Again",
            kind="screen",
            width_cm=100,
            height_cm=100,
        )
    mapped_output(house)
    with pytest.raises(StateError):  # a fed surface cannot be maintained away
        projection.set_surface_status(house, ACTOR, "GRAND", "MAIN", "CYC", status="maintenance")
    with pytest.raises(StateError):  # nor can its server
        projection.set_server_status(house, ACTOR, "GRAND", "PB1", status="maintenance")
    server = projection.get_server(house, "GRAND", "PB1")
    assert server["outputs_used"] == 1 and server["outputs_free"] == 1
    with pytest.raises(NotFoundError):
        projection.get_server(house, "GRAND", "ghost")


def test_output_mapping_rules(house: sqlite3.Connection) -> None:
    with pytest.raises(ConflictError):  # 8,000 lumens will not light the cyc
        projection.add_output(
            house,
            ACTOR,
            production_code="HAMLET",
            code="dim",
            venue_code="GRAND",
            stage_code="MAIN",
            surface_code="CYC",
            server_code="PB1",
            output_number=1,
            projector_lumens=8_000,
        )
    with pytest.raises(ValidationError):  # the server has only two outputs
        projection.add_output(
            house,
            ACTOR,
            production_code="HAMLET",
            code="third",
            venue_code="GRAND",
            stage_code="MAIN",
            surface_code="CYC",
            server_code="PB1",
            output_number=3,
            projector_lumens=12_000,
        )
    mapped_output(house)
    with pytest.raises(ConflictError):  # one feed per surface per production
        projection.add_output(
            house,
            ACTOR,
            production_code="HAMLET",
            code="cyc-2",
            venue_code="GRAND",
            stage_code="MAIN",
            surface_code="CYC",
            server_code="PB1",
            output_number=2,
            projector_lumens=12_000,
        )
    with pytest.raises(ConflictError):  # server output 1 is taken
        projection.add_output(
            house,
            ACTOR,
            production_code="HAMLET",
            code="gauze-out",
            venue_code="GRAND",
            stage_code="MAIN",
            surface_code="GAUZE",
            server_code="PB1",
            output_number=1,
            projector_lumens=12_000,
        )
    load = projection.server_load(house, venue_code="GRAND")
    assert load["outputs_used"] == 1 and load["outputs_capacity"] == 2
    assert load["weekly_hire_cents"] == 25_000


def test_asset_versions_and_approval(house: sqlite3.Connection) -> None:
    with pytest.raises(ValidationError):  # checksum must be hex
        projection.add_asset(
            house,
            ACTOR,
            production_code="HAMLET",
            code="storm",
            title="Storm",
            kind="video",
            checksum="not-a-checksum",
            width_px=1920,
            height_px=1080,
            duration_seconds=120,
            rights_from="2026-09-01",
            rights_until="2027-06-01",
        )
    asset = approved_asset(house)
    assert asset["version"] == 1 and asset["status"] == "approved"
    with pytest.raises(ConflictError):  # revise, do not re-add
        projection.add_asset(
            house,
            ACTOR,
            production_code="HAMLET",
            code="storm",
            title="Storm again",
            kind="video",
            checksum=CHECKSUM_B,
            width_px=1920,
            height_px=1080,
            duration_seconds=120,
            rights_from="2026-09-01",
            rights_until="2027-06-01",
        )
    with pytest.raises(ValidationError):  # a revision must change the file
        projection.revise_asset(
            house,
            ACTOR,
            "HAMLET",
            "storm",
            checksum=CHECKSUM_A,
            width_px=1920,
            height_px=1080,
            duration_seconds=120,
            rights_from="2026-09-01",
            rights_until="2027-06-01",
        )
    revised = projection.revise_asset(
        house,
        ACTOR,
        "HAMLET",
        "storm",
        checksum=CHECKSUM_B,
        width_px=2560,
        height_px=1440,
        duration_seconds=120,
        rights_from="2026-09-01",
        rights_until="2027-06-01",
        licence_cents=75_000,
    )
    assert revised["version"] == 2 and revised["status"] == "draft"
    old = projection.get_asset(house, "HAMLET", "storm", version=1)
    assert old["status"] == "superseded"
    with pytest.raises(StateError):  # approval outside the rights window
        projection.approve_asset(
            house, ACTOR, "HAMLET", "storm", approver_code="SUE", approved_on="2027-07-01"
        )
    projection.approve_asset(
        house, ACTOR, "HAMLET", "storm", approver_code="SUE", approved_on="2026-09-20"
    )
    assert [a["version"] for a in projection.list_assets(house, production_code="HAMLET")] == [1, 2]


def test_cue_plotting_rules(house: sqlite3.Connection) -> None:
    mapped_output(house)
    # Draft media cannot be plotted.
    projection.add_asset(
        house,
        ACTOR,
        production_code="HAMLET",
        code="drafty",
        title="Draft",
        kind="video",
        checksum=CHECKSUM_B,
        width_px=1920,
        height_px=1080,
        duration_seconds=120,
        rights_from="2026-09-01",
        rights_until="2027-06-01",
    )
    with pytest.raises(StateError):
        projection.add_cue(
            house,
            ACTOR,
            production_code="HAMLET",
            code="q1",
            output_code="cyc-out",
            asset_code="drafty",
            start_second=600,
            duration_seconds=60,
        )
    approved_asset(house)
    cue = projection.add_cue(
        house,
        ACTOR,
        production_code="HAMLET",
        code="q1",
        output_code="cyc-out",
        asset_code="storm",
        start_second=600,
        duration_seconds=60,
        fade_seconds=5,
        cue_reference="VQ 1",
    )
    assert cue["ends_second"] == 665
    with pytest.raises(ConflictError):  # same layer, overlapping (fade counts)
        projection.add_cue(
            house,
            ACTOR,
            production_code="HAMLET",
            code="q2",
            output_code="cyc-out",
            asset_code="storm",
            start_second=660,
            duration_seconds=30,
        )
    # Another layer may composite over the same moment.
    projection.add_cue(
        house,
        ACTOR,
        production_code="HAMLET",
        code="q2",
        output_code="cyc-out",
        asset_code="storm",
        start_second=620,
        duration_seconds=30,
        layer=2,
    )
    with pytest.raises(ValidationError):  # longer than the asset itself
        projection.add_cue(
            house,
            ACTOR,
            production_code="HAMLET",
            code="q3",
            output_code="cyc-out",
            asset_code="storm",
            start_second=900,
            duration_seconds=121,
        )
    # A square asset does not fit a 16:9 cyclorama.
    approved_asset(house, code="square", checksum="c" * 64, width_px=2000, height_px=2000)
    with pytest.raises(ConflictError):
        projection.add_cue(
            house,
            ACTOR,
            production_code="HAMLET",
            code="q4",
            output_code="cyc-out",
            asset_code="square",
            start_second=1200,
            duration_seconds=30,
        )
    projection.set_cue_status(house, ACTOR, "HAMLET", "q1", status="locked")
    with pytest.raises(StateError):  # locked cues do not cancel
        projection.set_cue_status(house, ACTOR, "HAMLET", "q1", status="cancelled")


def test_calibration_gates_and_faults(house: sqlite3.Connection) -> None:
    mapped_output(house)
    with pytest.raises(StateError):  # aligned is earned, not declared
        projection.set_output_status(house, ACTOR, "HAMLET", "cyc-out", status="aligned")
    with pytest.raises(StateError):  # planned cannot skip to live
        projection.set_output_status(house, ACTOR, "HAMLET", "cyc-out", status="live")
    with pytest.raises(StateError):  # alignment below the gate cannot pass
        projection.record_calibration(
            house,
            ACTOR,
            "HAMLET",
            "cyc-out",
            calibrated_by_code="VERA",
            calibrated_at="2026-10-01T17:00",
            result="pass",
            brightness_percent=92,
            focus_percent=95,
            alignment_percent=60,
        )
    calibrated(house)
    assert projection.get_output(house, "HAMLET", "cyc-out")["status"] == "aligned"
    fault = projection.report_fault(
        house,
        ACTOR,
        "HAMLET",
        "cyc-out",
        severity="low",
        description="hot pixel cluster stage left",
        reported_at="2026-10-01T18:00",
    )
    with pytest.raises(StateError):  # open fault keeps it off the air
        projection.set_output_status(house, ACTOR, "HAMLET", "cyc-out", status="live")
    projection.resolve_fault(
        house,
        ACTOR,
        int(fault["id"]),
        resolved_at="2026-10-01T18:30",
        resolution="pixel mapped out in the warp",
    )
    projection.set_output_status(house, ACTOR, "HAMLET", "cyc-out", status="live")
    # A failed calibration knocks a live output back to failed.
    projection.record_calibration(
        house,
        ACTOR,
        "HAMLET",
        "cyc-out",
        calibrated_by_code="VERA",
        calibrated_at="2026-10-02T17:00",
        result="fail",
        brightness_percent=40,
        focus_percent=50,
        alignment_percent=45,
        notes="lamp at end of life",
    )
    assert projection.get_output(house, "HAMLET", "cyc-out")["status"] == "failed"
    assert len(projection.list_calibrations(house, production_code="HAMLET")) == 2


def test_execution_log_and_rights(house: sqlite3.Connection) -> None:
    mapped_output(house)
    approved_asset(house, rights_until="2026-10-31")
    projection.add_cue(
        house,
        ACTOR,
        production_code="HAMLET",
        code="q1",
        output_code="cyc-out",
        asset_code="storm",
        start_second=600,
        duration_seconds=60,
    )
    performance = add_performance(house)  # 2022-10-01, inside rights
    with pytest.raises(StateError):  # output not calibrated yet
        projection.log_execution(
            house,
            ACTOR,
            "HAMLET",
            "q1",
            performance_id=performance,
            outcome="executed",
            executed_at="2026-10-01T19:40",
        )
    calibrated(house)
    entry = projection.log_execution(
        house,
        ACTOR,
        "HAMLET",
        "q1",
        performance_id=performance,
        outcome="executed",
        executed_at="2026-10-01T19:40",
    )
    assert entry["fault_id"] is None
    with pytest.raises(ConflictError):  # already logged for this performance
        projection.log_execution(
            house,
            ACTOR,
            "HAMLET",
            "q1",
            performance_id=performance,
            outcome="executed",
            executed_at="2026-10-01T19:41",
        )
    # Rights lapse before the November performance.
    november = add_performance(house, "2026-11-15T19:30")
    with pytest.raises(StateError):
        projection.log_execution(
            house,
            ACTOR,
            "HAMLET",
            "q1",
            performance_id=november,
            outcome="executed",
            executed_at="2026-11-15T19:40",
        )
    # A failed execution opens a fault and fails the output.
    later = add_performance(house, "2026-10-02T19:30")
    failed = projection.log_execution(
        house,
        ACTOR,
        "HAMLET",
        "q1",
        performance_id=later,
        outcome="failed",
        executed_at="2026-10-02T19:40",
        notes="server froze on the fade",
    )
    assert failed["fault_id"] is not None
    assert projection.get_output(house, "HAMLET", "cyc-out")["status"] == "failed"
    assert len(projection.list_faults(house, production_code="HAMLET", open_only=True)) == 1
    assert len(projection.list_executions(house, production_code="HAMLET")) == 2


def test_plan_and_readiness(house: sqlite3.Connection) -> None:
    mapped_output(house)
    approved_asset(house)
    projection.add_cue(
        house,
        ACTOR,
        production_code="HAMLET",
        code="q1",
        output_code="cyc-out",
        asset_code="storm",
        start_second=600,
        duration_seconds=60,
    )
    performance = add_performance(house)
    report = projection.readiness(house, "HAMLET", performance_id=performance)
    assert report["ready"] is False
    assert "CYC-OUT: never calibrated" in report["blockers"]
    calibrated(house)
    report = projection.readiness(house, "HAMLET", performance_id=performance)
    assert report["ready"] is True and report["blockers"] == []
    plan = projection.production_plan(house, "HAMLET")
    assert plan["approved_assets"] == 1
    assert plan["licence_cents"] == 75_000
    assert plan["weekly_hire_cents"] == 25_000
    assert plan["show_seconds_covered"] == 60
    # Revising the plotted asset strands the cue on superseded media.
    projection.revise_asset(
        house,
        ACTOR,
        "HAMLET",
        "storm",
        checksum=CHECKSUM_B,
        width_px=1920,
        height_px=1080,
        duration_seconds=120,
        rights_from="2026-09-01",
        rights_until="2027-06-01",
    )
    plan = projection.production_plan(house, "HAMLET")
    assert plan["superseded_assets_with_cues"] == ["STORM v1"]
    report = projection.readiness(house, "HAMLET", performance_id=performance)
    assert report["ready"] is False


def test_cli_round_trip(run: Callable[..., int], capsys: pytest.CaptureFixture[str]) -> None:
    assert run("venue", "add", "GRAND", "Grand Theatre") == 0
    assert run("stage", "add", "GRAND", "MAIN", "Main House") == 0
    assert run("section", "add", "GRAND", "MAIN", "STALLS", "Stalls") == 0
    assert run("seat", "add-row", "GRAND", "MAIN", "STALLS", "A", "10") == 0
    assert run("production", "add", "HAMLET", "Hamlet") == 0
    assert run("production", "status", "HAMLET", "approved") == 0
    assert run("person", "add", "VERA", "Vera Video", "vera@example.com") == 0
    assert run("person", "add", "SUE", "Sue Safety", "sue@example.com") == 0
    assert (
        run(
            "projection",
            "surface-add",
            "GRAND",
            "MAIN",
            "CYC",
            "Cyclorama",
            "cyclorama",
            "800",
            "450",
        )
        == 0
    )
    assert run("projection", "surface-list", "--venue", "GRAND") == 0
    assert (
        run(
            "projection",
            "server-add",
            "GRAND",
            "PB1",
            "Playback 1",
            "2",
            "--hire-cents",
            "25000",
        )
        == 0
    )
    assert run("projection", "server-list", "--venue", "GRAND") == 0
    assert (
        run(
            "projection",
            "asset-add",
            "HAMLET",
            "STORM",
            "Storm clouds",
            "video",
            CHECKSUM_A,
            "1920",
            "1080",
            "2026-09-01",
            "2027-06-01",
            "--duration",
            "120",
            "--licence-cents",
            "75000",
        )
        == 0
    )
    assert run("projection", "asset-approve", "HAMLET", "STORM", "SUE", "2026-09-15") == 0
    assert run("projection", "asset-list", "--production", "HAMLET") == 0
    assert run("projection", "asset-show", "HAMLET", "STORM") == 0
    assert (
        run(
            "projection",
            "output-add",
            "HAMLET",
            "CYC-OUT",
            "GRAND",
            "MAIN",
            "CYC",
            "PB1",
            "1",
            "12000",
        )
        == 0
    )
    assert run("projection", "output-list", "--production", "HAMLET") == 0
    assert (
        run(
            "projection",
            "cue-add",
            "HAMLET",
            "Q1",
            "CYC-OUT",
            "STORM",
            "600",
            "60",
            "--fade",
            "5",
            "--reference",
            "VQ 1",
        )
        == 0
    )
    assert run("projection", "cue-list", "--production", "HAMLET") == 0
    assert run("projection", "output-show", "HAMLET", "CYC-OUT") == 0
    assert run("ticketclass", "add", "HAMLET", "STANDARD", "Standard", "50.00") == 0
    assert run("performance", "add", "HAMLET", "GRAND", "MAIN", "2026-10-01T19:30") == 0
    assert run("projection", "readiness", "HAMLET", "1") == 1  # never calibrated
    assert "NOT READY" in capsys.readouterr().out
    assert (
        run(
            "projection",
            "calibration-record",
            "HAMLET",
            "CYC-OUT",
            "VERA",
            "2026-10-01T17:00",
            "pass",
            "92",
            "95",
            "90",
        )
        == 0
    )
    assert run("projection", "calibration-list", "--production", "HAMLET") == 0
    assert run("projection", "readiness", "HAMLET", "1") == 0
    assert run("projection", "output-status", "HAMLET", "CYC-OUT", "live") == 0
    assert run("projection", "cue-status", "HAMLET", "Q1", "locked") == 0
    assert (
        run(
            "projection",
            "execution-log",
            "HAMLET",
            "Q1",
            "1",
            "executed",
            "2026-10-01T19:40",
        )
        == 0
    )
    assert run("projection", "execution-list", "--production", "HAMLET") == 0
    assert (
        run(
            "projection",
            "fault-report",
            "HAMLET",
            "CYC-OUT",
            "low",
            "hot pixel",
            "2026-10-01T20:00",
        )
        == 0
    )
    assert run("projection", "fault-list", "--open") == 0
    assert run("projection", "fault-resolve", "1", "2026-10-01T20:30", "mapped out") == 0
    assert run("projection", "plan", "HAMLET") == 0
    assert "1 output(s)" in capsys.readouterr().out
    assert run("projection", "server-load", "--venue", "GRAND") == 0
    assert (
        run(
            "projection",
            "asset-revise",
            "HAMLET",
            "STORM",
            CHECKSUM_B,
            "1920",
            "1080",
            "2026-09-01",
            "2027-06-01",
            "--duration",
            "120",
        )
        == 0
    )
    assert run("projection", "output-status", "HAMLET", "CYC-OUT", "retired") == 0
    assert run("projection", "surface-status", "GRAND", "MAIN", "CYC", "maintenance") == 0
    assert run("projection", "server-status", "GRAND", "PB1", "maintenance") == 0


def test_migration_from_schema_46(tmp_path: Path) -> None:
    path = tmp_path / "old.db"
    raw = sqlite3.connect(path, isolation_level=None)
    for number, script in MIGRATIONS:
        if number > 46:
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
        assert current_version(conn) == SCHEMA_VERSION >= 47
        tables = {
            row["name"]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            ).fetchall()
        }
        assert {
            "projection_surfaces",
            "projection_servers",
            "projection_assets",
            "projection_outputs",
            "projection_cues",
            "projection_calibrations",
            "projection_faults",
            "projection_show_log",
        } <= tables
    finally:
        conn.close()
