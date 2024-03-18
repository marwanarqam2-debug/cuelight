"""Armoury: custody chain, blank reconciliation, quarantine, expiry."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable
from pathlib import Path

import pytest

from cuelight import armoury, boxoffice, people, productions, venues
from cuelight.db import MIGRATIONS, SCHEMA_VERSION, connect, current_version
from cuelight.errors import ConflictError, NotFoundError, StateError, ValidationError
from tests.conftest import ACTOR

OTHER = "Priya Front"


@pytest.fixture
def house(conn: sqlite3.Connection) -> sqlite3.Connection:
    venues.add_venue(conn, ACTOR, code="grand", name="Grand Theatre")
    productions.add_production(conn, ACTOR, code="hamlet", title="Hamlet")
    people.add_person(
        conn,
        ACTOR,
        code="ana",
        name="Ana Actor",
        email="ana@example.com",
        disciplines=("actor",),
    )
    people.add_person(
        conn,
        ACTOR,
        code="ben",
        name="Ben Actor",
        email="ben@example.com",
        disciplines=("actor",),
    )
    armoury.create_store(
        conn,
        ACTOR,
        code="safe1",
        name="Main safe",
        venue_code="GRAND",
        capacity=3,
        location="Stage door",
    )
    armoury.inspect_store(
        conn,
        ACTOR,
        "SAFE1",
        inspected_on="2026-01-10",
        inspector="Licensing",
        outcome="pass",
    )
    armoury.register_armourer(
        conn,
        ACTOR,
        code="arm1",
        full_name="Arm One",
        certificate_number="CERT-1",
        issued_on="2026-01-01",
        expires_on="2028-01-01",
    )
    armoury.register_weapon(
        conn,
        ACTOR,
        code="pistol1",
        kind="blank_pistol",
        store_code="SAFE1",
        serial_number="SN-1",
        licence_number="LIC-1",
        make_model="Stage pistol",
        calibre="9mm",
        acquired_on="2026-01-15",
        purchase_cents=50_000,
    )
    armoury.receive_lot(
        conn,
        ACTOR,
        code="lot1",
        calibre="9mm",
        quantity=100,
        received_on="2026-02-01",
        expires_on="2027-02-01",
        supplier="Props Co",
        unit_cost_cents=25,
    )
    return conn


def issue(conn: sqlite3.Connection, **overrides: object) -> dict:
    values: dict[str, object] = {
        "holder_code": "ANA",
        "armourer_code": "ARM1",
        "issued_at": "2026-09-01T18:00",
        "due_back_at": "2026-09-01T23:00",
        "production_code": "HAMLET",
        "lot_code": "LOT1",
        "blanks": 10,
    }
    values.update(overrides)
    return armoury.issue_weapon(conn, ACTOR, "PISTOL1", **values)  # type: ignore[arg-type]


def test_store_inspection_quarantine(house: sqlite3.Connection) -> None:
    store = armoury.get_store(house, "SAFE1")
    assert store["status"] == "active"
    assert store["inspection_due_on"] == "2026-07-11"
    assert store["weapons"] == 1 and store["places_left"] == 2
    with pytest.raises(ValidationError):  # failed inspection needs findings
        armoury.inspect_store(
            house,
            ACTOR,
            "SAFE1",
            inspected_on="2026-03-01",
            inspector="Licensing",
            outcome="fail",
        )
    armoury.inspect_store(
        house,
        ACTOR,
        "SAFE1",
        inspected_on="2026-03-01",
        inspector="Licensing",
        outcome="fail",
        findings="Lock damaged",
    )
    assert armoury.get_store(house, "SAFE1")["status"] == "quarantined"
    with pytest.raises(StateError) as excinfo:
        issue(house, issued_at="2026-03-02T18:00", due_back_at="2026-03-02T23:00")
    assert "quarantined" in str(excinfo.value)
    armoury.inspect_store(
        house,
        ACTOR,
        "SAFE1",
        inspected_on="2026-03-05",
        inspector="Licensing",
        outcome="pass",
        findings="Lock replaced",
    )
    assert armoury.get_store(house, "SAFE1")["status"] == "active"
    assert len(armoury.list_inspections(house, "SAFE1")) == 3
    with pytest.raises(StateError):  # cannot close a store holding weapons
        armoury.close_store(house, ACTOR, "SAFE1", on="2026-03-06", note="Done")
    armoury.create_store(house, ACTOR, code="safe2", name="Spare safe")
    assert (
        armoury.close_store(house, ACTOR, "SAFE2", on="2026-03-06", note="Surplus")["status"]
        == "closed"
    )
    assert len(armoury.list_stores(house, status="active")) == 1


def test_armourer_certificate_gates(house: sqlite3.Connection) -> None:
    with pytest.raises(ConflictError):
        armoury.register_armourer(
            house,
            ACTOR,
            code="arm2",
            full_name="Arm Two",
            certificate_number="CERT-1",
            issued_on="2026-01-01",
            expires_on="2028-01-01",
        )
    armoury.register_armourer(
        house,
        ACTOR,
        code="arm2",
        full_name="Arm Two",
        certificate_number="CERT-2",
        issued_on="2025-01-01",
        expires_on="2026-06-01",
    )
    with pytest.raises(StateError) as excinfo:  # certificate expired by September
        issue(house, armourer_code="ARM2")
    assert "certificate" in str(excinfo.value)
    armoury.renew_armourer(house, ACTOR, "ARM2", issued_on="2026-06-02", expires_on="2029-06-02")
    custody = issue(house, armourer_code="ARM2")
    assert custody["status"] == "issued"
    armoury.return_weapon(
        house,
        ACTOR,
        int(custody["id"]),
        armourer_code="ARM1",
        returned_at="2026-09-01T22:30",
        blanks_returned=10,
    )
    with pytest.raises(ValidationError):
        armoury.set_armourer_status(house, ACTOR, "ARM2", "suspended", on="2026-09-02")
    armoury.set_armourer_status(house, ACTOR, "ARM2", "suspended", on="2026-09-02", note="Review")
    with pytest.raises(StateError):
        issue(
            house,
            armourer_code="ARM2",
            issued_at="2026-09-03T18:00",
            due_back_at="2026-09-03T23:00",
        )
    assert len(armoury.list_armourers(house, status="active")) == 1


def test_weapon_registration_and_transfer(house: sqlite3.Connection) -> None:
    with pytest.raises(ConflictError):  # serial already registered
        armoury.register_weapon(
            house,
            ACTOR,
            code="pistol2",
            kind="blank_pistol",
            store_code="SAFE1",
            serial_number="SN-1",
            calibre="9mm",
        )
    with pytest.raises(ValidationError):  # blank weapon needs a calibre
        armoury.register_weapon(
            house,
            ACTOR,
            code="pistol2",
            kind="blank_pistol",
            store_code="SAFE1",
            serial_number="SN-2",
        )
    weapon = armoury.register_weapon(
        house,
        ACTOR,
        code="sword1",
        kind="edged",
        store_code="SAFE1",
        serial_number="SN-9",
        acquired_on="2026-01-15",
    )
    assert weapon["proof_due_on"] == "2027-01-15"
    armoury.create_store(house, ACTOR, code="safe2", name="Spare", capacity=1)
    moved = armoury.transfer_weapon(
        house,
        ACTOR,
        "SWORD1",
        to_store_code="SAFE2",
        armourer_code="ARM1",
        on="2026-03-01",
    )
    assert moved["store_code"] == "SAFE2"
    with pytest.raises(StateError):  # destination full
        armoury.transfer_weapon(
            house,
            ACTOR,
            "PISTOL1",
            to_store_code="SAFE2",
            armourer_code="ARM1",
            on="2026-03-01",
        )
    assert len(armoury.list_weapons(house, store_code="SAFE1")) == 1
    assert len(armoury.list_weapons(house, kind="edged")) == 1
    with pytest.raises(NotFoundError):
        armoury.get_weapon(house, "NOPE")


def test_issue_return_reconciliation(house: sqlite3.Connection) -> None:
    custody = issue(house)
    assert armoury.get_weapon(house, "PISTOL1")["status"] == "issued"
    assert armoury.get_weapon(house, "PISTOL1")["holder_code"] == "ANA"
    assert armoury.get_lot(house, "LOT1")["available"] == 90
    assert armoury.get_lot(house, "LOT1")["outstanding"] == 10
    with pytest.raises(StateError):  # already issued
        issue(house, holder_code="BEN")
    with pytest.raises(ValidationError):  # overcount
        armoury.return_weapon(
            house,
            ACTOR,
            int(custody["id"]),
            armourer_code="ARM1",
            returned_at="2026-09-01T22:30",
            blanks_fired=6,
            blanks_returned=5,
        )
    with pytest.raises(ValidationError):  # shortfall without a note
        armoury.return_weapon(
            house,
            ACTOR,
            int(custody["id"]),
            armourer_code="ARM1",
            returned_at="2026-09-01T22:30",
            blanks_fired=6,
            blanks_returned=3,
        )
    returned = armoury.return_weapon(
        house,
        ACTOR,
        int(custody["id"]),
        armourer_code="ARM1",
        returned_at="2026-09-01T23:30",
        blanks_fired=6,
        blanks_returned=4,
    )
    assert returned["shortfall"] == 0
    assert returned["late_minutes"] == 30
    assert armoury.get_weapon(house, "PISTOL1")["status"] == "in_store"
    lot = armoury.get_lot(house, "LOT1")
    assert lot["available"] == 94  # 100 - 6 fired
    assert lot["fired_total"] == 6
    assert lot["stock_value_cents"] == 94 * 25
    assert len(armoury.list_custody(house, weapon_code="PISTOL1")) == 1
    assert len(armoury.list_custody(house, holder_code="ANA", status="returned")) == 1


def test_misfire_and_discrepancy_quarantine(house: sqlite3.Connection) -> None:
    custody = issue(house)
    returned = armoury.return_weapon(
        house,
        ACTOR,
        int(custody["id"]),
        armourer_code="ARM1",
        returned_at="2026-09-01T22:30",
        blanks_fired=5,
        blanks_returned=4,
        blanks_misfired=1,
    )
    assert returned["blanks_misfired"] == 1
    weapon = armoury.get_weapon(house, "PISTOL1")
    assert weapon["status"] == "quarantined"
    assert weapon["open_incidents"] == 1
    incidents = armoury.list_incidents(house, weapon_code="PISTOL1", kind="misfire")
    incident_id = int(incidents[0]["id"])
    with pytest.raises(StateError):  # reporter cannot close
        armoury.advance_incident(
            house,
            ACTOR,
            incident_id,
            outcome="closed",
            on="2026-09-02",
            armourer_code="ARM1",
            note="Checked",
        )
    armoury.advance_incident(
        house, OTHER, incident_id, outcome="under_investigation", on="2026-09-02"
    )
    armoury.advance_incident(
        house,
        OTHER,
        incident_id,
        outcome="closed",
        on="2026-09-03",
        armourer_code="ARM1",
        note="Lot checked, weapon cleaned",
    )
    assert armoury.get_weapon(house, "PISTOL1")["status"] == "in_store"

    custody = issue(house, issued_at="2026-09-05T18:00", due_back_at="2026-09-05T23:00")
    armoury.return_weapon(
        house,
        ACTOR,
        int(custody["id"]),
        armourer_code="ARM1",
        returned_at="2026-09-05T22:30",
        blanks_fired=8,
        blanks_returned=1,
        discrepancy_note="One blank unaccounted for; search made",
    )
    assert armoury.get_weapon(house, "PISTOL1")["status"] == "quarantined"
    assert armoury.list_incidents(house, kind="discrepancy")


def test_issue_gates(house: sqlite3.Connection) -> None:
    armoury.receive_lot(
        house,
        ACTOR,
        code="lot2",
        calibre="12ga",
        quantity=50,
        received_on="2026-02-01",
        expires_on="2027-02-01",
    )
    with pytest.raises(StateError) as excinfo:  # calibre mismatch
        issue(house, lot_code="LOT2")
    assert "calibre" in str(excinfo.value)
    with pytest.raises(StateError):  # more blanks than the lot holds
        issue(house, blanks=101)
    armoury.quarantine_lot(house, ACTOR, "LOT1", on="2026-08-01", note="Suspect batch")
    with pytest.raises(StateError):
        issue(house)
    armoury.release_lot(house, ACTOR, "LOT1", on="2026-08-15")
    # Proof overdue by 2027-02-01 (due 2027-01-15).
    with pytest.raises(StateError) as excinfo:
        issue(
            house,
            issued_at="2027-02-01T18:00",
            due_back_at="2027-02-01T23:00",
            blanks=0,
            lot_code=None,
        )
    assert "proof" in str(excinfo.value)


def test_lot_write_off_and_stock(house: sqlite3.Connection) -> None:
    custody = issue(house)
    armoury.return_weapon(
        house,
        ACTOR,
        int(custody["id"]),
        armourer_code="ARM1",
        returned_at="2026-09-01T22:30",
        blanks_fired=10,
    )
    with pytest.raises(ValidationError):
        armoury.write_off_lot(house, ACTOR, "LOT1", quantity=91, on="2026-09-02", reason="Damaged")
    lot = armoury.write_off_lot(
        house, ACTOR, "LOT1", quantity=5, on="2026-09-02", reason="Water damaged"
    )
    assert lot["available"] == 85
    report = armoury.stock_report(house)
    assert report[0]["received"] == 100
    assert report[0]["fired_total"] == 10
    assert report[0]["written_off"] == 5
    assert report[0]["available"] == 85
    assert len(armoury.list_lots(house, calibre="9mm")) == 1


def test_maintenance_and_decommission(house: sqlite3.Connection) -> None:
    armoury.send_to_maintenance(house, ACTOR, "PISTOL1", on="2026-10-01", note="Annual service")
    with pytest.raises(StateError):
        issue(house, issued_at="2026-10-02T18:00", due_back_at="2026-10-02T23:00")
    record = armoury.record_maintenance(
        house,
        ACTOR,
        "PISTOL1",
        kind="proof",
        on="2026-10-05",
        performed_by="Proof house",
        cost_cents=12_000,
    )
    assert record["next_due_on"] == "2027-10-05"
    weapon = armoury.get_weapon(house, "PISTOL1")
    assert weapon["status"] == "in_store"
    assert weapon["proof_due_on"] == "2027-10-05"
    assert len(armoury.list_maintenance(house, "PISTOL1")) == 1

    custody = issue(
        house, issued_at="2026-10-10T18:00", due_back_at="2026-10-10T23:00", blanks=0, lot_code=None
    )
    with pytest.raises(StateError):  # issued weapons cannot decommission
        armoury.decommission_weapon(
            house,
            ACTOR,
            "PISTOL1",
            armourer_code="ARM1",
            on="2026-10-10",
            method="destroyed",
            certificate="DC-1",
        )
    armoury.return_weapon(
        house,
        ACTOR,
        int(custody["id"]),
        armourer_code="ARM1",
        returned_at="2026-10-10T22:30",
    )
    done = armoury.decommission_weapon(
        house,
        ACTOR,
        "PISTOL1",
        armourer_code="ARM1",
        on="2026-11-01",
        method="deactivated",
        certificate="DC-1",
    )
    assert done["status"] == "decommissioned"
    assert armoury.get_store(house, "SAFE1")["weapons"] == 0


def test_lost_weapon_and_overdue(house: sqlite3.Connection) -> None:
    custody = issue(house)
    overdue = armoury.overdue_report(house, at="2026-09-02T01:00")
    assert overdue[0]["custody_id"] == custody["id"]
    assert overdue[0]["overdue_minutes"] == 120
    assert armoury.list_custody(house, overdue_at="2026-09-02T01:00")
    lost = armoury.report_weapon_lost(
        house, ACTOR, "PISTOL1", on="2026-09-03", note="Missing after get-out"
    )
    assert lost["status"] == "lost"
    assert armoury.list_custody(house, status="lost")
    assert armoury.list_incidents(house, kind="loss")


def test_incident_record_and_history(house: sqlite3.Connection) -> None:
    custody = issue(house)
    armoury.return_weapon(
        house,
        ACTOR,
        int(custody["id"]),
        armourer_code="ARM1",
        returned_at="2026-09-01T22:30",
        blanks_returned=10,
    )
    incident = armoury.record_incident(
        house,
        ACTOR,
        "PISTOL1",
        kind="damage",
        occurred_at="2026-09-02T10:00",
        description="Grip cracked",
        custody_id=int(custody["id"]),
    )
    assert armoury.get_weapon(house, "PISTOL1")["status"] == "quarantined"
    armoury.advance_incident(
        house,
        OTHER,
        int(incident["id"]),
        outcome="closed",
        on="2026-09-03",
        armourer_code="ARM1",
        note="Grip replaced",
    )
    history = armoury.weapon_history(house, "PISTOL1")
    assert len(history["custody"]) == 1
    assert len(history["incidents"]) == 1
    horizon = armoury.expiry_horizon(house, on="2026-12-01", within_days=90)
    kinds = {entry["kind"] for entry in horizon}
    assert "blank_lot" in kinds and "weapon_proof" in kinds


def test_cli_end_to_end(run: Callable[..., int], capsys: pytest.CaptureFixture[str]) -> None:
    assert run("venue", "add", "grand", "Grand Theatre") == 0
    assert run("person", "add", "ana", "Ana Actor", "ana@example.com", "--discipline", "actor") == 0
    assert run("production", "add", "hamlet", "Hamlet") == 0
    assert (
        run("armoury", "store-add", "safe1", "Main safe", "--venue", "GRAND", "--capacity", "3")
        == 0
    )
    assert (
        run(
            "armoury",
            "store-inspect",
            "SAFE1",
            "2026-01-10",
            "pass",
            "--inspector",
            "Licensing",
        )
        == 0
    )
    assert run("armoury", "store-list") == 0
    assert run("armoury", "store-show", "SAFE1") == 0
    assert run("armoury", "inspection-list", "SAFE1") == 0
    assert (
        run(
            "armoury",
            "armourer-add",
            "arm1",
            "Arm One",
            "CERT-1",
            "2026-01-01",
            "2028-01-01",
        )
        == 0
    )
    assert run("armoury", "armourer-list") == 0
    assert run("armoury", "armourer-show", "ARM1") == 0
    assert (
        run(
            "armoury",
            "weapon-add",
            "pistol1",
            "blank_pistol",
            "SAFE1",
            "SN-1",
            "--calibre",
            "9mm",
            "--acquired-on",
            "2026-01-15",
            "--purchase",
            "500",
        )
        == 0
    )
    assert run("armoury", "weapon-list") == 0
    assert run("armoury", "weapon-show", "PISTOL1") == 0
    assert (
        run(
            "armoury",
            "lot-add",
            "lot1",
            "9mm",
            "100",
            "2026-02-01",
            "2027-02-01",
            "--unit-cost",
            "0.25",
        )
        == 0
    )
    assert run("armoury", "lot-list") == 0
    assert run("armoury", "lot-show", "LOT1") == 0
    assert (
        run(
            "armoury",
            "issue",
            "PISTOL1",
            "ANA",
            "2026-09-01T18:00",
            "2026-09-01T23:00",
            "--armourer",
            "ARM1",
            "--production",
            "HAMLET",
            "--lot",
            "LOT1",
            "--blanks",
            "10",
        )
        == 0
    )
    assert run("armoury", "custody-list", "--weapon", "PISTOL1") == 0
    assert run("armoury", "overdue", "2026-09-02T01:00") == 0
    assert (
        run(
            "armoury",
            "return",
            "1",
            "2026-09-01T22:30",
            "--armourer",
            "ARM1",
            "--fired",
            "6",
            "--returned",
            "4",
        )
        == 0
    )
    assert run("armoury", "stock") == 0
    assert run("armoury", "horizon", "2026-12-01") == 0
    assert run("armoury", "history", "PISTOL1") == 0
    assert (
        run(
            "armoury",
            "incident-record",
            "PISTOL1",
            "damage",
            "2026-09-02T10:00",
            "--description",
            "Grip cracked",
        )
        == 0
    )
    assert run("armoury", "incident-list") == 0
    assert (
        run(
            "armoury",
            "incident-advance",
            "1",
            "closed",
            "2026-09-03",
            "--armourer",
            "ARM1",
            "--note",
            "Grip replaced",
            actor=OTHER,
        )
        == 0
    )
    assert run("armoury", "weapon-maintenance", "PISTOL1", "2026-10-01") == 0
    assert (
        run(
            "armoury",
            "maintenance-record",
            "PISTOL1",
            "proof",
            "2026-10-05",
            "--performed-by",
            "Proof house",
            "--cost",
            "120",
        )
        == 0
    )
    assert run("armoury", "maintenance-list", "PISTOL1") == 0
    # Mutations still demand an actor.
    assert (
        run("armoury", "lot-quarantine", "LOT1", "2026-10-06", "--note", "Suspect", actor=None) == 2
    )
    capsys.readouterr()


def test_migration_from_schema_57(tmp_path: Path) -> None:
    path = tmp_path / "old.db"
    raw = sqlite3.connect(path, isolation_level=None)
    for number, script in MIGRATIONS:
        if number > 57:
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
        assert current_version(conn) == SCHEMA_VERSION >= 58
        tables = {
            row["name"]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            ).fetchall()
        }
        assert {
            "armoury_stores",
            "store_inspections",
            "armourers",
            "stage_weapons",
            "blank_lots",
            "weapon_custody",
            "weapon_incidents",
            "weapon_maintenance",
        } <= tables
        assert conn.execute("SELECT code FROM venues").fetchone()["code"] == "GRAND"
    finally:
        conn.close()


def test_damage_on_return_quarantines(house: sqlite3.Connection) -> None:
    custody = issue(house)
    armoury.return_weapon(
        house,
        ACTOR,
        int(custody["id"]),
        armourer_code="ARM1",
        returned_at="2026-09-01T22:30",
        blanks_fired=2,
        blanks_returned=8,
        condition_in="Grip split",
        damage_note="Grip split on the revolver",
    )
    weapon = armoury.get_weapon(house, "PISTOL1")
    assert weapon["status"] == "quarantined"
    assert weapon["open_incidents"] == 1
    assert armoury.list_incidents(house, kind="damage")
    with pytest.raises(StateError):  # quarantined weapons do not issue
        issue(house, issued_at="2026-09-02T18:00", due_back_at="2026-09-02T23:00")


def test_open_incident_during_custody_blocks_clean_return(
    house: sqlite3.Connection,
) -> None:
    custody = issue(house)
    armoury.record_incident(
        house,
        ACTOR,
        "PISTOL1",
        kind="near_miss",
        occurred_at="2026-09-01T20:00",
        description="Muzzle swept the wing",
        custody_id=int(custody["id"]),
    )
    armoury.return_weapon(
        house,
        ACTOR,
        int(custody["id"]),
        armourer_code="ARM1",
        returned_at="2026-09-01T22:30",
        blanks_returned=10,
    )
    assert armoury.get_weapon(house, "PISTOL1")["status"] == "quarantined"


def test_lost_custody_blanks_leave_stock(house: sqlite3.Connection) -> None:
    issue(house)
    armoury.report_weapon_lost(
        house, ACTOR, "PISTOL1", on="2026-09-03", note="Missing after get-out"
    )
    lot = armoury.get_lot(house, "LOT1")
    assert lot["lost_total"] == 10
    assert lot["outstanding"] == 0
    assert lot["available"] == 90  # lost blanks never return to stock
    report = armoury.calibre_report(house)
    assert report[0]["calibre"] == "9mm"
    assert report[0]["lost_total"] == 10 and report[0]["available"] == 90


def test_certificate_gates_transfer_return_decommission(
    house: sqlite3.Connection,
) -> None:
    armoury.register_armourer(
        house,
        ACTOR,
        code="arm9",
        full_name="Arm Nine",
        certificate_number="CERT-9",
        issued_on="2025-01-01",
        expires_on="2026-06-01",
    )
    armoury.create_store(house, ACTOR, code="safe2", name="Spare")
    with pytest.raises(StateError):  # expired certificate cannot transfer
        armoury.transfer_weapon(
            house,
            ACTOR,
            "PISTOL1",
            to_store_code="SAFE2",
            armourer_code="ARM9",
            on="2026-09-01",
        )
    with pytest.raises(StateError):  # ... nor decommission
        armoury.decommission_weapon(
            house,
            ACTOR,
            "PISTOL1",
            armourer_code="ARM9",
            on="2026-09-01",
            method="destroyed",
            certificate="DC-9",
        )
    custody = issue(house)
    with pytest.raises(StateError):  # ... nor receive a return
        armoury.return_weapon(
            house,
            ACTOR,
            int(custody["id"]),
            armourer_code="ARM9",
            returned_at="2026-09-01T22:30",
            blanks_returned=10,
        )
    armoury.return_weapon(
        house,
        ACTOR,
        int(custody["id"]),
        armourer_code="ARM1",
        returned_at="2026-09-01T22:30",
        blanks_returned=10,
    )


def test_issue_gate_variants(house: sqlite3.Connection) -> None:
    armoury.register_weapon(
        house,
        ACTOR,
        code="sword1",
        kind="edged",
        store_code="SAFE1",
        serial_number="SN-9",
        acquired_on="2026-01-15",
    )
    with pytest.raises(StateError):  # blanks only with a blank-firing weapon
        armoury.issue_weapon(
            house,
            ACTOR,
            "SWORD1",
            holder_code="ANA",
            armourer_code="ARM1",
            issued_at="2026-09-01T18:00",
            due_back_at="2026-09-01T23:00",
            lot_code="LOT1",
            blanks=5,
        )
    with pytest.raises(ValidationError):  # a lot with no blanks is a mistake
        issue(house, blanks=0)
    armoury.receive_lot(
        house,
        ACTOR,
        code="lotold",
        calibre="9mm",
        quantity=10,
        received_on="2025-01-01",
        expires_on="2026-01-01",
    )
    with pytest.raises(StateError):  # expired lot
        issue(house, lot_code="LOTOLD")
    people.set_person_status(house, ACTOR, "BEN", "inactive")
    with pytest.raises(StateError):  # inactive holder
        issue(house, holder_code="BEN")
    with pytest.raises(ValidationError):  # due back before issue
        issue(house, due_back_at="2026-09-01T17:00")


def test_performance_link_derives_and_checks_production(
    house: sqlite3.Connection,
) -> None:
    venues.add_stage(house, ACTOR, venue_code="GRAND", code="main", name="Main House")
    productions.add_production(house, ACTOR, code="othello", title="Othello")
    productions.set_production_status(house, ACTOR, "HAMLET", "approved")
    performance = boxoffice.add_performance(
        house,
        ACTOR,
        production_code="HAMLET",
        venue_code="GRAND",
        stage_code="MAIN",
        starts_at="2026-09-01T19:30",
    )
    with pytest.raises(ValidationError):  # performance is Hamlet, not Othello
        issue(house, production_code="OTHELLO", performance_id=int(performance["id"]))
    custody = issue(house, production_code=None, performance_id=int(performance["id"]))
    assert custody["production_code"] == "HAMLET"
    with pytest.raises(NotFoundError):
        issue(house, performance_id=9999)


def test_maintenance_rules(house: sqlite3.Connection) -> None:
    # A plain service does not reset the proof clock.
    record = armoury.record_maintenance(
        house,
        ACTOR,
        "PISTOL1",
        kind="service",
        on="2026-10-01",
        performed_by="Armourer",
        cost_cents=5_000,
    )
    assert record["next_due_on"] is None
    weapon = armoury.get_weapon(house, "PISTOL1")
    assert weapon["proof_due_on"] == "2027-01-15"
    assert weapon["last_maintained_on"] == "2026-10-01"
    # Open incidents block a return to service.
    incident = armoury.record_incident(
        house,
        ACTOR,
        "PISTOL1",
        kind="damage",
        occurred_at="2026-10-02T10:00",
        description="Barrel scored",
    )
    with pytest.raises(StateError):
        armoury.record_maintenance(
            house,
            ACTOR,
            "PISTOL1",
            kind="repair",
            on="2026-10-03",
            performed_by="Armourer",
        )
    held = armoury.record_maintenance(
        house,
        ACTOR,
        "PISTOL1",
        kind="repair",
        on="2026-10-03",
        performed_by="Armourer",
        outcome="quarantined",
    )
    assert held["outcome"] == "quarantined"
    with pytest.raises(StateError):  # open incidents block decommissioning
        armoury.decommission_weapon(
            house,
            ACTOR,
            "PISTOL1",
            armourer_code="ARM1",
            on="2026-10-04",
            method="destroyed",
            certificate="DC-1",
        )
    armoury.advance_incident(
        house,
        OTHER,
        int(incident["id"]),
        outcome="closed",
        on="2026-10-05",
        armourer_code="ARM1",
        note="Barrel replaced and proofed",
    )
    armoury.decommission_weapon(
        house,
        ACTOR,
        "PISTOL1",
        armourer_code="ARM1",
        on="2026-10-06",
        method="destroyed",
        certificate="DC-1",
    )
    with pytest.raises(StateError):  # irreversible
        armoury.decommission_weapon(
            house,
            ACTOR,
            "PISTOL1",
            armourer_code="ARM1",
            on="2026-10-07",
            method="destroyed",
            certificate="DC-2",
        )
    with pytest.raises(StateError):
        armoury.record_incident(
            house,
            ACTOR,
            "PISTOL1",
            kind="damage",
            occurred_at="2026-10-08T10:00",
            description="Too late",
        )


def test_store_and_incident_edge_rules(house: sqlite3.Connection) -> None:
    with pytest.raises(ValidationError):  # no backdated inspections
        armoury.inspect_store(
            house,
            ACTOR,
            "SAFE1",
            inspected_on="2026-01-01",
            inspector="Licensing",
            outcome="pass",
        )
    armoury.inspect_store(
        house,
        ACTOR,
        "SAFE1",
        inspected_on="2026-03-01",
        inspector="Licensing",
        outcome="fail",
        findings="Lock damaged",
    )
    with pytest.raises(StateError):  # nothing registers into quarantine
        armoury.register_weapon(
            house,
            ACTOR,
            code="sword1",
            kind="edged",
            store_code="SAFE1",
            serial_number="SN-9",
        )
    armoury.inspect_store(
        house,
        ACTOR,
        "SAFE1",
        inspected_on="2026-03-05",
        inspector="Licensing",
        outcome="pass",
    )
    armoury.create_store(house, ACTOR, code="safe2", name="Spare")
    armoury.inspect_store(
        house,
        ACTOR,
        "SAFE2",
        inspected_on="2026-03-05",
        inspector="Licensing",
        outcome="fail",
        findings="No alarm",
    )
    with pytest.raises(StateError):  # nor transfers into it
        armoury.transfer_weapon(
            house,
            ACTOR,
            "PISTOL1",
            to_store_code="SAFE2",
            armourer_code="ARM1",
            on="2026-03-06",
        )
    # The reporting armourer cannot close their own incident even when a
    # different CLI actor submits the closure.
    incident = armoury.record_incident(
        house,
        "Arm One",
        "PISTOL1",
        kind="damage",
        occurred_at="2026-03-07T10:00",
        description="Grip cracked",
    )
    with pytest.raises(StateError):
        armoury.advance_incident(
            house,
            OTHER,
            int(incident["id"]),
            outcome="closed",
            on="2026-03-08",
            armourer_code="ARM1",
            note="Fixed",
        )


def test_cli_json_and_exit_codes(
    run: Callable[..., int], capsys: pytest.CaptureFixture[str]
) -> None:
    assert run("armoury", "store-add", "safe1", "Main safe") == 0
    capsys.readouterr()
    assert run("--json", "armoury", "store-show", "SAFE1") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["code"] == "SAFE1" and payload["status"] == "active"
    assert run("--json", "armoury", "stock", "--by-calibre") == 0
    assert json.loads(capsys.readouterr().out) == []
    # Unknown weapon is a negative answer; missing actor is unusable input.
    assert run("armoury", "weapon-show", "NOPE") == 1
    capsys.readouterr()
    assert run("armoury", "store-add", "safe2", "Spare", actor=None) == 2
    capsys.readouterr()
    assert run("armoury", "lot-add", "lot1", "9mm", "10", "2026-02-01", "2027-02-01") == 0
    assert run("armoury", "lot-quarantine", "LOT1", "2026-03-01", "--note", "Suspect") == 0
    assert run("armoury", "lot-release", "LOT1", "2026-03-02") == 0
    assert (
        run(
            "armoury",
            "lot-write-off",
            "LOT1",
            "2026-03-03",
            "--quantity",
            "10",
            "--note",
            "Expired",
        )
        == 0
    )
    capsys.readouterr()
    assert run("--json", "armoury", "lot-show", "LOT1") == 0
    assert json.loads(capsys.readouterr().out)["status"] == "depleted"


def test_export_tables_cover_armoury() -> None:
    from cuelight.portability import EXPORT_TABLES

    for table in (
        "armoury_stores",
        "store_inspections",
        "armourers",
        "stage_weapons",
        "blank_lots",
        "weapon_custody",
        "weapon_incidents",
        "weapon_maintenance",
    ):
        assert table in EXPORT_TABLES
