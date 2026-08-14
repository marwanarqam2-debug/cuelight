"""Concurrency and upgrade behaviour against a real database file.

The rest of the suite runs on cloned in-memory databases; these
tests use two connections to one file (the deployment shape: a
venue office machine, possibly two CLI invocations at once) and an
old-schema database carrying real rows, upgraded in place.
"""

from __future__ import annotations

import sqlite3
import threading
from pathlib import Path

import pytest

from cuelight import boxoffice, productions, venues
from cuelight.db import MIGRATIONS, SCHEMA_VERSION, connect, current_version, mutate
from cuelight.errors import ConflictError, StateError
from tests.conftest import ACTOR


def _house(path: Path) -> None:
    conn = connect(path)
    venues.add_venue(conn, ACTOR, code="grand", name="Grand Theatre")
    venues.add_stage(conn, ACTOR, venue_code="GRAND", code="main", name="Main House")
    conn.close()


def test_racing_writers_one_wins(tmp_path: Path) -> None:
    """Two connections racing one status change: exactly one commits.

    Guard reads run inside BEGIN IMMEDIATE, so the loser re-reads
    the winner's committed state and is refused with no_change
    instead of overwriting it.
    """
    db = tmp_path / "house.db"
    _house(db)
    outcomes: list[str] = []

    def race() -> None:
        conn = connect(db)
        try:
            venues.set_stage_status(conn, ACTOR, "GRAND", "MAIN", "maintenance")
            outcomes.append("committed")
        except StateError as exc:
            outcomes.append(exc.code)
        finally:
            conn.close()

    threads = [threading.Thread(target=race) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)
    assert sorted(outcomes) == ["committed", "no_change"]
    conn = connect(db)
    assert venues.get_stage(conn, "GRAND", "MAIN")["status"] == "maintenance"
    rows = conn.execute("SELECT COUNT(*) FROM audit_log WHERE action = 'stage.status'").fetchone()[
        0
    ]
    assert rows == 1  # the refused race wrote no audit row
    conn.close()


def test_racing_duplicate_code_one_wins(tmp_path: Path) -> None:
    db = tmp_path / "house.db"
    _house(db)
    outcomes: list[str] = []

    def race() -> None:
        conn = connect(db)
        try:
            venues.add_venue(conn, ACTOR, code="annex", name="Annex")
            outcomes.append("committed")
        except ConflictError as exc:
            outcomes.append(exc.code)
        finally:
            conn.close()

    threads = [threading.Thread(target=race) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)
    assert sorted(outcomes) == ["committed", "venue_exists"]


def test_writer_waits_for_the_write_lock(tmp_path: Path) -> None:
    """A second writer blocks on busy_timeout, then commits cleanly."""
    db = tmp_path / "house.db"
    _house(db)
    first = connect(db)
    done = threading.Event()
    errors: list[BaseException] = []

    def second_writer() -> None:
        conn = connect(db)
        try:
            venues.add_venue(conn, ACTOR, code="annex", name="Annex")
        except BaseException as exc:  # reported to the main thread below
            errors.append(exc)
        finally:
            conn.close()
            done.set()

    with mutate(first):
        thread = threading.Thread(target=second_writer)
        thread.start()
        assert not done.wait(timeout=0.5)  # still blocked on the lock
    thread.join(timeout=30)
    assert done.is_set() and not errors
    assert venues.get_venue(first, "ANNEX")["name"] == "Annex"
    first.close()


def test_upgrade_preserves_existing_rows(tmp_path: Path) -> None:
    """An old-schema database with rows upgrades in place, data intact."""
    db = tmp_path / "old.db"
    raw = sqlite3.connect(db, isolation_level=None)
    raw.row_factory = sqlite3.Row
    for number, script in MIGRATIONS:
        if number > 30:
            break
        raw.executescript(script)
        raw.execute(
            "INSERT INTO schema_meta (key, value) VALUES ('schema_version', ?)"
            " ON CONFLICT (key) DO UPDATE SET value = excluded.value",
            (str(number),),
        )
    assert current_version(raw) == 30
    raw.execute("INSERT INTO venues (code, name, city) VALUES ('GRAND', 'Grand Theatre', 'Leeds')")
    raw.execute(
        "INSERT INTO audit_log (actor, action, entity, entity_id, detail)"
        " VALUES (?, 'venue.add', 'venue', 1, '{}')",
        (ACTOR,),
    )
    raw.close()

    conn = connect(db)  # upgrades through every later migration
    assert current_version(conn) == SCHEMA_VERSION
    venue = venues.get_venue(conn, "GRAND")
    assert venue["name"] == "Grand Theatre" and venue["city"] == "Leeds"
    assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
    # The upgraded house is fully usable, not just readable.
    venues.add_stage(conn, ACTOR, venue_code="GRAND", code="main", name="Main House")
    conn.close()


