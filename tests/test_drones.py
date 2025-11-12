"""Drones: house model, safety gates, lifecycle cascades, hires, digest."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable

import pytest

from cuelight import boxoffice, drones, people, productions, venues
from cuelight.errors import ConflictError, NotFoundError, StateError, ValidationError
from tests.conftest import ACTOR

# Parent registers these in portability.EXPORT_TABLES at integration.
DRONE_TABLES = (
    "drone_units",
    "drone_pilots",
    "drone_shows",
    "drone_zones",
    "drone_sorties",
    "drone_batteries",
    "drone_weather",
    "drone_checks",
    "drone_incidents",
    "drone_maintenance",
    "drone_hires",
)


def house(conn: sqlite3.Connection) -> dict[str, int]:
    """Venue, productions, people and performances; returns perf ids.

    Ada holds a medium licence (to 2027), Ben a light licence whose
    ticket runs out 2022-03-20, Mia manages, Ivy is inactive.
    Hamlet plays 2022-03-02 and 2022-03-03 evenings; Othello is a
    different production for mismatch checks.
    """
    venues.add_venue(conn, ACTOR, code="grand", name="Grand Theatre")
    venues.add_stage(conn, ACTOR, venue_code="GRAND", code="main", name="Main Stage")
    venues.add_venue(conn, ACTOR, code="annex", name="Annex")
    venues.add_stage(conn, ACTOR, venue_code="ANNEX", code="main", name="Annex Stage")
    productions.add_production(conn, ACTOR, code="hamlet", title="Hamlet", runtime_minutes=120)
    productions.add_production(conn, ACTOR, code="othello", title="Othello")
    productions.set_production_status(conn, ACTOR, "HAMLET", "approved")
    productions.set_production_status(conn, ACTOR, "OTHELLO", "approved")
    for code, name in (
        ("ada", "Ada Pilot"),
        ("ben", "Ben Pilot"),
        ("mia", "Mia Manager"),
        ("sam", "Sam Stage"),
        ("ivy", "Ivy Inactive"),
    ):
        people.add_person(conn, ACTOR, code=code, name=name, email=f"{code}@example.com")
    people.set_person_status(conn, ACTOR, "IVY", "inactive")
    drones.add_pilot(
        conn,
        ACTOR,
        code="lic-ada",
        person_code="ADA",
        licence_class="medium",
        certified_on="2026-01-01",
        expires_on="2027-01-01",
        licence_number="LIC-ADA-1",
    )
    drones.add_pilot(
        conn,
        ACTOR,
        code="lic-ben",
        person_code="BEN",
        licence_class="light",
        certified_on="2025-03-21",
        expires_on="2026-03-20",
    )
    performances = {}
    for label, production, venue, starts in (
        ("evening", "HAMLET", "GRAND", "2026-03-02T19:30"),
        ("next", "HAMLET", "GRAND", "2026-03-03T19:30"),
        ("other", "OTHELLO", "ANNEX", "2026-03-02T20:00"),
    ):
        made = boxoffice.add_performance(
            conn,
            ACTOR,
            production_code=production,
            venue_code=venue,
            stage_code="MAIN",
            starts_at=starts,
        )
        performances[label] = int(made["id"])
    return performances


def unit(conn: sqlite3.Connection, code: str = "falcon1", **overrides: object) -> dict:
    values: dict[str, object] = {
        "code": code,
        "name": "Falcon Light-Show Aircraft",
        "serial": f"SN-{code.upper()}",
        "aircraft_class": "light",
        "max_takeoff_weight_g": 3500,
        "max_speed_kmh": 60,
        "max_altitude_m": 120,
        "purchase_cost_cents": 250_000,
    }
    values.update(overrides)
    return drones.add_unit(conn, ACTOR, **values)  # type: ignore[arg-type]


def battery(conn: sqlite3.Connection, code: str = "bat1", **overrides: object) -> dict:
    values: dict[str, object] = {
        "code": code,
        "serial": f"BATSN-{code.upper()}",
        "cycles": 40,
        "health_pct": 95,
        "charge_pct": 100,
        "purchase_cost_cents": 30_000,
    }
    values.update(overrides)
    return drones.add_battery(conn, ACTOR, **values)  # type: ignore[arg-type]


def inspect(
    conn: sqlite3.Connection,
    unit_code: str = "FALCON1",
    code: str = "insp-falcon1",
    completed_on: str = "2026-02-01",
    cost_cents: int = 12_500,
    kind: str = "inspection",
) -> dict:
    drones.add_maintenance(
        conn,
        ACTOR,
        code=code,
        unit_code=unit_code,
        kind=kind,
        scheduled_on="2026-01-20",
        cost_cents=10_000,
        technician="SkyWorks",
    )
    drones.start_maintenance(conn, ACTOR, code)
    return drones.complete_maintenance(
        conn, ACTOR, code, completed_on=completed_on, cost_cents=cost_cents
    )


def fleet(conn: sqlite3.Connection) -> None:
    """A light and a micro aircraft, inspected, with two batteries."""
    unit(conn)
    unit(
        conn,
        "pixie1",
        name="Pixie Micro",
        aircraft_class="micro",
        max_takeoff_weight_g=240,
        max_speed_kmh=40,
        max_altitude_m=60,
        purchase_cost_cents=80_000,
    )
    battery(conn)
    battery(conn, "bat2", cycles=55, health_pct=92, purchase_cost_cents=28_000)
    inspect(conn)
    inspect(conn, "PIXIE1", "insp-pixie1", cost_cents=7_500)


def show(conn: sqlite3.Connection, code: str = "show1", **overrides: object) -> dict:
    values: dict[str, object] = {
        "code": code,
        "production_code": "HAMLET",
        "title": "Ghost Flight",
        "pic_code": "ADA",
    }
    values.update(overrides)
    return drones.add_show(conn, ACTOR, **values)  # type: ignore[arg-type]


def rigged_show(conn: sqlite3.Connection, code: str = "SHOW1") -> dict:
    """Show with zones and two sorties, assessed.

    Sortie 1 is the light Falcon at 60 m for 10 minutes (estimated
    drain 20% of BAT1); sortie 2 is the micro Pixie at 40 m for 8
    minutes (12% of BAT2). Both land well above the 20% reserve.
    """
    made = show(conn, code.lower())
    drones.add_zone(
        conn,
        ACTOR,
        code=f"aud-{code.lower()}",
        show_code=code,
        name="Front lawn",
        kind="audience",
        max_altitude_m=80,
        min_audience_distance_m=30,
    )
    drones.add_zone(
        conn,
        ACTOR,
        code=f"stg-{code.lower()}",
        show_code=code,
        name="Stage roof",
        kind="stage",
        max_altitude_m=50,
        min_audience_distance_m=5,
    )
    drones.add_zone(
        conn,
        ACTOR,
        code=f"exc-{code.lower()}",
        show_code=code,
        name="Fly tower",
        kind="exclusion",
        max_altitude_m=0,
    )
    drones.add_sortie(
        conn,
        ACTOR,
        show_code=code,
        unit_code="FALCON1",
        battery_code="BAT1",
        zone_code=f"AUD-{code}",
        sequence=1,
        description="Ghost reveal formation",
        effect="formation",
        altitude_m=60,
        speed_kmh=30,
        duration_minutes=10,
        audience_distance_m=50,
    )
    drones.add_sortie(
        conn,
        ACTOR,
        show_code=code,
        unit_code="PIXIE1",
        battery_code="BAT2",
        zone_code=f"AUD-{code}",
        sequence=2,
        description="Firefly chase",
        effect="chase",
        altitude_m=40,
        speed_kmh=20,
        duration_minutes=8,
        audience_distance_m=40,
    )
    drones.assess_show(conn, ACTOR, code, as_of="2026-03-01")
    return made


def approved_show(conn: sqlite3.Connection, code: str = "SHOW1") -> dict:
    rigged_show(conn, code)
    return drones.approve_show(conn, ACTOR, code, as_of="2026-03-01", approver="Mia Manager")


def clear_for_performance(
    conn: sqlite3.Connection, performance_id: int, code: str = "SHOW1"
) -> None:
    """Passing checks of every kind plus calm, fresh weather."""
    drones.add_weather(
        conn,
        ACTOR,
        code=f"wx-{performance_id}",
        show_code=code,
        recorded_at="2026-03-02T18:00",
        recorded_by="Ada Pilot",
        wind_kmh=10,
        gust_kmh=20,
        visibility_m=5000,
        performance_id=performance_id,
        temperature_c=12,
    )
    for kind in drones.CHECK_KINDS:
        drones.add_check(
            conn,
            ACTOR,
            code=f"chk-{performance_id}-{kind}",
            show_code=code,
            kind=kind,
            result="pass",
            checked_at="2026-03-02T18:30",
            checked_by="Ben Pilot",
            performance_id=performance_id,
        )


def blocker_codes(report: dict) -> list[str]:
    return [blocker["code"] for blocker in report["blockers"]]


def warning_codes(report: dict) -> list[str]:
    return [warning["code"] for warning in report["warnings"]]


# -------------------------------------------------------------------- model


def test_house_model_arithmetic_exact() -> None:
    assert drones.class_rank("micro") == 1
    assert drones.class_rank("heavy") == 4
    # The licence must rank at least the aircraft.
    assert drones.licence_covers("medium", "light") is True
    assert drones.licence_covers("light", "light") is True
    assert drones.licence_covers("light", "medium") is False
    assert drones.licence_covers("micro", "heavy") is False
    # Base drain: micro 1.5, light 2.0, medium 2.5, heavy 3.0 %/min.
    assert drones.estimated_consumption_pct("light", 10, 30, 60) == 20
    assert drones.estimated_consumption_pct("micro", 8, 20, 40) == 12
    assert drones.estimated_consumption_pct("medium", 10, 30, 60) == 25
    assert drones.estimated_consumption_pct("heavy", 10, 30, 60) == 30
    # Above three quarters of max speed adds 0.5 %/min: light at
    # 50 of 60 km/h drains 2.5 %/min, so 10 minutes is 25%.
    assert drones.estimated_consumption_pct("light", 10, 50, 60) == 25
    # Exactly three quarters is not above it.
    assert drones.estimated_consumption_pct("light", 10, 45, 60) == 20
    # Estimates round up: micro 7 minutes at 1.5 %/min is 10.5 -> 11.
    assert drones.estimated_consumption_pct("micro", 7, 20, 40) == 11
    # Weather minima by class; gusts get 15 km/h of headroom.
    assert drones.weather_limits("micro") == {
        "wind_limit_kmh": 20,
        "gust_limit_kmh": 35,
        "visibility_min_m": 1000,
    }
    assert drones.weather_limits("heavy")["visibility_min_m"] == 1500
    assert drones.weather_within_limits("light", 30, 45, 1000) is True
    assert drones.weather_within_limits("light", 31, 45, 1000) is False
    assert drones.weather_within_limits("micro", 25, 30, 5000) is False
    assert drones.weather_within_limits("heavy", 25, 30, 1200) is False
    # Flight hours in tenths, half up.
    assert drones.flight_hours_x10(90) == 15
    assert drones.flight_hours_x10(25) == 4
    assert drones.flight_hours_x10(6) == 1
    assert drones.flight_hours_x10(0) == 0
    assert drones.BATTERY_RESERVE_PCT == 20
    assert drones.MIN_TAKEOFF_CHARGE_PCT == 50
    assert drones.MIN_BATTERY_HEALTH_PCT == 70
    assert drones.MAX_BATTERY_CYCLES == 500
    assert drones.INSPECTION_INTERVAL_DAYS == 90
    with pytest.raises(ValidationError):
        drones.class_rank("enormous")
    with pytest.raises(ValidationError):
        drones.estimated_consumption_pct("light", 0, 30, 60)
    with pytest.raises(ValidationError):
        drones.weather_limits("enormous")


# -------------------------------------------------------------------- units


def test_unit_registration_and_validation(conn: sqlite3.Connection) -> None:
    house(conn)
    made = unit(conn)
    assert made["status"] == "active"
    assert made["flight_minutes"] == 0
    assert made["flight_hours_x10"] == 0
    assert made["maintenance_cost_cents"] == 0
    assert made["last_inspection_on"] is None
    assert made["inspection_due_on"] is None
    with pytest.raises(ConflictError) as exc:
        unit(conn)
    assert exc.value.code == "drone_unit_exists"
    with pytest.raises(ConflictError) as exc:
        unit(conn, "falcon2", serial="SN-FALCON1")
    assert exc.value.code == "drone_unit_serial_exists"
    # Class must match the weight band: 3500 g is not micro, and
    # 240 g is not light.
    with pytest.raises(ValidationError) as exc:
        unit(conn, "x1", aircraft_class="micro")
    assert exc.value.code == "aircraft_class_weight"
    with pytest.raises(ValidationError):
        unit(conn, "x1", max_takeoff_weight_g=249)
    with pytest.raises(ValidationError):
        unit(conn, "x1", aircraft_class="heavy", max_takeoff_weight_g=25_000)
    with pytest.raises(ValidationError):
        unit(conn, "x1", max_speed_kmh=0)
    with pytest.raises(ValidationError):
        unit(conn, "x1", max_altitude_m=501)
    with pytest.raises(ValidationError):
        unit(conn, "x1", purchase_cost_cents=-1)
    unit(
        conn,
        "hauler1",
        name="Heavy Hauler",
        aircraft_class="heavy",
        max_takeoff_weight_g=30_000,
        max_speed_kmh=80,
        max_altitude_m=150,
    )
    assert [u["code"] for u in drones.list_units(conn, aircraft_class="heavy")] == ["HAULER1"]
    assert len(drones.list_units(conn, status="active")) == 2
    with pytest.raises(NotFoundError) as exc:
        drones.get_unit(conn, "NOPE")
    assert exc.value.code == "drone_unit_not_found"
    retired = drones.retire_unit(conn, ACTOR, "HAULER1")
    assert retired["status"] == "retired"
    with pytest.raises(StateError) as exc:
        drones.retire_unit(conn, ACTOR, "HAULER1")
    assert exc.value.code == "no_change"


def test_unit_retire_refused_while_out_or_in_work(conn: sqlite3.Connection) -> None:
    house(conn)
    fleet(conn)
    drones.add_hire(
        conn,
        ACTOR,
        code="h1",
        unit_code="PIXIE1",
        hirer="Rival Theatre",
        starts_on="2026-04-01",
        ends_on="2026-04-03",
    )
    drones.hire_out(conn, ACTOR, "H1")
    with pytest.raises(StateError) as exc:
        drones.retire_unit(conn, ACTOR, "PIXIE1")
    assert exc.value.code == "drone_unit_on_hire"
    drones.hire_return(conn, ACTOR, "H1", condition_in="good", returned_on="2026-04-03")
    drones.add_maintenance(
        conn,
        ACTOR,
        code="fix1",
        unit_code="FALCON1",
        kind="repair",
        scheduled_on="2026-04-01",
    )
    drones.start_maintenance(conn, ACTOR, "FIX1")
    with pytest.raises(StateError) as exc:
        drones.retire_unit(conn, ACTOR, "FALCON1")
    assert exc.value.code == "drone_unit_in_maintenance"


# ------------------------------------------------------------------- pilots


def test_pilot_licence_lifecycle(conn: sqlite3.Connection) -> None:
    house(conn)
    ada = drones.get_pilot(conn, "LIC-ADA")
    assert ada["person_code"] == "ADA"
    assert ada["licence_class"] == "medium"
    assert ada["licence_rank"] == 3
    assert [p["code"] for p in drones.list_pilots(conn, licence_class="light")] == ["LIC-BEN"]
    assert len(drones.list_pilots(conn, person_code="ADA")) == 1
    # One licence record per person, whatever the class.
    with pytest.raises(ConflictError) as exc:
        drones.add_pilot(
            conn,
            ACTOR,
            code="lic-ada2",
            person_code="ADA",
            licence_class="heavy",
            certified_on="2026-01-01",
            expires_on="2027-01-01",
        )
    assert exc.value.code == "drone_pilot_exists"
    with pytest.raises(ValidationError) as exc:
        drones.add_pilot(
            conn,
            ACTOR,
            code="lic-mia",
            person_code="MIA",
            licence_class="light",
            certified_on="2026-01-01",
            expires_on="2026-01-01",
        )
    assert exc.value.code == "licence_window"
    with pytest.raises(StateError) as exc:
        drones.add_pilot(
            conn,
            ACTOR,
            code="lic-ivy",
            person_code="IVY",
            licence_class="light",
            certified_on="2026-01-01",
            expires_on="2027-01-01",
        )
    assert exc.value.code == "person_inactive"
    suspended = drones.suspend_pilot(conn, ACTOR, "LIC-BEN")
    assert suspended["status"] == "suspended"
    with pytest.raises(StateError):
        drones.suspend_pilot(conn, ACTOR, "LIC-BEN")
    reactivated = drones.reactivate_pilot(conn, ACTOR, "LIC-BEN", as_of="2026-03-01")
    assert reactivated["status"] == "active"
    with pytest.raises(StateError) as exc:
        drones.reactivate_pilot(conn, ACTOR, "LIC-BEN", as_of="2026-03-01")
    assert exc.value.code == "no_change"
    # Past expiry, reactivation marks the licence expired instead.
    drones.suspend_pilot(conn, ACTOR, "LIC-BEN")
    with pytest.raises(StateError) as exc:
        drones.reactivate_pilot(conn, ACTOR, "LIC-BEN", as_of="2026-03-21")
    assert exc.value.code == "drone_pilot_expired"
    assert drones.get_pilot(conn, "LIC-BEN")["status"] == "expired"
    with pytest.raises(StateError) as exc:
        drones.suspend_pilot(conn, ACTOR, "LIC-BEN")
    assert exc.value.code == "drone_pilot_expired"
    with pytest.raises(NotFoundError) as exc:
        drones.get_pilot(conn, "NOPE")
    assert exc.value.code == "drone_pilot_not_found"


# ---------------------------------------------------------------- batteries


def test_battery_lifecycle_and_floors(conn: sqlite3.Connection) -> None:
    house(conn)
    made = battery(conn)
    assert made["status"] == "available"
    assert made["usable"] is True
    assert made["retirement_due"] is False
    with pytest.raises(ConflictError) as exc:
        battery(conn)
    assert exc.value.code == "drone_battery_exists"
    with pytest.raises(ConflictError) as exc:
        battery(conn, "bat2", serial="BATSN-BAT1")
    assert exc.value.code == "drone_battery_serial_exists"
    # A pack past its floors registers retired, never flyable.
    worn = battery(conn, "bat-worn", health_pct=65)
    assert worn["status"] == "retired"
    assert worn["retirement_due"] is True
    assert worn["usable"] is False
    cycled = battery(conn, "bat-cycled", cycles=500)
    assert cycled["status"] == "retired"
    # Below the takeoff charge floor is registered but not usable.
    flat = battery(conn, "bat-flat", charge_pct=40)
    assert flat["status"] == "available"
    assert flat["usable"] is False
    charged = drones.charge_battery(conn, ACTOR, "BAT-FLAT", charge_pct=90)
    assert charged["charge_pct"] == 90
    assert charged["usable"] is True
    with pytest.raises(StateError) as exc:
        drones.charge_battery(conn, ACTOR, "BAT-FLAT", charge_pct=90)
    assert exc.value.code == "no_change"
    with pytest.raises(StateError) as exc:
        drones.charge_battery(conn, ACTOR, "BAT-WORN", charge_pct=100)
    assert exc.value.code == "drone_battery_retired"
    quarantined = drones.quarantine_battery(conn, ACTOR, "BAT1")
    assert quarantined["status"] == "quarantined"
    assert quarantined["usable"] is False
    with pytest.raises(StateError):
        drones.quarantine_battery(conn, ACTOR, "BAT1")
    # Charging is how a quarantined pack comes back.
    back = drones.charge_battery(conn, ACTOR, "BAT1", charge_pct=100)
    assert back["status"] == "available"
    retired = drones.retire_battery(conn, ACTOR, "BAT-FLAT")
    assert retired["status"] == "retired"
    with pytest.raises(StateError) as exc:
        drones.retire_battery(conn, ACTOR, "BAT-FLAT")
    assert exc.value.code == "no_change"
    assert [b["code"] for b in drones.list_batteries(conn, status="retired")] == [
        "BAT-CYCLED",
        "BAT-FLAT",
        "BAT-WORN",
    ]
    with pytest.raises(NotFoundError) as exc:
        drones.get_battery(conn, "NOPE")
    assert exc.value.code == "drone_battery_not_found"


def test_battery_report_numbers(conn: sqlite3.Connection) -> None:
    house(conn)
    fleet(conn)
    battery(conn, "bat-flat", charge_pct=40, health_pct=80, cycles=10, purchase_cost_cents=5_000)
    battery(conn, "bat-dead", health_pct=60, purchase_cost_cents=9_000)
    report = drones.battery_report(conn)
    assert report["counts"] == {
        "available": 3,
        "charging": 0,
        "quarantined": 0,
        "retired": 1,
    }
    assert report["live_count"] == 3
    # Live value excludes the retired pack: 30000 + 28000 + 5000.
    assert report["live_value_cents"] == 63_000
    # Health (95 + 92 + 80) / 3 = 89.0; charge (100 + 100 + 40) / 3 = 80.0.
    assert report["average_health_pct_x10"] == 890
    assert report["average_charge_pct_x10"] == 800
    assert report["total_cycles"] == 40 + 55 + 10
    assert report["retirement_due_count"] == 0
    assert [b["code"] for b in report["low_charge"]] == ["BAT-FLAT"]
    assert report["usable_count"] == 2


# -------------------------------------------------------------------- shows


def test_show_assessment_prerequisites(conn: sqlite3.Connection) -> None:
    house(conn)
    fleet(conn)
    bare = show(conn, "bare", pic_code=None)
    assert bare["status"] == "draft"
    assert bare["pic_code"] is None
    with pytest.raises(StateError) as exc:
        drones.assess_show(conn, ACTOR, "BARE", as_of="2026-03-01")
    assert exc.value.code == "drone_show_not_assessable"
    assert "no pilot in command" in exc.value.message
    # Mia holds no licence at all.
    with pytest.raises(StateError) as exc:
        drones.set_show_pic(conn, ACTOR, "BARE", "MIA")
    assert exc.value.code == "pic_unlicensed"
    drones.set_show_pic(conn, ACTOR, "BARE", "ADA", as_of="2026-03-01")
    with pytest.raises(StateError) as exc:
        drones.set_show_pic(conn, ACTOR, "BARE", "ADA")
    assert exc.value.code == "no_change"
    # PIC named, but nothing to assess yet.
    with pytest.raises(StateError) as exc:
        drones.assess_show(conn, ACTOR, "BARE", as_of="2026-03-01")
    assert "no sorties" in exc.value.message
    assert "no zones" in exc.value.message
    # A suspended PIC counts for nothing at assessment.
    rigged = rigged_show(conn, "SHOW2")
    assert rigged["status"] == "draft"  # the pre-assessment view
    drones.suspend_pilot(conn, ACTOR, "LIC-ADA")
    show(conn, "show3")
    drones.add_zone(
        conn,
        ACTOR,
        code="aud-show3",
        show_code="SHOW3",
        name="Lawn",
        kind="audience",
        max_altitude_m=80,
        min_audience_distance_m=30,
    )
    drones.add_sortie(
        conn,
        ACTOR,
        show_code="SHOW3",
        unit_code="FALCON1",
        battery_code="BAT1",
        zone_code="AUD-SHOW3",
        sequence=1,
        description="Reveal",
        effect="reveal",
        altitude_m=60,
        speed_kmh=30,
        duration_minutes=10,
        audience_distance_m=50,
    )
    with pytest.raises(StateError) as exc:
        drones.assess_show(conn, ACTOR, "SHOW3", as_of="2026-03-01")
    assert "suspended" in exc.value.message
    drones.reactivate_pilot(conn, ACTOR, "LIC-ADA", as_of="2026-03-01")
    assessed = drones.assess_show(conn, ACTOR, "SHOW3", as_of="2026-03-01")
    assert assessed["status"] == "risk_assessed"
    with pytest.raises(StateError) as exc:
        drones.assess_show(conn, ACTOR, "SHOW3", as_of="2026-03-01")
    assert exc.value.code == "no_change"


def test_pic_licence_class_gate(conn: sqlite3.Connection) -> None:
    house(conn)
    fleet(conn)
    unit(
        conn,
        "hauler1",
        name="Heavy Hauler",
        aircraft_class="heavy",
        max_takeoff_weight_g=30_000,
        max_speed_kmh=80,
        max_altitude_m=150,
    )
    inspect(conn, "HAULER1", "insp-hauler1")
    # Ben's light licence cannot PIC a show flying a heavy unit:
    # refused when the sortie is added under his name...
    show(conn, "heavy1", pic_code="BEN")
    drones.add_zone(
        conn,
        ACTOR,
        code="aud-heavy1",
        show_code="HEAVY1",
        name="Lawn",
        kind="audience",
        max_altitude_m=100,
        min_audience_distance_m=30,
    )
    with pytest.raises(StateError) as exc:
        drones.add_sortie(
            conn,
            ACTOR,
            show_code="HEAVY1",
            unit_code="HAULER1",
            battery_code="BAT1",
            zone_code="AUD-HEAVY1",
            sequence=1,
            description="Banner lift",
            effect="reveal",
            altitude_m=80,
            speed_kmh=30,
            duration_minutes=5,
            audience_distance_m=60,
        )
    assert exc.value.code == "pic_licence_class"
    # ...and refused when he is named PIC over an existing heavy
    # sortie. Ada's medium licence does not cover heavy either.
    show(conn, "heavy2", pic_code=None)
    drones.add_zone(
        conn,
        ACTOR,
        code="aud-heavy2",
        show_code="HEAVY2",
        name="Lawn",
        kind="audience",
        max_altitude_m=100,
        min_audience_distance_m=30,
    )
    drones.add_sortie(
        conn,
        ACTOR,
        show_code="HEAVY2",
        unit_code="HAULER1",
        battery_code="BAT1",
        zone_code="AUD-HEAVY2",
        sequence=1,
        description="Banner lift",
        effect="reveal",
        altitude_m=80,
        speed_kmh=30,
        duration_minutes=5,
        audience_distance_m=60,
    )
    with pytest.raises(StateError) as exc:
        drones.set_show_pic(conn, ACTOR, "HEAVY2", "ADA")
    assert exc.value.code == "pic_licence_class"
    report = drones.readiness(conn, "HEAVY2", as_of="2026-03-01")
    assert "no_pic" in blocker_codes(report)


def test_show_on_frozen_production_refused(conn: sqlite3.Connection) -> None:
    house(conn)
    productions.add_production(conn, ACTOR, code="dead", title="Dead Show")
    productions.set_production_status(conn, ACTOR, "DEAD", "approved")
    productions.set_production_status(conn, ACTOR, "DEAD", "cancelled")
    with pytest.raises(StateError) as exc:
        show(conn, "ghost", production_code="DEAD")
    assert exc.value.code == "production_frozen"
    with pytest.raises(ConflictError):
        show(conn, "dup")
        show(conn, "dup")
    with pytest.raises(NotFoundError) as exc:
        drones.get_show(conn, "NOPE")
    assert exc.value.code == "drone_show_not_found"
    retired = drones.retire_show(conn, ACTOR, "DUP")
    assert retired["status"] == "retired"
    with pytest.raises(StateError) as exc:
        drones.retire_show(conn, ACTOR, "DUP")
    assert exc.value.code == "no_change"


def test_approval_gate_and_separation_of_duties(conn: sqlite3.Connection) -> None:
    house(conn)
    fleet(conn)
    rigged_show(conn)
    report = drones.readiness(conn, "SHOW1", as_of="2026-03-01")
    assert report["ready"] is True
    assert report["blockers"] == []
    # No weather yet is a warning, not a blocker, at approval time.
    assert warning_codes(report) == ["weather_not_recorded"]
    assert report["sorties"][0]["estimated_consumption_pct"] == 20
    assert report["batteries"][0]["landing_charge_pct"] == 80
    # The PIC does not sign off their own show, by name, any case.
    with pytest.raises(StateError) as exc:
        drones.approve_show(conn, ACTOR, "SHOW1", as_of="2026-03-01", approver="ada pilot")
    assert exc.value.code == "approver_is_pic"
    approved = drones.approve_show(conn, ACTOR, "SHOW1", as_of="2026-03-01", approver="Mia Manager")
    assert approved["status"] == "approved"
    assert approved["approved_by"] == "Mia Manager"
    assert approved["sortie_count"] == 2
    assert approved["zone_count"] == 3
    assert approved["planned_minutes"] == 18
    assert approved["aircraft_classes"] == ["micro", "light"]
    with pytest.raises(StateError) as exc:
        drones.approve_show(conn, ACTOR, "SHOW1", as_of="2026-03-01", approver="Mia Manager")
    assert exc.value.code == "no_change"
    # An approved show is frozen against sorties, zones and PIC swaps.
    with pytest.raises(StateError) as exc:
        drones.add_zone(
            conn,
            ACTOR,
            code="late-zone",
            show_code="SHOW1",
            name="Late",
            kind="stage",
            max_altitude_m=40,
            min_audience_distance_m=5,
        )
    assert exc.value.code == "drone_show_approved"
    with pytest.raises(StateError) as exc:
        drones.set_show_pic(conn, ACTOR, "SHOW1", "BEN")
    assert exc.value.code == "drone_show_approved"
    with pytest.raises(StateError) as exc:
        drones.add_sortie(
            conn,
            ACTOR,
            show_code="SHOW1",
            unit_code="FALCON1",
            battery_code="BAT1",
            zone_code="AUD-SHOW1",
            sequence=3,
            description="Late",
            effect="finale",
            altitude_m=60,
            speed_kmh=30,
            duration_minutes=5,
            audience_distance_m=50,
        )
    assert exc.value.code == "drone_show_approved"


def test_approval_refused_from_draft_and_with_blockers(conn: sqlite3.Connection) -> None:
    house(conn)
    fleet(conn)
    show(conn, "drafty")
    with pytest.raises(StateError) as exc:
        drones.approve_show(conn, ACTOR, "DRAFTY", as_of="2026-03-01", approver="Mia Manager")
    assert exc.value.code == "drone_show_not_assessed"
    rigged_show(conn)
    # Quarantining a named battery after assessment blocks approval.
    drones.quarantine_battery(conn, ACTOR, "BAT1")
    report = drones.readiness(conn, "SHOW1", as_of="2026-03-01")
    assert report["ready"] is False
    assert "battery_not_flyable" in blocker_codes(report)
    with pytest.raises(StateError) as exc:
        drones.approve_show(conn, ACTOR, "SHOW1", as_of="2026-03-01", approver="Mia Manager")
    assert exc.value.code == "drone_show_not_ready"
    drones.charge_battery(conn, ACTOR, "BAT1", charge_pct=100)
    assert drones.readiness(conn, "SHOW1", as_of="2026-03-01")["ready"] is True


# -------------------------------------------------------------- zones/sorties


def test_zone_rules(conn: sqlite3.Connection) -> None:
    house(conn)
    fleet(conn)
    show(conn)
    # House minimum audience distances by kind.
    with pytest.raises(ValidationError) as exc:
        drones.add_zone(
            conn,
            ACTOR,
            code="z1",
            show_code="SHOW1",
            name="Too close",
            kind="audience",
            max_altitude_m=80,
            min_audience_distance_m=20,
        )
    assert exc.value.code == "zone_audience_distance"
    with pytest.raises(ValidationError):
        drones.add_zone(
            conn,
            ACTOR,
            code="z1",
            show_code="SHOW1",
            name="Performer",
            kind="performer",
            max_altitude_m=60,
            min_audience_distance_m=10,
        )
    # An exclusion zone caps altitude at zero; other zones allow some.
    with pytest.raises(ValidationError) as exc:
        drones.add_zone(
            conn,
            ACTOR,
            code="z1",
            show_code="SHOW1",
            name="Tower",
            kind="exclusion",
            max_altitude_m=10,
        )
    assert exc.value.code == "exclusion_altitude"
    with pytest.raises(ValidationError) as exc:
        drones.add_zone(
            conn,
            ACTOR,
            code="z1",
            show_code="SHOW1",
            name="Flat",
            kind="stage",
            max_altitude_m=0,
            min_audience_distance_m=5,
        )
    assert exc.value.code == "zone_altitude"
    zone = drones.add_zone(
        conn,
        ACTOR,
        code="aud1",
        show_code="SHOW1",
        name="Lawn",
        kind="audience",
        max_altitude_m=80,
        min_audience_distance_m=30,
    )
    assert zone["show_code"] == "SHOW1"
    with pytest.raises(ConflictError) as exc:
        drones.add_zone(
            conn,
            ACTOR,
            code="aud1",
            show_code="SHOW1",
            name="Again",
            kind="audience",
            max_altitude_m=80,
            min_audience_distance_m=30,
        )
    assert exc.value.code == "drone_zone_exists"
    assert [z["code"] for z in drones.list_zones(conn, kind="audience")] == ["AUD1"]


def sortie_kwargs(**overrides: object) -> dict:
    values: dict[str, object] = {
        "show_code": "SHOW1",
        "unit_code": "FALCON1",
        "battery_code": "BAT1",
        "zone_code": "AUD-SHOW1",
        "sequence": 1,
        "description": "Reveal",
        "effect": "reveal",
        "altitude_m": 60,
        "speed_kmh": 30,
        "duration_minutes": 10,
        "audience_distance_m": 50,
    }
    values.update(overrides)
    return values


def test_sortie_rules(conn: sqlite3.Connection) -> None:
    house(conn)
    fleet(conn)
    rigged_show(conn)
    # A second show to plan against, sharing the fleet.
    show(conn, "show2")
    drones.add_zone(
        conn,
        ACTOR,
        code="aud-show2",
        show_code="SHOW2",
        name="Lawn",
        kind="audience",
        max_altitude_m=80,
        min_audience_distance_m=30,
    )
    drones.add_zone(
        conn,
        ACTOR,
        code="exc-show2",
        show_code="SHOW2",
        name="Tower",
        kind="exclusion",
        max_altitude_m=0,
    )
    base = sortie_kwargs(show_code="SHOW2", zone_code="AUD-SHOW2")
    # Altitude over the zone cap (80) though under the unit cap (120).
    with pytest.raises(ValidationError) as exc:
        drones.add_sortie(conn, ACTOR, **{**base, "altitude_m": 90})  # type: ignore[arg-type]
    assert exc.value.code == "sortie_altitude_over_cap"
    # Altitude over the unit cap (Pixie 60) though under the zone cap.
    with pytest.raises(ValidationError) as exc:
        drones.add_sortie(
            conn,
            ACTOR,
            **{**base, "unit_code": "PIXIE1", "altitude_m": 70},  # type: ignore[arg-type]
        )
    assert exc.value.code == "sortie_altitude_over_cap"
    with pytest.raises(ValidationError) as exc:
        drones.add_sortie(conn, ACTOR, **{**base, "speed_kmh": 61})  # type: ignore[arg-type]
    assert exc.value.code == "sortie_speed_over_max"
    with pytest.raises(ValidationError) as exc:
        drones.add_sortie(conn, ACTOR, **{**base, "audience_distance_m": 25})  # type: ignore[arg-type]
    assert exc.value.code == "sortie_audience_distance"
    with pytest.raises(StateError) as exc:
        drones.add_sortie(conn, ACTOR, **{**base, "zone_code": "EXC-SHOW2"})  # type: ignore[arg-type]
    assert exc.value.code == "exclusion_zone_sortie"
    # A zone from another show proves nothing about this one.
    with pytest.raises(ValidationError) as exc:
        drones.add_sortie(conn, ACTOR, **{**base, "zone_code": "AUD-SHOW1"})  # type: ignore[arg-type]
    assert exc.value.code == "zone_show_mismatch"
    made = drones.add_sortie(conn, ACTOR, **base)  # type: ignore[arg-type]
    assert made["altitude_cap_m"] == 80
    assert made["estimated_consumption_pct"] == 20
    with pytest.raises(ConflictError) as exc:
        drones.add_sortie(conn, ACTOR, **base)  # type: ignore[arg-type]
    assert exc.value.code == "drone_sortie_exists"
    # A maintenance unit takes no sorties.
    drones.add_maintenance(
        conn,
        ACTOR,
        code="fix-pixie",
        unit_code="PIXIE1",
        kind="repair",
        scheduled_on="2026-03-05",
    )
    drones.start_maintenance(conn, ACTOR, "FIX-PIXIE")
    with pytest.raises(StateError) as exc:
        drones.add_sortie(
            conn,
            ACTOR,
            **{**base, "sequence": 2, "unit_code": "PIXIE1", "battery_code": "BAT2"},  # type: ignore[arg-type]
        )
    assert exc.value.code == "drone_unit_not_active"
    assert len(drones.list_sorties(conn, show_code="SHOW2")) == 1
    assert len(drones.list_sorties(conn, unit_code="FALCON1")) == 2
    assert len(drones.list_sorties(conn, battery_code="BAT1", status="planned")) == 2


def test_sortie_battery_gates_and_reserve(conn: sqlite3.Connection) -> None:
    house(conn)
    fleet(conn)
    show(conn)
    drones.add_zone(
        conn,
        ACTOR,
        code="aud-show1",
        show_code="SHOW1",
        name="Lawn",
        kind="audience",
        max_altitude_m=80,
        min_audience_distance_m=30,
    )
    battery(conn, "bat-flat", charge_pct=40)
    battery(conn, "bat-sick", health_pct=75, cycles=499)
    drones.quarantine_battery(conn, ACTOR, "BAT-SICK")
    # Below the takeoff charge floor.
    with pytest.raises(StateError) as exc:
        drones.add_sortie(conn, ACTOR, **sortie_kwargs(battery_code="BAT-FLAT"))  # type: ignore[arg-type]
    assert exc.value.code == "drone_battery_not_flyable"
    assert "takeoff floor" in exc.value.message
    # Quarantined packs do not fly either.
    with pytest.raises(StateError) as exc:
        drones.add_sortie(conn, ACTOR, **sortie_kwargs(battery_code="BAT-SICK"))  # type: ignore[arg-type]
    assert "quarantined" in exc.value.message
    drones.charge_battery(conn, ACTOR, "BAT-SICK", charge_pct=100)
    # One 10-minute light sortie drains 20%: landing at 80% is fine.
    drones.add_sortie(conn, ACTOR, **sortie_kwargs(battery_code="BAT-SICK"))  # type: ignore[arg-type]
    # The reserve is cumulative across the battery's planned
    # sorties in the show: 20 + 35 more would land at 45... still
    # fine; a further 30 would land at 15, under the 20 reserve.
    drones.add_sortie(
        conn,
        ACTOR,
        **sortie_kwargs(battery_code="BAT-SICK", sequence=2, duration_minutes=17, speed_kmh=50),  # type: ignore[arg-type]
    )  # 17 min at 2.5%/min = 43% (rounded up); cumulative 63, landing 37
    with pytest.raises(StateError) as exc:
        drones.add_sortie(
            conn,
            ACTOR,
            **sortie_kwargs(battery_code="BAT-SICK", sequence=3, duration_minutes=10),  # type: ignore[arg-type]
        )
    assert exc.value.code == "battery_reserve"
    # Health and cycle floors refuse at planning time too. The
    # sick pack is at 499 cycles and 75% health: still flyable.
    assert drones.get_battery(conn, "BAT-SICK")["usable"] is True


def test_sortie_sequence_gap_blocks_approval(conn: sqlite3.Connection) -> None:
    house(conn)
    fleet(conn)
    show(conn)
    drones.add_zone(
        conn,
        ACTOR,
        code="aud-show1",
        show_code="SHOW1",
        name="Lawn",
        kind="audience",
        max_altitude_m=80,
        min_audience_distance_m=30,
    )
    drones.add_sortie(conn, ACTOR, **sortie_kwargs(sequence=2))  # type: ignore[arg-type]
    drones.assess_show(conn, ACTOR, "SHOW1", as_of="2026-03-01")
    report = drones.readiness(conn, "SHOW1", as_of="2026-03-01")
    assert "sortie_sequence_gap" in blocker_codes(report)
    with pytest.raises(StateError) as exc:
        drones.approve_show(conn, ACTOR, "SHOW1", as_of="2026-03-01", approver="Mia Manager")
    assert exc.value.code == "drone_show_not_ready"
    # Cancelling the only sortie leaves nothing to approve; adding
    # sequence 1 then makes the live plan contiguous again... but
    # the cancelled sequence 2 still occupies its slot, so the
    # live sequences are [1] and approval can proceed.
    cancelled = drones.cancel_sortie(conn, ACTOR, "SHOW1", 2)
    assert cancelled["status"] == "cancelled"
    with pytest.raises(StateError) as exc:
        drones.cancel_sortie(conn, ACTOR, "SHOW1", 2)
    assert exc.value.code == "drone_sortie_not_planned"
    with pytest.raises(NotFoundError) as exc:
        drones.cancel_sortie(conn, ACTOR, "SHOW1", 9)
    assert exc.value.code == "drone_sortie_not_found"
    drones.add_sortie(conn, ACTOR, **sortie_kwargs(sequence=1))  # type: ignore[arg-type]
    assert drones.readiness(conn, "SHOW1", as_of="2026-03-01")["ready"] is True
    approved = drones.approve_show(conn, ACTOR, "SHOW1", as_of="2026-03-01", approver="Mia Manager")
    assert approved["sortie_count"] == 1


# ------------------------------------------------------------------ weather


def test_weather_latest_governs_readiness(conn: sqlite3.Connection) -> None:
    house(conn)
    fleet(conn)
    rigged_show(conn)
    with pytest.raises(ValidationError) as exc:
        drones.add_weather(
            conn,
            ACTOR,
            code="wx-bad",
            show_code="SHOW1",
            recorded_at="2026-03-01T18:00",
            recorded_by="Ada Pilot",
            wind_kmh=30,
            gust_kmh=20,
            visibility_m=5000,
        )
    assert exc.value.code == "weather_gust"
    # Wind 25 is inside the light limit (30) but over the micro
    # limit (20): the Pixie sortie grounds the show.
    made = drones.add_weather(
        conn,
        ACTOR,
        code="wx-windy",
        show_code="SHOW1",
        recorded_at="2026-03-01T18:00",
        recorded_by="Ada Pilot",
        wind_kmh=25,
        gust_kmh=35,
        visibility_m=5000,
    )
    assert made["within_limits"] is False
    assert made["judged_classes"] == ["micro", "light"]
    report = drones.readiness(conn, "SHOW1", as_of="2026-03-01")
    assert "weather_wind" in blocker_codes(report)
    assert report["weather"]["within_limits"] is False
    with pytest.raises(StateError) as exc:
        drones.approve_show(conn, ACTOR, "SHOW1", as_of="2026-03-01", approver="Mia Manager")
    assert exc.value.code == "drone_show_not_ready"
    # A later calm reading supersedes the windy one.
    drones.add_weather(
        conn,
        ACTOR,
        code="wx-calm",
        show_code="SHOW1",
        recorded_at="2026-03-01T19:00",
        recorded_by="Ada Pilot",
        wind_kmh=10,
        gust_kmh=20,
        visibility_m=5000,
    )
    report = drones.readiness(conn, "SHOW1", as_of="2026-03-01")
    assert report["ready"] is True
    assert report["weather"]["code"] == "WX-CALM"
    assert [w["code"] for w in drones.list_weather(conn, show_code="SHOW1")] == [
        "WX-WINDY",
        "WX-CALM",
    ]
    with pytest.raises(ConflictError):
        drones.add_weather(
            conn,
            ACTOR,
            code="wx-calm",
            show_code="SHOW1",
            recorded_at="2026-03-01T20:00",
            recorded_by="Ada Pilot",
            wind_kmh=5,
            gust_kmh=10,
            visibility_m=5000,
        )


def test_weather_visibility_and_gust_blockers(conn: sqlite3.Connection) -> None:
    house(conn)
    fleet(conn)
    rigged_show(conn)
    drones.add_weather(
        conn,
        ACTOR,
        code="wx-fog",
        show_code="SHOW1",
        recorded_at="2026-03-01T18:00",
        recorded_by="Ada Pilot",
        wind_kmh=10,
        gust_kmh=50,
        visibility_m=800,
    )
    codes = blocker_codes(drones.readiness(conn, "SHOW1", as_of="2026-03-01"))
    assert "weather_gust" in codes
    assert "weather_visibility" in codes
    assert "weather_wind" not in codes


# ------------------------------------------------------------------- checks


def test_performance_readiness_checks_and_weather(
    conn: sqlite3.Connection,
) -> None:
    performances = house(conn)
    fleet(conn)
    approved_show(conn)
    # No checks and no weather for the performance yet.
    report = drones.performance_readiness(conn, "SHOW1", performances["evening"])
    assert report["ready"] is False
    assert blocker_codes(report).count("check_missing") == len(drones.CHECK_KINDS)
    assert "weather_missing" in blocker_codes(report)
    clear_for_performance(conn, performances["evening"])
    report = drones.performance_readiness(conn, "SHOW1", performances["evening"])
    assert report["ready"] is True
    assert report["weather"]["code"] == f"WX-{performances['evening']}"
    assert all(check["result"] == "pass" for check in report["checks"])
    # The other production's performance is a mismatch, not a gate.
    with pytest.raises(ValidationError) as exc:
        drones.performance_readiness(conn, "SHOW1", performances["other"])
    assert exc.value.code == "performance_show_mismatch"
    with pytest.raises(ValidationError) as exc:
        drones.add_check(
            conn,
            ACTOR,
            code="chk-wrong",
            show_code="SHOW1",
            kind="gps",
            result="pass",
            checked_at="2026-03-02T18:30",
            checked_by="Ben Pilot",
            performance_id=performances["other"],
        )
    assert exc.value.code == "performance_show_mismatch"
    with pytest.raises(ValidationError) as exc:
        drones.add_weather(
            conn,
            ACTOR,
            code="wx-wrong",
            show_code="SHOW1",
            recorded_at="2026-03-02T18:00",
            recorded_by="Ada Pilot",
            wind_kmh=5,
            gust_kmh=10,
            visibility_m=5000,
            performance_id=performances["other"],
        )
    assert exc.value.code == "performance_show_mismatch"


def test_performance_weather_stale_and_after_curtain(
    conn: sqlite3.Connection,
) -> None:
    performances = house(conn)
    fleet(conn)
    approved_show(conn)
    for kind in drones.CHECK_KINDS:
        drones.add_check(
            conn,
            ACTOR,
            code=f"chk-{kind}",
            show_code="SHOW1",
            kind=kind,
            result="pass",
            checked_at="2026-03-02T18:30",
            checked_by="Ben Pilot",
            performance_id=performances["evening"],
        )
    # Recorded at noon for a 19:30 curtain: more than six hours old.
    drones.add_weather(
        conn,
        ACTOR,
        code="wx-noon",
        show_code="SHOW1",
        recorded_at="2026-03-02T12:00",
        recorded_by="Ada Pilot",
        wind_kmh=10,
        gust_kmh=20,
        visibility_m=5000,
        performance_id=performances["evening"],
    )
    report = drones.performance_readiness(conn, "SHOW1", performances["evening"])
    assert "weather_stale" in blocker_codes(report)
    # A fresh reading clears it; a reading after curtain does not.
    drones.add_weather(
        conn,
        ACTOR,
        code="wx-fresh",
        show_code="SHOW1",
        recorded_at="2026-03-02T18:00",
        recorded_by="Ada Pilot",
        wind_kmh=10,
        gust_kmh=20,
        visibility_m=5000,
        performance_id=performances["evening"],
    )
    assert drones.performance_readiness(conn, "SHOW1", performances["evening"])["ready"] is True
    drones.add_weather(
        conn,
        ACTOR,
        code="wx-late",
        show_code="SHOW1",
        recorded_at="2026-03-02T20:00",
        recorded_by="Ada Pilot",
        wind_kmh=10,
        gust_kmh=20,
        visibility_m=5000,
        performance_id=performances["evening"],
    )
    report = drones.performance_readiness(conn, "SHOW1", performances["evening"])
    assert "weather_after_curtain" in blocker_codes(report)


def test_failing_check_drops_approval_and_latest_governs(
    conn: sqlite3.Connection,
) -> None:
    performances = house(conn)
    fleet(conn)
    approved_show(conn)
    clear_for_performance(conn, performances["evening"])
    assert drones.performance_readiness(conn, "SHOW1", performances["evening"])["ready"] is True
    failed = drones.add_check(
        conn,
        ACTOR,
        code="chk-gps-fail",
        show_code="SHOW1",
        kind="gps",
        result="fail",
        checked_at="2026-03-02T19:00",
        checked_by="Ben Pilot",
        performance_id=performances["evening"],
    )
    assert failed["dropped_approval"] is True
    assert failed["show_status"] == "risk_assessed"
    report = drones.performance_readiness(conn, "SHOW1", performances["evening"])
    assert "show_not_approved" in blocker_codes(report)
    assert "check_failing" in blocker_codes(report)
    # A later passing check is the latest and governs; the show
    # must still be re-approved by a second person.
    drones.add_check(
        conn,
        ACTOR,
        code="chk-gps-pass",
        show_code="SHOW1",
        kind="gps",
        result="pass",
        checked_at="2026-03-02T19:10",
        checked_by="Ben Pilot",
        performance_id=performances["evening"],
    )
    drones.approve_show(conn, ACTOR, "SHOW1", as_of="2026-03-02", approver="Mia Manager")
    assert drones.performance_readiness(conn, "SHOW1", performances["evening"])["ready"] is True
    assert len(drones.list_checks(conn, performance_id=performances["evening"], kind="gps")) == 3


# ---------------------------------------------------------------- incidents


def test_incident_lifecycle_and_blocking(conn: sqlite3.Connection) -> None:
    house(conn)
    fleet(conn)
    rigged_show(conn)
    with pytest.raises(ValidationError) as exc:
        drones.add_incident(
            conn,
            ACTOR,
            code="inc-none",
            reported_by="Ben Pilot",
            severity="low",
            description="Something, somewhere",
        )
    assert exc.value.code == "incident_unattached"
    made = drones.add_incident(
        conn,
        ACTOR,
        code="inc-prop",
        reported_by="Ben Pilot",
        severity="medium",
        description="Propeller nick found at inspection",
        unit_code="FALCON1",
    )
    assert made["status"] == "open"
    assert made["dropped_shows"] == []
    # An open incident on a unit the show flies blocks approval.
    report = drones.readiness(conn, "SHOW1", as_of="2026-03-01")
    assert "open_incidents" in blocker_codes(report)
    reviewed = drones.review_incident(conn, ACTOR, "INC-PROP")
    assert reviewed["status"] == "under_review"
    with pytest.raises(StateError):
        drones.review_incident(conn, ACTOR, "INC-PROP")
    # The reporter does not resolve their own incident.
    with pytest.raises(StateError) as exc:
        drones.resolve_incident(
            conn, ACTOR, "INC-PROP", resolution="Prop replaced", resolved_by="ben pilot"
        )
    assert exc.value.code == "resolver_is_reporter"
    resolved = drones.resolve_incident(
        conn, ACTOR, "INC-PROP", resolution="Prop replaced", resolved_by="Ada Pilot"
    )
    assert resolved["status"] == "resolved"
    with pytest.raises(StateError) as exc:
        drones.resolve_incident(conn, ACTOR, "INC-PROP", resolution="Again")
    assert exc.value.code == "no_change"
    with pytest.raises(StateError) as exc:
        drones.review_incident(conn, ACTOR, "INC-PROP")
    assert exc.value.code == "drone_incident_resolved"
    assert drones.readiness(conn, "SHOW1", as_of="2026-03-01")["ready"] is True
    assert [i["code"] for i in drones.list_incidents(conn, unit_code="FALCON1")] == ["INC-PROP"]


def test_critical_incident_drops_approval(conn: sqlite3.Connection) -> None:
    house(conn)
    fleet(conn)
    approved_show(conn)
    # Critical on a unit the approved show flies drops it.
    made = drones.add_incident(
        conn,
        ACTOR,
        code="inc-crit",
        reported_by="Ben Pilot",
        severity="critical",
        description="Flyaway during rehearsal",
        unit_code="PIXIE1",
    )
    assert made["dropped_shows"] == ["SHOW1"]
    assert drones.get_show(conn, "SHOW1")["status"] == "risk_assessed"
    assert drones.get_show(conn, "SHOW1")["approved_by"] == ""
    # A non-critical incident does not drop a re-approved show,
    # but it still blocks the gate until resolved.
    drones.resolve_incident(
        conn, ACTOR, "INC-CRIT", resolution="Failsafe reflashed", resolved_by="Ada Pilot"
    )
    drones.approve_show(conn, ACTOR, "SHOW1", as_of="2026-03-01", approver="Mia Manager")
    made = drones.add_incident(
        conn,
        ACTOR,
        code="inc-low",
        reported_by="Ben Pilot",
        severity="low",
        description="LED strip flickers",
        show_code="SHOW1",
    )
    assert made["dropped_shows"] == []
    assert drones.get_show(conn, "SHOW1")["status"] == "approved"
    report = drones.readiness(conn, "SHOW1", as_of="2026-03-01")
    assert "open_incidents" in blocker_codes(report)


# -------------------------------------------------------------- maintenance


def test_maintenance_unit_down_and_release(conn: sqlite3.Connection) -> None:
    house(conn)
    fleet(conn)
    # Inspection is bench work: the unit stays active.
    assert drones.get_unit(conn, "FALCON1")["status"] == "active"
    assert drones.get_unit(conn, "FALCON1")["maintenance_cost_cents"] == 12_500
    assert drones.get_unit(conn, "FALCON1")["maintenance_by_kind_cents"]["inspection"] == 12_500
    assert drones.get_unit(conn, "FALCON1")["inspection_due_on"] == "2026-05-02"
    drones.add_maintenance(
        conn,
        ACTOR,
        code="fix1",
        unit_code="FALCON1",
        kind="repair",
        scheduled_on="2026-03-05",
        cost_cents=20_000,
        technician="SkyWorks",
    )
    # Estimates never count as spend.
    assert drones.get_unit(conn, "FALCON1")["maintenance_cost_cents"] == 12_500
    with pytest.raises(StateError) as exc:
        drones.complete_maintenance(conn, ACTOR, "FIX1", completed_on="2026-03-06")
    assert exc.value.code == "drone_maintenance_not_in_progress"
    started = drones.start_maintenance(conn, ACTOR, "FIX1")
    assert started["status"] == "in_progress"
    assert started["unit_status"] == "maintenance"
    with pytest.raises(StateError) as exc:
        drones.start_maintenance(conn, ACTOR, "FIX1")
    assert exc.value.code == "drone_maintenance_not_scheduled"
    with pytest.raises(ValidationError) as exc:
        drones.complete_maintenance(conn, ACTOR, "FIX1", completed_on="2026-03-04")
    assert exc.value.code == "maintenance_completed_early"
    done = drones.complete_maintenance(
        conn, ACTOR, "FIX1", completed_on="2026-03-07", cost_cents=18_750
    )
    assert done["status"] == "done"
    assert done["unit_status"] == "active"
    unit_view = drones.get_unit(conn, "FALCON1")
    assert unit_view["maintenance_cost_cents"] == 12_500 + 18_750
    assert unit_view["maintenance_by_kind_cents"]["repair"] == 18_750
    with pytest.raises(StateError) as exc:
        drones.cancel_maintenance(conn, ACTOR, "FIX1")
    assert exc.value.code == "drone_maintenance_not_cancellable"
    assert [m["code"] for m in drones.list_maintenance(conn, kind="repair")] == ["FIX1"]


def test_maintenance_overlap_and_cancel_release(conn: sqlite3.Connection) -> None:
    house(conn)
    fleet(conn)
    for code, kind in (("job-a", "repair"), ("job-b", "motor_service")):
        drones.add_maintenance(
            conn, ACTOR, code=code, unit_code="FALCON1", kind=kind, scheduled_on="2026-03-05"
        )
        drones.start_maintenance(conn, ACTOR, code)
    assert drones.get_unit(conn, "FALCON1")["status"] == "maintenance"
    # Finishing one of two running jobs does not release the unit.
    drones.complete_maintenance(conn, ACTOR, "JOB-A", completed_on="2026-03-06")
    assert drones.get_unit(conn, "FALCON1")["status"] == "maintenance"
    # Cancelling the last running job does.
    cancelled = drones.cancel_maintenance(conn, ACTOR, "JOB-B")
    assert cancelled["status"] == "cancelled"
    assert cancelled["unit_status"] == "active"
    # A retired unit takes no new maintenance.
    drones.retire_unit(conn, ACTOR, "PIXIE1")
    with pytest.raises(StateError) as exc:
        drones.add_maintenance(
            conn,
            ACTOR,
            code="job-c",
            unit_code="PIXIE1",
            kind="inspection",
            scheduled_on="2026-03-05",
        )
    assert exc.value.code == "drone_unit_retired"


def test_inspection_overdue_blocks_and_reports(conn: sqlite3.Connection) -> None:
    house(conn)
    fleet(conn)
    rigged_show(conn)
    # Inspections completed 2022-02-01 run out 2022-05-02 (90 days).
    report = drones.inspection_report(conn, as_of="2026-03-01")
    assert report["overdue_count"] == 0
    assert report["due_soon_count"] == 0
    report = drones.inspection_report(conn, as_of="2026-04-15")
    assert report["due_soon_count"] == 2
    assert report["due_soon"][0]["days_until_due"] == 17
    report = drones.inspection_report(conn, as_of="2026-05-10")
    assert report["overdue_count"] == 2
    assert report["overdue"][0]["days_overdue"] == 8
    gate = drones.readiness(conn, "SHOW1", as_of="2026-05-10")
    assert blocker_codes(gate).count("inspection_overdue") == 2
    # A unit never inspected is overdue with no due date to count.
    unit(conn, "new1", name="New Arrival")
    report = drones.inspection_report(conn, as_of="2026-03-01")
    never = [row for row in report["overdue"] if row["unit_code"] == "NEW1"]
    assert len(never) == 1
    assert never[0]["days_overdue"] is None
    assert never[0]["due_on"] is None
    # Calibration also restarts the clock.
    inspect(conn, "NEW1", "cal-new1", completed_on="2026-02-20", kind="calibration")
    assert drones.get_unit(conn, "NEW1")["inspection_due_on"] == "2026-05-21"
    report = drones.inspection_report(conn, as_of="2026-03-01")
    assert report["overdue_count"] == 0


# -------------------------------------------------------------------- hires


def test_hire_overlap_and_lifecycle(conn: sqlite3.Connection) -> None:
    house(conn)
    fleet(conn)
    made = drones.add_hire(
        conn,
        ACTOR,
        code="h1",
        unit_code="FALCON1",
        hirer="Rival Theatre",
        starts_on="2026-04-01",
        ends_on="2026-04-03",
        fee_cents=90_000,
        deposit_cents=200_000,
    )
    assert made["status"] == "booked"
    # Sharing a boundary day is an overlap.
    with pytest.raises(ConflictError) as exc:
        drones.add_hire(
            conn,
            ACTOR,
            code="h2",
            unit_code="FALCON1",
            hirer="Other",
            starts_on="2026-04-03",
            ends_on="2026-04-05",
        )
    assert exc.value.code == "drone_hire_overlap"
    with pytest.raises(ValidationError) as exc:
        drones.add_hire(
            conn,
            ACTOR,
            code="h2",
            unit_code="PIXIE1",
            hirer="Other",
            starts_on="2026-04-05",
            ends_on="2026-04-01",
        )
    assert exc.value.code == "hire_window"
    # A different unit may hire over the same days.
    drones.add_hire(
        conn,
        ACTOR,
        code="h2",
        unit_code="PIXIE1",
        hirer="Other",
        starts_on="2026-04-01",
        ends_on="2026-04-03",
    )
    cancelled = drones.hire_cancel(conn, ACTOR, "H2")
    assert cancelled["status"] == "cancelled"
    with pytest.raises(StateError) as exc:
        drones.hire_out(conn, ACTOR, "H2")
    assert exc.value.code == "drone_hire_not_booked"
    out = drones.hire_out(conn, ACTOR, "H1")
    assert out["status"] == "out"
    with pytest.raises(StateError) as exc:
        drones.hire_cancel(conn, ACTOR, "H1")
    assert exc.value.code == "drone_hire_not_booked"
    with pytest.raises(ValidationError) as exc:
        drones.hire_return(conn, ACTOR, "H1", condition_in="good", returned_on="2026-03-31")
    assert exc.value.code == "hire_return_early"
    returned = drones.hire_return(conn, ACTOR, "H1", condition_in="worn", returned_on="2026-04-04")
    assert returned["status"] == "returned"
    assert returned["condition_in"] == "worn"
    assert returned["returned_on"] == "2026-04-04"
    assert returned["incident_code"] is None
    assert returned["maintenance_code"] is None
    assert drones.get_unit(conn, "FALCON1")["status"] == "active"
    # The window is free again once the hire is returned.
    drones.add_hire(
        conn,
        ACTOR,
        code="h3",
        unit_code="FALCON1",
        hirer="Third",
        starts_on="2026-04-01",
        ends_on="2026-04-03",
    )
    assert len(drones.list_hires(conn, unit_code="FALCON1")) == 2


def test_hire_refusals_and_damaged_return(conn: sqlite3.Connection) -> None:
    house(conn)
    fleet(conn)
    drones.add_maintenance(
        conn, ACTOR, code="fix1", unit_code="PIXIE1", kind="repair", scheduled_on="2026-03-05"
    )
    drones.start_maintenance(conn, ACTOR, "FIX1")
    with pytest.raises(StateError) as exc:
        drones.add_hire(
            conn,
            ACTOR,
            code="h1",
            unit_code="PIXIE1",
            hirer="Rival",
            starts_on="2026-04-01",
            ends_on="2026-04-02",
        )
    assert exc.value.code == "drone_unit_not_active"
    drones.complete_maintenance(conn, ACTOR, "FIX1", completed_on="2026-03-06")
    drones.add_hire(
        conn,
        ACTOR,
        code="h1",
        unit_code="PIXIE1",
        hirer="Rival Theatre",
        starts_on="2026-04-01",
        ends_on="2026-04-02",
        fee_cents=15_000,
        deposit_cents=50_000,
    )
    drones.hire_out(conn, ACTOR, "H1")
    returned = drones.hire_return(
        conn, ACTOR, "H1", condition_in="damaged", returned_on="2026-04-02"
    )
    assert returned["incident_code"] == "INC-H1"
    assert returned["maintenance_code"] == "MNT-H1"
    assert returned["unit_status"] == "maintenance"
    incident = drones.list_incidents(conn, unit_code="PIXIE1")[0]
    assert incident["severity"] == "medium"
    assert incident["reported_by"] == ACTOR
    job = drones.list_maintenance(conn, unit_code="PIXIE1", status="in_progress")[0]
    assert job["code"] == "MNT-H1"
    assert job["kind"] == "repair"
    assert job["scheduled_on"] == "2026-04-02"
    # The unit stays down until that repair completes.
    with pytest.raises(StateError):
        drones.add_hire(
            conn,
            ACTOR,
            code="h2",
            unit_code="PIXIE1",
            hirer="Other",
            starts_on="2026-05-01",
            ends_on="2026-05-02",
        )
    drones.complete_maintenance(conn, ACTOR, "MNT-H1", completed_on="2026-04-05", cost_cents=9_000)
    assert drones.get_unit(conn, "PIXIE1")["status"] == "active"
    # A retired unit is refused hires outright.
    drones.retire_unit(conn, ACTOR, "PIXIE1")
    with pytest.raises(StateError) as exc:
        drones.add_hire(
            conn,
            ACTOR,
            code="h3",
            unit_code="PIXIE1",
            hirer="Other",
            starts_on="2026-05-01",
            ends_on="2026-05-02",
        )
    assert exc.value.code == "drone_unit_not_active"


# --------------------------------------------------------- flight completion


def test_complete_sortie_cascade(conn: sqlite3.Connection) -> None:
    house(conn)
    fleet(conn)
    rigged_show(conn)
    # Only an approved show flies.
    with pytest.raises(StateError) as exc:
        drones.complete_sortie(conn, ACTOR, "SHOW1", 1, flown_on="2026-03-02")
    assert exc.value.code == "drone_show_not_approved"
    drones.approve_show(conn, ACTOR, "SHOW1", as_of="2026-03-01", approver="Mia Manager")
    with pytest.raises(NotFoundError) as exc:
        drones.complete_sortie(conn, ACTOR, "SHOW1", 9, flown_on="2026-03-02")
    assert exc.value.code == "drone_sortie_not_found"
    made = drones.complete_sortie(conn, ACTOR, "SHOW1", 1, flown_on="2026-03-02")
    assert made["status"] == "flown"
    assert made["flown_minutes"] == 10
    assert made["battery_drain_pct"] == 20
    assert made["show_flown"] is False
    assert made["show_status"] == "approved"
    # The cascade: aircraft minutes, PIC minutes, battery drain+cycle.
    assert drones.get_unit(conn, "FALCON1")["flight_minutes"] == 10
    assert drones.get_pilot(conn, "LIC-ADA")["flight_minutes"] == 10
    bat1 = drones.get_battery(conn, "BAT1")
    assert bat1["charge_pct"] == 80
    assert bat1["cycles"] == 41
    with pytest.raises(StateError) as exc:
        drones.complete_sortie(conn, ACTOR, "SHOW1", 1, flown_on="2026-03-02")
    assert exc.value.code == "drone_sortie_not_planned"
    # Actuals replace the plan: 12 minutes, 15% recorded drain.
    made = drones.complete_sortie(
        conn, ACTOR, "SHOW1", 2, flown_on="2026-03-02", actual_minutes=12, battery_drain_pct=15
    )
    assert made["show_flown"] is True
    assert made["show_status"] == "flown"
    show_view = drones.get_show(conn, "SHOW1")
    assert show_view["status"] == "flown"
    assert show_view["flown_on"] == "2026-03-02"
    assert show_view["flown_minutes"] == 22
    assert show_view["planned_minutes"] == 0
    assert drones.get_unit(conn, "PIXIE1")["flight_minutes"] == 12
    assert drones.get_pilot(conn, "LIC-ADA")["flight_minutes"] == 22
    assert drones.get_battery(conn, "BAT2")["charge_pct"] == 85
    # A flown show is history: no retirement, no new sorties.
    with pytest.raises(StateError) as exc:
        drones.retire_show(conn, ACTOR, "SHOW1")
    assert exc.value.code == "drone_show_flown"
    report = drones.readiness(conn, "SHOW1", as_of="2026-03-03")
    assert "show_flown" in blocker_codes(report)


def test_complete_sortie_battery_retirement_and_drain_guard(
    conn: sqlite3.Connection,
) -> None:
    house(conn)
    fleet(conn)
    battery(conn, "bat-old", cycles=499, health_pct=80)
    show(conn)
    drones.add_zone(
        conn,
        ACTOR,
        code="aud-show1",
        show_code="SHOW1",
        name="Lawn",
        kind="audience",
        max_altitude_m=80,
        min_audience_distance_m=30,
    )
    drones.add_sortie(conn, ACTOR, **sortie_kwargs(battery_code="BAT-OLD"))  # type: ignore[arg-type]
    drones.assess_show(conn, ACTOR, "SHOW1", as_of="2026-03-01")
    drones.approve_show(conn, ACTOR, "SHOW1", as_of="2026-03-01", approver="Mia Manager")
    # A drain larger than the charge in hand cannot be logged.
    drones.charge_battery(conn, ACTOR, "BAT-OLD", charge_pct=10)
    with pytest.raises(StateError) as exc:
        drones.complete_sortie(conn, ACTOR, "SHOW1", 1, flown_on="2026-03-02")
    assert exc.value.code == "battery_drain_over_charge"
    drones.charge_battery(conn, ACTOR, "BAT-OLD", charge_pct=100)
    made = drones.complete_sortie(conn, ACTOR, "SHOW1", 1, flown_on="2026-03-02")
    # The 500th cycle retires the pack as it lands.
    assert made["battery_retired"] is True
    pack = drones.get_battery(conn, "BAT-OLD")
    assert pack["cycles"] == 500
    assert pack["status"] == "retired"
    assert pack["charge_pct"] == 80


def test_mark_show_flown_cascade_and_refusal(conn: sqlite3.Connection) -> None:
    house(conn)
    fleet(conn)
    approved_show(conn)
    with pytest.raises(NotFoundError) as exc:
        drones.mark_show_flown(conn, ACTOR, "NOPE", flown_on="2026-03-02")
    assert exc.value.code == "drone_show_not_found"
    # Draining a battery after approval refuses the whole show:
    # nothing is logged half-way.
    drones.charge_battery(conn, ACTOR, "BAT2", charge_pct=5)
    with pytest.raises(StateError) as exc:
        drones.mark_show_flown(conn, ACTOR, "SHOW1", flown_on="2026-03-02")
    assert exc.value.code == "battery_drain_over_charge"
    assert drones.get_show(conn, "SHOW1")["status"] == "approved"
    assert drones.get_unit(conn, "FALCON1")["flight_minutes"] == 0
    drones.charge_battery(conn, ACTOR, "BAT2", charge_pct=100)
    made = drones.mark_show_flown(conn, ACTOR, "SHOW1", flown_on="2026-03-02")
    assert made["status"] == "flown"
    assert made["completed_sorties"] == 2
    assert made["flown_minutes"] == 18
    assert made["retired_batteries"] == []
    assert drones.get_unit(conn, "FALCON1")["flight_minutes"] == 10
    assert drones.get_unit(conn, "PIXIE1")["flight_minutes"] == 8
    assert drones.get_pilot(conn, "LIC-ADA")["flight_minutes"] == 18
    assert drones.get_battery(conn, "BAT1")["charge_pct"] == 80
    assert drones.get_battery(conn, "BAT2")["charge_pct"] == 88
    with pytest.raises(StateError) as exc:
        drones.mark_show_flown(conn, ACTOR, "SHOW1", flown_on="2026-03-03")
    assert exc.value.code == "no_change"
    # A draft show cannot be marked flown.
    show(conn, "drafty")
    with pytest.raises(StateError) as exc:
        drones.mark_show_flown(conn, ACTOR, "DRAFTY", flown_on="2026-03-02")
    assert exc.value.code == "drone_show_not_approved"


def test_flight_report_totals(conn: sqlite3.Connection) -> None:
    house(conn)
    fleet(conn)
    approved_show(conn)
    drones.mark_show_flown(conn, ACTOR, "SHOW1", flown_on="2026-03-02")
    report = drones.flight_report(conn)
    assert report["total_flight_minutes"] == 18
    assert report["total_flight_hours_x10"] == 3
    assert report["total_pilot_minutes"] == 18
    assert report["total_flown_show_minutes"] == 18
    units = {row["unit_code"]: row for row in report["units"]}
    assert units["FALCON1"]["flight_minutes"] == 10
    assert units["FALCON1"]["flown_sortie_count"] == 1
    assert units["PIXIE1"]["flight_hours_x10"] == 1
    pilots = {row["pilot_code"]: row for row in report["pilots"]}
    assert pilots["LIC-ADA"]["flight_minutes"] == 18
    assert pilots["LIC-BEN"]["flight_minutes"] == 0
    shows = {row["show_code"]: row for row in report["shows"]}
    assert shows["SHOW1"]["flown_minutes"] == 18
    assert shows["SHOW1"]["planned_minutes"] == 0


# ------------------------------------------------------- readiness warnings


def test_readiness_warnings(conn: sqlite3.Connection) -> None:
    house(conn)
    fleet(conn)
    # Ben PICs a light-only show; his licence expires 2022-03-20.
    show(conn, "ben1", pic_code="BEN")
    drones.add_zone(
        conn,
        ACTOR,
        code="aud-ben1",
        show_code="BEN1",
        name="Lawn",
        kind="audience",
        max_altitude_m=80,
        min_audience_distance_m=30,
    )
    battery(conn, "bat-weak", health_pct=75, cycles=450, charge_pct=65)
    drones.add_sortie(
        conn,
        ACTOR,
        show_code="BEN1",
        unit_code="FALCON1",
        battery_code="BAT-WEAK",
        zone_code="AUD-BEN1",
        sequence=1,
        description="Near the cap",
        effect="formation",
        altitude_m=75,  # over 90% of the 80 m zone cap
        speed_kmh=30,
        duration_minutes=10,
        audience_distance_m=50,
    )
    drones.assess_show(conn, ACTOR, "BEN1", as_of="2026-03-01")
    # Weather within 5 km/h of the light wind limit warns.
    drones.add_weather(
        conn,
        ACTOR,
        code="wx-close",
        show_code="BEN1",
        recorded_at="2026-03-01T18:00",
        recorded_by="Ben Pilot",
        wind_kmh=27,
        gust_kmh=40,
        visibility_m=5000,
    )
    report = drones.readiness(conn, "BEN1", as_of="2026-03-01")
    assert report["ready"] is True
    codes = warning_codes(report)
    assert "pic_licence_expiring" in codes
    assert "battery_near_floor" in codes
    assert "sortie_near_altitude_cap" in codes
    assert "weather_near_limit" in codes
    # Inspection due inside 30 days warns as the date approaches
    # (due 2022-05-02), and blocks once past it.
    report = drones.readiness(conn, "BEN1", as_of="2026-04-15")
    assert "inspection_due_soon" in warning_codes(report)
    report = drones.readiness(conn, "BEN1", as_of="2026-05-10")
    assert "inspection_overdue" in blocker_codes(report)
    # Ben's licence is expired by then too.
    assert "pic_expired" in blocker_codes(report)


def test_readiness_unit_on_hire_blocks(conn: sqlite3.Connection) -> None:
    house(conn)
    fleet(conn)
    rigged_show(conn)
    drones.add_hire(
        conn,
        ACTOR,
        code="h1",
        unit_code="FALCON1",
        hirer="Rival Theatre",
        starts_on="2026-02-28",
        ends_on="2026-03-05",
    )
    # Booked but not out does not block; out on the day does.
    assert drones.readiness(conn, "SHOW1", as_of="2026-03-01")["ready"] is True
    drones.hire_out(conn, ACTOR, "H1")
    report = drones.readiness(conn, "SHOW1", as_of="2026-03-01")
    assert "sortie_unit_on_hire" in blocker_codes(report)
    # Outside the hire window the gate is clear again.
    assert drones.readiness(conn, "SHOW1", as_of="2026-03-10")["ready"] is True


# ------------------------------------------------------------------- digest


def test_digest_numbers(conn: sqlite3.Connection) -> None:
    house(conn)
    fleet(conn)
    approved_show(conn)
    show(conn, "drafty")
    unit(conn, "old1", name="Old Aircraft", purchase_cost_cents=10_000)
    drones.retire_unit(conn, ACTOR, "OLD1")
    drones.add_incident(
        conn,
        ACTOR,
        code="inc-crit",
        reported_by="Ben Pilot",
        severity="critical",
        description="Flyaway on the bench",
        unit_code="OLD1",
    )
    drones.add_incident(
        conn,
        ACTOR,
        code="inc-low",
        reported_by="Ben Pilot",
        severity="low",
        description="Label peeling",
        unit_code="FALCON1",
    )
    drones.add_hire(
        conn,
        ACTOR,
        code="h-late",
        unit_code="PIXIE1",
        hirer="Rival Theatre",
        starts_on="2026-02-20",
        ends_on="2026-02-25",
        fee_cents=15_000,
        deposit_cents=50_000,
    )
    drones.hire_out(conn, ACTOR, "H-LATE")
    drones.add_hire(
        conn,
        ACTOR,
        code="h-booked",
        unit_code="FALCON1",
        hirer="Other",
        starts_on="2026-04-01",
        ends_on="2026-04-02",
        fee_cents=90_000,
        deposit_cents=200_000,
    )
    data = drones.digest(conn, as_of="2026-03-01")
    assert data["unit_counts"] == {"active": 2, "maintenance": 0, "retired": 1}
    assert data["fleet_value_cents"] == 330_000  # retired unit excluded
    assert data["show_counts"]["approved"] == 1
    assert data["show_counts"]["draft"] == 1
    assert data["show_counts"]["flown"] == 0
    # Completed inspections only: 12500 + 7500.
    assert data["maintenance_spend_cents"] == 20_000
    assert data["maintenance_by_kind_cents"]["inspection"] == 20_000
    assert data["open_incidents_by_severity"]["critical"] == 1
    assert data["open_incidents_by_severity"]["low"] == 1
    # Ben's light licence expires 2022-03-20, inside 30 days.
    assert [row["code"] for row in data["expiring_licences"]] == ["LIC-BEN"]
    assert data["expiring_licences"][0]["days_until_expiry"] == 19
    assert data["expired_licence_count"] == 0
    assert data["overdue_inspection_count"] == 0
    assert data["battery_live_count"] == 2
    assert data["battery_value_cents"] == 58_000
    # Health (95 + 92) / 2 = 93.5.
    assert data["battery_average_health_pct_x10"] == 935
    assert data["battery_retirement_due_count"] == 0
    assert data["hires_out_count"] == 1
    assert data["overdue_hire_count"] == 1
    assert data["overdue_hires"][0]["days_overdue"] == 4
    assert data["live_hire_fee_cents"] == 105_000
    assert data["live_hire_deposit_cents"] == 250_000
    # Draft show not ready; approved show blocked by the open low
    # incident on its Falcon (and the Pixie being out on hire).
    assert data["shows_not_ready_count"] == 2
    assert data["approved_blocked_count"] == 1
    # Attention: 1 critical + 0 inspection + 1 overdue hire + 0
    # batteries + 1 approved-but-blocked.
    assert data["attention_count"] == 3


def test_digest_quiet_house(conn: sqlite3.Connection) -> None:
    house(conn)
    fleet(conn)
    approved_show(conn)
    data = drones.digest(conn, as_of="2026-03-01")
    assert data["attention_count"] == 0
    assert data["shows_not_ready_count"] == 0
    assert data["open_incident_count"] == 0
    # After Ben's licence and both inspections run out, attention
    # counts the two overdue inspections and the blocked approval.
    later = drones.digest(conn, as_of="2026-09-01")
    assert later["expired_licence_count"] == 1
    assert later["overdue_inspection_count"] == 2
    assert later["approved_blocked_count"] == 1
    assert later["attention_count"] == 3


# ------------------------------------------------------------------- tables


def test_drone_tables_exist(conn: sqlite3.Connection) -> None:
    rows = conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall()
    names = {str(row["name"]) for row in rows}
    assert set(DRONE_TABLES) <= names


# ---------------------------------------------------------------------- CLI


def test_cli_round_trip(run: Callable[..., int], capsys: pytest.CaptureFixture[str]) -> None:
    assert run("venue", "add", "grand", "Grand Theatre") == 0
    assert run("stage", "add", "GRAND", "main", "Main Stage") == 0
    assert run("production", "add", "hamlet", "Hamlet", "--runtime-minutes", "120") == 0
    assert run("production", "status", "HAMLET", "approved") == 0
    for code, name in (("ada", "Ada Pilot"), ("ben", "Ben Pilot")):
        assert run("person", "add", code, name, f"{code}@example.com") == 0
    assert run("performance", "add", "HAMLET", "GRAND", "MAIN", "2026-03-02T19:30") == 0
    assert (
        run(
            "drones",
            "pilot-add",
            "lic-ada",
            "ada",
            "medium",
            "2026-01-01",
            "2027-01-01",
            "--licence-number",
            "LIC-ADA-1",
        )
        == 0
    )
    assert (
        run(
            "drones",
            "unit-add",
            "falcon1",
            "Falcon",
            "SN-F1",
            "light",
            "3500",
            "60",
            "120",
            "--purchase-cost",
            "2500.00",
        )
        == 0
    )
    assert (
        run(
            "drones",
            "unit-add",
            "pixie1",
            "Pixie",
            "SN-P1",
            "micro",
            "240",
            "40",
            "60",
            "--purchase-cost",
            "800.00",
        )
        == 0
    )
    assert run("drones", "battery-add", "bat1", "BATSN-1", "--purchase-cost", "300.00") == 0
    assert run("drones", "battery-add", "bat2", "BATSN-2") == 0
    for unit_code in ("falcon1", "pixie1"):
        assert (
            run(
                "drones",
                "maintenance-add",
                f"insp-{unit_code}",
                unit_code,
                "inspection",
                "2026-01-20",
                "--cost",
                "100.00",
            )
            == 0
        )
        assert run("drones", "maintenance-start", f"insp-{unit_code}") == 0
        assert (
            run(
                "drones",
                "maintenance-complete",
                f"insp-{unit_code}",
                "2026-02-01",
                "--cost",
                "125.00",
            )
            == 0
        )
    assert run("drones", "show-add", "show1", "hamlet", "Ghost Flight", "--pic", "ada") == 0
    assert (
        run(
            "drones",
            "zone-add",
            "aud1",
            "show1",
            "Front lawn",
            "audience",
            "80",
            "--min-audience-distance-m",
            "30",
        )
        == 0
    )
    assert (
        run(
            "drones",
            "sortie-add",
            "show1",
            "falcon1",
            "bat1",
            "aud1",
            "1",
            "Ghost reveal",
            "formation",
            "60",
            "30",
            "10",
            "50",
        )
        == 0
    )
    assert (
        run(
            "drones",
            "sortie-add",
            "show1",
            "pixie1",
            "bat2",
            "aud1",
            "2",
            "Firefly chase",
            "chase",
            "40",
            "20",
            "8",
            "40",
        )
        == 0
    )
    assert run("drones", "show-assess", "show1", "2026-03-01") == 0
    assert run("drones", "readiness", "show1", "2026-03-01") == 0
    # The actor is Sam Stage, not the PIC: approval goes through.
    assert run("drones", "show-approve", "show1", "2026-03-01") == 0
    assert run("drones", "performance-readiness", "show1", "1") == 1  # no checks yet
    assert (
        run(
            "drones",
            "weather-add",
            "wx1",
            "show1",
            "2026-03-02T18:00",
            "Ada Pilot",
            "10",
            "20",
            "5000",
            "--performance",
            "1",
            "--temperature-c",
            "12",
        )
        == 0
    )
    for kind in drones.CHECK_KINDS:
        assert (
            run(
                "drones",
                "check-add",
                f"chk-{kind}",
                "show1",
                kind,
                "pass",
                "2026-03-02T18:30",
                "Ben Pilot",
                "--performance",
                "1",
            )
            == 0
        )
    assert run("drones", "performance-readiness", "show1", "1") == 0
    assert run("drones", "inspection-report", "2026-03-01") == 0
    assert run("drones", "inspection-report", "2026-09-01") == 1
    assert run("drones", "battery-report") == 0
    assert run("drones", "flight-report") == 0
    assert run("drones", "digest", "2026-03-01") == 0
    assert run("drones", "digest", "2026-09-01") == 1
    # Fly the show from the CLI: one sortie, then the rest.
    assert run("drones", "sortie-complete", "show1", "1", "2026-03-02") == 0
    assert run("drones", "show-flown", "show1", "2026-03-02") == 0
    capsys.readouterr()
    assert run("--json", "drones", "show-show", "show1") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["status"] == "flown"
    assert payload["sortie_count"] == 2
    assert payload["flown_minutes"] == 18
    assert payload["sorties"][0]["battery_drain_pct"] == 20
    assert run("--json", "drones", "unit-show", "falcon1") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["flight_minutes"] == 10
    assert payload["purchase_cost_cents"] == 250_000
    assert run("--json", "drones", "battery-show", "bat1") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["charge_pct"] == 80
    assert payload["cycles"] == 1
    assert run("--json", "drones", "pilot-show", "lic-ada") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["flight_minutes"] == 18
    for argv in (
        ("drones", "units"),
        ("drones", "pilots"),
        ("drones", "batteries"),
        ("drones", "shows"),
        ("drones", "sorties", "--show", "show1"),
        ("drones", "zones", "--show", "show1"),
        ("drones", "weather", "--show", "show1"),
        ("drones", "checks", "--show", "show1"),
        ("drones", "incidents"),
        ("drones", "maintenance"),
        ("drones", "hires"),
    ):
        assert run(*argv) == 0, argv
    assert run("drones", "unit-show", "nope") == 1
    assert run("drones", "unit-add", "x", "X", "SN-X", "micro", "3500", "60", "120") == 2


def test_cli_incident_hire_and_battery_paths(
    run: Callable[..., int], capsys: pytest.CaptureFixture[str]
) -> None:
    assert run("venue", "add", "grand", "Grand Theatre") == 0
    assert run("stage", "add", "GRAND", "main", "Main Stage") == 0
    assert run("production", "add", "hamlet", "Hamlet") == 0
    assert run("production", "status", "HAMLET", "approved") == 0
    assert run("person", "add", "ada", "Ada Pilot", "ada@example.com") == 0
    assert (
        run(
            "drones",
            "unit-add",
            "falcon1",
            "Falcon",
            "SN-F1",
            "light",
            "3500",
            "60",
            "120",
        )
        == 0
    )
    assert (
        run(
            "drones",
            "hire-add",
            "h1",
            "falcon1",
            "Rival Theatre",
            "2026-04-01",
            "2026-04-02",
            "--fee",
            "900.00",
            "--deposit",
            "2000.00",
        )
        == 0
    )
    assert run("drones", "hire-out", "h1") == 0
    assert run("drones", "hire-return", "h1", "damaged", "2026-04-02") == 0
    capsys.readouterr()
    assert run("--json", "drones", "incidents") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload[0]["code"] == "INC-H1"
    assert payload[0]["severity"] == "medium"
    assert run("drones", "incident-review", "inc-h1") == 0
    # Sam Stage reported it (the actor); Ada resolves.
    assert run("drones", "incident-resolve", "inc-h1", "Arm replaced") == 1
    assert (
        run(
            "drones",
            "incident-resolve",
            "inc-h1",
            "Arm replaced",
            "--resolved-by",
            "Ada Pilot",
        )
        == 0
    )
    assert run("drones", "maintenance-complete", "mnt-h1", "2026-04-05") == 0
    assert run("drones", "battery-add", "bat1", "BATSN-1", "--charge-pct", "40") == 0
    assert run("drones", "battery-quarantine", "bat1") == 0
    assert run("drones", "battery-charge", "bat1", "100") == 0
    assert run("drones", "battery-retire", "bat1") == 0
    assert run("drones", "pilot-add", "lic-ada", "ada", "medium", "2026-01-01", "2027-01-01") == 0
    assert run("drones", "pilot-suspend", "lic-ada") == 0
    assert run("drones", "pilot-reactivate", "lic-ada", "2026-03-01") == 0
    assert run("drones", "show-add", "show1", "hamlet", "Ghost Flight") == 0
    assert run("drones", "show-pic", "show1", "ada", "--as-of", "2026-03-01") == 0
    assert run("drones", "sortie-cancel", "show1", "1") == 1  # no such sortie
    assert run("drones", "show-retire", "show1") == 0
    assert run("drones", "unit-retire", "falcon1") == 0
    capsys.readouterr()
    assert run("--json", "drones", "units") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload[0]["status"] == "retired"
