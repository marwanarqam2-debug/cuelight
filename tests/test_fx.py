"""Special effects: certificates, licence limits, firing gates."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from pathlib import Path

import pytest

from cuelight import fx, people
from cuelight.db import MIGRATIONS, SCHEMA_VERSION, connect, current_version
from cuelight.errors import ConflictError, NotFoundError, StateError, ValidationError
from tests.conftest import ACTOR
from tests.test_show import add_performance, make_house


@pytest.fixture
def house(conn: sqlite3.Connection) -> sqlite3.Connection:
    make_house(conn)
    for code, name in (("pye", "Pye Operator"), ("una", "Una Uncertified"), ("sue", "Sue Safety")):
        people.add_person(
            conn,
            ACTOR,
            code=code,
            name=name,
            email=f"{code}@example.com",
            disciplines=("technician",),
        )
    fx.add_certificate(
        conn,
        ACTOR,
        person_code="PYE",
        kind="pyro",
        certificate_number="PYRO-123",
        issued_on="2026-01-01",
        expires_on="2027-01-01",
    )
    fx.add_store(
        conn,
        ACTOR,
        venue_code="GRAND",
        code="mag",
        name="Pyro Magazine",
        licence_limit_grams=5_000,
        licence_reference="LIC-9",
    )
    return conn


def installed_effect(conn: sqlite3.Connection, code: str = "flash") -> dict:
    fx.add_effect(
        conn,
        ACTOR,
        production_code="HAMLET",
        code=code,
        name="Flash pot",
        kind="pyrotechnic",
        cue_reference="LXQ 42",
    )
    fx.approve_effect(
        conn,
        ACTOR,
        "HAMLET",
        code,
        approver_code="SUE",
        approved_on="2026-09-01",
        conditions="2m exclusion zone",
    )
    return fx.set_effect_status(conn, ACTOR, "HAMLET", code, status="installed")


def test_certificate_rules(house: sqlite3.Connection) -> None:
    with pytest.raises(ConflictError):
        fx.add_certificate(
            house,
            ACTOR,
            person_code="UNA",
            kind="pyro",
            certificate_number="PYRO-123",
            issued_on="2026-01-01",
            expires_on="2027-01-01",
        )
    with pytest.raises(ValidationError):
        fx.add_certificate(
            house,
            ACTOR,
            person_code="UNA",
            kind="pyro",
            certificate_number="PYRO-9",
            issued_on="2027-01-01",
            expires_on="2026-01-01",
        )
    certs = fx.list_certificates(house, expiring_before="2027-06-01")
    assert [c["person_code"] for c in certs] == ["PYE"]


def test_effect_approval_gate(house: sqlite3.Connection) -> None:
    effect = fx.add_effect(
        house,
        ACTOR,
        production_code="HAMLET",
        code="flash",
        name="Flash pot",
        kind="pyrotechnic",
    )
    assert effect["certificate_kind"] == "pyro"
    with pytest.raises(StateError):
        fx.set_effect_status(house, ACTOR, "HAMLET", "flash", status="installed")
    with pytest.raises(StateError):
        fx.set_effect_status(house, ACTOR, "HAMLET", "flash", status="approved")
    approved = fx.approve_effect(
        house, ACTOR, "HAMLET", "flash", approver_code="SUE", approved_on="2026-09-01"
    )
    assert approved["approver_code"] == "SUE"
    with pytest.raises(ConflictError):
        fx.add_effect(
            house,
            ACTOR,
            production_code="HAMLET",
            code="flash",
            name="Again",
            kind="flame",
        )
    with pytest.raises(NotFoundError):
        fx.get_effect(house, "HAMLET", "ghost")


def test_store_licence_limit(house: sqlite3.Connection) -> None:
    installed_effect(house)
    batch = fx.add_batch(
        house,
        ACTOR,
        "HAMLET",
        "flash",
        venue_code="GRAND",
        store_code="mag",
        batch_code="B1",
        quantity=40,
        unit_grams=100,
        received_on="2026-09-01",
        expires_on="2027-03-01",
    )
    assert batch["total_grams"] == 4_000
    with pytest.raises(ConflictError):
        fx.add_batch(
            house,
            ACTOR,
            "HAMLET",
            "flash",
            venue_code="GRAND",
            store_code="mag",
            batch_code="B2",
            quantity=20,
            unit_grams=100,
            received_on="2026-09-01",
            expires_on="2027-03-01",
        )
    store = fx.get_store(house, "GRAND", "mag")
    assert store["headroom_grams"] == 1_000
    with pytest.raises(StateError):
        fx.set_store_status(house, ACTOR, "GRAND", "mag", status="closed")
    fx.set_store_status(house, ACTOR, "GRAND", "mag", status="suspended")
    with pytest.raises(StateError):
        fx.add_batch(
            house,
            ACTOR,
            "HAMLET",
            "flash",
            venue_code="GRAND",
            store_code="mag",
            batch_code="B3",
            quantity=1,
            unit_grams=10,
            received_on="2026-09-02",
            expires_on="2027-03-01",
        )


def test_firing_gates_and_stock(house: sqlite3.Connection) -> None:
    installed_effect(house)
    batch = fx.add_batch(
        house,
        ACTOR,
        "HAMLET",
        "flash",
        venue_code="GRAND",
        store_code="mag",
        batch_code="B1",
        quantity=10,
        unit_grams=100,
        received_on="2026-09-01",
        expires_on="2026-10-01",
    )
    performance = add_performance(house, "2026-09-15T19:30")
    with pytest.raises(StateError):  # operator has no pyro certificate
        fx.log_firing(
            house,
            ACTOR,
            "HAMLET",
            "flash",
            performance_id=performance,
            operator_code="UNA",
            outcome="fired",
            fired_at="2026-09-15T20:40",
            batch_id=int(batch["id"]),
            units_used=2,
        )
    with pytest.raises(ConflictError):  # batch too small
        fx.log_firing(
            house,
            ACTOR,
            "HAMLET",
            "flash",
            performance_id=performance,
            operator_code="PYE",
            outcome="fired",
            fired_at="2026-09-15T20:40",
            batch_id=int(batch["id"]),
            units_used=11,
        )
    firing = fx.log_firing(
        house,
        ACTOR,
        "HAMLET",
        "flash",
        performance_id=performance,
        operator_code="PYE",
        outcome="fired",
        fired_at="2026-09-15T20:40",
        batch_id=int(batch["id"]),
        units_used=2,
    )
    assert firing["incident_id"] is None
    assert fx.list_batches(house, production_code="HAMLET")[0]["quantity"] == 8
    with pytest.raises(ConflictError):  # already logged for this performance
        fx.log_firing(
            house,
            ACTOR,
            "HAMLET",
            "flash",
            performance_id=performance,
            operator_code="PYE",
            outcome="fired",
            fired_at="2026-09-15T20:41",
        )
    # The batch expires before the next performance: it cannot be fired.
    later = add_performance(house, "2026-10-05T19:30")
    with pytest.raises(StateError):
        fx.log_firing(
            house,
            ACTOR,
            "HAMLET",
            "flash",
            performance_id=later,
            operator_code="PYE",
            outcome="fired",
            fired_at="2026-10-05T20:40",
            batch_id=int(batch["id"]),
            units_used=1,
        )


def test_misfire_opens_incident_and_blocks(house: sqlite3.Connection) -> None:
    installed_effect(house)
    first = add_performance(house, "2026-09-15T19:30")
    firing = fx.log_firing(
        house,
        ACTOR,
        "HAMLET",
        "flash",
        performance_id=first,
        operator_code="PYE",
        outcome="misfire",
        fired_at="2026-09-15T20:40",
        notes="pot failed to ignite",
    )
    assert firing["incident_id"] is not None
    assert firing["open_incidents"] == 1
    second = add_performance(house, "2026-09-16T19:30")
    with pytest.raises(StateError):
        fx.log_firing(
            house,
            ACTOR,
            "HAMLET",
            "flash",
            performance_id=second,
            operator_code="PYE",
            outcome="fired",
            fired_at="2026-09-16T20:40",
        )
    with pytest.raises(StateError):
        fx.set_effect_status(house, ACTOR, "HAMLET", "flash", status="retired")
    incidents = fx.list_incidents(house, open_only=True)
    assert len(incidents) == 1 and incidents[0]["severity"] == "high"
    resolved = fx.resolve_incident(
        house,
        ACTOR,
        int(incidents[0]["id"]),
        resolved_on="2026-09-16",
        resolution="firing cable replaced and bench-tested",
    )
    assert resolved["resolved_on"] == "2026-09-16"
    with pytest.raises(StateError):
        fx.resolve_incident(
            house,
            ACTOR,
            int(incidents[0]["id"]),
            resolved_on="2026-09-17",
            resolution="again",
        )
    fx.log_firing(
        house,
        ACTOR,
        "HAMLET",
        "flash",
        performance_id=second,
        operator_code="PYE",
        outcome="fired",
        fired_at="2026-09-16T20:40",
    )
    effect = fx.get_effect(house, "HAMLET", "flash")
    assert effect["firings"] == 2 and effect["misfires"] == 1


def test_expired_certificate_does_not_count(house: sqlite3.Connection) -> None:
    fx.add_certificate(
        house,
        ACTOR,
        person_code="UNA",
        kind="pyro",
        certificate_number="PYRO-OLD",
        issued_on="2024-01-01",
        expires_on="2025-01-01",
    )
    installed_effect(house)
    performance = add_performance(house, "2026-09-15T19:30")
    with pytest.raises(StateError):
        fx.log_firing(
            house,
            ACTOR,
            "HAMLET",
            "flash",
            performance_id=performance,
            operator_code="UNA",
            outcome="fired",
            fired_at="2026-09-15T20:40",
        )


def test_plan_and_compliance(house: sqlite3.Connection) -> None:
    installed_effect(house)
    fx.add_batch(
        house,
        ACTOR,
        "HAMLET",
        "flash",
        venue_code="GRAND",
        store_code="mag",
        batch_code="OLD",
        quantity=3,
        unit_grams=100,
        received_on="2026-01-01",
        expires_on="2026-06-01",
    )
    plan = fx.production_plan(house, "HAMLET", as_of="2026-09-15")
    assert plan["installed"] == 1
    assert plan["units_in_stock"] == 3
    assert len(plan["expiring_batches"]) == 1
    assert plan["certified_operators"] == {"PYE": ["pyro"]}
    report = fx.compliance_report(house, as_of="2026-09-15")
    assert report["stores_over_licence"] == []
    assert len(report["expired_batches_in_stock"]) == 1
    assert report["open_incidents"] == []


def test_cli_round_trip(run: Callable[..., int], capsys: pytest.CaptureFixture[str]) -> None:
    assert run("venue", "add", "GRAND", "Grand Theatre") == 0
    assert run("stage", "add", "GRAND", "MAIN", "Main House") == 0
    assert run("section", "add", "GRAND", "MAIN", "STALLS", "Stalls") == 0
    assert run("seat", "add-row", "GRAND", "MAIN", "STALLS", "A", "10") == 0
    assert run("production", "add", "HAMLET", "Hamlet") == 0
    assert run("production", "status", "HAMLET", "approved") == 0
    assert run("person", "add", "PYE", "Pye Operator", "pye@example.com") == 0
    assert run("person", "add", "SUE", "Sue Safety", "sue@example.com") == 0
    assert run("fx", "certificate-add", "PYE", "pyro", "PYRO-123", "2026-01-01", "2027-01-01") == 0
    assert run("fx", "certificate-list") == 0
    assert (
        run("fx", "store-add", "GRAND", "MAG", "Pyro Magazine", "5000", "--licence", "LIC-9") == 0
    )
    assert run("fx", "store-list", "--venue", "GRAND") == 0
    assert (
        run("fx", "effect-add", "HAMLET", "FLASH", "Flash pot", "pyrotechnic", "--cue", "LXQ 42")
        == 0
    )
    assert (
        run(
            "fx",
            "effect-approve",
            "HAMLET",
            "FLASH",
            "SUE",
            "2026-09-01",
            "--conditions",
            "2m exclusion zone",
        )
        == 0
    )
    assert run("fx", "effect-status", "HAMLET", "FLASH", "installed") == 0
    assert (
        run(
            "fx",
            "batch-add",
            "HAMLET",
            "FLASH",
            "GRAND",
            "MAG",
            "B1",
            "10",
            "100",
            "2026-09-01",
            "2027-03-01",
        )
        == 0
    )
    assert run("fx", "batch-list", "--production", "HAMLET") == 0
    assert run("ticketclass", "add", "HAMLET", "STANDARD", "Standard", "50.00") == 0
    assert run("performance", "add", "HAMLET", "GRAND", "MAIN", "2026-09-15T19:30") == 0
    assert (
        run(
            "fx",
            "firing-log",
            "HAMLET",
            "FLASH",
            "1",
            "PYE",
            "fired",
            "2026-09-15T20:40",
            "--batch",
            "1",
            "--units",
            "2",
        )
        == 0
    )
    assert run("fx", "firing-list", "--production", "HAMLET") == 0
    assert run("fx", "effect-show", "HAMLET", "FLASH") == 0
    assert run("fx", "effect-list", "--production", "HAMLET") == 0
    assert run("fx", "plan", "HAMLET", "2026-09-15") == 0
    assert "1 installed" in capsys.readouterr().out
    assert run("fx", "compliance", "2026-09-15") == 0
    assert run("fx", "incident-list", "--open") == 0
    assert run("fx", "store-status", "GRAND", "MAG", "suspended") == 0


def test_migration_from_schema_44(tmp_path: Path) -> None:
    path = tmp_path / "old.db"
    raw = sqlite3.connect(path, isolation_level=None)
    for number, script in MIGRATIONS:
        if number > 44:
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
        assert current_version(conn) == SCHEMA_VERSION >= 45
        tables = {
            row["name"]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            ).fetchall()
        }
        assert {
            "fx_certificates",
            "fx_stores",
            "fx_effects",
            "fx_batches",
            "fx_firings",
            "fx_incidents",
        } <= tables
    finally:
        conn.close()