@pytest.mark.parametrize("version", [1, 60])
def test_upgrade_from_any_era(tmp_path: Path, version: int) -> None:
    db = tmp_path / f"old{version}.db"
    raw = sqlite3.connect(db, isolation_level=None)
    for number, script in MIGRATIONS:
        if number > version:
            break
        raw.executescript(script)
        raw.execute(
            "INSERT INTO schema_meta (key, value) VALUES ('schema_version', ?)"
            " ON CONFLICT (key) DO UPDATE SET value = excluded.value",
            (str(number),),
        )
    raw.close()
    conn = connect(db)
    assert current_version(conn) == SCHEMA_VERSION
    assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    conn.close()


def _audit_count(conn: sqlite3.Connection, action: str) -> int:
    return int(
        conn.execute("SELECT COUNT(*) FROM audit_log WHERE action = ?", (action,)).fetchone()[0]
    )


def test_add_stage_refuses_venue_closed_by_other_connection(tmp_path: Path) -> None:
    """The closed check reads inside the transaction, not before it."""
    db = tmp_path / "house.db"
    first = connect(db)
    venues.add_venue(first, ACTOR, code="grand", name="Grand Theatre")
    assert venues.get_venue(first, "GRAND")["status"] == "open"
    other = connect(db)
    venues.set_venue_status(other, ACTOR, "GRAND", "closed")
    other.close()
    with pytest.raises(StateError) as exc:
        venues.add_stage(first, ACTOR, venue_code="GRAND", code="main", name="Main House")
    assert exc.value.code == "venue_closed"
    assert _audit_count(first, "stage.add") == 0
    first.close()


def test_add_seat_row_refuses_stage_retired_by_other_connection(tmp_path: Path) -> None:
    db = tmp_path / "house.db"
    _house(db)
    first = connect(db)
    venues.add_section(
        first, ACTOR, venue_code="GRAND", stage_code="MAIN", code="stalls", name="Stalls"
    )
    assert venues.get_stage(first, "GRAND", "MAIN")["status"] == "active"
    other = connect(db)
    venues.set_stage_status(other, ACTOR, "GRAND", "MAIN", "retired")
    other.close()
    with pytest.raises(StateError) as exc:
        venues.add_seat_row(
            first,
            ACTOR,
            venue_code="GRAND",
            stage_code="MAIN",
            section_code="STALLS",
            row_label="A",
            seats=10,
        )
    assert exc.value.code == "stage_retired"
    assert _audit_count(first, "seats.add_row") == 0
    first.close()


def test_sell_refuses_performance_taken_off_sale_by_other_connection(tmp_path: Path) -> None:
    db = tmp_path / "house.db"
    first = connect(db)
    venues.add_venue(first, ACTOR, code="grand", name="Grand Theatre")
    venues.add_stage(first, ACTOR, venue_code="GRAND", code="main", name="Main House")
    venues.add_section(
        first, ACTOR, venue_code="GRAND", stage_code="MAIN", code="stalls", name="Stalls"
    )
    venues.add_seat_row(
        first,
        ACTOR,
        venue_code="GRAND",
        stage_code="MAIN",
        section_code="STALLS",
        row_label="A",
        seats=10,
    )
    productions.add_production(first, ACTOR, code="hamlet", title="Hamlet", runtime_minutes=120)
    productions.set_production_status(first, ACTOR, "HAMLET", "approved")
    boxoffice.add_ticket_class(
        first, ACTOR, production_code="HAMLET", code="standard", name="Standard", price_cents=5_000
    )
    performance = boxoffice.add_performance(
        first,
        ACTOR,
        production_code="HAMLET",
        venue_code="GRAND",
        stage_code="MAIN",
        starts_at="2026-10-01T19:30",
    )
    performance_id = int(performance["id"])
    boxoffice.set_performance_status(first, ACTOR, performance_id, "on_sale")
    assert boxoffice.get_performance(first, performance_id)["status"] == "on_sale"
    other = connect(db)
    boxoffice.set_performance_status(other, ACTOR, performance_id, "postponed")
    other.close()
    with pytest.raises(StateError) as exc:
        boxoffice.sell(
            first,
            ACTOR,
            performance_id=performance_id,
            ticket_class_code="STANDARD",
            seat_refs=("STALLS:A1",),
            buyer_name="Ada",
            now="2026-09-01T10:00",
        )
    assert exc.value.code == "not_on_sale"
    assert _audit_count(first, "order.sell") == 0
    first.close()
