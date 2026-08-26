"""Weather: forecasts, limits, assessments, holds, decisions, proposals."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable
from pathlib import Path

import pytest

from cuelight import boxoffice, portability, productions, venues, weather
from cuelight.db import MIGRATIONS, SCHEMA_VERSION, connect, current_version
from cuelight.errors import ConflictError, NotFoundError, StateError, ValidationError
from tests.conftest import ACTOR

CURTAIN = "2026-08-14T19:30"
BEFORE = "2026-08-14T17:00"


@pytest.fixture
def house(conn: sqlite3.Connection) -> sqlite3.Connection:
    venues.add_venue(conn, ACTOR, code="park", name="Park Theatre")
    venues.add_stage(
        conn,
        ACTOR,
        venue_code="PARK",
        code="lawn",
        name="Great Lawn",
        stage_type="outdoor",
        licensed_capacity=100,
    )
    venues.add_stage(
        conn,
        ACTOR,
        venue_code="PARK",
        code="hall",
        name="Main Hall",
        stage_type="proscenium",
        licensed_capacity=100,
    )
    venues.add_stage(
        conn,
        ACTOR,
        venue_code="PARK",
        code="booth",
        name="Booth",
        stage_type="black_box",
        licensed_capacity=10,
    )
    for stage, seats in (("LAWN", 20), ("HALL", 20), ("BOOTH", 2)):
        venues.add_section(
            conn, ACTOR, venue_code="PARK", stage_code=stage, code="stalls", name="Stalls"
        )
        venues.add_seat_row(
            conn,
            ACTOR,
            venue_code="PARK",
            stage_code=stage,
            section_code="STALLS",
            row_label="A",
            seats=seats,
        )
    productions.add_production(
        conn,
        ACTOR,
        code="midsummer",
        title="A Midsummer Night's Dream",
        runtime_minutes=120,
        intervals=1,
    )
    productions.set_production_status(conn, ACTOR, "MIDSUMMER", "approved")
    boxoffice.add_ticket_class(
        conn,
        ACTOR,
        production_code="MIDSUMMER",
        code="std",
        name="Standard",
        price_cents=2500,
    )
    weather.add_source(
        conn, ACTOR, code="wx1", name="Lawn station", venue_code="PARK", kind="station"
    )
    weather.add_source(
        conn,
        ACTOR,
        code="fc1",
        name="Forecast feed",
        venue_code="PARK",
        kind="forecast_service",
        provider="Met Office",
    )
    weather.add_source(
        conn,
        ACTOR,
        code="lt1",
        name="Lightning detector",
        venue_code="PARK",
        kind="lightning_detector",
    )
    weather.check_source(conn, ACTOR, "WX1", checked_at="2026-08-01T09:00", outcome="pass")
    return conn


def performance(conn: sqlite3.Connection, starts_at: str = CURTAIN, stage: str = "LAWN") -> dict:
    return boxoffice.add_performance(
        conn,
        ACTOR,
        production_code="MIDSUMMER",
        venue_code="PARK",
        stage_code=stage,
        starts_at=starts_at,
    )


def forecast(conn: sqlite3.Connection, **overrides: object) -> dict:
    values: dict[str, object] = {
        "source_code": "FC1",
        "issued_at": "2026-08-14T08:00",
        "valid_from": "2026-08-14T18:00",
        "valid_to": "2026-08-15T00:00",
        "condition": "clear",
        "wind_kph_x10": 100,
        "gust_kph_x10": 180,
        "rain_probability_bp": 1000,
        "rain_mm_x10": 0,
        "temp_min_c_x10": 180,
        "temp_max_c_x10": 240,
    }
    values.update(overrides)
    return weather.record_forecast(conn, ACTOR, **values)  # type: ignore[arg-type]


def observation(conn: sqlite3.Connection, **overrides: object) -> dict:
    values: dict[str, object] = {
        "source_code": "WX1",
        "observed_at": BEFORE,
        "condition": "clear",
        "wind_kph_x10": 90,
        "gust_kph_x10": 150,
        "rain_mm_x10": 0,
        "temp_c_x10": 210,
    }
    values.update(overrides)
    return weather.record_observation(conn, ACTOR, **values)  # type: ignore[arg-type]


def sell(conn: sqlite3.Connection, performance_id: int, seats: str, **kwargs: object) -> dict:
    defaults: dict[str, object] = {
        "ticket_class_code": "STD",
        "seat_refs": tuple(seats.split(",")),
        "buyer_name": "Bea Buyer",
        "buyer_email": "bea@example.com",
        "fee_cents": 300,
        "now": "2026-08-01T10:00",
    }
    defaults.update(kwargs)
    if boxoffice.get_performance(conn, performance_id)["status"] == "scheduled":
        boxoffice.set_performance_status(conn, ACTOR, performance_id, "on_sale")
    return boxoffice.sell(conn, ACTOR, performance_id=performance_id, **defaults)  # type: ignore[arg-type]


def test_source_lifecycle_and_kind_rules(house: sqlite3.Connection) -> None:
    with pytest.raises(ConflictError):
        weather.add_source(house, ACTOR, code="wx1", name="Again", venue_code="PARK")
    with pytest.raises(NotFoundError):
        weather.get_source(house, "NOPE")
    # A lightning detector cannot issue forecasts; a feed cannot observe.
    with pytest.raises(StateError) as excinfo:
        forecast(house, source_code="LT1")
    assert excinfo.value.code == "source_kind"
    with pytest.raises(StateError):
        observation(house, source_code="FC1")
    # Failed check -> maintenance, and it stops feeding decisions.
    source = weather.check_source(
        house,
        ACTOR,
        "WX1",
        checked_at="2026-08-10T09:00",
        outcome="fail",
        findings="anemometer seized",
    )
    assert source["status"] == "maintenance"
    with pytest.raises(StateError) as excinfo:
        observation(house)
    assert excinfo.value.code == "source_not_active"
    # No fiat return to active; a passing check restores it.
    with pytest.raises(StateError) as excinfo:
        weather.set_source_status(house, ACTOR, "WX1", "active", on="2026-08-11")
    assert excinfo.value.code == "needs_check"
    with pytest.raises(ValidationError):  # fail needs findings
        weather.check_source(house, ACTOR, "WX1", checked_at="2026-08-11T09:00", outcome="fail")
    source = weather.check_source(
        house, ACTOR, "WX1", checked_at="2026-08-11T09:00", outcome="pass"
    )
    assert source["status"] == "active"
    assert [c["outcome"] for c in weather.list_source_checks(house, "WX1")] == [
        "pass",
        "fail",
        "pass",
    ]
    # Retirement needs a note and is terminal.
    with pytest.raises(ValidationError):
        weather.set_source_status(house, ACTOR, "LT1", "retired", on="2026-08-12")
    retired = weather.set_source_status(
        house, ACTOR, "LT1", "retired", on="2026-08-12", note="replaced by WX1"
    )
    assert retired["status"] == "retired"
    with pytest.raises(StateError):
        weather.check_source(house, ACTOR, "LT1", checked_at="2026-08-13T09:00", outcome="pass")
    assert [s["code"] for s in weather.list_sources(house, status="active")] == ["FC1", "WX1"]
    assert len(weather.list_sources(house, venue_code="PARK")) == 3


def test_forecast_supersession_and_validation(house: sqlite3.Connection) -> None:
    first = forecast(house)
    second = forecast(house, issued_at="2026-08-14T12:00", wind_kph_x10=200, gust_kph_x10=300)
    assert second["superseded_id"] == first["id"]
    assert weather.get_forecast(house, int(first["id"]))["status"] == "superseded"
    assert weather.get_forecast(house, int(first["id"]))["superseded_by_id"] == second["id"]
    # Re-issuing the older snapshot is stale, not a rollback.
    with pytest.raises(ConflictError) as excinfo:
        forecast(house, issued_at="2026-08-14T09:00")
    assert excinfo.value.code == "stale_forecast"
    # A different window from the same source coexists.
    other = forecast(
        house,
        issued_at="2026-08-14T12:00",
        valid_from="2026-08-15T18:00",
        valid_to="2026-08-16T00:00",
    )
    assert other["status"] == "current" and other["superseded_id"] is None
    assert len(weather.list_forecasts(house, status="current")) == 2
    assert len(weather.list_forecasts(house, status="superseded")) == 1
    with pytest.raises(ValidationError):  # gust below wind
        forecast(
            house,
            wind_kph_x10=300,
            gust_kph_x10=200,
            valid_from="2026-08-16T18:00",
            valid_to="2026-08-17T00:00",
        )
    with pytest.raises(ValidationError):  # rain amount, zero probability
        forecast(
            house,
            rain_probability_bp=0,
            rain_mm_x10=10,
            valid_from="2026-08-16T18:00",
            valid_to="2026-08-17T00:00",
        )
    with pytest.raises(ValidationError):  # issued after its window
        forecast(
            house,
            issued_at="2026-08-20T08:00",
            valid_from="2026-08-16T18:00",
            valid_to="2026-08-17T00:00",
        )
    with pytest.raises(ValidationError):  # inverted window
        forecast(house, valid_from="2026-08-17T00:00", valid_to="2026-08-16T18:00")


def test_observation_duplicate_and_auto_lightning_hold(house: sqlite3.Connection) -> None:
    perf = performance(house)
    far = performance(house, "2026-08-21T19:30")
    observation(house)
    with pytest.raises(ConflictError):
        observation(house)
    # Lightning 5km away, curtain in 2.5h from 17:00... doors window is
    # two hours before curtain, so 17:30 is inside it; the far show is not.
    struck = observation(
        house,
        observed_at="2026-08-14T17:30",
        condition="storm",
        lightning_km_x10=50,
    )
    assert len(struck["holds_started"]) == 1
    hold = weather.active_hold(house, int(perf["id"]))
    assert hold is not None and hold["kind"] == "lightning" and hold["automatic"]
    assert weather.active_hold(house, int(far["id"])) is None
    # A second strike does not stack a second hold.
    again = observation(
        house,
        observed_at="2026-08-14T17:45",
        condition="storm",
        lightning_km_x10=40,
    )
    assert again["holds_started"] == []
    # Distant lightning starts nothing.
    other = performance(house, "2026-08-15T19:30")
    distant = observation(house, observed_at="2026-08-15T18:00", lightning_km_x10=250)
    assert distant["holds_started"] == []
    assert weather.active_hold(house, int(other["id"])) is None


def test_limits_defaults_precedence_and_partial_update(house: sqlite3.Connection) -> None:
    perf = performance(house)
    limits = weather.limits_for_performance(house, int(perf["id"]))
    assert limits["scope"] == "default:outdoor"
    assert limits["max_wind_kph_x10"] == 400
    assert limits["lightning_radius_km_x10"] == 100
    indoor = performance(house, "2026-08-15T19:30", stage="HALL")
    assert weather.limits_for_performance(house, int(indoor["id"]))["max_wind_kph_x10"] == 600
    assert weather.default_limits("black_box")["clear_period_minutes"] == 20
    # Stage scope, then production scope beats it, then both beats all.
    weather.set_limits(house, ACTOR, venue_code="PARK", stage_code="LAWN", max_wind_kph_x10=350)
    limits = weather.limits_for_performance(house, int(perf["id"]))
    assert limits["scope"] == "stage" and limits["max_wind_kph_x10"] == 350
    assert limits["max_gust_kph_x10"] == 600  # untouched default kept
    weather.set_limits(house, ACTOR, production_code="MIDSUMMER", max_wind_kph_x10=300)
    limits = weather.limits_for_performance(house, int(perf["id"]))
    assert limits["scope"] == "production" and limits["max_wind_kph_x10"] == 300
    weather.set_limits(
        house,
        ACTOR,
        venue_code="PARK",
        stage_code="LAWN",
        production_code="MIDSUMMER",
        max_wind_kph_x10=250,
        clear_period_minutes=45,
    )
    limits = weather.limits_for_performance(house, int(perf["id"]))
    assert limits["scope"] == "production_stage"
    assert limits["max_wind_kph_x10"] == 250 and limits["clear_period_minutes"] == 45
    # Partial update keeps the other numbers.
    weather.set_limits(
        house,
        ACTOR,
        venue_code="PARK",
        stage_code="LAWN",
        production_code="MIDSUMMER",
        max_gust_kph_x10=500,
    )
    limits = weather.limits_for_performance(house, int(perf["id"]))
    assert limits["max_wind_kph_x10"] == 250 and limits["max_gust_kph_x10"] == 500
    # Clearing falls back scope by scope.
    weather.clear_limits(
        house, ACTOR, venue_code="PARK", stage_code="LAWN", production_code="MIDSUMMER"
    )
    assert weather.limits_for_performance(house, int(perf["id"]))["scope"] == "production"
    with pytest.raises(NotFoundError):
        weather.clear_limits(
            house,
            ACTOR,
            venue_code="PARK",
            stage_code="LAWN",
            production_code="MIDSUMMER",
        )
    assert len(weather.list_limits(house)) == 2
    with pytest.raises(ValidationError):  # no target
        weather.set_limits(house, ACTOR, max_wind_kph_x10=100)
    with pytest.raises(ValidationError):  # gust below wind
        weather.set_limits(
            house,
            ACTOR,
            venue_code="PARK",
            stage_code="HALL",
            max_wind_kph_x10=500,
            max_gust_kph_x10=400,
        )
    with pytest.raises(ValidationError):  # unknown field
        weather.set_limits(house, ACTOR, production_code="MIDSUMMER", max_snow=1)


def test_assessment_levels_and_reasons(house: sqlite3.Connection) -> None:
    perf = performance(house)
    # No data at all near curtain: amber, never green.
    verdict = weather.preview_assessment(house, int(perf["id"]), at=BEFORE)
    assert verdict["level"] == "amber"
    codes = {r["code"] for r in verdict["reasons"]}
    assert {"no_forecast", "no_observation"} <= codes
    # Benign forecast + observation: green.
    forecast(house)
    observation(house)
    verdict = weather.preview_assessment(house, int(perf["id"]), at=BEFORE)
    assert verdict["level"] == "green", verdict["reasons"]
    assert verdict["forecast_id"] is not None and verdict["observation_id"] is not None
    # Near-limit wind (34km/h against 40, amber at 80% = 32): amber.
    forecast(house, issued_at="2026-08-14T12:00", wind_kph_x10=340, gust_kph_x10=400)
    verdict = weather.preview_assessment(house, int(perf["id"]), at=BEFORE)
    assert verdict["level"] == "amber"
    assert any(r["code"] == "wind" and "near" in r["message"] for r in verdict["reasons"])
    # Over-limit gusts, rain and heat: red with each breach named.
    forecast(
        house,
        issued_at="2026-08-14T13:00",
        condition="storm",
        wind_kph_x10=450,
        gust_kph_x10=700,
        rain_probability_bp=9000,
        rain_mm_x10=90,
        temp_min_c_x10=200,
        temp_max_c_x10=390,
        aqi=220,
    )
    verdict = weather.preview_assessment(house, int(perf["id"]), at=BEFORE)
    assert verdict["level"] == "red"
    red_codes = {r["code"] for r in verdict["reasons"] if r["level"] == "red"}
    assert {"wind", "gust", "rain_probability", "rain_amount", "temp_high", "aqi"} <= red_codes
    # Recording stores the verdict and its limits snapshot.
    stored = weather.record_assessment(house, ACTOR, int(perf["id"]), at=BEFORE)
    assert stored["level"] == "red" and stored["limits"]["scope"] == "default:outdoor"
    assert len(weather.list_assessments(house, performance_id=int(perf["id"]))) == 1
    # A performed/cancelled performance cannot be assessed.
    boxoffice.set_performance_status(house, ACTOR, int(perf["id"]), "cancelled")
    with pytest.raises(StateError):
        weather.preview_assessment(house, int(perf["id"]), at=BEFORE)


def test_assessment_lightning_and_staleness(house: sqlite3.Connection) -> None:
    perf = performance(house)
    forecast(house, condition="storm", lightning_km_x10=80)
    observation(house, lightning_km_x10=140)  # approaching the 10km radius
    verdict = weather.preview_assessment(house, int(perf["id"]), at=BEFORE)
    assert verdict["level"] == "red" and verdict["lightning_within_radius"]
    assert any(r["code"] == "lightning" for r in verdict["reasons"])
    # Stale observation near curtain is amber on its own.
    other = performance(house, "2026-08-16T19:30")
    forecast(
        house,
        issued_at="2026-08-16T08:00",
        valid_from="2026-08-16T18:00",
        valid_to="2026-08-17T00:00",
    )
    verdict = weather.preview_assessment(house, int(other["id"]), at="2026-08-16T17:00")
    assert verdict["level"] == "amber"
    assert any(r["code"] == "observation_stale" for r in verdict["reasons"])
    # Far-future performance with a forecast needs no observation yet.
    verdict = weather.preview_assessment(house, int(other["id"]), at="2026-08-16T09:00")
    assert verdict["level"] == "green", verdict["reasons"]


def test_refund_exposure_exact_cents(house: sqlite3.Connection) -> None:
    perf = performance(house)
    sell(house, int(perf["id"]), "STALLS:A1,STALLS:A2")  # 2 x 2500 + 300 fee
    sell(
        house,
        int(perf["id"]),
        "STALLS:A3",
        buyer_name="Cy Other",
        buyer_email="cy@example.com",
        fee_cents=150,
    )
    boxoffice.hold(
        house,
        ACTOR,
        performance_id=int(perf["id"]),
        ticket_class_code="STD",
        seat_refs=("STALLS:A4",),
        buyer_name="Hal Hold",
        now="2026-08-14T16:00",
    )
    exposure = weather.refund_exposure(house, int(perf["id"]))
    assert exposure["sold_tickets"] == 3 and exposure["held_tickets"] == 1
    assert exposure["orders"] == 2 and exposure["buyers"] == 2
    assert exposure["paid_cents"] == 7500 and exposure["fee_cents"] == 450
    assert exposure["exposure_cents"] == 7950


def test_decide_proceed_rules(house: sqlite3.Connection) -> None:
    perf = performance(house)
    forecast(house)
    observation(house)
    decision = weather.decide(
        house,
        ACTOR,
        int(perf["id"]),
        decision="proceed",
        decided_at=BEFORE,
        decider="Sam Stage",
        rationale="clear evening",
    )
    assert decision["assessment_level"] == "green" and decision["tasks"] == []
    # Red needs a named override with a reason.
    forecast(house, issued_at="2026-08-14T13:00", wind_kph_x10=500, gust_kph_x10=650)
    with pytest.raises(StateError) as excinfo:
        weather.decide(
            house,
            ACTOR,
            int(perf["id"]),
            decision="proceed",
            decided_at="2026-08-14T17:30",
            decider="Sam Stage",
            rationale="push on",
        )
    assert excinfo.value.code == "override_required"
    with pytest.raises(ValidationError):  # half an override
        weather.decide(
            house,
            ACTOR,
            int(perf["id"]),
            decision="proceed",
            decided_at="2026-08-14T17:30",
            decider="Sam Stage",
            rationale="push on",
            override_by="Pat Producer",
        )
    decision = weather.decide(
        house,
        ACTOR,
        int(perf["id"]),
        decision="proceed",
        decided_at="2026-08-14T17:30",
        decider="Sam Stage",
        rationale="push on",
        override_by="Pat Producer",
        override_reason="set is wind-rated to 60km/h",
        channels=("social",),
    )
    assert decision["assessment_level"] == "red"
    assert [t["channel"] for t in decision["tasks"]] == ["social"]
    # The earlier proceed is superseded; only one active decision.
    decisions = weather.list_decisions(house, performance_id=int(perf["id"]))
    assert [d["status"] for d in decisions] == ["active", "superseded"]
    # Lightning inside the radius: no override clears it.
    forecast(
        house,
        issued_at="2026-08-14T14:00",
        condition="storm",
        wind_kph_x10=100,
        gust_kph_x10=200,
        lightning_km_x10=60,
    )
    with pytest.raises(StateError) as excinfo:
        weather.decide(
            house,
            ACTOR,
            int(perf["id"]),
            decision="proceed",
            decided_at="2026-08-14T18:00",
            decider="Sam Stage",
            rationale="push on",
            override_by="Pat Producer",
            override_reason="brave",
        )
    assert excinfo.value.code == "lightning_hold"
    # A stale assessment cannot carry a decision.
    stale = weather.record_assessment(house, ACTOR, int(perf["id"]), at="2026-08-13T08:00")
    with pytest.raises(StateError) as excinfo:
        weather.decide(
            house,
            ACTOR,
            int(perf["id"]),
            decision="delay",
            decided_at=BEFORE,
            decider="Sam Stage",
            rationale="wait",
            delay_minutes=30,
            assessment_id=int(stale["id"]),
        )
    assert excinfo.value.code == "assessment_stale"


def test_decide_delay_and_interval_extension(house: sqlite3.Connection) -> None:
    perf = performance(house)
    sell(house, int(perf["id"]), "STALLS:A1,STALLS:A2")
    forecast(house, condition="rain", rain_probability_bp=8000, rain_mm_x10=30)
    observation(house, condition="rain", rain_mm_x10=20)
    decision = weather.decide(
        house,
        ACTOR,
        int(perf["id"]),
        decision="delay",
        decided_at=BEFORE,
        decider="Sam Stage",
        rationale="front passing",
        delay_minutes=45,
    )
    assert decision["new_starts_at"] == "2026-08-14T20:15"
    moved = boxoffice.get_performance(house, int(perf["id"]))
    assert moved["starts_at"] == "2026-08-14T20:15"
    assert {t["channel"] for t in decision["tasks"]} == {"venue_signage", "social", "website"}
    assert all(t["due_at"] == "2026-08-14T17:15" for t in decision["tasks"])
    assert all(t["audience_count"] == 1 for t in decision["tasks"])
    assert decision["refund_exposure_cents"] == 5300
    # Interval extension only during the show.
    with pytest.raises(StateError):
        weather.decide(
            house,
            ACTOR,
            int(perf["id"]),
            decision="interval_extension",
            decided_at="2026-08-14T19:00",
            decider="Sam Stage",
            rationale="rain break",
            delay_minutes=20,
        )
    decision = weather.decide(
        house,
        ACTOR,
        int(perf["id"]),
        decision="interval_extension",
        decided_at="2026-08-14T21:30",
        decider="Sam Stage",
        rationale="rain break",
        delay_minutes=20,
    )
    assert decision["delay_minutes"] == 20 and decision["new_starts_at"] is None
    with pytest.raises(ValidationError):  # delay too short
        weather.decide(
            house,
            ACTOR,
            int(perf["id"]),
            decision="delay",
            decided_at="2026-08-14T21:40",
            decider="Sam Stage",
            rationale="more",
            delay_minutes=2,
        )
    # A delay into another performance on the stage is refused.
    clash = performance(house, "2026-08-15T19:30")
    performance(house, "2026-08-15T22:30")
    with pytest.raises(ConflictError):
        weather.decide(
            house,
            ACTOR,
            int(clash["id"]),
            decision="delay",
            decided_at="2026-08-15T17:00",
            decider="Sam Stage",
            rationale="wait",
            delay_minutes=120,
        )


def test_decide_cancel_refunds_and_tasks(house: sqlite3.Connection) -> None:
    perf = performance(house)
    sell(house, int(perf["id"]), "STALLS:A1,STALLS:A2")
    forecast(house, condition="storm", wind_kph_x10=600, gust_kph_x10=800)
    decision = weather.decide(
        house,
        ACTOR,
        int(perf["id"]),
        decision="cancel",
        decided_at=BEFORE,
        decider="Pat Producer",
        rationale="unsafe rigging wind",
    )
    assert decision["refund_exposure_cents"] == 5300
    assert decision["refunded_cents"] == 5300  # tickets plus the fee
    assert boxoffice.get_performance(house, int(perf["id"]))["status"] == "cancelled"
    house_report = boxoffice.house_report(house, int(perf["id"]))
    assert house_report["sold"] == 0 and house_report["refunded_cents"] == 5000
    channels = {t["channel"] for t in decision["tasks"]}
    assert channels == {"email", "sms", "website", "social", "box_office_phone", "press"}
    assert all(t["due_at"] == "2026-08-14T18:00" for t in decision["tasks"])
    with pytest.raises(StateError):  # no decisions on a cancelled show
        weather.decide(
            house,
            ACTOR,
            int(perf["id"]),
            decision="proceed",
            decided_at=BEFORE,
            decider="Sam Stage",
            rationale="changed mind",
        )


def test_decide_move_indoors(house: sqlite3.Connection) -> None:
    perf = performance(house)
    sell(house, int(perf["id"]), "STALLS:A1,STALLS:A2,STALLS:A3")
    forecast(house, condition="rain", rain_probability_bp=9500, rain_mm_x10=80)
    # The booth seats two; three are sold.
    with pytest.raises(StateError) as excinfo:
        weather.decide(
            house,
            ACTOR,
            int(perf["id"]),
            decision="move_indoors",
            decided_at=BEFORE,
            decider="Sam Stage",
            rationale="rain",
            target_venue_code="PARK",
            target_stage_code="BOOTH",
        )
    assert excinfo.value.code == "target_too_small"
    # Moving to another outdoor stage is refused (same stage here).
    with pytest.raises(StateError):
        weather.decide(
            house,
            ACTOR,
            int(perf["id"]),
            decision="move_indoors",
            decided_at=BEFORE,
            decider="Sam Stage",
            rationale="rain",
            target_venue_code="PARK",
            target_stage_code="LAWN",
        )
    decision = weather.decide(
        house,
        ACTOR,
        int(perf["id"]),
        decision="move_indoors",
        decided_at=BEFORE,
        decider="Sam Stage",
        rationale="rain",
        target_venue_code="PARK",
        target_stage_code="HALL",
    )
    assert decision["target_stage_code"] == "HALL"
    moved = boxoffice.get_performance(house, int(perf["id"]))
    assert moved["stage_code"] == "HALL" and moved["capacity"] == 20
    assert {t["channel"] for t in decision["tasks"]} == {
        "email",
        "sms",
        "website",
        "venue_signage",
    }
    # An occupied hall refuses the next move.
    productions.add_production(
        house, ACTOR, code="tempest", title="The Tempest", runtime_minutes=120
    )
    productions.set_production_status(house, ACTOR, "TEMPEST", "approved")
    other = boxoffice.add_performance(
        house,
        ACTOR,
        production_code="TEMPEST",
        venue_code="PARK",
        stage_code="LAWN",
        starts_at=CURTAIN,
    )
    with pytest.raises(ConflictError):
        weather.decide(
            house,
            ACTOR,
            int(other["id"]),
            decision="move_indoors",
            decided_at=BEFORE,
            decider="Sam Stage",
            rationale="rain",
            target_venue_code="PARK",
            target_stage_code="HALL",
        )


def test_hold_all_clear_evidence(house: sqlite3.Connection) -> None:
    perf = performance(house)
    observation(house, observed_at="2026-08-14T18:00", condition="storm", lightning_km_x10=50)
    hold = weather.active_hold(house, int(perf["id"]))
    assert hold is not None
    # Proceed is blocked while the hold is active.
    with pytest.raises(StateError) as excinfo:
        weather.decide(
            house,
            ACTOR,
            int(perf["id"]),
            decision="proceed",
            decided_at="2026-08-14T18:10",
            decider="Sam Stage",
            rationale="go",
            override_by="Pat Producer",
            override_reason="brave",
        )
    assert excinfo.value.code == "hold_active"
    # Too early: the 30-minute clear period runs from the 18:00 strike.
    with pytest.raises(StateError) as excinfo:
        weather.clear_hold(
            house,
            ACTOR,
            int(hold["id"]),
            cleared_at="2026-08-14T18:20",
            note="looks fine",
        )
    assert excinfo.value.code == "clear_period"
    # Period elapsed but no confirming observation.
    with pytest.raises(StateError) as excinfo:
        weather.clear_hold(
            house,
            ACTOR,
            int(hold["id"]),
            cleared_at="2026-08-14T18:35",
            note="looks fine",
        )
    assert excinfo.value.code == "no_all_clear_evidence"
    # A fresh strike restarts the clock.
    observation(house, observed_at="2026-08-14T18:40", condition="storm", lightning_km_x10=70)
    observation(house, observed_at="2026-08-14T19:00", lightning_km_x10=180)
    with pytest.raises(StateError) as excinfo:
        weather.clear_hold(
            house,
            ACTOR,
            int(hold["id"]),
            cleared_at="2026-08-14T19:05",
            note="moving away",
        )
    assert excinfo.value.code == "clear_period"
    cleared = weather.clear_hold(
        house,
        ACTOR,
        int(hold["id"]),
        cleared_at="2026-08-14T19:15",
        note="cell beyond radius, clear period served",
    )
    assert cleared["status"] == "cleared" and cleared["duration_minutes"] == 75
    with pytest.raises(StateError):
        weather.clear_hold(
            house, ACTOR, int(hold["id"]), cleared_at="2026-08-14T19:20", note="again"
        )
    # Manual non-lightning hold clears on the note alone; no stacking.
    manual = weather.start_hold(
        house,
        ACTOR,
        int(perf["id"]),
        started_at="2026-08-14T19:20",
        kind="wind",
        detail="gusts over the rig limit",
    )
    with pytest.raises(ConflictError):
        weather.start_hold(
            house,
            ACTOR,
            int(perf["id"]),
            started_at="2026-08-14T19:25",
            kind="rain",
            detail="also rain",
        )
    cleared = weather.clear_hold(
        house,
        ACTOR,
        int(manual["id"]),
        cleared_at="2026-08-14T19:40",
        note="gusts dropped",
    )
    assert cleared["duration_minutes"] == 20
    assert len(weather.list_holds(house, performance_id=int(perf["id"]))) == 2


def test_postpone_proposals_and_accept(house: sqlite3.Connection) -> None:
    perf = performance(house)
    sell(house, int(perf["id"]), "STALLS:A1,STALLS:A2")
    forecast(house, condition="storm", wind_kph_x10=550, gust_kph_x10=750)
    with pytest.raises(StateError):  # proposals need a postponed show
        weather.generate_proposals(house, ACTOR, int(perf["id"]), at=BEFORE)
    decision = weather.decide(
        house,
        ACTOR,
        int(perf["id"]),
        decision="postpone",
        decided_at=BEFORE,
        decider="Pat Producer",
        rationale="storm front",
    )
    assert boxoffice.get_performance(house, int(perf["id"]))["status"] == "postponed"
    assert {t["channel"] for t in decision["tasks"]} == {
        "email",
        "sms",
        "website",
        "social",
        "box_office_phone",
    }
    # Book out the next day's matinee and evening on the lawn.
    performance(house, "2026-08-15T14:00")
    performance(house, "2026-08-15T19:30")
    proposals = weather.generate_proposals(
        house, ACTOR, int(perf["id"]), at="2026-08-14T18:00", max_results=3
    )
    assert [p["proposed_starts_at"] for p in proposals] == [
        "2026-08-16T14:00",
        "2026-08-16T19:30",
        "2026-08-17T14:00",
    ]
    # Rejected candidates are recorded with reasons, not silently dropped.
    import json as _json

    detail = house.execute(
        "SELECT detail FROM audit_log WHERE action = 'weather.proposals_generate'"
        " ORDER BY id DESC LIMIT 1"
    ).fetchone()[0]
    rejected_candidates = _json.loads(detail)["rejected_candidates"]
    assert rejected_candidates
    assert all(r["reason_code"] and r["reason"] for r in rejected_candidates)
    # Rejecting one keeps the rest open.
    rejected = weather.reject_proposal(
        house,
        ACTOR,
        int(proposals[0]["id"]),
        decided_at="2026-08-14T19:00",
        decider="Pat Producer",
        note="cast unavailable at matinee",
    )
    assert rejected["status"] == "rejected"
    accepted = weather.accept_proposal(
        house,
        ACTOR,
        int(proposals[1]["id"]),
        decided_at="2026-08-14T19:05",
        decider="Pat Producer",
        rationale="evening slot works",
    )
    assert accepted["status"] == "accepted"
    assert accepted["performance_status"] == "on_sale"  # tickets were sold
    moved = boxoffice.get_performance(house, int(perf["id"]))
    assert moved["starts_at"] == "2026-08-16T19:30" and moved["status"] == "on_sale"
    assert accepted["decision"]["decision"] == "reschedule"
    assert {t["channel"] for t in accepted["decision"]["tasks"]} == {
        "email",
        "sms",
        "website",
    }
    statuses = {
        p["id"]: p["status"] for p in weather.list_proposals(house, performance_id=int(perf["id"]))
    }
    assert statuses[proposals[2]["id"]] == "superseded"
    with pytest.raises(StateError):  # already accepted
        weather.accept_proposal(
            house,
            ACTOR,
            int(proposals[1]["id"]),
            decided_at="2026-08-14T20:00",
            decider="Pat Producer",
            rationale="again",
        )


def test_proposal_regeneration_and_expiry(house: sqlite3.Connection) -> None:
    perf = performance(house)
    weather.decide(
        house,
        ACTOR,
        int(perf["id"]),
        decision="postpone",
        decided_at=BEFORE,
        decider="Pat Producer",
        rationale="storm",
    )
    first = weather.generate_proposals(house, ACTOR, int(perf["id"]), at=BEFORE)
    second = weather.generate_proposals(house, ACTOR, int(perf["id"]), at="2026-08-14T18:00")
    assert second and second[0]["proposed_starts_at"] == "2026-08-15T14:00"
    old = weather.list_proposals(house, performance_id=int(perf["id"]), status="superseded")
    assert {p["id"] for p in old} == {p["id"] for p in first}
    with pytest.raises(StateError) as excinfo:  # slot has passed
        weather.accept_proposal(
            house,
            ACTOR,
            int(second[0]["id"]),
            decided_at="2026-08-15T15:00",
            decider="Pat Producer",
            rationale="too late",
        )
    assert excinfo.value.code == "proposal_expired"
    # No sold tickets: acceptance returns to scheduled.
    accepted = weather.accept_proposal(
        house,
        ACTOR,
        int(second[1]["id"]),
        decided_at="2026-08-14T19:00",
        decider="Pat Producer",
        rationale="evening",
    )
    assert accepted["performance_status"] == "scheduled"


def test_tasks_and_backlog(house: sqlite3.Connection) -> None:
    perf = performance(house)
    sell(house, int(perf["id"]), "STALLS:A1")
    decision = weather.decide(
        house,
        ACTOR,
        int(perf["id"]),
        decision="cancel",
        decided_at=BEFORE,
        decider="Pat Producer",
        rationale="storm",
    )
    tasks = {t["channel"]: t for t in decision["tasks"]}
    done = weather.complete_task(
        house,
        ACTOR,
        int(tasks["email"]["id"]),
        at="2026-08-14T17:30",
        note="sent to 1 buyer",
    )
    assert done["status"] == "done" and not done["late"]
    late = weather.complete_task(
        house,
        ACTOR,
        int(tasks["sms"]["id"]),
        at="2026-08-14T19:00",
        note="gateway delayed",
    )
    assert late["late"]
    waived = weather.waive_task(
        house,
        ACTOR,
        int(tasks["press"]["id"]),
        at="2026-08-14T17:40",
        note="no press invited",
    )
    assert waived["status"] == "waived"
    with pytest.raises(StateError):
        weather.complete_task(
            house, ACTOR, int(tasks["email"]["id"]), at="2026-08-14T18:00", note="again"
        )
    backlog = weather.comm_backlog(house, at="2026-08-14T20:00")
    assert backlog["pending"] == 3
    assert backlog["by_channel"] == {"website": 1, "social": 1, "box_office_phone": 1}
    overdue = weather.list_tasks(house, overdue_at="2026-08-14T20:00")
    assert len(overdue) == 3
    assert len(weather.list_tasks(house, status="done")) == 2


def test_reports_accuracy_holds_at_risk_health(house: sqlite3.Connection) -> None:
    perf = performance(house)
    forecast(
        house,
        wind_kph_x10=200,
        gust_kph_x10=300,
        rain_probability_bp=8000,
        rain_mm_x10=40,
        temp_min_c_x10=180,
        temp_max_c_x10=220,
        lightning_km_x10=80,
    )
    observation(
        house,
        observed_at="2026-08-14T19:00",
        condition="rain",
        wind_kph_x10=260,
        gust_kph_x10=340,
        rain_mm_x10=25,
        temp_c_x10=190,
        lightning_km_x10=60,
    )
    # The 19:00 strike auto-holds the show; clear it on evidence.
    hold = weather.active_hold(house, int(perf["id"]))
    assert hold is not None
    observation(house, observed_at="2026-08-14T19:20", lightning_km_x10=200)
    weather.clear_hold(
        house,
        ACTOR,
        int(hold["id"]),
        cleared_at="2026-08-14T19:35",
        note="cell passed",
    )
    accuracy = weather.forecast_accuracy(house, venue_code="PARK")
    assert len(accuracy) == 1
    row = accuracy[0]
    assert row["source_code"] == "FC1" and row["matched"] == 1
    # Observations in window average wind (260+90)/2=175 vs forecast 200.
    assert row["wind_mae_kph_x10"] == 25
    assert row["lightning_hits"] == 1 and row["lightning_misses"] == 0
    # Rain fell; Brier for 80% is (8000-10000)^2/10000 = 400bp.
    assert row["rain_brier_bp"] == 400
    summary = weather.holds_summary(house)
    assert summary[0]["holds"] == 1 and summary[0]["total_minutes"] == 35
    assert summary[0]["automatic"] == 1 and summary[0]["active"] == 0
    # At-risk: a red show tomorrow, a green one the day after.
    risky = performance(house, "2026-08-15T19:30")
    forecast(
        house,
        issued_at="2026-08-14T09:00",
        valid_from="2026-08-15T18:00",
        valid_to="2026-08-16T00:00",
        condition="storm",
        wind_kph_x10=600,
        gust_kph_x10=800,
    )
    calm = performance(house, "2026-08-16T19:30")
    forecast(
        house,
        issued_at="2026-08-14T09:00",
        valid_from="2026-08-16T18:00",
        valid_to="2026-08-17T00:00",
    )
    at_risk = weather.upcoming_at_risk(house, at="2026-08-14T10:00", within_hours=72)
    ids = [r["performance_id"] for r in at_risk]
    assert int(risky["id"]) in ids and int(calm["id"]) not in ids
    assert at_risk[0]["level"] == "red"
    # Source health flags the never-checked, silent sources.
    health = {
        row["source_code"]: row for row in weather.source_health(house, at="2026-08-14T20:00")
    }
    assert "never_checked" in health["FC1"]["flags"]
    assert "no_observation" in health["LT1"]["flags"]
    assert health["WX1"]["healthy"]
    # Decision history and per-performance history.
    weather.decide(
        house,
        ACTOR,
        int(risky["id"]),
        decision="postpone",
        decided_at="2026-08-14T12:00",
        decider="Pat Producer",
        rationale="storm",
    )
    history_rows = weather.decision_history(house, decision="postpone")
    assert len(history_rows) == 1
    assert history_rows[0]["performance_id"] == risky["id"]
    history = weather.performance_history(house, int(risky["id"]))
    assert history["performance"]["status"] == "postponed"
    assert len(history["decisions"]) == 1 and len(history["tasks"]) == 5
    assert history["limits"]["scope"] == "default:outdoor"


def test_cli_flow_json_and_exit_codes(
    run: Callable[..., int], capsys: pytest.CaptureFixture[str]
) -> None:
    assert run("venue", "add", "park", "Park Theatre") == 0
    assert (
        run(
            "stage",
            "add",
            "PARK",
            "lawn",
            "Great Lawn",
            "--type",
            "outdoor",
            "--licensed-capacity",
            "100",
        )
        == 0
    )
    assert run("section", "add", "PARK", "LAWN", "stalls", "Stalls") == 0
    assert run("seat", "add-row", "PARK", "LAWN", "STALLS", "A", "20") == 0
    assert run("production", "add", "midsummer", "Midsummer", "--runtime-minutes", "120") == 0
    assert run("production", "status", "MIDSUMMER", "approved") == 0
    assert run("performance", "add", "MIDSUMMER", "PARK", "LAWN", CURTAIN) == 0
    capsys.readouterr()
    assert (
        run(
            "weather",
            "source-add",
            "fc1",
            "Forecast feed",
            "PARK",
            "--kind",
            "forecast_service",
        )
        == 0
    )
    assert run("weather", "source-add", "wx1", "Lawn station", "PARK") == 0
    assert (
        run(
            "weather",
            "forecast-record",
            "FC1",
            "2026-08-14T08:00",
            "2026-08-14T18:00",
            "2026-08-15T00:00",
            "--condition",
            "storm",
            "--wind",
            "55",
            "--gust",
            "72.5",
            "--rain-probability",
            "90",
            "--rain",
            "8",
            "--temp-min",
            "18",
            "--temp-max",
            "24",
        )
        == 0
    )
    assert (
        run(
            "weather",
            "observation-record",
            "WX1",
            BEFORE,
            "--wind",
            "30",
            "--gust",
            "45",
            "--temp",
            "21.5",
        )
        == 0
    )
    capsys.readouterr()
    # Red preview exits 1; recording the assessment answers 0.
    assert run("weather", "check", "1", BEFORE) == 1
    out = capsys.readouterr().out
    assert "RED" in out and "exceeds" in out
    assert run("--json", "weather", "assess", "1", BEFORE) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["level"] == "red" and payload["limits"]["scope"] == "default:outdoor"
    assert (
        run(
            "weather",
            "decide",
            "1",
            "postpone",
            BEFORE,
            "--decider",
            "Pat Producer",
            "--rationale",
            "storm front",
        )
        == 0
    )
    capsys.readouterr()
    assert run("--json", "weather", "propose", "1", "2026-08-14T18:00") == 0
    proposals = json.loads(capsys.readouterr().out)
    assert proposals[0]["proposed_starts_at"] == "2026-08-15T14:00"
    assert (
        run(
            "weather",
            "proposal-accept",
            str(proposals[0]["id"]),
            "2026-08-14T19:00",
            "--decider",
            "Pat Producer",
            "--rationale",
            "matinee works",
        )
        == 0
    )
    capsys.readouterr()
    assert run("--json", "weather", "history", "1") == 0
    history = json.loads(capsys.readouterr().out)
    assert history["performance"]["starts_at"] == "2026-08-15T14:00"
    assert len(history["decisions"]) == 2
    assert run("weather", "limits-show", "1") == 0
    assert (
        run(
            "weather",
            "limits-set",
            "--venue",
            "PARK",
            "--stage",
            "LAWN",
            "--max-wind",
            "35",
            "--lightning-radius",
            "12",
        )
        == 0
    )
    capsys.readouterr()
    assert run("--json", "weather", "limits-list") == 0
    limits = json.loads(capsys.readouterr().out)
    assert limits[0]["max_wind_kph_x10"] == 350
    assert limits[0]["lightning_radius_km_x10"] == 120
    # Exit codes: not found 1, unusable input 2, anonymous mutation 2.
    assert run("weather", "source-show", "NOPE") == 1
    capsys.readouterr()
    assert (
        run(
            "weather",
            "forecast-record",
            "FC1",
            "2026-08-14T08:00",
            "2026-08-14T18:00",
            "2026-08-15T00:00",
            "--wind",
            "fast",
        )
        == 2
    )
    capsys.readouterr()
    assert run("weather", "source-add", "wx2", "Second", "PARK", actor=None) == 2
    capsys.readouterr()
    for argv in (
        ("weather", "source-list"),
        ("weather", "forecast-list"),
        ("weather", "observation-list"),
        ("weather", "assessment-list"),
        ("weather", "decision-list"),
        ("weather", "hold-list"),
        ("weather", "task-list"),
        ("weather", "exposure", "1"),
        ("weather", "decisions"),
        ("weather", "accuracy"),
        ("weather", "holds-summary"),
        ("weather", "at-risk", "2026-08-14T10:00"),
        ("weather", "source-health", "2026-08-14T20:00"),
        ("weather", "backlog", "2026-08-14T20:00"),
    ):
        assert run(*argv) == 0, argv
        capsys.readouterr()


def test_export_round_trip_includes_weather_and_animals(
    house: sqlite3.Connection, tmp_path: Path
) -> None:
    perf = performance(house)
    forecast(house)
    forecast(house, issued_at="2026-08-14T12:00")  # supersedes: self-FK row
    observation(house)
    weather.decide(
        house,
        ACTOR,
        int(perf["id"]),
        decision="postpone",
        decided_at=BEFORE,
        decider="Pat Producer",
        rationale="storm",
    )
    document = portability.build_export(house)
    assert document["counts"]["weather_sources"] == 3
    assert document["counts"]["weather_forecasts"] == 2
    assert document["counts"]["weather_decisions"] == 1
    assert document["counts"]["weather_comm_tasks"] == 5
    assert "animal_handlers" in document["tables"]
    other = connect(tmp_path / "fresh.db")
    try:
        result = portability.import_document(other, ACTOR, document)
        assert result["skipped_total"] == 0
        assert (
            other.execute(
                "SELECT COUNT(*) FROM weather_forecasts WHERE status = 'superseded'"
            ).fetchone()[0]
            == 1
        )
        assert weather.list_decisions(other)[0]["decision"] == "postpone"
    finally:
        other.close()


def test_migration_from_schema_59(tmp_path: Path) -> None:
    path = tmp_path / "old.db"
    raw = sqlite3.connect(path, isolation_level=None)
    for number, script in MIGRATIONS:
        if number > 59:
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
        assert current_version(conn) == SCHEMA_VERSION >= 60
        tables = {
            row["name"]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            ).fetchall()
        }
        assert {
            "weather_sources",
            "weather_source_checks",
            "weather_forecasts",
            "weather_observations",
            "weather_limits",
            "weather_assessments",
            "weather_decisions",
            "weather_holds",
            "weather_comm_tasks",
            "weather_reschedule_proposals",
        } <= tables
        assert conn.execute("SELECT code FROM venues").fetchone()["code"] == "GRAND"
    finally:
        conn.close()


def test_list_sources_batched_matches_single_views(house: sqlite3.Connection) -> None:
    forecast(house)
    forecast(house, issued_at="2026-08-14T12:00")
    observation(house)
    listed = weather.list_sources(house)
    assert listed == [weather.get_source(house, str(view["code"])) for view in listed]
    assert weather.list_sources(house, status="retired") == []
