"""Licensed spectrum: licences, channels, devices, assignments, incidents."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable

import pytest

from cuelight import portability, productions, rf
from cuelight.db import MIGRATIONS, SCHEMA_VERSION, current_version
from cuelight.errors import ConflictError, NotFoundError, StateError, ValidationError
from tests.conftest import ACTOR


@pytest.fixture
def house(conn: sqlite3.Connection) -> sqlite3.Connection:
    productions.add_production(
        conn, ACTOR, code="panto", title="Panto", runtime_minutes=90, intervals=1
    )
    productions.add_production(
        conn, ACTOR, code="hamlet", title="Hamlet", runtime_minutes=120, intervals=1
    )
    return conn


def licence(conn: sqlite3.Connection, code: str = "lic1", **overrides: object) -> dict:
    values: dict[str, object] = {
        "code": code,
        "holder": "Grand Theatre",
        "authority": "Ofcom",
        "licence_number": f"PMSE-{code.upper()}",
        "band_low_khz": 606_500,
        "band_high_khz": 613_500,
        "valid_from_on": "2026-01-01",
        "valid_to_on": "2026-12-31",
        "max_channels": 4,
    }
    values.update(overrides)
    return rf.add_licence(conn, ACTOR, **values)  # type: ignore[arg-type]


def channel(conn: sqlite3.Connection, code: str = "ch1", **overrides: object) -> dict:
    values: dict[str, object] = {
        "code": code,
        "licence_code": "LIC1",
        "frequency_khz": 606_500,
    }
    values.update(overrides)
    return rf.add_channel(conn, ACTOR, **values)  # type: ignore[arg-type]


def active_channel(conn: sqlite3.Connection, code: str = "ch1", **overrides: object) -> dict:
    made = channel(conn, code, **overrides)
    return rf.set_channel_status(conn, ACTOR, str(made["code"]), "active")


def device(conn: sqlite3.Connection, code: str = "bp1", **overrides: object) -> dict:
    values: dict[str, object] = {
        "code": code,
        "kind": "bodypack",
        "serial": f"SN-{code.upper()}",
        "battery_type": "AA",
    }
    values.update(overrides)
    return rf.add_device(conn, ACTOR, **values)  # type: ignore[arg-type]


def stocked(conn: sqlite3.Connection) -> None:
    licence(conn)
    active_channel(conn, "ch1", frequency_khz=606_500)
    active_channel(conn, "ch2", frequency_khz=607_500)
    device(conn, "bp1")
    device(conn, "bp2")


def assign(conn: sqlite3.Connection, code: str = "as1", **overrides: object) -> dict:
    values: dict[str, object] = {
        "code": code,
        "device_code": "BP1",
        "channel_code": "CH1",
        "production_code": "PANTO",
        "wearer": "Dame",
        "starts_at": "2026-09-07T18:00",
        "ends_at": "2026-09-07T21:00",
    }
    values.update(overrides)
    return rf.add_assignment(conn, ACTOR, **values)  # type: ignore[arg-type]


# ------------------------------------------------------------------- helpers


def test_frequency_helpers() -> None:
    assert rf.format_frequency(606_500) == "606.500 MHz"
    assert rf.format_frequency(470_025) == "470.025 MHz"
    assert rf.spacing_capacity(606_500, 613_500) == 18
    assert rf.spacing_capacity(606_500, 606_899) == 1
    assert rf.MIN_SPACING_KHZ == 400


# ------------------------------------------------------------------ licences


def test_licence_registration_and_views(house: sqlite3.Connection) -> None:
    made = licence(house, notes="Channel 38")
    assert made["code"] == "LIC1"
    assert made["band_low"] == "606.500 MHz"
    assert made["band_width_khz"] == 7_000
    assert made["spacing_capacity"] == 18
    assert made["effective_capacity"] == 4
    assert made["channels"] == 0
    assert [row["code"] for row in rf.list_licences(house)] == ["LIC1"]
    assert rf.list_licences(house, status="suspended") == []
    with pytest.raises(NotFoundError):
        rf.get_licence(house, "NOPE")
    with pytest.raises(ValidationError):
        rf.list_licences(house, status="bogus")


def test_licence_refusals(house: sqlite3.Connection) -> None:
    licence(house)
    with pytest.raises(ConflictError) as caught:
        licence(house)
    assert caught.value.code == "rf_licence_exists"
    with pytest.raises(ConflictError) as caught:
        licence(house, "lic2", licence_number="PMSE-LIC1")
    assert caught.value.code == "rf_licence_number_exists"
    with pytest.raises(ValidationError):
        licence(house, "lic3", band_high_khz=606_500)
    with pytest.raises(ValidationError):
        licence(house, "lic3", band_low_khz=10)
    with pytest.raises(ValidationError):
        licence(house, "lic3", max_channels=0)
    with pytest.raises(ValidationError):
        licence(house, "lic3", valid_to_on="2025-12-31")
    with pytest.raises(ValidationError):
        rf.add_licence(
            house,
            "",
            code="lic9",
            holder="H",
            authority="A",
            licence_number="N",
            band_low_khz=606_500,
            band_high_khz=613_500,
            valid_from_on="2026-01-01",
            valid_to_on="2026-12-31",
            max_channels=2,
        )


def test_licence_transitions(house: sqlite3.Connection) -> None:
    licence(house)
    assert rf.set_licence_status(house, ACTOR, "LIC1", "suspended")["status"] == "suspended"
    assert rf.set_licence_status(house, ACTOR, "LIC1", "active")["status"] == "active"
    with pytest.raises(StateError):
        rf.set_licence_status(house, ACTOR, "LIC1", "active")
    rf.set_licence_status(house, ACTOR, "LIC1", "revoked")
    with pytest.raises(StateError) as caught:
        rf.set_licence_status(house, ACTOR, "LIC1", "active")
    assert caught.value.code == "bad_rf_licence_transition"
    with pytest.raises(ValidationError):
        rf.set_licence_status(house, ACTOR, "LIC1", "bogus")


# ------------------------------------------------------------------ channels


def test_channel_coordination_rules(house: sqlite3.Connection) -> None:
    licence(house)
    made = channel(house, label="Dame")
    assert made["status"] == "planned"
    assert made["frequency"] == "606.500 MHz"
    # Inside the spacing floor of a live channel on the same licence.
    with pytest.raises(ConflictError) as caught:
        channel(house, "ch2", frequency_khz=606_800)
    assert caught.value.code == "frequency_spacing"
    # Exactly at the floor is coordinated.
    assert channel(house, "ch2", frequency_khz=606_900)["code"] == "CH2"
    # Outside the band on both sides.
    with pytest.raises(ValidationError) as caught:
        channel(house, "ch3", frequency_khz=606_499)
    assert caught.value.code == "frequency_outside_band"
    with pytest.raises(ValidationError):
        channel(house, "ch3", frequency_khz=613_501)
    with pytest.raises(ConflictError):
        channel(house, "ch1", frequency_khz=610_000)
    with pytest.raises(NotFoundError):
        channel(house, "ch9", licence_code="NOPE")
    assert [row["code"] for row in rf.list_channels(house, licence_code="LIC1")] == [
        "CH1",
        "CH2",
    ]


def test_channel_retirement_frees_spectrum(house: sqlite3.Connection) -> None:
    licence(house)
    channel(house)
    rf.set_channel_status(house, ACTOR, "CH1", "retired")
    # The retired carrier no longer blocks its old frequency.
    assert channel(house, "ch2", frequency_khz=606_600)["code"] == "CH2"
    with pytest.raises(StateError):
        rf.set_channel_status(house, ACTOR, "CH1", "active")


def test_channel_activation_needs_active_licence(house: sqlite3.Connection) -> None:
    licence(house)
    channel(house)
    rf.set_licence_status(house, ACTOR, "LIC1", "suspended")
    with pytest.raises(StateError) as caught:
        rf.set_channel_status(house, ACTOR, "CH1", "active")
    assert caught.value.code == "rf_licence_not_active"
    rf.set_licence_status(house, ACTOR, "LIC1", "revoked")
    with pytest.raises(StateError) as caught:
        channel(house, "ch2", frequency_khz=608_000)
    assert caught.value.code == "rf_licence_revoked"


# ------------------------------------------------------------------- devices


def test_device_registry(house: sqlite3.Connection) -> None:
    made = device(house)
    assert made["status"] == "available"
    device(house, "hh1", kind="handheld")
    assert [row["code"] for row in rf.list_devices(house, kind="handheld")] == ["HH1"]
    with pytest.raises(ConflictError):
        device(house, "bp1", serial="OTHER")
    with pytest.raises(ConflictError) as caught:
        device(house, "bp9", serial="SN-BP1")
    assert caught.value.code == "rf_serial_exists"
    with pytest.raises(ValidationError):
        device(house, "bp9", kind="laser")
    with pytest.raises(NotFoundError):
        rf.get_device(house, "NOPE")


def test_device_transitions(house: sqlite3.Connection) -> None:
    device(house)
    assert rf.set_device_status(house, ACTOR, "BP1", "in_service")["status"] == "in_service"
    assert rf.set_device_status(house, ACTOR, "BP1", "faulty")["status"] == "faulty"
    assert rf.set_device_status(house, ACTOR, "BP1", "available")["status"] == "available"
    rf.set_device_status(house, ACTOR, "BP1", "retired")
    with pytest.raises(StateError):
        rf.set_device_status(house, ACTOR, "BP1", "available")


# --------------------------------------------------------------- assignments


def test_assignment_happy_path(house: sqlite3.Connection) -> None:
    stocked(house)
    made = assign(house, role_label="Principal boy")
    assert made["status"] == "scheduled"
    assert made["frequency"] == "606.500 MHz"
    assert made["minutes"] == 180
    assert made["licence_code"] == "LIC1"
    assert [row["code"] for row in rf.list_assignments(house, production_code="PANTO")] == ["AS1"]
    assert rf.get_device(house, "BP1")["assignments"] == 1
    assert rf.get_channel(house, "CH1")["assignments"] == 1
    assert rf.get_licence(house, "LIC1")["assignments"] == 1
    with pytest.raises(ConflictError):
        assign(
            house,
            "as1",
            device_code="BP2",
            channel_code="CH2",
            wearer="Villain",
            starts_at="2026-09-08T18:00",
            ends_at="2026-09-08T21:00",
        )


def test_assignment_overlap_rules(house: sqlite3.Connection) -> None:
    stocked(house)
    assign(house)
    with pytest.raises(ConflictError) as caught:
        assign(house, "as2", channel_code="CH2", wearer="Villain")
    assert caught.value.code == "rf_device_overlap"
    with pytest.raises(ConflictError) as caught:
        assign(house, "as2", device_code="BP2", wearer="Villain")
    assert caught.value.code == "rf_channel_overlap"
    with pytest.raises(ConflictError) as caught:
        assign(house, "as2", device_code="BP2", channel_code="CH2", wearer="dame")
    assert caught.value.code == "rf_wearer_overlap"
    # The same wearer in another production at that time is fine, and
    # back-to-back windows do not overlap.
    assign(
        house,
        "as2",
        device_code="BP2",
        channel_code="CH2",
        production_code="HAMLET",
    )
    assign(
        house,
        "as3",
        starts_at="2026-09-07T21:00",
        ends_at="2026-09-07T22:00",
    )


def test_assignment_state_refusals(house: sqlite3.Connection) -> None:
    stocked(house)
    channel(house, "ch9", frequency_khz=609_000)  # still planned
    device(house, "bp9")
    with pytest.raises(StateError) as caught:
        assign(house, "as9", device_code="BP9", channel_code="CH9")
    assert caught.value.code == "rf_channel_not_active"
    rf.set_device_status(house, ACTOR, "BP9", "faulty")
    with pytest.raises(StateError) as caught:
        assign(house, "as9", device_code="BP9", channel_code="CH1")
    assert caught.value.code == "rf_device_unavailable"
    rf.set_device_status(house, ACTOR, "BP9", "retired")
    with pytest.raises(StateError):
        assign(house, "as9", device_code="BP9", channel_code="CH1")
    rf.set_licence_status(house, ACTOR, "LIC1", "suspended")
    with pytest.raises(StateError) as caught:
        assign(house, "as9")
    assert caught.value.code == "rf_licence_not_active"


def test_assignment_licence_validity_window(house: sqlite3.Connection) -> None:
    stocked(house)
    with pytest.raises(StateError) as caught:
        assign(house, "as9", starts_at="2027-01-02T18:00", ends_at="2027-01-02T21:00")
    assert caught.value.code == "outside_rf_licence_validity"
    with pytest.raises(StateError):
        assign(house, "as9", starts_at="2025-12-31T18:00", ends_at="2025-12-31T21:00")
    with pytest.raises(ValidationError):
        assign(house, "as9", ends_at="2026-09-07T18:00")
    with pytest.raises(ValidationError):
        assign(house, "as9", ends_at="2026-09-15T18:00")


def test_assignment_simultaneous_cap(house: sqlite3.Connection) -> None:
    licence(house, max_channels=2)
    for index, frequency in enumerate((606_500, 607_500, 608_500), start=1):
        active_channel(house, f"ch{index}", frequency_khz=frequency)
        device(house, f"bp{index}")
    assign(house, "as1")
    assign(
        house,
        "as2",
        device_code="BP2",
        channel_code="CH2",
        wearer="Villain",
        ends_at="2026-09-07T20:00",
    )
    with pytest.raises(StateError) as caught:
        assign(house, "as3", device_code="BP3", channel_code="CH3", wearer="Hero")
    assert caught.value.code == "rf_licence_capacity"
    # A staggered third call peaks at two, so the cap allows it.
    assign(
        house,
        "as3",
        device_code="BP3",
        channel_code="CH3",
        wearer="Hero",
        starts_at="2026-09-07T20:00",
        ends_at="2026-09-07T23:00",
        production_code="HAMLET",
    )


def test_assignment_frequency_clash_across_licences(house: sqlite3.Connection) -> None:
    stocked(house)
    licence(
        house,
        "lic2",
        holder="Touring Company",
        band_low_khz=606_000,
        band_high_khz=614_000,
    )
    active_channel(house, "chx", licence_code="LIC2", frequency_khz=606_700)
    device(house, "bp9")
    assign(house)
    with pytest.raises(ConflictError) as caught:
        assign(house, "as9", device_code="BP9", channel_code="CHX", wearer="Villain")
    assert caught.value.code == "rf_frequency_clash"
    # Non-overlapping, the close carrier is lawful.
    assign(
        house,
        "as9",
        device_code="BP9",
        channel_code="CHX",
        wearer="Villain",
        starts_at="2026-09-07T21:00",
        ends_at="2026-09-07T22:00",
    )


def test_assignment_cancel_frees_everything(house: sqlite3.Connection) -> None:
    stocked(house)
    assign(house)
    cancelled = rf.cancel_assignment(house, ACTOR, "AS1", reason="Cast change")
    assert cancelled["status"] == "cancelled"
    assert cancelled["cancel_reason"] == "Cast change"
    # Device, channel and wearer are all free again at that time.
    assert assign(house, "as2")["status"] == "scheduled"
    with pytest.raises(StateError):
        rf.cancel_assignment(house, ACTOR, "AS1")


def test_assignment_close_out(house: sqlite3.Connection) -> None:
    stocked(house)
    assign(house)
    with pytest.raises(ValidationError):
        rf.complete_assignment(house, ACTOR, "AS1", at="2026-09-07T17:00")
    with pytest.raises(ValidationError):
        rf.mark_no_show(house, ACTOR, "AS1", at="2026-09-07T20:00")
    done = rf.complete_assignment(house, ACTOR, "AS1", at="2026-09-07T21:05")
    assert done["status"] == "completed"
    assert done["closed_at"] == "2026-09-07T21:05"
    with pytest.raises(StateError):
        rf.complete_assignment(house, ACTOR, "AS1", at="2026-09-07T21:10")
    assign(
        house,
        "as2",
        device_code="BP2",
        channel_code="CH2",
        wearer="Villain",
        starts_at="2026-09-08T18:00",
        ends_at="2026-09-08T21:00",
    )
    assert rf.mark_no_show(house, ACTOR, "AS2", at="2026-09-08T21:30")["status"] == "no_show"


def test_retire_blocked_by_scheduled_assignment(house: sqlite3.Connection) -> None:
    stocked(house)
    assign(house)
    with pytest.raises(StateError) as caught:
        rf.set_channel_status(house, ACTOR, "CH1", "retired")
    assert caught.value.code == "rf_channel_in_use"
    with pytest.raises(StateError) as caught:
        rf.set_device_status(house, ACTOR, "BP1", "retired")
    assert caught.value.code == "rf_device_in_use"
    rf.cancel_assignment(house, ACTOR, "AS1")
    assert rf.set_channel_status(house, ACTOR, "CH1", "retired")["status"] == "retired"
    assert rf.set_device_status(house, ACTOR, "BP1", "retired")["status"] == "retired"


# ----------------------------------------------------------------- incidents


def test_incident_lifecycle(house: sqlite3.Connection) -> None:
    stocked(house)
    assign(house)
    made = rf.add_incident(
        house,
        ACTOR,
        code="inc1",
        channel_code="CH1",
        severity="high",
        description="Dropouts stage left",
        reported_at="2026-09-07T19:10",
        assignment_code="AS1",
    )
    assert made["status"] == "open"
    assert made["assignment_code"] == "AS1"
    assert rf.get_assignment(house, "AS1")["incidents"] == 1
    # Resolution is earned through investigation, with a note.
    with pytest.raises(StateError):
        rf.resolve_incident(house, ACTOR, "INC1", resolution="Moved aerial", at="2026-09-07T20:00")
    assert rf.investigate_incident(house, ACTOR, "INC1")["status"] == "investigating"
    with pytest.raises(StateError):
        rf.investigate_incident(house, ACTOR, "INC1")
    with pytest.raises(ValidationError):
        rf.resolve_incident(house, ACTOR, "INC1", resolution=" ", at="2026-09-07T20:00")
    with pytest.raises(ValidationError):
        rf.resolve_incident(house, ACTOR, "INC1", resolution="Moved aerial", at="2026-09-07T19:00")
    resolved = rf.resolve_incident(
        house, ACTOR, "INC1", resolution="Moved aerial", at="2026-09-07T20:00"
    )
    assert resolved["status"] == "resolved"
    assert resolved["resolution"] == "Moved aerial"
    with pytest.raises(StateError):
        rf.resolve_incident(house, ACTOR, "INC1", resolution="Again", at="2026-09-07T20:30")
    assert [row["code"] for row in rf.list_incidents(house, status="resolved")] == ["INC1"]


def test_incident_refusals(house: sqlite3.Connection) -> None:
    stocked(house)
    assign(house)
    with pytest.raises(ConflictError) as caught:
        rf.add_incident(
            house,
            ACTOR,
            code="inc1",
            channel_code="CH2",
            severity="low",
            description="Wrong channel",
            reported_at="2026-09-07T19:10",
            assignment_code="AS1",
        )
    assert caught.value.code == "rf_incident_channel_mismatch"
    rf.add_incident(
        house,
        ACTOR,
        code="inc1",
        channel_code="CH1",
        severity="low",
        description="Hiss",
        reported_at="2026-09-07T19:10",
    )
    with pytest.raises(ConflictError):
        rf.add_incident(
            house,
            ACTOR,
            code="inc1",
            channel_code="CH1",
            severity="low",
            description="Hiss again",
            reported_at="2026-09-07T19:20",
        )
    with pytest.raises(ValidationError):
        rf.add_incident(
            house,
            ACTOR,
            code="inc2",
            channel_code="CH1",
            severity="severe",
            description="Hiss",
            reported_at="2026-09-07T19:20",
        )
    with pytest.raises(NotFoundError):
        rf.get_incident(house, "NOPE")


# ------------------------------------------------------------------- reports


def test_expiry_report(house: sqlite3.Connection) -> None:
    licence(house)
    licence(house, "lic2", valid_to_on="2027-06-30")
    licence(house, "lic3", valid_from_on="2025-01-01", valid_to_on="2025-12-31")
    rf.set_licence_status(house, ACTOR, "LIC3", "revoked")
    report = rf.expiry_report(house, as_of="2026-12-10", within_days=30)
    assert report["licence_count"] == 1
    assert report["licences"][0]["code"] == "LIC1"
    assert report["licences"][0]["days_left"] == 21
    assert report["expired_count"] == 0
    later = rf.expiry_report(house, as_of="2027-01-15", within_days=30)
    assert later["expired_count"] == 1
    with pytest.raises(ValidationError):
        rf.expiry_report(house, as_of="2026-12-10", within_days=999)


def test_channel_plan(house: sqlite3.Connection) -> None:
    stocked(house)
    assign(house, "as2", device_code="BP2", channel_code="CH2", wearer="Villain")
    assign(house, "as1")
    plan = rf.channel_plan(house, production_code="PANTO", on="2026-09-07")
    assert plan["assignment_count"] == 2
    assert [row["channel_code"] for row in plan["assignments"]] == ["CH1", "CH2"]
    assert plan["assignments"][0]["spacing_to_next_khz"] == 1_000
    assert plan["assignments"][0]["spacing_ok"] is True
    assert plan["assignments"][1]["spacing_to_next_khz"] is None
    assert plan["spacing_clashes"] == 0
    empty = rf.channel_plan(house, production_code="PANTO", on="2026-09-09")
    assert empty["assignment_count"] == 0
    with pytest.raises(NotFoundError):
        rf.channel_plan(house, production_code="NOPE", on="2026-09-07")


def test_channel_plan_flags_close_non_overlapping_carriers(
    house: sqlite3.Connection,
) -> None:
    stocked(house)
    licence(house, "lic2", holder="Touring Company", band_low_khz=606_000, band_high_khz=614_000)
    active_channel(house, "chx", licence_code="LIC2", frequency_khz=606_700)
    device(house, "bp9")
    assign(house)
    assign(
        house,
        "as9",
        device_code="BP9",
        channel_code="CHX",
        wearer="Villain",
        starts_at="2026-09-07T21:00",
        ends_at="2026-09-07T22:00",
    )
    plan = rf.channel_plan(house, production_code="PANTO", on="2026-09-07")
    assert plan["spacing_clashes"] == 1
    assert plan["assignments"][0]["spacing_ok"] is False


def test_utilisation_report(house: sqlite3.Connection) -> None:
    licence(house, max_channels=2)
    for index, frequency in enumerate((606_500, 607_500), start=1):
        active_channel(house, f"ch{index}", frequency_khz=frequency)
        device(house, f"bp{index}")
    assign(house, "as1")
    assign(house, "as2", device_code="BP2", channel_code="CH2", wearer="Villain")
    assign(
        house,
        "as3",
        starts_at="2026-09-08T18:00",
        ends_at="2026-09-08T20:00",
    )
    report = rf.utilisation_report(house, from_on="2026-09-07", to_on="2026-09-07")
    row = report["licences"][0]
    assert row["assignments"] == 2
    assert row["assignment_minutes"] == 360
    assert row["peak_simultaneous"] == 2
    assert row["peak_bp_of_cap"] == 10_000
    assert row["at_capacity"] is True
    assert report["at_capacity"] == 1
    week = rf.utilisation_report(house, from_on="2026-09-07", to_on="2026-09-13")
    assert week["assignments"] == 3
    with pytest.raises(ValidationError):
        rf.utilisation_report(house, from_on="2026-09-13", to_on="2026-09-07")


def test_digest(house: sqlite3.Connection) -> None:
    stocked(house)
    assign(house)
    fresh = rf.digest(house, as_of="2026-09-07")
    assert fresh["active_licences"] == 1
    assert fresh["active_channels"] == 2
    assert fresh["assignments_today"] == 1
    assert fresh["attention_count"] == 0
    rf.add_incident(
        house,
        ACTOR,
        code="inc1",
        channel_code="CH1",
        severity="critical",
        description="Total dropout",
        reported_at="2026-09-07T19:10",
        assignment_code="AS1",
    )
    device(house, "bp9")
    rf.set_device_status(house, ACTOR, "BP9", "faulty")
    rf.set_licence_status(house, ACTOR, "LIC1", "suspended")
    flagged = rf.digest(house, as_of="2026-09-01")
    assert flagged["open_incidents"] == 1
    assert flagged["critical_incidents"] == 1
    assert flagged["faulty_devices"] == 1
    assert flagged["stranded_assignments"] == 1
    assert flagged["attention_count"] == 3
    expiring = rf.digest(house, as_of="2026-12-10")
    assert expiring["expiring_licences"] == 1


def test_schema_and_export_tables(house: sqlite3.Connection) -> None:
    assert SCHEMA_VERSION >= 80
    assert 80 in [number for number, _script in MIGRATIONS]
    assert current_version(house) == SCHEMA_VERSION
    for table in (
        "rf_licences",
        "rf_channels",
        "rf_devices",
        "rf_assignments",
        "rf_incidents",
    ):
        assert table in portability.EXPORT_TABLES
    # Export carries the new tables' rows.
    stocked(house)
    assign(house)
    document = portability.build_export(house)
    assert document["tables"]["rf_licences"][0]["code"] == "LIC1"
    assert document["tables"]["rf_assignments"][0]["code"] == "AS1"


# ---------------------------------------------------------------------- CLI


def test_cli_flow(run: Callable[..., int], capsys: pytest.CaptureFixture[str]) -> None:
    assert run("production", "add", "panto", "Panto") == 0
    capsys.readouterr()
    assert (
        run(
            "rf",
            "licence-add",
            "lic1",
            "Grand Theatre",
            "Ofcom",
            "PMSE-001",
            "606500",
            "613500",
            "2026-01-01",
            "2026-12-31",
            "4",
        )
        == 0
    )
    assert "606.500 MHz to 613.500 MHz" in capsys.readouterr().out
    assert run("rf", "licences") == 0
    assert "LIC1" in capsys.readouterr().out
    assert run("rf", "licence-show", "LIC1") == 0
    assert "effective capacity 4" in capsys.readouterr().out
    assert run("rf", "channel-add", "ch1", "LIC1", "606500", "--label", "Dame") == 0
    assert "coordinated at 606.500 MHz" in capsys.readouterr().out
    assert run("rf", "channel-add", "ch2", "LIC1", "606800") == 1
    capsys.readouterr()
    assert run("rf", "channel-add", "ch2", "LIC1", "607500") == 0
    capsys.readouterr()
    assert run("rf", "channel-status", "CH1", "active") == 0
    capsys.readouterr()
    assert run("rf", "channel-status", "CH2", "active") == 0
    capsys.readouterr()
    assert run("rf", "channels", "--licence", "LIC1") == 0
    assert "CH1" in capsys.readouterr().out
    assert run("rf", "channel-show", "CH1") == 0
    capsys.readouterr()
    assert run("rf", "device-add", "bp1", "bodypack", "SN-1", "--battery-type", "AA") == 0
    assert "serial SN-1" in capsys.readouterr().out
    assert run("rf", "device-add", "bp2", "handheld", "SN-2") == 0
    capsys.readouterr()
    assert run("rf", "devices") == 0
    assert "BP1" in capsys.readouterr().out
    assert run("rf", "device-show", "BP1") == 0
    capsys.readouterr()
    assert run("rf", "device-status", "BP1", "in_service") == 0
    capsys.readouterr()
    assert (
        run(
            "rf",
            "assign",
            "as1",
            "BP1",
            "CH1",
            "PANTO",
            "Dame",
            "2026-09-07T18:00",
            "2026-09-07T21:00",
        )
        == 0
    )
    assert "(180 minutes)" in capsys.readouterr().out
    # Same device at the same time is a negative answer (exit 1).
    assert (
        run(
            "rf",
            "assign",
            "as2",
            "BP1",
            "CH2",
            "PANTO",
            "Villain",
            "2026-09-07T18:00",
            "2026-09-07T21:00",
        )
        == 1
    )
    capsys.readouterr()
    assert run("rf", "assignments", "--production", "PANTO") == 0
    assert "AS1" in capsys.readouterr().out
    assert run("rf", "assignment-show", "AS1") == 0
    assert "Licence LIC1" in capsys.readouterr().out
    assert run("rf", "channel-plan", "PANTO", "2026-09-07") == 0
    assert "1 carrier(s)" in capsys.readouterr().out
    assert (
        run(
            "rf",
            "incident-add",
            "inc1",
            "CH1",
            "high",
            "Dropouts stage left",
            "2026-09-07T19:10",
            "--assignment",
            "AS1",
        )
        == 0
    )
    assert "logged on channel CH1" in capsys.readouterr().out
    assert run("rf", "incidents", "--status", "open") == 0
    assert "INC1" in capsys.readouterr().out
    assert run("rf", "incident-show", "INC1") == 0
    assert "Dropouts stage left" in capsys.readouterr().out
    assert run("rf", "digest", "2026-09-07") == 1
    assert "needing attention" in capsys.readouterr().out
    assert run("rf", "incident-investigate", "INC1") == 0
    capsys.readouterr()
    assert run("rf", "incident-resolve", "INC1", "Moved aerial", "2026-09-07T20:00") == 0
    assert "resolved at" in capsys.readouterr().out
    assert run("rf", "assignment-complete", "AS1", "2026-09-07T21:05") == 0
    capsys.readouterr()
    assert (
        run(
            "rf",
            "assign",
            "as3",
            "BP2",
            "CH2",
            "PANTO",
            "Villain",
            "2026-09-08T18:00",
            "2026-09-08T21:00",
        )
        == 0
    )
    capsys.readouterr()
    assert run("rf", "assignment-cancel", "AS3", "--reason", "Cut") == 0
    assert "cancelled" in capsys.readouterr().out
    assert (
        run(
            "rf",
            "assign",
            "as4",
            "BP2",
            "CH2",
            "PANTO",
            "Villain",
            "2026-09-09T18:00",
            "2026-09-09T21:00",
        )
        == 0
    )
    capsys.readouterr()
    assert run("rf", "no-show", "AS4", "2026-09-09T21:30") == 0
    assert "marked no-show" in capsys.readouterr().out
    assert run("rf", "utilisation-report", "2026-09-07", "2026-09-07") == 0
    assert "1 assignment(s)" in capsys.readouterr().out
    assert run("rf", "expiry-report", "2026-09-07") == 0
    capsys.readouterr()
    assert run("rf", "expiry-report", "2026-12-10") == 1
    assert "1 RF licence(s) expiring" in capsys.readouterr().out
    assert run("rf", "digest", "2026-09-10") == 0
    capsys.readouterr()
    assert run("rf", "licence-status", "LIC1", "suspended") == 0
    capsys.readouterr()
    assert run("--json", "rf", "assignment-show", "AS1") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["status"] == "completed"
    assert payload["frequency_khz"] == 606_500
    assert run("rf", "assignment-show", "NOPE") == 1
    capsys.readouterr()
    assert (
        run(
            "rf",
            "device-add",
            "bp9",
            "bodypack",
            "SN-9",
            actor=None,
        )
        == 2
    )
    capsys.readouterr()
