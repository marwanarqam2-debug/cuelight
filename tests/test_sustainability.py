"""Environmental sustainability: factors, meters, carbon ledger, offsets."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable

import pytest

from cuelight import people, productions, sustainability
from cuelight.db import SCHEMA_VERSION, current_version
from cuelight.errors import ConflictError, NotFoundError, StateError, ValidationError
from tests.conftest import ACTOR
from tests.test_show import add_performance, make_house, perform


@pytest.fixture
def house(conn: sqlite3.Connection) -> sqlite3.Connection:
    make_house(conn)
    people.add_person(
        conn, ACTOR, code="ivy", name="Ivy Lead", email="ivy@example.com", disciplines=("actor",)
    )
    productions.add_season(
        conn,
        ACTOR,
        code="autumn26",
        name="Autumn 2022",
        starts_on="2026-09-01",
        ends_on="2026-12-31",
    )
    productions.add_production(conn, ACTOR, code="othello", title="Othello", season_code="AUTUMN26")
    sustainability.add_factor(
        conn,
        ACTOR,
        code="grid26",
        name="Grid electricity 2022",
        source_kind="grid_electricity",
        unit="kwh",
        grams_per_unit=207,
        effective_from="2026-01-01",
        effective_to="2026-12-31",
        source="published grid factor",
    )
    sustainability.add_factor(
        conn,
        ACTOR,
        code="flight26",
        name="Short-haul flight",
        source_kind="flight",
        unit="passenger_km",
        grams_per_unit=255,
        effective_from="2026-01-01",
    )
    sustainability.add_factor(
        conn,
        ACTOR,
        code="landfill26",
        name="Landfill waste",
        source_kind="waste_landfill",
        unit="kg",
        grams_per_unit=450,
        effective_from="2026-01-01",
    )
    sustainability.add_factor(
        conn,
        ACTOR,
        code="recycle26",
        name="Recycled waste",
        source_kind="waste_recycling",
        unit="kg",
        grams_per_unit=21,
        effective_from="2026-01-01",
    )
    return conn


def activity(conn: sqlite3.Connection, **overrides: object) -> dict:
    values: dict[str, object] = {
        "production_code": "HAMLET",
        "source_kind": "grid_electricity",
        "unit": "kwh",
        "occurred_on": "2026-10-01",
        "description": "Rig and house power",
        "quantity_milliunits": 1_250_500,
    }
    values.update(overrides)
    return sustainability.add_activity(conn, ACTOR, **values)  # type: ignore[arg-type]


def test_quantity_and_mass_arithmetic() -> None:
    assert sustainability.parse_quantity("1250.5") == 1_250_500
    assert sustainability.parse_quantity("2") == 2_000
    assert sustainability.parse_quantity("0.001") == 1
    with pytest.raises(ValidationError):
        sustainability.parse_quantity("1.0001")
    with pytest.raises(ValidationError):
        sustainability.parse_quantity("-3")
    assert sustainability.format_quantity(1_250_500) == "1250.5"
    assert sustainability.format_quantity(2_000) == "2"
    assert sustainability.parse_grams("500g") == 500
    assert sustainability.parse_grams("12.5kg") == 12_500
    assert sustainability.parse_grams("2t") == 2_000_000
    assert sustainability.parse_grams("1.234567t") == 1_234_567
    with pytest.raises(ValidationError):  # finer than a gram
        sustainability.parse_grams("0.0001kg")
    with pytest.raises(ValidationError):
        sustainability.parse_grams("12")
    assert sustainability.format_grams(500) == "500 g"
    assert sustainability.format_grams(12_500) == "12.500 kg"
    assert sustainability.format_grams(2_500_000) == "2.500 t"
    assert sustainability.format_grams(-1_500) == "-1.500 kg"


def test_factor_overlap_and_succession(house: sqlite3.Connection) -> None:
    with pytest.raises(ConflictError):  # same source/unit, overlapping dates
        sustainability.add_factor(
            house,
            ACTOR,
            code="grid26b",
            name="Rival grid",
            source_kind="grid_electricity",
            unit="kwh",
            grams_per_unit=190,
            effective_from="2026-06-01",
        )
    with pytest.raises(ConflictError):  # duplicate code
        sustainability.add_factor(
            house,
            ACTOR,
            code="GRID26",
            name="Again",
            source_kind="diesel",
            unit="litre",
            grams_per_unit=2_680,
            effective_from="2026-01-01",
        )
    # A different unit for the same source does not clash.
    sustainability.add_factor(
        house,
        ACTOR,
        code="gridmwh",
        name="Grid per MWh",
        source_kind="grid_electricity",
        unit="item",
        grams_per_unit=207_000,
        effective_from="2026-01-01",
    )
    successor = sustainability.add_factor(
        house,
        ACTOR,
        code="grid27",
        name="Grid electricity 2027",
        source_kind="grid_electricity",
        unit="kwh",
        grams_per_unit=180,
        effective_from="2027-01-01",
    )
    assert successor["category"] == "energy"
    in_force = sustainability.factor_in_force(house, "grid_electricity", "kwh", "2026-12-31")
    assert in_force["code"] == "GRID26"
    assert (
        sustainability.factor_in_force(house, "grid_electricity", "kwh", "2027-06-01")["code"]
        == "GRID27"
    )
    with pytest.raises(NotFoundError):  # before any factor
        sustainability.factor_in_force(house, "grid_electricity", "kwh", "2025-06-01")
    with pytest.raises(ValidationError):
        sustainability.add_factor(
            house,
            ACTOR,
            code="bad1",
            name="Bad",
            source_kind="diesel",
            unit="litre",
            grams_per_unit=1,
            effective_from="2026-02-01",
            effective_to="2026-01-01",
        )
    # Closing an open-ended factor frees the future for a successor.
    sustainability.add_factor(
        house,
        ACTOR,
        code="diesel26",
        name="Diesel",
        source_kind="diesel",
        unit="litre",
        grams_per_unit=2_680,
        effective_from="2026-01-01",
    )
    closed = sustainability.close_factor(house, ACTOR, "DIESEL26", effective_to="2026-12-31")
    assert closed["effective_to"] == "2026-12-31"
    with pytest.raises(StateError):  # cannot extend a closed factor
        sustainability.close_factor(house, ACTOR, "DIESEL26", effective_to="2027-06-30")
    listed = sustainability.list_factors(house, on="2026-10-01")
    assert {f["code"] for f in listed} >= {"GRID26", "FLIGHT26", "DIESEL26"}
    assert "GRID27" not in {f["code"] for f in listed}


def test_activity_conversion_snapshot_and_void(house: sqlite3.Connection) -> None:
    recorded = activity(house)
    # 1250.5 kWh x 207 g, half up: (1250500*207+500)//1000
    assert recorded["grams_co2e"] == 258_854
    assert recorded["category"] == "energy"
    assert recorded["factor_code"] == "GRID26"
    flight = activity(
        house,
        source_kind="flight",
        unit="passenger_km",
        description="Company flight",
        quantity_milliunits=800_000,
    )
    assert flight["grams_co2e"] == 204_000
    assert flight["category"] == "travel"
    with pytest.raises(NotFoundError):  # no diesel factor in force
        activity(house, source_kind="diesel", unit="litre")
    with pytest.raises(ValidationError):  # zero quantity
        activity(house, quantity_milliunits=0)
    with pytest.raises(NotFoundError):  # unknown production
        activity(house, production_code="MACBETH")
    voided = sustainability.void_activity(
        house, ACTOR, int(flight["id"]), voided_on="2026-10-02", reason="Booked in error"
    )
    assert voided["status"] == "void"
    with pytest.raises(StateError):
        sustainability.void_activity(
            house, ACTOR, int(flight["id"]), voided_on="2026-10-03", reason="Again"
        )
    with pytest.raises(ValidationError):  # void before it happened
        sustainability.void_activity(
            house, ACTOR, int(recorded["id"]), voided_on="2026-09-01", reason="Early"
        )
    live = sustainability.list_activities(house, production_code="HAMLET")
    assert [a["id"] for a in live] == [recorded["id"]]
    voids = sustainability.list_activities(house, status="void")
    assert [a["id"] for a in voids] == [flight["id"]]


def test_meter_readings_monotonic_rollover_and_estimates(house: sqlite3.Connection) -> None:
    meter = sustainability.add_meter(
        house,
        ACTOR,
        venue_code="GRAND",
        code="elec1",
        utility="electricity",
        unit="kwh",
        installed_on="2026-09-01",
        serial="M-100",
    )
    assert meter["venue_code"] == "GRAND"
    with pytest.raises(ValidationError):  # water does not read in kWh
        sustainability.add_meter(
            house,
            ACTOR,
            venue_code="GRAND",
            code="wat1",
            utility="water",
            unit="kwh",
            installed_on="2026-09-01",
        )
    baseline = sustainability.add_reading(
        house, ACTOR, meter_code="ELEC1", read_on="2026-09-01", reading_value=10_000
    )
    assert baseline["consumption_units"] is None
    assert baseline["grams_co2e"] is None
    assert baseline["emissions_status"] == "no_consumption_period"
    september = sustainability.add_reading(
        house, ACTOR, meter_code="ELEC1", read_on="2026-10-01", reading_value=11_250
    )
    assert september["consumption_units"] == 1_250
    assert september["period_days"] == 30
    assert september["grams_co2e"] == 1_250 * 207
    assert september["factor_code"] == "GRID26"
    assert september["emissions_status"] == "computed"
    with pytest.raises(ConflictError):  # period overlap / same day
        sustainability.add_reading(
            house, ACTOR, meter_code="ELEC1", read_on="2026-10-01", reading_value=11_300
        )
    with pytest.raises(ValidationError):  # dial backwards, no rollover
        sustainability.add_reading(
            house, ACTOR, meter_code="ELEC1", read_on="2026-11-01", reading_value=11_000
        )
    estimate = sustainability.add_reading(
        house,
        ACTOR,
        meter_code="ELEC1",
        read_on="2026-11-01",
        reading_value=12_000,
        kind="estimated",
    )
    assert estimate["consumption_units"] == 750
    with pytest.raises(StateError):  # estimate on estimate
        sustainability.add_reading(
            house,
            ACTOR,
            meter_code="ELEC1",
            read_on="2026-12-01",
            reading_value=12_500,
            kind="estimated",
        )
    # A wrapping dial: 99980 -> 30 over a 100000 rollover is 50 units.
    sustainability.add_meter(
        house,
        ACTOR,
        venue_code="GRAND",
        code="gas1",
        utility="gas",
        unit="cubic_metre",
        installed_on="2026-09-01",
        rollover_at=100_000,
    )
    sustainability.add_reading(
        house, ACTOR, meter_code="GAS1", read_on="2026-09-01", reading_value=99_980
    )
    wrapped = sustainability.add_reading(
        house, ACTOR, meter_code="GAS1", read_on="2026-10-01", reading_value=30
    )
    assert wrapped["consumption_units"] == 50
    assert wrapped["grams_co2e"] is None  # no gas factor registered
    assert wrapped["emissions_status"] == "no_factor_in_force"
    with pytest.raises(ValidationError):  # beyond the dial
        sustainability.add_reading(
            house, ACTOR, meter_code="GAS1", read_on="2026-11-01", reading_value=100_000
        )
    sustainability.retire_meter(house, ACTOR, "GAS1", retired_on="2026-10-15")
    with pytest.raises(StateError):  # retired meters take no readings
        sustainability.add_reading(
            house, ACTOR, meter_code="GAS1", read_on="2026-11-01", reading_value=80
        )
    readings = sustainability.list_readings(house, meter_code="ELEC1")
    assert [r["read_on"] for r in readings] == ["2026-09-01", "2026-10-01", "2026-11-01"]


def test_budget_thresholds_and_revision(house: sqlite3.Connection) -> None:
    with pytest.raises(NotFoundError):
        sustainability.get_budget(house, "HAMLET")
    budget = sustainability.set_budget(
        house, ACTOR, production_code="HAMLET", budget_grams=1_000_000
    )
    assert budget["state"] == "ok"
    assert budget["revision"] == 1
    activity(house)  # 258,854 g
    assert sustainability.get_budget(house, "HAMLET")["used_bp"] == 2_588
    revised = sustainability.set_budget(
        house, ACTOR, production_code="HAMLET", budget_grams=300_000, alert_threshold_bp=8_000
    )
    assert revised["revision"] == 2
    assert revised["state"] == "warning"  # 86.28% used, past the 80% alert
    assert revised["remaining_grams"] == 41_146
    activity(house, description="More power", quantity_milliunits=500_000)
    exceeded = sustainability.get_budget(house, "HAMLET")
    assert exceeded["state"] == "exceeded"
    assert exceeded["remaining_grams"] < 0
    sustainability.set_budget(house, ACTOR, production_code="OTHELLO", budget_grams=5_000_000)
    report = sustainability.budget_report(house)
    assert [b["production_code"] for b in report] == ["HAMLET", "OTHELLO"]
    with pytest.raises(ValidationError):
        sustainability.set_budget(house, ACTOR, production_code="HAMLET", budget_grams=0)


def test_waste_diversion_and_footprint(house: sqlite3.Connection) -> None:
    activity(house)
    activity(
        house,
        source_kind="waste_landfill",
        unit="kg",
        description="Skip to landfill",
        quantity_milliunits=200_000,
    )
    activity(
        house,
        source_kind="waste_recycling",
        unit="kg",
        description="Cardboard and cans",
        quantity_milliunits=600_000,
    )
    waste = sustainability.waste_diversion(house, "HAMLET")
    assert waste["total_millikg"] == 800_000
    assert waste["diverted_millikg"] == 600_000
    assert waste["diversion_bp"] == 7_500
    footprint = sustainability.footprint_report(house, "HAMLET")
    assert footprint["gross_grams"] == 258_854 + 90_000 + 12_600
    categories = {row["category"]: row for row in footprint["by_category"]}
    assert categories["energy"]["grams_co2e"] == 258_854
    assert categories["waste"]["activities"] == 2
    assert sum(int(row["share_bp"]) for row in footprint["by_category"]) in (9_999, 10_000)
    assert footprint["waste"]["diversion_bp"] == 7_500
    assert footprint["budget"] is None
    empty = sustainability.waste_diversion(house, "OTHELLO")
    assert empty["diversion_bp"] is None


def test_initiative_state_machine_and_verified_savings(house: sqlite3.Connection) -> None:
    initiative = sustainability.add_initiative(
        house,
        ACTOR,
        code="led1",
        title="LED rig conversion",
        category="energy",
        proposed_on="2026-09-05",
        production_code="HAMLET",
        venue_code="GRAND",
        owner_code="ivy",
        estimated_saving_grams=2_000_000,
        cost_cents=450_000,
    )
    assert initiative["status"] == "proposed"
    with pytest.raises(StateError):  # cannot start before approval
        sustainability.set_initiative_status(house, ACTOR, "LED1", "in_progress", on="2026-09-06")
    sustainability.set_initiative_status(house, ACTOR, "LED1", "approved", on="2026-09-07")
    sustainability.set_initiative_status(house, ACTOR, "LED1", "in_progress", on="2026-09-10")
    with pytest.raises(ValidationError):  # verified figure required
        sustainability.set_initiative_status(
            house, ACTOR, "LED1", "completed", on="2026-10-01", note="Metered"
        )
    with pytest.raises(ValidationError):  # verification note required
        sustainability.set_initiative_status(
            house, ACTOR, "LED1", "completed", on="2026-10-01", verified_saving_grams=1_800_000
        )
    done = sustainability.set_initiative_status(
        house,
        ACTOR,
        "LED1",
        "completed",
        on="2026-10-01",
        verified_saving_grams=1_800_000,
        actual_cost_cents=432_000,
        note="Metered against September baseline",
    )
    assert done["verified_saving_grams"] == 1_800_000
    assert done["cost_cents"] == 432_000
    with pytest.raises(StateError):  # terminal
        sustainability.set_initiative_status(house, ACTOR, "LED1", "approved", on="2026-10-02")
    sustainability.add_initiative(
        house,
        ACTOR,
        code="flyless",
        title="Rail instead of flights",
        category="travel",
        proposed_on="2026-09-05",
        estimated_saving_grams=500_000,
    )
    rejected = sustainability.set_initiative_status(
        house, ACTOR, "FLYLESS", "rejected", on="2026-09-08", note="Tour dates impossible"
    )
    assert rejected["closed_on"] == "2026-09-08"
    report = sustainability.initiatives_report(house)
    assert report["verified_grams"] == 1_800_000
    # $4,320 for 1.8 t = $2,400 per tonne.
    assert report["cost_per_tonne_cents"] == 240_000
    by_status = {row["status"]: row["initiatives"] for row in report["by_status"]}
    assert by_status["completed"] == 1
    assert by_status["rejected"] == 1


def test_offsets_never_retire_more_than_held(house: sqlite3.Connection) -> None:
    activity(house)  # Hamlet gross 258,854 g
    activity(house, production_code="OTHELLO", quantity_milliunits=100_000)  # 20,700 g
    batch = sustainability.buy_offset(
        house,
        ACTOR,
        code="off26a",
        provider="Reforest Co",
        project="Highland planting",
        vintage_year=2025,
        grams_purchased=300_000,
        purchased_on="2026-09-15",
        price_cents=90_000,
    )
    assert batch["status"] == "held"
    assert batch["remaining_grams"] == 300_000
    with pytest.raises(ValidationError):  # exactly one target
        sustainability.retire_offset(
            house,
            ACTOR,
            offset_code="OFF26A",
            grams=1_000,
            retired_on="2026-10-05",
            production_code="HAMLET",
            season_code="AUTUMN26",
        )
    with pytest.raises(ConflictError):  # more than held
        sustainability.retire_offset(
            house,
            ACTOR,
            offset_code="OFF26A",
            grams=300_001,
            retired_on="2026-10-05",
            production_code="HAMLET",
        )
    with pytest.raises(ValidationError):  # before purchase
        sustainability.retire_offset(
            house,
            ACTOR,
            offset_code="OFF26A",
            grams=1_000,
            retired_on="2026-09-01",
            production_code="HAMLET",
        )
    sustainability.retire_offset(
        house,
        ACTOR,
        offset_code="OFF26A",
        grams=258_854,
        retired_on="2026-10-05",
        production_code="HAMLET",
        reference="RET-1",
    )
    net = sustainability.net_position(house, "HAMLET")
    assert net["net_grams"] == 0
    assert net["carbon_neutral"] is True
    assert net["coverage_bp"] == 10_000
    held = sustainability.get_offset(house, "OFF26A")
    assert held["status"] == "partially_retired"
    assert held["remaining_grams"] == 41_146
    # The rest goes to the season; Othello's gross counts against it.
    sustainability.retire_offset(
        house,
        ACTOR,
        offset_code="OFF26A",
        grams=41_146,
        retired_on="2026-10-06",
        season_code="AUTUMN26",
    )
    assert sustainability.get_offset(house, "OFF26A")["status"] == "fully_retired"
    season = sustainability.season_net_position(house, "AUTUMN26")
    assert season["gross_grams"] == 20_700  # only Othello sits in the season
    assert season["retired_grams"] == 41_146
    assert season["net_grams"] == -20_446
    ledger = sustainability.offset_ledger_report(house)
    assert ledger["purchased_grams"] == 300_000
    assert ledger["held_grams"] == 0
    assert ledger["spend_cents"] == 90_000
    assert ledger["price_per_tonne_cents"] == 300_000  # $900 for 0.3 t
    assert ledger["batches"][0]["retirement_count"] == 2


def test_venue_energy_per_performance(house: sqlite3.Connection) -> None:
    sustainability.add_meter(
        house,
        ACTOR,
        venue_code="GRAND",
        code="elec1",
        utility="electricity",
        unit="kwh",
        installed_on="2026-09-01",
    )
    sustainability.add_reading(
        house, ACTOR, meter_code="ELEC1", read_on="2026-09-01", reading_value=10_000
    )
    sustainability.add_reading(
        house, ACTOR, meter_code="ELEC1", read_on="2026-10-01", reading_value=11_000
    )
    for starts in ("2026-09-10T19:30", "2026-09-11T19:30", "2026-09-12T14:30"):
        perform(house, add_performance(house, starts))
    report = sustainability.venue_energy_report(
        house, "GRAND", since="2026-09-01", until="2026-10-01"
    )
    assert report["performances"] == 3
    meter = report["meters"][0]
    assert meter["consumption_units"] == 1_000
    assert meter["consumption_per_performance_milliunits"] == 333_333
    assert meter["grams_co2e"] == 207_000
    assert meter["grams_per_performance"] == 69_000
    assert report["unconverted_readings"] == 0
    empty = sustainability.venue_energy_report(house, "GRAND", since="2027-01-01")
    assert empty["performances"] == 0
    assert empty["meters"] == []


def test_cli_round_trip(run: Callable[..., int], capsys: pytest.CaptureFixture[str]) -> None:
    assert run("venue", "add", "grand", "Grand Theatre") == 0
    assert run("production", "add", "hamlet", "Hamlet") == 0
    assert (
        run(
            "sustainability",
            "factor-add",
            "grid26",
            "Grid 2022",
            "grid_electricity",
            "kwh",
            "207",
            "2026-01-01",
            "--effective-to",
            "2026-12-31",
        )
        == 0
    )
    assert (
        run(
            "sustainability",
            "activity-add",
            "HAMLET",
            "grid_electricity",
            "kwh",
            "2026-10-01",
            "1250.5",
            "Rig power",
        )
        == 0
    )
    assert run("sustainability", "budget-set", "HAMLET", "300kg") == 0
    assert run("sustainability", "footprint", "HAMLET") == 0
    out = capsys.readouterr().out
    assert "258.854 kg" in out
    assert (
        run("sustainability", "meter-add", "GRAND", "elec1", "electricity", "kwh", "2026-09-01")
        == 0
    )
    assert run("sustainability", "reading-add", "ELEC1", "2026-09-01", "10000") == 0
    assert run("sustainability", "reading-add", "ELEC1", "2026-10-01", "11000") == 0
    assert run("sustainability", "venue-energy", "GRAND") == 0
    assert (
        run(
            "sustainability",
            "initiative-add",
            "led1",
            "LED rig",
            "energy",
            "2026-09-05",
            "--estimated-saving",
            "2t",
            "--cost",
            "4500.00",
        )
        == 0
    )
    assert run("sustainability", "initiative-status", "LED1", "approved", "2026-09-07") == 0
    assert run("sustainability", "initiative-status", "LED1", "in_progress", "2026-09-10") == 0
    assert (
        run(
            "sustainability",
            "initiative-status",
            "LED1",
            "completed",
            "2026-10-01",
            "--verified-saving",
            "1.8t",
            "--note",
            "Metered",
        )
        == 0
    )
    assert run("sustainability", "initiatives") == 0
    assert (
        run(
            "sustainability",
            "offset-buy",
            "off26a",
            "Reforest Co",
            "Highland planting",
            "2025",
            "300kg",
            "2026-09-15",
            "--price",
            "900.00",
        )
        == 0
    )
    assert (
        run(
            "sustainability",
            "offset-retire",
            "OFF26A",
            "258.854kg",
            "2026-10-05",
            "--production",
            "HAMLET",
        )
        == 0
    )
    assert run("sustainability", "net-position", "HAMLET") == 0
    assert "carbon neutral" in capsys.readouterr().out
    assert run("sustainability", "offset-ledger") == 0
    assert run("sustainability", "budget-list") == 0
    assert run("sustainability", "factor-list", "--on", "2026-10-01") == 0
    assert run("sustainability", "activity-list", "--production", "HAMLET") == 0
    assert run("sustainability", "waste", "HAMLET") == 0
    assert run("sustainability", "meter-list", "--venue", "GRAND") == 0
    assert run("sustainability", "reading-list", "--meter", "ELEC1") == 0
    assert run("sustainability", "initiative-list", "--status", "completed") == 0
    assert run("sustainability", "offset-list") == 0
    assert run("sustainability", "factor-close", "GRID26", "2026-06-30") == 0
    assert (
        run("sustainability", "activity-void", "1", "2026-10-07", "--reason", "Double counted") == 0
    )
    assert run("sustainability", "net-position") == 2
    # Mutations still demand an actor.
    assert run("sustainability", "budget-set", "HAMLET", "1t", actor=None) == 2


def test_listings_and_filters(house: sqlite3.Connection) -> None:
    activity(house)
    sustainability.add_meter(
        house,
        ACTOR,
        venue_code="GRAND",
        code="elec1",
        utility="electricity",
        unit="kwh",
        installed_on="2026-09-01",
    )
    sustainability.add_reading(
        house, ACTOR, meter_code="ELEC1", read_on="2026-09-01", reading_value=100
    )
    sustainability.add_initiative(
        house,
        ACTOR,
        code="led1",
        title="LED rig",
        category="energy",
        proposed_on="2026-09-05",
        production_code="HAMLET",
    )
    assert [m["code"] for m in sustainability.list_meters(house, venue_code="GRAND")] == ["ELEC1"]
    assert sustainability.list_meters(house, utility="gas") == []
    assert len(sustainability.list_meters(house, status="active")) == 1
    assert len(sustainability.list_readings(house, since="2026-08-01", until="2026-09-30")) == 1
    assert sustainability.list_readings(house, since="2027-01-01") == []
    assert (
        len(
            sustainability.list_activities(
                house, category="energy", since="2026-09-01", until="2026-10-31"
            )
        )
        == 1
    )
    assert [
        i["code"]
        for i in sustainability.list_initiatives(
            house, status="proposed", category="energy", production_code="HAMLET"
        )
    ] == ["LED1"]
    assert [f["code"] for f in sustainability.list_factors(house, source_kind="flight")] == [
        "FLIGHT26"
    ]
    with pytest.raises(NotFoundError):
        sustainability.get_factor(house, "NOPE1")
    with pytest.raises(NotFoundError):
        sustainability.get_meter(house, "NOPE1")
    with pytest.raises(NotFoundError):
        sustainability.get_initiative(house, "NOPE1")
    with pytest.raises(NotFoundError):
        sustainability.get_offset(house, "NOPE1")


def test_schema_version(house: sqlite3.Connection) -> None:
    assert current_version(house) == SCHEMA_VERSION >= 50
