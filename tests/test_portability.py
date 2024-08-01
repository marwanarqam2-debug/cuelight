"""Portability: export/import round trip, backup, audit filters, digest."""

from __future__ import annotations

import json
import os
import sqlite3
import stat
from collections.abc import Callable
from pathlib import Path

import pytest

from cuelight import audit, finance, foh, portability, rights, touring, venues
from cuelight.db import connect
from cuelight.errors import ConflictError, ValidationError
from tests.conftest import ACTOR
from tests.test_show import add_performance, add_person, make_house, sign_contract
from tests.test_touring import add_leg, make_tour


def seed_house(conn: sqlite3.Connection) -> None:
    make_tour(conn)
    add_leg(conn)
    add_person(conn, "alice")
    member = touring.add_roster_member(conn, ACTOR, leg_code="ALEX", person_code="ALICE")
    touring.set_roster_status(conn, ACTOR, int(member["id"]), "confirmed")
    add_performance(conn)


def test_export_import_round_trip_into_fresh_db(conn: sqlite3.Connection, tmp_path: Path) -> None:
    seed_house(conn)
    document = portability.build_export(conn)
    assert document["format"] == "cuelight-export"
    assert document["counts"]["venues"] == 4
    assert document["counts"]["tour_legs"] == 1
    assert "audit_log" not in document["tables"]
    other = connect(tmp_path / "fresh.db")
    try:
        dry = portability.import_document(other, ACTOR, document, dry_run=True)
        assert dry["inserted_total"] > 0
        assert dry["run_id"] is None
        assert other.execute("SELECT COUNT(*) FROM venues").fetchone()[0] == 0
        result = portability.import_document(other, ACTOR, document)
        assert result["inserted_total"] == dry["inserted_total"]
        assert result["skipped_total"] == 0
        leg = touring.get_leg(other, "ALEX")
        assert leg["venue_code"] == "ROYAL"
        assert leg["confirmed_count"] == 1
        # Re-import with skip: everything already there.
        again = portability.import_document(other, ACTOR, document)
        assert again["inserted_total"] == 0
        assert again["skipped_total"] == result["inserted_total"]
        # Re-import with fail: refused, nothing changes.
        with pytest.raises(ConflictError):
            portability.import_document(other, ACTOR, document, on_conflict="fail")
        runs = portability.list_runs(other)
        assert [r["kind"] for r in runs] == ["import", "import"]
    finally:
        other.close()


def test_import_validation_and_unique_conflict_skip(
    conn: sqlite3.Connection, tmp_path: Path
) -> None:
    make_house(conn)
    document = portability.build_export(conn)
    with pytest.raises(ValidationError):
        portability.import_document(conn, ACTOR, {"format": "nope", "tables": {}})
    with pytest.raises(ValidationError):
        portability.import_document(conn, ACTOR, {**document, "tables": {"secrets": []}})
    bad_column = json.loads(json.dumps(document))
    bad_column["tables"]["venues"][0]["password"] = "x"
    with pytest.raises(ValidationError):
        portability.import_document(conn, ACTOR, bad_column)
    bad_value = json.loads(json.dumps(document))
    bad_value["tables"]["venues"][0]["name"] = 1.5
    with pytest.raises(ValidationError):
        portability.import_document(conn, ACTOR, bad_value)
    dup = json.loads(json.dumps(document))
    dup["tables"]["venues"].append(dict(dup["tables"]["venues"][0]))
    with pytest.raises(ValidationError):
        portability.import_document(conn, ACTOR, dup)
    # Same venue code under a different id: unique conflict, skipped.
    other = connect(tmp_path / "other.db")
    try:
        venues.add_venue(other, ACTOR, code="grand", name="A Different Grand")
        result = portability.import_document(other, ACTOR, document)
        assert result["skipped"].get("venues", 0) >= 1
        names = [r[0] for r in other.execute("SELECT name FROM venues").fetchall()]
        assert names == ["A Different Grand"]
    finally:
        other.close()
    with pytest.raises(ValidationError):
        portability.import_from_file(conn, ACTOR, tmp_path / "missing.json")


