"""Maintenance: assets, contract coverage, work orders, compliance."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable

import pytest

from cuelight import maintenance
from cuelight.errors import ConflictError, NotFoundError, StateError, ValidationError
from tests.conftest import ACTOR
from tests.test_show import make_house


@pytest.fixture
def house(conn: sqlite3.Connection) -> sqlite3.Connection:
    make_house(conn)
    maintenance.add_asset(
        conn,
        ACTOR,
        "GRAND",
        code="AHU1",
        name="Air handling unit 1",
        category="hvac",
        location="Roof",
        installed_on="2024-01-15",
        service_interval_days=180,
        last_serviced_on="2026-03-01",
        criticality="high",
        replacement_cents=2_500_000,
    )
    maintenance.add_asset(
        conn,
        ACTOR,
        "GRAND",
        code="FIRE1",
        name="Fire alarm panel",
        category="fire",
        installed_on="2023-06-01",
        service_interval_days=365,
        last_serviced_on="2025-09-10",
        criticality="safety",
    )
    return conn


def test_asset_rules_and_due_dates(house: sqlite3.Connection) -> None:
    conn = house
    ahu = maintenance.get_asset(conn, "GRAND", "AHU1")
    assert ahu["next_due_on"] == "2026-08-28"
    assert maintenance.get_asset(conn, "GRAND", "FIRE1")["next_due_on"] == "2026-09-10"
    with pytest.raises(ConflictError):
        maintenance.add_asset(conn, ACTOR, "GRAND", code="AHU1", name="Again", category="hvac")
    with pytest.raises(ValidationError):  # serviced before installed
        maintenance.add_asset(
            conn,
            ACTOR,
            "GRAND",
            code="X1",
            name="X",
            category="lift",
            installed_on="2026-01-01",
            last_serviced_on="2025-01-01",
        )
    with pytest.raises(NotFoundError):
        maintenance.get_asset(conn, "GRAND", "NOPE")
    # Installed but never serviced: due one interval after installation.
    lift = maintenance.add_asset(
        conn,
        ACTOR,
        "GRAND",
        code="LIFT1",
        name="Stage lift",
        category="lift",
        installed_on="2026-01-01",
        service_interval_days=90,
    )
    assert lift["next_due_on"] == "2026-04-01"
    assert [a["code"] for a in maintenance.list_assets(conn, "GRAND")] == [
        "LIFT1",
        "AHU1",
        "FIRE1",
    ]


def test_service_rolls_due_and_fail_does_not(house: sqlite3.Connection) -> None:
    conn = house
    serviced = maintenance.record_service(
        conn,
        ACTOR,
        "GRAND",
        "AHU1",
        serviced_on="2026-08-20",
        contractor="CoolAir",
        cost_cents=45_000,
        certificate_ref="CA-9",
    )
    assert serviced["charged_cents"] == 45_000
    assert serviced["covered_by_contract"] is False
    assert serviced["last_serviced_on"] == "2026-08-20"
    assert serviced["next_due_on"] == "2027-02-16"
    failed = maintenance.record_service(
        conn,
        ACTOR,
        "GRAND",
        "FIRE1",
        serviced_on="2026-09-05",
        contractor="SafeCo",
        result="fail",
        cost_cents=10_000,
    )
    assert failed["next_due_on"] == "2026-09-10"  # clock not reset
    history = maintenance.list_services(conn, "GRAND", "AHU1")
    assert len(history) == 1
    assert history[0]["certificate_ref"] == "CA-9"
    maintenance.set_asset_status(conn, ACTOR, "GRAND", "AHU1", "retired")
    with pytest.raises(StateError):
        maintenance.record_service(conn, ACTOR, "GRAND", "AHU1", serviced_on="2026-09-01")


def test_contract_coverage_visits(house: sqlite3.Connection) -> None:
    conn = house
    contract = maintenance.add_contract(
        conn,
        ACTOR,
        "GRAND",
        code="HVAC26",
        contractor="CoolAir",
        category="hvac",
        starts_on="2026-01-01",
        ends_on="2026-12-31",
        annual_cents=300_000,
        visits_included=2,
        response_hours=24,
    )
    assert contract["visits_remaining"] == 2
    first = maintenance.record_service(
        conn,
        ACTOR,
        "GRAND",
        "AHU1",
        serviced_on="2026-08-20",
        contractor="CoolAir",
        cost_cents=45_000,
    )
    assert first["covered_by_contract"] is True
    assert first["charged_cents"] == 0
    second = maintenance.record_service(
        conn,
        ACTOR,
        "GRAND",
        "AHU1",
        serviced_on="2026-11-01",
        contractor="CoolAir",
        cost_cents=45_000,
    )
    assert second["covered_by_contract"] is True
    third = maintenance.record_service(
        conn,
        ACTOR,
        "GRAND",
        "AHU1",
        serviced_on="2026-12-01",
        contractor="CoolAir",
        cost_cents=45_000,
    )
    assert third["covered_by_contract"] is False  # visits exhausted
    assert third["charged_cents"] == 45_000
    view = maintenance.get_contract(conn, "GRAND", "HVAC26")
    assert view["visits_used"] == 2
    assert view["visits_remaining"] == 0
    # Outside the term there is no coverage either.
    later = maintenance.record_service(
        conn,
        ACTOR,
        "GRAND",
        "AHU1",
        serviced_on="2027-02-01",
        contractor="CoolAir",
        cost_cents=45_000,
    )
    assert later["contract_code"] is None
    with pytest.raises(ConflictError):
        maintenance.add_contract(
            conn,
            ACTOR,
            "GRAND",
            code="HVAC26",
            contractor="X",
            category="hvac",
            starts_on="2027-01-01",
            ends_on="2027-12-31",
        )


def test_work_order_lifecycle(house: sqlite3.Connection) -> None:
    conn = house
    order = maintenance.add_work_order(
        conn,
        ACTOR,
        "GRAND",
        title="AHU belt squealing",
        reported_on="2026-08-01",
        asset_code="AHU1",
        priority="high",
        estimated_cents=20_000,
    )
    assert order["status"] == "open"
    order_id = int(order["id"])
    with pytest.raises(StateError):  # open cannot complete directly
        maintenance.set_work_order_status(conn, ACTOR, order_id, "completed", on="2026-08-02")
    with pytest.raises(ValidationError):  # scheduling needs a date
        maintenance.set_work_order_status(conn, ACTOR, order_id, "scheduled")
    scheduled = maintenance.set_work_order_status(
        conn, ACTOR, order_id, "scheduled", scheduled_on="2026-08-05"
    )
    assert scheduled["scheduled_on"] == "2026-08-05"
    maintenance.set_work_order_status(conn, ACTOR, order_id, "in_progress")
    maintenance.set_work_order_status(conn, ACTOR, order_id, "on_hold")
    maintenance.set_work_order_status(conn, ACTOR, order_id, "in_progress")
    done = maintenance.set_work_order_status(
        conn,
        ACTOR,
        order_id,
        "completed",
        on="2026-08-06",
        actual_cents=23_500,
        downtime_minutes=90,
    )
    assert done["status"] == "completed"
    assert done["variance_cents"] == 3_500
    assert done["downtime_minutes"] == 90
    with pytest.raises(StateError):  # terminal
        maintenance.set_work_order_status(conn, ACTOR, order_id, "cancelled")
    with pytest.raises(NotFoundError):
        maintenance.get_work_order(conn, 999)
    with pytest.raises(ValidationError):  # planned needs an asset
        maintenance.add_work_order(
            conn,
            ACTOR,
            "GRAND",
            title="Annual service",
            kind="planned",
            reported_on="2026-08-01",
        )


def test_planned_completion_writes_service(house: sqlite3.Connection) -> None:
    conn = house
    maintenance.add_contract(
        conn,
        ACTOR,
        "GRAND",
        code="FIRE26",
        contractor="SafeCo",
        category="fire",
        starts_on="2026-01-01",
        ends_on="2026-12-31",
        visits_included=1,
    )
    order = maintenance.add_work_order(
        conn,
        ACTOR,
        "GRAND",
        title="Annual fire inspection",
        kind="inspection",
        reported_on="2026-08-15",
        asset_code="FIRE1",
        scheduled_on="2026-09-01",
        contractor="SafeCo",
        estimated_cents=30_000,
    )
    assert order["status"] == "scheduled"
    maintenance.set_work_order_status(conn, ACTOR, int(order["id"]), "in_progress")
    done = maintenance.set_work_order_status(
        conn,
        ACTOR,
        int(order["id"]),
        "completed",
        on="2026-09-01",
        actual_cents=30_000,
        certificate_ref="FIRE-CERT-1",
    )
    assert done["actual_cents"] == 0  # covered by the contract visit
    assert done["service"]["covered_by_contract"] is True
    asset = maintenance.get_asset(conn, "GRAND", "FIRE1")
    assert asset["last_serviced_on"] == "2026-09-01"
    assert asset["next_due_on"] == "2027-09-01"
    history = maintenance.list_services(conn, "GRAND", "FIRE1")
    assert history[0]["work_order_id"] == order["id"]
    assert history[0]["certificate_ref"] == "FIRE-CERT-1"


def test_reports(house: sqlite3.Connection) -> None:
    conn = house
    maintenance.record_service(
        conn,
        ACTOR,
        "GRAND",
        "AHU1",
        serviced_on="2026-08-20",
        contractor="CoolAir",
        cost_cents=45_000,
    )
    urgent = maintenance.add_work_order(
        conn,
        ACTOR,
        "GRAND",
        title="No heating",
        reported_on="2026-08-25",
        priority="urgent",
        estimated_cents=50_000,
    )
    maintenance.add_work_order(
        conn,
        ACTOR,
        "GRAND",
        title="Paint dock door",
        reported_on="2026-08-01",
        priority="low",
        estimated_cents=10_000,
    )
    reactive = maintenance.add_work_order(
        conn,
        ACTOR,
        "GRAND",
        title="Burst pipe",
        reported_on="2026-08-10",
        estimated_cents=80_000,
    )
    maintenance.set_work_order_status(conn, ACTOR, int(reactive["id"]), "in_progress")
    maintenance.set_work_order_status(
        conn,
        ACTOR,
        int(reactive["id"]),
        "completed",
        on="2026-08-11",
        actual_cents=95_000,
        downtime_minutes=240,
    )

    due = maintenance.due_report(conn, as_of="2026-09-15", within_days=30)
    assert due["overdue"] == 1  # fire panel, due 2022-09-10
    assert due["safety_overdue"] == 1
    assert due["assets"][0]["code"] == "FIRE1"
    assert due["assets"][0]["days_overdue"] == 5

    backlog = maintenance.backlog_report(conn, as_of="2026-09-15")
    assert backlog["open"] == 2
    assert backlog["estimated_cents"] == 60_000
    assert backlog["by_priority"]["urgent"]["oldest_days"] == 21
    assert backlog["orders"][0]["id"] == urgent["id"]

    spend = maintenance.spend_report(conn, since="2026-08-01", until="2026-08-31")
    assert spend["service_visits"] == 1
    assert spend["service_charged_cents"] == 45_000
    assert spend["by_category"] == {"hvac": 45_000}
    assert spend["by_contractor"] == {"CoolAir": 45_000}
    assert spend["reactive_jobs"] == 1
    assert spend["reactive_cents"] == 95_000
    assert spend["downtime_minutes"] == 240
    with pytest.raises(ValidationError):
        maintenance.spend_report(conn, since="2026-09-01", until="2026-08-01")

    compliance = maintenance.compliance_report(conn, as_of="2026-09-15")
    assert compliance["assets"] == 2
    assert compliance["compliant"] == 1
    assert compliance["overdue"] == 1
    assert compliance["compliance_percent"] == 50.0
    assert compliance["by_category"]["fire"]["overdue"] == 1


def test_cli_round_trip(run: Callable[..., int], capsys: pytest.CaptureFixture[str]) -> None:
    assert run("venue", "add", "GRAND", "Grand Theatre") == 0
    assert (
        run(
            "maintenance",
            "asset-add",
            "GRAND",
            "AHU1",
            "Air handling unit",
            "hvac",
            "--installed-on",
            "2024-01-15",
            "--interval-days",
            "180",
            "--last-serviced-on",
            "2026-03-01",
            "--criticality",
            "high",
        )
        == 0
    )
    assert run("maintenance", "asset-list", "GRAND") == 0
    assert (
        run(
            "maintenance",
            "contract-add",
            "GRAND",
            "HVAC26",
            "CoolAir",
            "hvac",
            "2026-01-01",
            "2026-12-31",
            "--annual",
            "3000",
            "--visits",
            "2",
        )
        == 0
    )
    assert run("maintenance", "contract-list", "GRAND") == 0
    assert (
        run(
            "maintenance",
            "service",
            "GRAND",
            "AHU1",
            "2026-08-20",
            "--contractor",
            "CoolAir",
            "--cost",
            "450",
        )
        == 0
    )
    assert "covered by contract" in capsys.readouterr().out
    assert run("maintenance", "services", "GRAND", "AHU1") == 0
    assert (
        run(
            "maintenance",
            "wo-add",
            "GRAND",
            "Belt squealing",
            "2026-08-25",
            "--asset",
            "AHU1",
            "--priority",
            "urgent",
            "--estimate",
            "200",
        )
        == 0
    )
    assert run("maintenance", "wo-list", "GRAND", "--open") == 0
    assert run("maintenance", "wo-status", "1", "in_progress") == 0
    assert (
        run(
            "maintenance",
            "wo-status",
            "1",
            "completed",
            "--on",
            "2026-08-26",
            "--actual",
            "230",
            "--downtime-minutes",
            "60",
        )
        == 0
    )
    assert run("maintenance", "report", "due", "--as-of", "2027-03-01") == 0
    assert run("maintenance", "report", "backlog", "--as-of", "2026-09-01") == 0
    assert run("maintenance", "report", "compliance", "--as-of", "2026-09-01") == 0
    assert "100.0%" in capsys.readouterr().out
    assert (
        run(
            "maintenance",
            "report",
            "spend",
            "--since",
            "2026-08-01",
            "--until",
            "2026-08-31",
        )
        == 0
    )
    assert run("maintenance", "report", "spend") == 2
    assert run("maintenance", "contract-status", "GRAND", "HVAC26", "ended") == 0
    assert run("maintenance", "asset-status", "GRAND", "AHU1", "retired") == 0
