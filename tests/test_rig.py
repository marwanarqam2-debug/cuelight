"""Lighting rig: DMX patch rules, position/circuit loads, focus checks."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from pathlib import Path

import pytest

from cuelight import rig
from cuelight.db import MIGRATIONS, SCHEMA_VERSION, connect, current_version
from cuelight.errors import ConflictError, NotFoundError, StateError, ValidationError
from tests.conftest import ACTOR
from tests.test_show import make_house


@pytest.fixture
def house(conn: sqlite3.Connection) -> sqlite3.Connection:
    make_house(conn)
    rig.add_position(
        conn,
        ACTOR,
        "GRAND",
        "MAIN",
        code="lx1",
        name="LX1 bar",
        kind="lx_bar",
        capacity=4,
        max_load_grams=40_000,
    )
    rig.add_position(conn, ACTOR, "GRAND", "MAIN", code="foh", name="FOH bridge", kind="foh_bar")
    rig.add_circuit(conn, ACTOR, "GRAND", "MAIN", code="dim-1", amp_rating=10)
    rig.add_fixture(
        conn,
        ACTOR,
        code="prof-1",
        fixture_type="profile",
        wattage=750,
        weight_grams=9_000,
        dmx_footprint=1,
    )
    rig.add_fixture(
        conn,
        ACTOR,
        code="wash-1",
        fixture_type="led_wash",
        wattage=300,
        weight_grams=7_000,
        dmx_footprint=12,
    )
    rig.add_fixture(
        conn,
        ACTOR,
        code="wash-2",
        fixture_type="led_wash",
        wattage=300,
        weight_grams=7_000,
        dmx_footprint=12,
    )
    return conn


def hang(conn: sqlite3.Connection, fixture: str, channel: int, **kw: object) -> dict:
    return rig.rig_fixture(
        conn,
        ACTOR,
        "HAMLET",
        "GRAND",
        "MAIN",
        fixture=fixture,
        position="LX1",
        channel=channel,
        **kw,  # type: ignore[arg-type]
    )


def test_stock_and_positions(house: sqlite3.Connection) -> None:
    with pytest.raises(ConflictError):
        rig.add_fixture(house, ACTOR, code="prof-1", fixture_type="par", wattage=500)
    with pytest.raises(ConflictError):
        rig.add_position(house, ACTOR, "GRAND", "MAIN", code="lx1", name="dup")
    with pytest.raises(ValidationError):
        rig.add_fixture(house, ACTOR, code="x-1", fixture_type="laser", wattage=100)
    assert len(rig.list_positions(house, "GRAND", "MAIN")) == 2
    assert len(rig.list_fixtures(house, status="available")) == 3
    rig.set_fixture_status(house, ACTOR, "WASH-2", "faulty", note="fan noise")
    assert [f["code"] for f in rig.list_fixtures(house, status="faulty")] == ["WASH-2"]
    with pytest.raises(StateError) as exc:
        hang(house, "WASH-2", 3)
    assert exc.value.code == "fixture_unavailable"


def test_dmx_patch_rules(house: sqlite3.Connection) -> None:
    item = hang(house, "WASH-1", 1, dmx_address=100, circuit="DIM-1", colour="L201")
    assert item["dmx_end"] == 111
    with pytest.raises(ConflictError) as exc:
        hang(house, "WASH-2", 2, dmx_address=105)
    assert exc.value.code == "dmx_overlap"
    # Same addresses in another universe are fine.
    other = hang(house, "WASH-2", 2, universe=2, dmx_address=105)
    assert other["universe"] == 2
    with pytest.raises(ConflictError) as exc:
        hang(house, "PROF-1", 1, dmx_address=200)
    assert exc.value.code == "channel_in_use"
    with pytest.raises(ConflictError) as exc:
        hang(house, "WASH-1", 9, dmx_address=300)
    assert exc.value.code == "fixture_already_rigged"
    rig.add_fixture(
        house,
        ACTOR,
        code="mov-1",
        fixture_type="moving_head",
        wattage=800,
        weight_grams=20_000,
        dmx_footprint=32,
    )
    with pytest.raises(ValidationError) as exc:
        hang(house, "MOV-1", 5, dmx_address=490)
    assert exc.value.code == "dmx_overrun"
    sheet = rig.patch_sheet(house, "HAMLET")
    assert [i["channel"] for i in sheet] == [1, 2]


def test_position_capacity_and_load(house: sqlite3.Connection) -> None:
    rig.add_position(
        house,
        ACTOR,
        "GRAND",
        "MAIN",
        code="boom-l",
        name="Boom L",
        kind="boom",
        capacity=1,
        max_load_grams=10_000,
    )
    rig.rig_fixture(
        house,
        ACTOR,
        "HAMLET",
        "GRAND",
        "MAIN",
        fixture="PROF-1",
        position="BOOM-L",
        channel=1,
        dmx_address=1,
    )
    with pytest.raises(ConflictError) as exc:
        rig.rig_fixture(
            house,
            ACTOR,
            "HAMLET",
            "GRAND",
            "MAIN",
            fixture="WASH-1",
            position="BOOM-L",
            channel=2,
            dmx_address=10,
        )
    assert exc.value.code == "position_full"
    rig.add_position(
        house,
        ACTOR,
        "GRAND",
        "MAIN",
        code="ladder",
        name="Ladder",
        kind="ladder",
        max_load_grams=10_000,
    )
    rig.rig_fixture(
        house,
        ACTOR,
        "HAMLET",
        "GRAND",
        "MAIN",
        fixture="WASH-1",
        position="LADDER",
        channel=2,
        dmx_address=10,
    )
    with pytest.raises(ConflictError) as exc:
        rig.rig_fixture(
            house,
            ACTOR,
            "HAMLET",
            "GRAND",
            "MAIN",
            fixture="WASH-2",
            position="LADDER",
            channel=3,
            dmx_address=30,
        )
    assert exc.value.code == "position_overloaded"


def test_circuit_derating(house: sqlite3.Connection) -> None:
    # 10A x 230V = 2300W, derated to 80% = 1840W usable.
    hang(house, "PROF-1", 1, dmx_address=1, circuit="DIM-1")
    hang(house, "WASH-1", 2, dmx_address=10, circuit="DIM-1")
    rig.add_fixture(
        house,
        ACTOR,
        code="prof-2",
        fixture_type="profile",
        wattage=1000,
        weight_grams=9_000,
    )
    with pytest.raises(ConflictError) as exc:
        hang(house, "PROF-2", 3, dmx_address=30, circuit="DIM-1")
    assert exc.value.code == "circuit_overloaded"
    report = rig.rig_report(house, "HAMLET")
    assert report["circuits"] == [
        {
            "circuit_code": "DIM-1",
            "amp_rating": 10,
            "voltage": 230,
            "load_watts": 1050,
            "usable_watts": 1840,
            "headroom_watts": 790,
            "load_bp": 1050 * 10_000 // 1840,
        }
    ]


def test_focus_checks_and_report(house: sqlite3.Connection) -> None:
    hang(house, "PROF-1", 1, dmx_address=1, circuit="DIM-1")
    hang(house, "WASH-1", 2)  # unpatched
    report = rig.rig_report(house, "HAMLET")
    assert report["unpatched"] == [2]
    assert report["unfocused"] == [1, 2]
    rig.record_focus_check(house, ACTOR, "HAMLET", 1, checked_on="2026-09-15")
    rig.record_focus_check(
        house,
        ACTOR,
        "HAMLET",
        2,
        checked_on="2026-09-15",
        result="faulty",
        note="no output",
    )
    report = rig.rig_report(house, "HAMLET")
    assert report["unfocused"] == [2]
    assert report["faulty_rigged"] == [2]
    assert report["total_watts"] == 1050
    assert report["dmx_used"] == {"1": 1}
    assert report["positions"][0]["hung"] == 2
    rig.unrig(house, ACTOR, "HAMLET", 2)
    assert [i["channel"] for i in rig.list_rig(house, "HAMLET")] == [1]
    with pytest.raises(NotFoundError):
        rig.unrig(house, ACTOR, "HAMLET", 2)


def test_migration_from_schema_35(tmp_path: Path) -> None:
    path = tmp_path / "old.db"
    raw = sqlite3.connect(path, isolation_level=None)
    for number, script in MIGRATIONS:
        if number > 35:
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
        assert current_version(conn) == SCHEMA_VERSION >= 36
        tables = {
            row["name"]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            ).fetchall()
        }
        assert {
            "rig_positions",
            "fixtures",
            "dimmer_circuits",
            "rig_items",
            "rig_focus_checks",
        } <= tables
    finally:
        conn.close()


def test_cli_round_trip(run: Callable[..., int], capsys: pytest.CaptureFixture[str]) -> None:
    assert run("venue", "add", "GRAND", "Grand Theatre") == 0
    assert run("stage", "add", "GRAND", "MAIN", "Main House") == 0
    assert run("production", "add", "HAMLET", "Hamlet") == 0
    assert (
        run(
            "rig",
            "position",
            "GRAND",
            "MAIN",
            "LX1",
            "LX1 bar",
            "--capacity",
            "4",
            "--max-load-grams",
            "40000",
        )
        == 0
    )
    assert run("rig", "positions", "GRAND", "MAIN") == 0
    assert run("rig", "circuit", "GRAND", "MAIN", "DIM-1", "10") == 0
    assert (
        run(
            "rig",
            "fixture",
            "PROF-1",
            "profile",
            "750",
            "--weight-grams",
            "9000",
        )
        == 0
    )
    assert run("rig", "fixtures") == 0
    assert (
        run(
            "rig",
            "hang",
            "HAMLET",
            "GRAND",
            "MAIN",
            "PROF-1",
            "LX1",
            "1",
            "--dmx",
            "1",
            "--circuit",
            "DIM-1",
            "--colour",
            "L201",
            "--purpose",
            "Act 1 key",
        )
        == 0
    )
    assert run("rig", "channels", "HAMLET") == 0
    assert run("rig", "patch", "HAMLET") == 0
    # Not focused yet: report is a negative answer.
    assert run("rig", "report", "HAMLET") == 1
    assert run("rig", "focus", "HAMLET", "1", "--checked-on", "2026-09-15") == 0
    assert run("rig", "report", "HAMLET") == 0
    assert run("rig", "fixture-status", "PROF-1", "faulty", "--note", "lamp") == 0
    assert run("rig", "unrig", "HAMLET", "1") == 0
    capsys.readouterr()
