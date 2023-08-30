"""Sound and RF: coordination, soundcheck gates, handoff chains."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from pathlib import Path

import pytest

from cuelight import people, productions, sound
from cuelight.db import MIGRATIONS, SCHEMA_VERSION, connect, current_version
from cuelight.errors import ConflictError, NotFoundError, StateError, ValidationError
from tests.conftest import ACTOR
from tests.test_show import add_performance, make_house


@pytest.fixture
def house(conn: sqlite3.Connection) -> sqlite3.Connection:
    make_house(conn)
    for code in ("alice", "bob", "cara", "dan"):
        people.add_person(
            conn,
            ACTOR,
            code=code,
            name=code.title(),
            email=f"{code}@example.com",
            disciplines=("actor",),
        )
    productions.add_role(conn, ACTOR, "HAMLET", code="hamlet", name="Hamlet")
    productions.add_role(conn, ACTOR, "HAMLET", code="ophelia", name="Ophelia")
    for index in range(1, 7):
        sound.add_pack(
            conn,
            ACTOR,
            venue_code="GRAND",
            code=f"rf{index}",
            serial=f"SN-{index:03d}",
            band="uhf",
            freq_min_khz=470_000,
            freq_max_khz=534_000,
            hire_cents_per_week=4_500,
        )
    return conn


def wireless(
    conn: sqlite3.Connection,
    code: str = "ham",
    number: int = 1,
    pack: str = "RF1",
    frequency: int = 486_200,
    person: str | None = "ALICE",
    role: str | None = "HAMLET",
) -> dict:
    return sound.add_channel(
        conn,
        ACTOR,
        production_code="HAMLET",
        code=code,
        channel_number=number,
        label=f"{code} headset",
        kind="wireless_mic",
        person_code=person,
        role_code=role,
        venue_code="GRAND",
        pack_code=pack,
        frequency_khz=frequency,
    )


def patched(conn: sqlite3.Connection, code: str = "ham") -> dict:
    return sound.set_channel_status(conn, ACTOR, "HAMLET", code, status="patched")


def test_pack_rules(house: sqlite3.Connection) -> None:
    with pytest.raises(ConflictError):  # serial is unique house-wide
        sound.add_pack(
            house,
            ACTOR,
            venue_code="GRAND",
            code="rf9",
            serial="SN-001",
            band="uhf",
            freq_min_khz=470_000,
            freq_max_khz=534_000,
        )
    with pytest.raises(ValidationError):  # empty tuning range
        sound.add_pack(
            house,
            ACTOR,
            venue_code="GRAND",
            code="rf9",
            serial="SN-009",
            band="uhf",
            freq_min_khz=534_000,
            freq_max_khz=470_000,
        )
    wireless(house)
    pack = sound.get_pack(house, "GRAND", "RF1")
    assert pack["assigned_channel"] == "HAM"
    assert pack["assigned_production"] == "HAMLET"
    with pytest.raises(StateError):  # assigned packs cannot leave the plot
        sound.set_pack_status(house, ACTOR, "GRAND", "RF1", status="maintenance")
    sound.set_pack_status(house, ACTOR, "GRAND", "RF6", status="maintenance")
    assert [p["code"] for p in sound.list_packs(house, status="maintenance")] == ["RF6"]
    with pytest.raises(NotFoundError):
        sound.get_pack(house, "GRAND", "ghost")


def test_channel_plot_rules(house: sqlite3.Connection) -> None:
    channel = wireless(house)
    assert channel["status"] == "planned"
    assert channel["frequency_khz"] == 486_200
    with pytest.raises(ConflictError):  # desk number already plotted
        sound.add_channel(
            house,
            ACTOR,
            production_code="HAMLET",
            code="pb",
            channel_number=1,
            label="Playback",
            kind="playback",
        )
    with pytest.raises(ConflictError):  # Alice already wears a pack
        wireless(house, code="oph", number=2, pack="RF2", frequency=487_000, role="OPHELIA")
    with pytest.raises(ConflictError):  # Hamlet is already miked
        wireless(house, code="ham2", number=2, pack="RF2", frequency=487_000, person="CARA")
    with pytest.raises(ConflictError):  # RF1 already serves a channel
        wireless(house, code="oph", number=2, pack="RF1", frequency=487_000, person="CARA")
    with pytest.raises(ValidationError):  # wireless needs pack + frequency
        sound.add_channel(
            house,
            ACTOR,
            production_code="HAMLET",
            code="oph",
            channel_number=2,
            label="Ophelia headset",
            kind="wireless_mic",
            person_code="CARA",
        )
    with pytest.raises(ValidationError):  # wired kinds take no pack
        sound.add_channel(
            house,
            ACTOR,
            production_code="HAMLET",
            code="pb",
            channel_number=17,
            label="Playback",
            kind="playback",
            venue_code="GRAND",
            pack_code="RF2",
            frequency_khz=487_000,
        )
    with pytest.raises(ValidationError):  # outside the pack's tuning range
        wireless(house, code="oph", number=2, pack="RF2", frequency=600_000, person="CARA")
    playback = sound.add_channel(
        house,
        ACTOR,
        production_code="HAMLET",
        code="pb",
        channel_number=17,
        label="Playback L/R",
        kind="playback",
    )
    assert playback["pack_code"] is None


def test_frequency_coordination(house: sqlite3.Connection) -> None:
    wireless(house)  # 486200
    with pytest.raises(ConflictError):  # only 300 kHz away
        wireless(
            house, code="oph", number=2, pack="RF2", frequency=486_500, person="CARA", role=None
        )
    wireless(house, code="oph", number=2, pack="RF2", frequency=487_000, person="CARA", role=None)
    # 487800 is 800 kHz clear of both, but 2*487000 - 486200 lands on it.
    with pytest.raises(ConflictError) as caught:
        wireless(
            house, code="dan", number=3, pack="RF3", frequency=487_800, person="DAN", role=None
        )
    assert caught.value.code == "intermod_clash"
    third = wireless(
        house, code="dan", number=3, pack="RF3", frequency=488_600, person="DAN", role=None
    )
    assert third["frequency_khz"] == 488_600
    plan = sound.rf_plan(house, "HAMLET")
    assert plan["carrier_count"] == 3
    assert plan["tightest_gap_khz"] == 800
    assert plan["span_khz"] == 2_400
    assert plan["weekly_hire_cents"] == 13_500
    # Retiring a channel frees its carrier for reuse.
    sound.set_channel_status(house, ACTOR, "HAMLET", "oph", status="retired")
    reused = wireless(
        house, code="bob", number=4, pack="RF4", frequency=487_000, person="BOB", role=None
    )
    assert reused["frequency_khz"] == 487_000


def test_retune_and_swap_pack(house: sqlite3.Connection) -> None:
    wireless(house)
    wireless(house, code="oph", number=2, pack="RF2", frequency=487_000, person="CARA", role=None)
    with pytest.raises(ConflictError):  # retune into the other carrier
        sound.retune_channel(house, ACTOR, "HAMLET", "ham", frequency_khz=486_900)
    moved = sound.retune_channel(house, ACTOR, "HAMLET", "ham", frequency_khz=485_000)
    assert moved["frequency_khz"] == 485_000
    swapped = sound.swap_pack(house, ACTOR, "HAMLET", "ham", venue_code="GRAND", pack_code="RF5")
    assert swapped["pack_code"] == "RF5"
    assert sound.get_pack(house, "GRAND", "RF1")["assigned_channel"] is None
    with pytest.raises(ConflictError):  # RF2 is busy on Ophelia
        sound.swap_pack(house, ACTOR, "HAMLET", "ham", venue_code="GRAND", pack_code="RF2")


def test_soundcheck_gates(house: sqlite3.Connection) -> None:
    wireless(house)
    performance = add_performance(house)
    with pytest.raises(StateError):  # not patched yet
        sound.record_check(
            house,
            ACTOR,
            "HAMLET",
            "ham",
            performance_id=performance,
            checked_by_code="BOB",
            checked_at="2026-10-01T18:30",
            result="pass",
            battery_percent=92,
            rf_dbm=-62,
        )
    patched(house)
    with pytest.raises(StateError):  # soundchecked is earned, not declared
        sound.set_channel_status(house, ACTOR, "HAMLET", "ham", status="soundchecked")
    with pytest.raises(StateError):  # patched cannot skip to live
        sound.set_channel_status(house, ACTOR, "HAMLET", "ham", status="live")
    with pytest.raises(ValidationError):  # a wireless pass needs readings
        sound.record_check(
            house,
            ACTOR,
            "HAMLET",
            "ham",
            performance_id=performance,
            checked_by_code="BOB",
            checked_at="2026-10-01T18:30",
            result="pass",
        )
    with pytest.raises(StateError):  # battery below the gate
        sound.record_check(
            house,
            ACTOR,
            "HAMLET",
            "ham",
            performance_id=performance,
            checked_by_code="BOB",
            checked_at="2026-10-01T18:30",
            result="pass",
            battery_percent=30,
            rf_dbm=-62,
        )
    with pytest.raises(StateError):  # RF below the gate
        sound.record_check(
            house,
            ACTOR,
            "HAMLET",
            "ham",
            performance_id=performance,
            checked_by_code="BOB",
            checked_at="2026-10-01T18:30",
            result="pass",
            battery_percent=92,
            rf_dbm=-110,
        )
    check = sound.record_check(
        house,
        ACTOR,
        "HAMLET",
        "ham",
        performance_id=performance,
        checked_by_code="BOB",
        checked_at="2026-10-01T18:30",
        result="pass",
        battery_percent=92,
        rf_dbm=-62,
    )
    assert check["result"] == "pass"
    assert sound.get_channel(house, "HAMLET", "ham")["status"] == "soundchecked"
    sound.set_channel_status(house, ACTOR, "HAMLET", "ham", status="live")
    # A failed check at the next performance knocks it back to failed.
    later = add_performance(house, "2026-10-02T19:30")
    sound.record_check(
        house,
        ACTOR,
        "HAMLET",
        "ham",
        performance_id=later,
        checked_by_code="BOB",
        checked_at="2026-10-02T18:30",
        result="fail",
        battery_percent=10,
        rf_dbm=-120,
        notes="pack dead",
    )
    assert sound.get_channel(house, "HAMLET", "ham")["status"] == "failed"
    assert len(sound.list_checks(house, production_code="HAMLET", result="fail")) == 1


def test_handoff_chain(house: sqlite3.Connection) -> None:
    wireless(house)  # Alice wears RF1
    with pytest.raises(ConflictError):  # Cara does not hold the pack yet
        sound.add_handoff(
            house,
            ACTOR,
            "HAMLET",
            "ham",
            from_person_code="CARA",
            to_person_code="DAN",
            show_minute=40,
        )
    first = sound.add_handoff(
        house,
        ACTOR,
        "HAMLET",
        "ham",
        from_person_code="ALICE",
        to_person_code="CARA",
        show_minute=40,
        cue_reference="Q 31",
        quick_change_seconds=90,
    )
    second = sound.add_handoff(
        house,
        ACTOR,
        "HAMLET",
        "ham",
        from_person_code="CARA",
        to_person_code="DAN",
        show_minute=74,
    )
    with pytest.raises(StateError):  # complete in chain order
        sound.set_handoff_status(house, ACTOR, int(second["id"]), status="done")
    with pytest.raises(StateError):  # cancelling mid-chain breaks it
        sound.set_handoff_status(house, ACTOR, int(first["id"]), status="cancelled")
    with pytest.raises(StateError):  # planned handoffs block retirement
        sound.set_channel_status(house, ACTOR, "HAMLET", "ham", status="retired")
    sound.set_handoff_status(house, ACTOR, int(first["id"]), status="done")
    assert sound.get_channel(house, "HAMLET", "ham")["person_code"] == "CARA"
    sound.set_handoff_status(house, ACTOR, int(second["id"]), status="cancelled")
    assert [h["status"] for h in sound.list_handoffs(house, production_code="HAMLET")] == [
        "done",
        "cancelled",
    ]


def test_faults_block_live(house: sqlite3.Connection) -> None:
    wireless(house)
    patched(house)
    performance = add_performance(house)
    sound.record_check(
        house,
        ACTOR,
        "HAMLET",
        "ham",
        performance_id=performance,
        checked_by_code="BOB",
        checked_at="2026-10-01T18:30",
        result="pass",
        battery_percent=92,
        rf_dbm=-62,
    )
    fault = sound.report_fault(
        house,
        ACTOR,
        "HAMLET",
        "ham",
        severity="low",
        description="intermittent crackle at the proscenium",
        reported_at="2026-10-01T18:45",
        performance_id=performance,
    )
    assert sound.get_channel(house, "HAMLET", "ham")["status"] == "soundchecked"
    with pytest.raises(StateError):  # open fault keeps it off the air
        sound.set_channel_status(house, ACTOR, "HAMLET", "ham", status="live")
    with pytest.raises(StateError):  # and blocks a passing re-check
        sound.record_check(
            house,
            ACTOR,
            "HAMLET",
            "ham",
            performance_id=performance,
            checked_by_code="BOB",
            checked_at="2026-10-01T18:50",
            result="pass",
            battery_percent=90,
            rf_dbm=-60,
        )
    sound.resolve_fault(
        house,
        ACTOR,
        int(fault["id"]),
        resolved_at="2026-10-01T19:00",
        resolution="antenna repositioned, walk test clean",
    )
    sound.set_channel_status(house, ACTOR, "HAMLET", "ham", status="live")
    # A critical fault fails a live channel outright.
    sound.report_fault(
        house,
        ACTOR,
        "HAMLET",
        "ham",
        severity="critical",
        description="pack dropped out mid-soliloquy",
        reported_at="2026-10-01T20:10",
        performance_id=performance,
    )
    assert sound.get_channel(house, "HAMLET", "ham")["status"] == "failed"
    assert len(sound.list_faults(house, production_code="HAMLET", open_only=True)) == 1


def test_readiness_and_plot(house: sqlite3.Connection) -> None:
    wireless(house)
    sound.add_channel(
        house,
        ACTOR,
        production_code="HAMLET",
        code="pb",
        channel_number=17,
        label="Playback L/R",
        kind="playback",
    )
    sound.add_channel(
        house,
        ACTOR,
        production_code="HAMLET",
        code="spare",
        channel_number=32,
        label="Spare handheld",
        kind="spare",
    )
    performance = add_performance(house)
    report = sound.readiness(house, "HAMLET", performance_id=performance)
    assert report["ready"] is False
    assert "HAM: not patched" in report["blockers"]
    assert "PB: no soundcheck for this performance" in report["blockers"]
    assert all(entry["channel_code"] != "SPARE" for entry in report["channels"])
    patched(house)
    patched(house, "pb")
    sound.record_check(
        house,
        ACTOR,
        "HAMLET",
        "ham",
        performance_id=performance,
        checked_by_code="BOB",
        checked_at="2026-10-01T18:30",
        result="pass",
        battery_percent=92,
        rf_dbm=-62,
    )
    sound.record_check(
        house,
        ACTOR,
        "HAMLET",
        "pb",
        performance_id=performance,
        checked_by_code="BOB",
        checked_at="2026-10-01T18:35",
        result="pass",
    )
    report = sound.readiness(house, "HAMLET", performance_id=performance)
    assert report["ready"] is True and report["blockers"] == []
    plot = sound.channel_plot(house, "HAMLET")
    assert plot["by_kind"] == {"wireless_mic": 1, "playback": 1, "spare": 1}
    assert plot["by_status"]["soundchecked"] == 2


def test_cli_round_trip(run: Callable[..., int], capsys: pytest.CaptureFixture[str]) -> None:
    assert run("venue", "add", "GRAND", "Grand Theatre") == 0
    assert run("stage", "add", "GRAND", "MAIN", "Main House") == 0
    assert run("section", "add", "GRAND", "MAIN", "STALLS", "Stalls") == 0
    assert run("seat", "add-row", "GRAND", "MAIN", "STALLS", "A", "10") == 0
    assert run("production", "add", "HAMLET", "Hamlet") == 0
    assert run("production", "status", "HAMLET", "approved") == 0
    assert run("person", "add", "ALICE", "Alice", "alice@example.com") == 0
    assert run("person", "add", "BOB", "Bob", "bob@example.com") == 0
    assert run("person", "add", "CARA", "Cara", "cara@example.com") == 0
    assert (
        run(
            "sound",
            "pack-add",
            "GRAND",
            "RF1",
            "SN-001",
            "uhf",
            "470000",
            "534000",
            "--hire-cents",
            "4500",
        )
        == 0
    )
    assert run("sound", "pack-list", "--venue", "GRAND") == 0
    assert (
        run(
            "sound",
            "channel-add",
            "HAMLET",
            "HAM",
            "1",
            "Hamlet headset",
            "wireless_mic",
            "--person",
            "ALICE",
            "--venue",
            "GRAND",
            "--pack",
            "RF1",
            "--frequency",
            "486200",
        )
        == 0
    )
    assert run("sound", "channel-list", "--production", "HAMLET") == 0
    assert run("sound", "channel-show", "HAMLET", "HAM") == 0
    assert run("ticketclass", "add", "HAMLET", "STANDARD", "Standard", "50.00") == 0
    assert run("performance", "add", "HAMLET", "GRAND", "MAIN", "2026-10-01T19:30") == 0
    assert run("sound", "readiness", "HAMLET", "1") == 1  # not patched, no check
    assert "NOT READY" in capsys.readouterr().out
    assert run("sound", "channel-status", "HAMLET", "HAM", "patched") == 0
    assert (
        run(
            "sound",
            "check-record",
            "HAMLET",
            "HAM",
            "1",
            "BOB",
            "2026-10-01T18:30",
            "pass",
            "--battery",
            "92",
            "--rf-dbm",
            "-62",
        )
        == 0
    )
    assert run("sound", "check-list", "--production", "HAMLET") == 0
    assert run("sound", "readiness", "HAMLET", "1") == 0
    assert (
        run(
            "sound",
            "handoff-add",
            "HAMLET",
            "HAM",
            "ALICE",
            "CARA",
            "40",
            "--cue",
            "Q 31",
            "--quick-change",
            "90",
        )
        == 0
    )
    assert run("sound", "handoff-list", "--production", "HAMLET") == 0
    assert run("sound", "handoff-status", "1", "done") == 0
    assert (
        run(
            "sound",
            "fault-report",
            "HAMLET",
            "HAM",
            "low",
            "crackle",
            "2026-10-01T18:45",
            "--performance",
            "1",
        )
        == 0
    )
    assert run("sound", "fault-list", "--open") == 0
    assert (
        run(
            "sound",
            "fault-resolve",
            "1",
            "2026-10-01T19:00",
            "antenna moved",
        )
        == 0
    )
    assert run("sound", "channel-retune", "HAMLET", "HAM", "485000") == 0
    assert run("sound", "rf-plan", "HAMLET") == 0
    assert "1 carrier(s)" in capsys.readouterr().out
    assert run("sound", "plot", "HAMLET") == 0
    assert run("sound", "pack-add", "GRAND", "RF2", "SN-002", "uhf", "470000", "534000") == 0
    assert run("sound", "channel-swap-pack", "HAMLET", "HAM", "GRAND", "RF2") == 0
    assert run("sound", "pack-status", "GRAND", "RF1", "maintenance") == 0


def test_migration_from_schema_45(tmp_path: Path) -> None:
    path = tmp_path / "old.db"
    raw = sqlite3.connect(path, isolation_level=None)
    for number, script in MIGRATIONS:
        if number > 45:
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
        assert current_version(conn) == SCHEMA_VERSION >= 46
        tables = {
            row["name"]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            ).fetchall()
        }
        assert {
            "sound_packs",
            "sound_channels",
            "sound_checks",
            "sound_handoffs",
            "sound_faults",
        } <= tables
    finally:
        conn.close()
