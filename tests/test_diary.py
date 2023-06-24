"""Stage diary: options, confirmation clashes, blackouts, expiry."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from pathlib import Path

import pytest

from cuelight import boxoffice, diary, productions, rehearsals
from cuelight.db import MIGRATIONS, SCHEMA_VERSION, connect, current_version
from cuelight.errors import ConflictError, NotFoundError, StateError, ValidationError
from tests.conftest import ACTOR
from tests.test_show import make_house


@pytest.fixture
def house(conn: sqlite3.Connection) -> sqlite3.Connection:
    make_house(conn)
    productions.add_production(conn, ACTOR, code="cabaret", title="Cabaret", runtime_minutes=90)
    productions.set_production_status(conn, ACTOR, "CABARET", "approved")
    return conn


def hold(conn: sqlite3.Connection, **kwargs: object) -> dict:
    defaults: dict[str, object] = {
        "venue_code": "GRAND",
        "stage_code": "MAIN",
        "kind": "tech",
        "starts_at": "2026-09-14T09:00",
        "ends_at": "2026-09-18T18:00",
        "production_code": "HAMLET",
    }
    defaults.update(kwargs)
    return diary.add_hold(conn, ACTOR, **defaults)  # type: ignore[arg-type]


def test_hold_registration_rules(house: sqlite3.Connection) -> None:
    entry = hold(house)
    assert entry["status"] == "pencilled"
    assert entry["production_code"] == "HAMLET"
    assert entry["hours"] == 105.0
    with pytest.raises(ValidationError):
        hold(house, production_code=None)  # tech needs a production
    with pytest.raises(ValidationError):
        hold(house, kind="dark")  # dark belongs to the house
    with pytest.raises(ValidationError):
        hold(house, ends_at="2026-09-14T09:00")
    with pytest.raises(ValidationError):
        hold(house, status="confirmed", expires_at="2026-09-01T09:00")
    with pytest.raises(NotFoundError):
        diary.get_hold(house, 999)
    dark = hold(
        house,
        kind="dark",
        production_code=None,
        starts_at="2026-12-25T00:00",
        ends_at="2026-12-26T00:00",
        status="confirmed",
    )
    assert dark["production_code"] is None


def test_options_may_overlap_but_confirmation_may_not(house: sqlite3.Connection) -> None:
    first = hold(house, status="held", option_rank=1)
    rival = hold(house, production_code="CABARET", kind="fit_up", option_rank=2)
    assert diary.hold_clashes(house, diary.get_hold(house, int(rival["id"]))) == []
    contended = diary.contention(house, venue_code="GRAND")
    assert {row["hold_id"] for row in contended} == {first["id"], rival["id"]}
    diary.set_hold_status(house, ACTOR, int(first["id"]), status="confirmed")
    with pytest.raises(ConflictError):
        diary.set_hold_status(house, ACTOR, int(rival["id"]), status="confirmed")
    clashes = diary.hold_clashes(house, diary.get_hold(house, int(rival["id"])))
    assert clashes[0]["type"] == "hold"
    assert clashes[0]["production_code"] == "HAMLET"
    # Releasing names the rival as first refusal, then it can confirm.
    released = diary.set_hold_status(house, ACTOR, int(first["id"]), status="released")
    assert [entry["id"] for entry in released["first_refusal"]] == [rival["id"]]
    diary.set_hold_status(house, ACTOR, int(rival["id"]), status="confirmed")
    with pytest.raises(StateError):
        diary.set_hold_status(house, ACTOR, int(rival["id"]), status="held")


def test_same_production_holds_coexist(house: sqlite3.Connection) -> None:
    hold(house, status="confirmed")
    dress = hold(
        house,
        kind="dress",
        starts_at="2026-09-17T10:00",
        ends_at="2026-09-17T14:00",
        status="confirmed",
    )
    assert dress["status"] == "confirmed"
    assert len(diary.list_holds(house, production_code="HAMLET", status="confirmed")) == 2


def test_confirmed_hold_blocks_other_productions(house: sqlite3.Connection) -> None:
    hold(house, status="confirmed")
    with pytest.raises(ConflictError):
        boxoffice.add_performance(
            house,
            ACTOR,
            production_code="CABARET",
            venue_code="GRAND",
            stage_code="MAIN",
            starts_at="2026-09-15T19:30",
        )
    with pytest.raises(ConflictError):
        rehearsals.add_rehearsal(
            house,
            ACTOR,
            production_code="CABARET",
            starts_at="2026-09-15T10:00",
            ends_at="2026-09-15T13:00",
            venue_code="GRAND",
            stage_code="MAIN",
        )
    # The holding production itself is welcome on its own stage time.
    performance = boxoffice.add_performance(
        house,
        ACTOR,
        production_code="HAMLET",
        venue_code="GRAND",
        stage_code="MAIN",
        starts_at="2026-09-15T19:30",
    )
    assert performance["production_code"] == "HAMLET"
    rehearsal = rehearsals.add_rehearsal(
        house,
        ACTOR,
        production_code="HAMLET",
        starts_at="2026-09-15T10:00",
        ends_at="2026-09-15T13:00",
        venue_code="GRAND",
        stage_code="MAIN",
        kind="tech",
    )
    assert rehearsal["production_code"] == "HAMLET"


def test_blackout_blocks_everyone(house: sqlite3.Connection) -> None:
    hold(
        house,
        kind="maintenance",
        production_code=None,
        starts_at="2026-09-20T00:00",
        ends_at="2026-09-27T00:00",
        status="confirmed",
        title="Fly tower service",
    )
    with pytest.raises(ConflictError):
        boxoffice.add_performance(
            house,
            ACTOR,
            production_code="HAMLET",
            venue_code="GRAND",
            stage_code="MAIN",
            starts_at="2026-09-21T19:30",
        )
    with pytest.raises(ConflictError):
        hold(
            house,
            kind="performance_block",
            starts_at="2026-09-21T00:00",
            ends_at="2026-09-22T00:00",
            status="confirmed",
        )


def test_confirmation_clashes_with_performance_and_rehearsal(
    house: sqlite3.Connection,
) -> None:
    boxoffice.add_performance(
        house,
        ACTOR,
        production_code="HAMLET",
        venue_code="GRAND",
        stage_code="MAIN",
        starts_at="2026-10-01T19:30",
    )
    rehearsals.add_rehearsal(
        house,
        ACTOR,
        production_code="HAMLET",
        starts_at="2026-10-02T10:00",
        ends_at="2026-10-02T13:00",
        venue_code="GRAND",
        stage_code="MAIN",
    )
    rival = hold(
        house,
        production_code="CABARET",
        kind="performance_block",
        starts_at="2026-10-01T00:00",
        ends_at="2026-10-03T00:00",
    )
    clashes = diary.hold_clashes(house, diary.get_hold(house, int(rival["id"])))
    assert {clash["type"] for clash in clashes} == {"performance", "rehearsal"}
    with pytest.raises(ConflictError):
        diary.set_hold_status(house, ACTOR, int(rival["id"]), status="confirmed")
    # Hamlet's own block over its own show is the point of the hold.
    own = hold(
        house,
        kind="performance_block",
        starts_at="2026-10-01T00:00",
        ends_at="2026-10-03T00:00",
        status="confirmed",
    )
    assert own["status"] == "confirmed"


def test_option_expiry_sweep(house: sqlite3.Connection) -> None:
    stale = hold(house, expires_at="2026-08-01T09:00")
    fresh = hold(
        house,
        production_code="CABARET",
        kind="fit_up",
        starts_at="2026-11-02T09:00",
        ends_at="2026-11-06T18:00",
        expires_at="2026-10-01T09:00",
    )
    confirmed = hold(
        house,
        kind="dark",
        production_code=None,
        starts_at="2026-12-25T00:00",
        ends_at="2026-12-26T00:00",
        status="confirmed",
    )
    expired = diary.sweep_expired(house, ACTOR, as_of="2026-08-02T09:00")
    assert [entry["id"] for entry in expired] == [stale["id"]]
    assert diary.get_hold(house, int(stale["id"]))["status"] == "expired"
    assert diary.get_hold(house, int(fresh["id"]))["status"] == "pencilled"
    assert diary.get_hold(house, int(confirmed["id"]))["status"] == "confirmed"
    with pytest.raises(StateError):
        diary.set_hold_status(house, ACTOR, int(stale["id"]), status="held")


def test_timeline_and_utilisation(house: sqlite3.Connection) -> None:
    hold(house, status="confirmed", title="Hamlet tech week")
    boxoffice.add_performance(
        house,
        ACTOR,
        production_code="HAMLET",
        venue_code="GRAND",
        stage_code="MAIN",
        starts_at="2026-09-15T19:30",
    )
    rehearsals.add_rehearsal(
        house,
        ACTOR,
        production_code="HAMLET",
        starts_at="2026-09-15T10:00",
        ends_at="2026-09-15T13:00",
        venue_code="GRAND",
        stage_code="MAIN",
        kind="tech",
    )
    report = diary.timeline(
        house, "GRAND", "MAIN", since="2026-09-14T00:00", until="2026-09-19T00:00"
    )
    assert [entry["type"] for entry in report["entries"]] == [
        "hold",
        "rehearsal",
        "performance",
    ]
    use = diary.utilisation(
        house, "GRAND", "MAIN", since="2026-09-14T00:00", until="2026-09-21T00:00"
    )
    assert use["period_hours"] == 168.0
    assert use["booked_hours"] == 105.0
    assert use["by_kind"] == {"tech": 105.0}
    assert use["performances"] == 1
    assert use["booked_pct"] == 62.5


def test_cli_round_trip(run: Callable[..., int], capsys: pytest.CaptureFixture[str]) -> None:
    assert run("venue", "add", "GRAND", "Grand Theatre") == 0
    assert run("stage", "add", "GRAND", "MAIN", "Main House") == 0
    assert run("production", "add", "HAMLET", "Hamlet") == 0
    assert run("production", "status", "HAMLET", "approved") == 0
    assert (
        run(
            "diary",
            "hold-add",
            "GRAND",
            "MAIN",
            "tech",
            "2026-09-14T09:00",
            "2026-09-18T18:00",
            "--production",
            "HAMLET",
            "--status",
            "held",
            "--expires",
            "2026-08-01T09:00",
        )
        == 0
    )
    assert run("diary", "hold-list", "--venue", "GRAND", "--stage", "MAIN") == 0
    assert run("diary", "hold-show", "1") == 0
    assert run("diary", "hold-confirm", "1") == 0
    assert (
        run(
            "diary",
            "hold-add",
            "GRAND",
            "MAIN",
            "dark",
            "2026-12-25T00:00",
            "2026-12-26T00:00",
            "--status",
            "confirmed",
        )
        == 0
    )
    assert run("diary", "timeline", "GRAND", "MAIN", "2026-09-14T00:00", "2026-09-19T00:00") == 0
    assert "tech" in capsys.readouterr().out
    assert run("diary", "contention", "--venue", "GRAND") == 0
    assert run("diary", "utilisation", "GRAND", "MAIN", "2026-09-14T00:00", "2026-09-21T00:00") == 0
    assert run("diary", "hold-release", "1") == 0
    assert run("diary", "sweep-expired", "2026-08-02T09:00") == 0
    assert run("diary", "hold-cancel", "2") == 0


def test_migration_from_schema_43(tmp_path: Path) -> None:
    path = tmp_path / "old.db"
    raw = sqlite3.connect(path, isolation_level=None)
    for number, script in MIGRATIONS:
        if number > 43:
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
        assert current_version(conn) == SCHEMA_VERSION >= 44
        tables = {
            row["name"]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            ).fetchall()
        }
        assert "diary_holds" in tables
    finally:
        conn.close()
