"""Cloakroom: points, deposits, lost tickets, lost property, disposal."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable
from pathlib import Path

import pytest

from cuelight import boxoffice, cloakroom, portability, productions, venues
from cuelight.db import MIGRATIONS, SCHEMA_VERSION, connect, current_version
from cuelight.errors import ConflictError, NotFoundError, StateError, ValidationError
from tests.conftest import ACTOR

EVENING = "2026-08-14T19:05"


@pytest.fixture
def house(conn: sqlite3.Connection) -> sqlite3.Connection:
    venues.add_venue(conn, ACTOR, code="grand", name="Grand Theatre")
    venues.add_venue(conn, ACTOR, code="studio", name="Studio")
    venues.add_stage(conn, ACTOR, venue_code="GRAND", code="main", name="Main")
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
    productions.set_production_status(conn, ACTOR, "HAMLET", "approved")
    cloakroom.add_point(
        conn,
        ACTOR,
        "GRAND",
        code="main",
        name="Main cloakroom",
        capacity_items=10,
        safe_capacity=2,
        fee_cents=200,
        valuables_fee_cents=500,
        lost_ticket_surcharge_cents=300,
        storage_fee_cents_per_day=100,
        storage_cap_cents=1000,
    )
    return conn


def deposit(conn: sqlite3.Connection, ticket: str = "T1", **overrides: object) -> dict:
    values: dict[str, object] = {
        "ticket_code": ticket,
        "category": "coat",
        "deposited_at": EVENING,
    }
    values.update(overrides)
    return cloakroom.deposit(conn, ACTOR, "GRAND", "MAIN", **values)  # type: ignore[arg-type]


def test_point_creation_and_fees(house: sqlite3.Connection) -> None:
    point = cloakroom.get_point(house, "GRAND", "MAIN")
    assert point["capacity_items"] == 10
    assert point["items_free"] == 10
    with pytest.raises(ConflictError):
        cloakroom.add_point(house, ACTOR, "GRAND", code="main", name="dup", capacity_items=5)
    with pytest.raises(ValidationError):  # storage fee without a cap
        cloakroom.add_point(
            house,
            ACTOR,
            "GRAND",
            code="x",
            name="x",
            capacity_items=5,
            storage_fee_cents_per_day=100,
        )
    with pytest.raises(ValidationError):  # safe bigger than the rail
        cloakroom.add_point(
            house, ACTOR, "GRAND", code="x", name="x", capacity_items=5, safe_capacity=6
        )
    assert len(cloakroom.list_points(house, "GRAND")) == 1
    with pytest.raises(NotFoundError):
        cloakroom.get_point(house, "GRAND", "ZZ")


def test_deposit_capacity_safe_and_ticket_rules(house: sqlite3.Connection) -> None:
    first = deposit(house, item_count=2, owner_name="A. Patron")
    assert first["fee_cents"] == 400
    assert first["status"] == "deposited"
    with pytest.raises(ConflictError):  # ticket already open
        deposit(house)
    valuables = deposit(house, "T2", category="valuables", item_count=2)
    assert valuables["fee_cents"] == 1000
    with pytest.raises(ConflictError):  # safe full
        deposit(house, "T3", category="valuables")
    with pytest.raises(ConflictError):  # rail full: 4 stored + 7 > 10
        deposit(house, "T4", item_count=7)
    point = cloakroom.get_point(house, "GRAND", "MAIN")
    assert point["items_stored"] == 4
    assert point["safe_items_stored"] == 2
    assert point["open_deposits"] == 2
    with pytest.raises(StateError):  # cannot close holding deposits
        cloakroom.set_point_status(house, ACTOR, "GRAND", "MAIN", "closed")
    assert len(cloakroom.list_deposits(house, "GRAND", "MAIN", status="deposited")) == 2


def test_collect_and_ticket_reuse(house: sqlite3.Connection) -> None:
    deposit(house)
    with pytest.raises(NotFoundError):
        cloakroom.collect(house, ACTOR, "GRAND", "MAIN", "ZZ", collected_at="2026-08-14T22:00")
    with pytest.raises(ValidationError):  # before deposit
        cloakroom.collect(house, ACTOR, "GRAND", "MAIN", "T1", collected_at="2026-08-14T18:00")
    done = cloakroom.collect(house, ACTOR, "GRAND", "MAIN", "T1", collected_at="2026-08-14T22:20")
    assert done["status"] == "collected"
    assert done["total_due_cents"] == 200
    again = deposit(house)  # ticket number reusable once collected
    assert again["id"] != done["id"]
    cloakroom.collect(house, ACTOR, "GRAND", "MAIN", "T1", collected_at="2026-08-14T23:00")
    closed = cloakroom.set_point_status(house, ACTOR, "GRAND", "MAIN", "closed")
    assert closed["status"] == "closed"
    with pytest.raises(StateError):
        deposit(house, "T9")
    with pytest.raises(StateError):
        cloakroom.set_point_status(house, ACTOR, "GRAND", "MAIN", "closed")


def test_valuables_need_id_check(house: sqlite3.Connection) -> None:
    deposit(house, "T2", category="valuables")
    with pytest.raises(ValidationError):
        cloakroom.collect(house, ACTOR, "GRAND", "MAIN", "T2", collected_at="2026-08-14T22:00")
    done = cloakroom.collect(
        house,
        ACTOR,
        "GRAND",
        "MAIN",
        "T2",
        collected_at="2026-08-14T22:00",
        id_check_note="driving licence seen",
    )
    assert done["id_check_note"] == "driving licence seen"


def test_deposit_performance_venue_check(house: sqlite3.Connection) -> None:
    perf = boxoffice.add_performance(
        house,
        ACTOR,
        production_code="HAMLET",
        venue_code="GRAND",
        stage_code="MAIN",
        starts_at="2026-08-14T19:30",
    )
    linked = deposit(house, performance_id=int(perf["id"]))
    assert linked["performance_id"] == perf["id"]
    cloakroom.add_point(house, ACTOR, "STUDIO", code="main", name="Studio", capacity_items=5)
    with pytest.raises(ValidationError):
        cloakroom.deposit(
            house,
            ACTOR,
            "STUDIO",
            "MAIN",
            ticket_code="S1",
            category="coat",
            performance_id=int(perf["id"]),
            deposited_at=EVENING,
        )


def test_lost_ticket_flow(house: sqlite3.Connection) -> None:
    made = deposit(house)
    claim = cloakroom.lost_ticket_claim(
        house,
        "Fay Front",
        "GRAND",
        "MAIN",
        "T1",
        claimant_name="A. Patron",
        description="black wool coat",
    )
    assert claim["status"] == "lost_ticket_claim"
    with pytest.raises(StateError):  # not yet approved
        cloakroom.collect(house, ACTOR, "GRAND", "MAIN", "T1", collected_at="2026-08-14T22:00")
    with pytest.raises(StateError):  # taker cannot approve
        cloakroom.decide_lost_ticket(
            house, ACTOR, int(made["id"]), approve=True, manager="Fay Front"
        )
    with pytest.raises(StateError):  # claimant cannot approve
        cloakroom.decide_lost_ticket(
            house, ACTOR, int(made["id"]), approve=True, manager="A. Patron"
        )
    approved = cloakroom.decide_lost_ticket(
        house, ACTOR, int(made["id"]), approve=True, manager="M. Manager"
    )
    assert approved["surcharge_cents"] == 300
    done = cloakroom.collect(house, ACTOR, "GRAND", "MAIN", "T1", collected_at="2026-08-14T22:30")
    assert done["total_due_cents"] == 500
    money = cloakroom.money_report(house)
    assert money["collected_surcharge_cents"] == 300


def test_lost_ticket_rejected_returns_to_rail(house: sqlite3.Connection) -> None:
    made = deposit(house)
    cloakroom.lost_ticket_claim(
        house,
        ACTOR,
        "GRAND",
        "MAIN",
        "T1",
        claimant_name="Someone Else",
        description="a coat, probably",
    )
    rejected = cloakroom.decide_lost_ticket(
        house, ACTOR, int(made["id"]), approve=False, manager="M. Manager"
    )
    assert rejected["status"] == "deposited"
    with pytest.raises(StateError):
        cloakroom.decide_lost_ticket(
            house, ACTOR, int(made["id"]), approve=True, manager="M. Manager"
        )
    with pytest.raises(NotFoundError):
        cloakroom.lost_ticket_claim(
            house,
            ACTOR,
            "GRAND",
            "MAIN",
            "ZZ",
            claimant_name="X",
            description="y",
        )


def test_sweep_storage_and_aging(house: sqlite3.Connection) -> None:
    deposit(house)
    deposit(house, "T2", deposited_at="2026-08-14T23:30")
    result = cloakroom.sweep_uncollected(house, ACTOR, as_of="2026-08-15T09:00")
    assert result["swept"] == 1  # only the 19:05 deposit is over 12h old
    assert result["uncollected_deposits"] == 1
    aging = cloakroom.aging_report(house, as_of="2026-08-17T09:00")
    assert aging["uncollected"] == 1
    assert aging["deposits"][0]["accrued_storage_cents"] == 300  # 3 days x 100
    done = cloakroom.collect(house, ACTOR, "GRAND", "MAIN", "T1", collected_at="2026-08-17T10:00")
    assert done["storage_fee_cents"] == 300
    assert done["total_due_cents"] == 500
    # Cap: a very late collection never exceeds the cap.
    cloakroom.sweep_uncollected(house, ACTOR, as_of="2026-09-01T09:00")
    late = cloakroom.collect(house, ACTOR, "GRAND", "MAIN", "T2", collected_at="2026-09-01T10:00")
    assert late["storage_fee_cents"] == 1000


def test_found_cash_two_counters(house: sqlite3.Connection) -> None:
    with pytest.raises(ValidationError):  # cash needs an amount
        cloakroom.record_found(
            house,
            ACTOR,
            "GRAND",
            code="lp1",
            category="cash",
            description="wallet",
            found_on="2026-08-14",
            cash_verified_by="V. Verifier",
        )
    with pytest.raises(StateError):  # verifier must differ from recorder
        cloakroom.record_found(
            house,
            ACTOR,
            "GRAND",
            code="lp1",
            category="cash",
            description="wallet",
            found_on="2026-08-14",
            cash_cents=4750,
            cash_verified_by=ACTOR,
        )
    with pytest.raises(ValidationError):  # cash amount on a non-cash item
        cloakroom.record_found(
            house,
            ACTOR,
            "GRAND",
            code="lp2",
            category="umbrella",
            description="red umbrella",
            found_on="2026-08-14",
            cash_cents=100,
        )
    item = cloakroom.record_found(
        house,
        ACTOR,
        "GRAND",
        code="lp1",
        category="cash",
        description="brown wallet, notes only",
        found_on="2026-08-14",
        finder_name="Usher Uma",
        stage_code="MAIN",
        cash_cents=4750,
        cash_verified_by="V. Verifier",
    )
    assert item["retention_until"] == "2026-11-12"  # 90 days
    with pytest.raises(ConflictError):
        cloakroom.record_found(
            house,
            ACTOR,
            "GRAND",
            code="lp1",
            category="other",
            description="dup",
            found_on="2026-08-14",
        )
    inventory = cloakroom.inventory_report(house, as_of="2026-08-20")
    assert inventory["cash_held_cents"] == 4750
    assert inventory["stored_by_category"] == {"cash": 1}


def test_retention_by_category(house: sqlite3.Connection) -> None:
    docs = cloakroom.record_found(
        house,
        ACTOR,
        "GRAND",
        code="lp-doc",
        category="documents",
        description="passport",
        found_on="2026-08-14",
    )
    assert docs["retention_until"] == "2026-08-21"
    food = cloakroom.record_found(
        house,
        ACTOR,
        "GRAND",
        code="lp-food",
        category="perishable",
        description="sandwich",
        found_on="2026-08-14",
    )
    assert food["retention_until"] == "2026-08-15"
    assert len(cloakroom.list_found(house, status="stored", venue_code="GRAND")) == 2
    assert len(cloakroom.list_found(house, category="documents")) == 1


def test_claim_release_cash_exact(house: sqlite3.Connection) -> None:
    cloakroom.record_found(
        house,
        ACTOR,
        "GRAND",
        code="lp1",
        category="cash",
        description="brown wallet",
        found_on="2026-08-14",
        cash_cents=4750,
        cash_verified_by="V. Verifier",
    )
    claim = cloakroom.add_claim(
        house,
        ACTOR,
        "LP1",
        claimant_name="A. Patron",
        proof_description="brown wallet, gym card inside",
        id_reference="DL-1234",
    )
    with pytest.raises(ConflictError):  # one live claim
        cloakroom.add_claim(
            house,
            ACTOR,
            "LP1",
            claimant_name="B. Other",
            proof_description="mine",
            id_reference="X",
        )
    with pytest.raises(StateError):  # not approved yet
        cloakroom.release_claim(house, ACTOR, int(claim["id"]), released_on="2026-08-15")
    with pytest.raises(StateError):  # claimant cannot decide
        cloakroom.decide_claim(
            house,
            ACTOR,
            int(claim["id"]),
            approve=True,
            decided_by="A. Patron",
            decided_on="2026-08-15",
        )
    cloakroom.decide_claim(
        house,
        ACTOR,
        int(claim["id"]),
        approve=True,
        decided_by="M. Manager",
        decided_on="2026-08-15",
    )
    released = cloakroom.release_claim(house, ACTOR, int(claim["id"]), released_on="2026-08-15")
    assert released["cash_released_cents"] == 4750
    assert cloakroom.get_found(house, "LP1")["status"] == "claimed"
    with pytest.raises(StateError):  # claimed item cannot be claimed again
        cloakroom.add_claim(
            house, ACTOR, "LP1", claimant_name="C", proof_description="x", id_reference="y"
        )
    money = cloakroom.money_report(house)
    assert money["cash_released_cents"] == 4750
    assert len(cloakroom.list_claims(house, status="released")) == 1


def test_claim_rejected_frees_item(house: sqlite3.Connection) -> None:
    cloakroom.record_found(
        house,
        ACTOR,
        "GRAND",
        code="lp1",
        category="umbrella",
        description="red umbrella",
        found_on="2026-08-14",
    )
    claim = cloakroom.add_claim(
        house,
        ACTOR,
        "LP1",
        claimant_name="Wrong Person",
        proof_description="an umbrella",
        id_reference="X",
    )
    cloakroom.decide_claim(
        house,
        ACTOR,
        int(claim["id"]),
        approve=False,
        decided_by="M. Manager",
        decided_on="2026-08-15",
    )
    second = cloakroom.add_claim(
        house,
        ACTOR,
        "LP1",
        claimant_name="Right Person",
        proof_description="red umbrella, broken spoke",
        id_reference="Y",
    )
    assert second["status"] == "pending"
    with pytest.raises(NotFoundError):
        cloakroom.get_claim(house, 999)


def test_disposal_rules(house: sqlite3.Connection) -> None:
    cloakroom.record_found(
        house,
        ACTOR,
        "GRAND",
        code="lp1",
        category="clothing",
        description="wool scarf",
        found_on="2026-08-14",
    )
    with pytest.raises(StateError):  # retention not elapsed (30 days)
        cloakroom.dispose(
            house,
            ACTOR,
            "LP1",
            method="donate",
            approver="M. Manager",
            disposed_on="2026-08-20",
        )
    with pytest.raises(StateError):  # approver is the recorder
        cloakroom.dispose(
            house,
            ACTOR,
            "LP1",
            method="donate",
            approver=ACTOR,
            disposed_on="2026-09-20",
        )
    with pytest.raises(ValidationError):  # proceeds only on auction
        cloakroom.dispose(
            house,
            ACTOR,
            "LP1",
            method="donate",
            approver="M. Manager",
            disposed_on="2026-09-20",
            proceeds_cents=100,
        )
    done = cloakroom.dispose(
        house,
        ACTOR,
        "LP1",
        method="donate",
        approver="M. Manager",
        disposed_on="2026-09-20",
    )
    assert done["status"] == "donated"
    with pytest.raises(StateError):
        cloakroom.dispose(
            house,
            ACTOR,
            "LP1",
            method="destroy",
            approver="M. Manager",
            disposed_on="2026-09-21",
        )


def test_disposal_method_restrictions(house: sqlite3.Connection) -> None:
    cloakroom.record_found(
        house,
        ACTOR,
        "GRAND",
        code="lp-doc",
        category="documents",
        description="passport",
        found_on="2026-08-14",
    )
    with pytest.raises(ValidationError):
        cloakroom.dispose(
            house,
            ACTOR,
            "LP-DOC",
            method="donate",
            approver="M. Manager",
            disposed_on="2026-08-22",
        )
    returned = cloakroom.dispose(
        house,
        ACTOR,
        "LP-DOC",
        method="return_to_authority",
        approver="M. Manager",
        disposed_on="2026-08-22",
    )
    assert returned["status"] == "disposed"
    cloakroom.record_found(
        house,
        ACTOR,
        "GRAND",
        code="lp-cash",
        category="cash",
        description="envelope of notes",
        found_on="2026-08-14",
        cash_cents=1000,
        cash_verified_by="V. Verifier",
    )
    with pytest.raises(ValidationError):
        cloakroom.dispose(
            house,
            ACTOR,
            "LP-CASH",
            method="auction",
            approver="M. Manager",
            disposed_on="2026-12-01",
            proceeds_cents=1000,
        )
    cloakroom.record_found(
        house,
        ACTOR,
        "GRAND",
        code="lp-phone",
        category="electronics",
        description="phone, cracked screen",
        found_on="2026-08-14",
    )
    with pytest.raises(ValidationError):  # auction needs proceeds
        cloakroom.dispose(
            house,
            ACTOR,
            "LP-PHONE",
            method="auction",
            approver="M. Manager",
            disposed_on="2026-11-01",
        )
    sold = cloakroom.dispose(
        house,
        ACTOR,
        "LP-PHONE",
        method="auction",
        approver="M. Manager",
        disposed_on="2026-11-01",
        proceeds_cents=2500,
    )
    assert sold["proceeds_cents"] == 2500
    assert cloakroom.money_report(house)["auction_proceeds_cents"] == 2500


def test_disposal_blocked_by_live_claim_and_overdue(house: sqlite3.Connection) -> None:
    cloakroom.record_found(
        house,
        ACTOR,
        "GRAND",
        code="lp1",
        category="umbrella",
        description="red umbrella",
        found_on="2026-08-14",
    )
    cloakroom.add_claim(
        house,
        ACTOR,
        "LP1",
        claimant_name="A. Patron",
        proof_description="red, broken spoke",
        id_reference="X",
    )
    with pytest.raises(StateError):
        cloakroom.dispose(
            house,
            ACTOR,
            "LP1",
            method="donate",
            approver="M. Manager",
            disposed_on="2026-09-01",
        )
    inventory = cloakroom.inventory_report(house, as_of="2026-09-01")
    assert inventory["overdue_count"] == 1
    assert inventory["overdue_disposal"][0]["code"] == "LP1"
    occupancy = cloakroom.occupancy_report(house, "GRAND")
    assert occupancy["capacity_items"] == 10


def test_cli_round_trip(run: Callable[..., int], capsys: pytest.CaptureFixture[str]) -> None:
    assert run("venue", "add", "grand", "Grand") == 0
    capsys.readouterr()
    assert (
        run(
            "cloakroom",
            "point-add",
            "GRAND",
            "main",
            "Main cloakroom",
            "50",
            "--safe-capacity",
            "5",
            "--fee",
            "2.00",
            "--valuables-fee",
            "5.00",
            "--surcharge",
            "3.00",
            "--storage-per-day",
            "1.00",
            "--storage-cap",
            "10.00",
        )
        == 0
    )
    assert run("cloakroom", "points", "GRAND") == 0
    assert (
        run(
            "cloakroom",
            "deposit",
            "GRAND",
            "MAIN",
            "T1",
            "coat",
            EVENING,
            "--owner",
            "A. Patron",
        )
        == 0
    )
    assert run("cloakroom", "deposits", "GRAND", "MAIN") == 0
    assert run("cloakroom", "collect", "GRAND", "MAIN", "T1", "2026-08-14T22:20") == 0
    assert run("cloakroom", "sweep", "2026-08-15T09:00") == 0
    assert run("cloakroom", "aging", "2026-08-15T09:00") == 0
    assert (
        run("cloakroom", "found-add", "GRAND", "lp1", "umbrella", "red umbrella", "2026-08-14") == 0
    )
    assert run("cloakroom", "found", "--status", "stored") == 0
    assert run("cloakroom", "found-show", "LP1") == 0
    assert run("cloakroom", "claim-add", "LP1", "A. Patron", "red, broken spoke", "DL-1") == 0
    assert run("cloakroom", "claims") == 0
    assert run("cloakroom", "claim-decide", "1", "approve", "M. Manager", "2026-08-15") == 0
    assert run("cloakroom", "claim-release", "1", "2026-08-15") == 0
    assert run("cloakroom", "occupancy", "GRAND") == 0
    assert run("cloakroom", "inventory", "2026-08-20") == 0
    assert run("cloakroom", "money") == 0
    out = capsys.readouterr().out
    assert "MAIN" in out
    assert run("--json", "cloakroom", "money") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["collected_fee_cents"] == 200
    assert run("cloakroom", "collect", "GRAND", "MAIN", "ZZ", "2026-08-14T22:00") == 1


def test_export_round_trip(house: sqlite3.Connection, tmp_path: Path) -> None:
    deposit(house)
    cloakroom.record_found(
        house,
        ACTOR,
        "GRAND",
        code="lp1",
        category="umbrella",
        description="red umbrella",
        found_on="2026-08-14",
    )
    document = portability.build_export(house)
    assert document["counts"]["cloakroom_points"] == 1
    assert document["counts"]["cloakroom_deposits"] == 1
    assert document["counts"]["lost_property_items"] == 1
    other = connect(tmp_path / "fresh.db")
    try:
        result = portability.import_document(other, ACTOR, document)
        assert result["skipped_total"] == 0
        assert cloakroom.get_point(other, "GRAND", "MAIN")["open_deposits"] == 1
    finally:
        other.close()


def test_migration_from_schema_61(tmp_path: Path) -> None:
    path = tmp_path / "old.db"
    raw = sqlite3.connect(path, isolation_level=None)
    for number, script in MIGRATIONS:
        if number > 61:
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
        assert current_version(conn) == SCHEMA_VERSION >= 62
        tables = {
            row["name"]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            ).fetchall()
        }
        assert {
            "cloakroom_points",
            "cloakroom_deposits",
            "lost_property_items",
            "lost_property_claims",
        } <= tables
        assert conn.execute("SELECT code FROM venues").fetchone()["code"] == "GRAND"
    finally:
        conn.close()