def test_export_file_permissions_and_backup(conn: sqlite3.Connection, tmp_path: Path) -> None:
    seed_house(conn)
    export_path = tmp_path / "house.json"
    result = portability.export_to_file(conn, ACTOR, export_path)
    assert result["total_rows"] > 0
    assert stat.S_IMODE(export_path.stat().st_mode) == 0o600
    with pytest.raises(ConflictError):  # no silent overwrite
        portability.export_to_file(conn, ACTOR, export_path)
    portability.export_to_file(conn, ACTOR, export_path, force=True)
    backup_path = tmp_path / "backup.db"
    backup = portability.backup_database(conn, ACTOR, backup_path)
    assert backup["integrity"] == "ok"
    assert stat.S_IMODE(backup_path.stat().st_mode) == 0o600
    with pytest.raises(ConflictError):
        portability.backup_database(conn, ACTOR, backup_path)
    restored = connect(backup_path)
    try:
        assert touring.get_leg(restored, "ALEX")["code"] == "ALEX"
    finally:
        restored.close()
    kinds = [r["kind"] for r in portability.list_runs(conn)]
    assert kinds == ["backup", "export", "export"]
    assert os.path.getsize(backup_path) == backup["bytes"]


def test_audit_filters_by_action_actor_and_date(conn: sqlite3.Connection) -> None:
    seed_house(conn)
    finance.add_budget(conn, ACTOR, code="ham26", production_code="HAMLET", name="Hamlet")
    touring_rows = audit.list_audit(conn, action="touring.")
    assert touring_rows
    assert all(r["action"].startswith("touring.") for r in touring_rows)
    assert audit.list_audit(conn, action="finance.budget")
    assert audit.list_audit(conn, actor=ACTOR, entity="tour_leg")
    assert audit.list_audit(conn, actor="Nobody") == []
    today = conn.execute("SELECT date('now')").fetchone()[0]
    assert audit.list_audit(conn, since=today, until=today)
    assert audit.list_audit(conn, since="2999-01-01") == []
    assert audit.list_audit(conn, until="2000-01-01") == []
    # Datetime bounds are inclusive at minute precision (regression:
    # the operator allowlist once refused the "<=" upper bound).
    assert audit.list_audit(conn, since="2000-01-01T00:00", until="2999-01-01T23:59")
    assert audit.list_audit(conn, until="2000-01-01T00:00") == []
    assert audit.list_audit(conn, since="2999-01-01T00:00") == []
    with pytest.raises(ValidationError):
        audit.list_audit(conn, since="not-a-date")


def test_digest_aggregates_the_window(conn: sqlite3.Connection) -> None:
    make_tour(conn)
    performance_id = add_performance(conn, "2026-10-05T19:30")
    foh.add_shift(
        conn,
        ACTOR,
        performance_id=performance_id,
        role="usher",
        starts_at="2026-10-05T18:15",
        ends_at="2026-10-05T21:15",
        needed_count=2,
    )
    finance.add_invoice(conn, ACTOR, code="inv1", payee_name="Timber Co")
    finance.add_invoice_line(
        conn, ACTOR, invoice_code="INV1", description="Plywood", unit_cents=10_000
    )
    finance.issue_invoice(conn, ACTOR, "INV1", issued_on="2026-09-01", due_on="2026-09-20")
    rights.add_licensor(conn, ACTOR, code="estate", name="The Estate", kind="estate")
    licence = rights.add_licence(
        conn,
        ACTOR,
        production_code="HAMLET",
        licensor_code="ESTATE",
        kind="play",
        starts_on="2026-01-01",
        ends_on="2026-10-10",
        royalty_bp=1000,
    )
    rights.set_licence_status(conn, ACTOR, int(licence["id"]), "active")
    add_person(conn, "alice")
    sign_contract(conn, "ALICE", "cast", starts_on="2026-09-01", ends_on="2026-10-12")
    add_leg(conn, starts_on="2026-10-06", ends_on="2026-10-08")
    report = portability.digest(conn, as_of="2026-10-01", days=14)
    assert report["counts"] == {
        "performances": 1,
        "understaffed_foh": 1,
        "overdue_invoices": 1,
        "expiring_licences": 1,
        "expiring_contracts": 1,
        "tour_legs_starting": 1,
    }
    assert report["overdue_balance_cents"] == 10_000
    assert report["overdue_invoices"][0]["days_overdue"] == 11
    assert report["expiring_licences"][0]["days_left"] == 9
    assert report["performances"][0]["venue_code"] == "GRAND"
    empty = portability.digest(conn, as_of="2027-06-01", days=7)
    assert empty["counts"]["performances"] == 0
    assert empty["overdue_balance_cents"] == 10_000  # still unpaid
    with pytest.raises(ValidationError):
        portability.digest(conn, as_of="2026-10-01", days=0)


def test_data_cli_round_trip(
    run: Callable[..., int], tmp_path: Path, capsys: pytest.CaptureFixture
) -> None:
    export_path = tmp_path / "out.json"
    backup_path = tmp_path / "out.db"
    assert run("venue", "add", "GRAND", "Grand Theatre") == 0
    assert run("data", "export", str(export_path)) == 0
    assert run("data", "export", str(export_path)) == 1  # exists
    assert run("data", "import", str(export_path), "--dry-run") == 0
    assert run("data", "import", str(export_path)) == 0  # all skipped
    assert run("data", "import", str(export_path), "--on-conflict", "fail") == 1
    assert run("data", "backup", str(backup_path)) == 0
    assert run("data", "backup", str(backup_path)) == 1
    assert run("data", "runs") == 0
    assert run("data", "digest", "--as-of", "2026-10-01", "--days", "14") == 0
    assert run("audit", "--action", "data.", "--limit", "5") == 0
    assert run("audit", "--since", "2000-01-01", "--until", "2999-01-01") == 0
    assert run("audit", "--since", "2000-01-01T00:00", "--until", "2999-01-01T23:59") == 0
    out = capsys.readouterr().out
    assert "Digest from 2026-10-01" in out
    assert run("data", "import", str(tmp_path / "nope.json")) == 2


def test_import_duplicate_key_refusal_and_skip_are_exact(
    conn: sqlite3.Connection,
) -> None:
    """Existing-key checks see only the document's keys, exactly.

    A document carrying one venue id that already exists and one
    that does not: ``fail`` refuses the whole import naming the
    duplicate key (nothing is inserted), ``skip`` imports the new
    row and counts the duplicate as skipped.
    """
    make_house(conn)
    document = portability.build_export(conn)
    existing_venue = dict(document["tables"]["venues"][0])
    new_venue = {**existing_venue, "id": 999001, "code": "ANNEX", "name": "The Annex"}
    subset = {
        **document,
        "tables": {"venues": [existing_venue, new_venue]},
    }
    with pytest.raises(ConflictError) as exc:
        portability.import_document(conn, ACTOR, subset, on_conflict="fail")
    assert exc.value.code == "import_conflict"
    assert f"venues key ({existing_venue['id']},) already exists" in str(exc.value)
    assert conn.execute("SELECT COUNT(*) FROM venues WHERE code = 'ANNEX'").fetchone()[0] == 0
    # A document larger than one IN-query chunk still refuses exactly.
    many = {
        **document,
        "tables": {
            "venues": [existing_venue]
            + [{**existing_venue, "id": 900000 + n, "code": f"ANNEX{n}"} for n in range(1000)]
        },
    }
    with pytest.raises(ConflictError) as exc:
        portability.import_document(conn, ACTOR, many, on_conflict="fail")
    assert exc.value.code == "import_conflict"
    result = portability.import_document(conn, ACTOR, subset)
    assert result["inserted"] == {"venues": 1}
    assert result["skipped"] == {"venues": 1}
    assert conn.execute("SELECT name FROM venues WHERE code = 'ANNEX'").fetchone()[0] == (
        "The Annex"
    )


def test_export_tables_cover_schema_once_in_fk_order(conn: sqlite3.Connection) -> None:
    """Every schema table is exported once or excluded by design, FK-safe.

    Regression: ``makeup_ops_designs``/``makeup_ops_patch_tests`` each
    appeared twice (the wig-era ``makeup_designs``/``makeup_patch_tests``
    were missing), ``ticket_returns`` was missing although
    ``waitlist_offer_returns`` references it, and ``drone_sorties``
    preceded its parent ``drone_batteries``.
    """
    exported = portability.EXPORT_TABLES
    excluded = portability.EXCLUDED_TABLES
    assert len(exported) == len(set(exported)), "duplicate export tables"
    assert len(excluded) == len(set(excluded)), "duplicate excluded tables"
    assert not set(exported) & set(excluded)
    schema = {
        str(row[0])
        for row in conn.execute(
            "SELECT name FROM sqlite_master" " WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
        )
    }
    assert set(exported) | set(excluded) == schema
    position = {table: index for index, table in enumerate(exported)}
    for table in exported:
        for fk in conn.execute(f"PRAGMA foreign_key_list({table})"):
            parent = str(fk[2])
            assert parent in position, f"{table} references unexported {parent}"
            # A self-reference cannot be ordered against itself; the
            # table's own position is the only constraint available.
            assert (
                parent == table or position[parent] < position[table]
            ), f"{parent} must precede its child {table}"
