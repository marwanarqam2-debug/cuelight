"""Young performers: licences, chaperone ratios, permitted hours."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable

import pytest

from cuelight import people, young
from cuelight.errors import ConflictError, NotFoundError, StateError, ValidationError
from tests.conftest import ACTOR
from tests.test_show import add_performance, make_house


@pytest.fixture
def house(conn: sqlite3.Connection) -> sqlite3.Connection:
    make_house(conn)
    people.add_person(conn, ACTOR, code="mia", name="Mia Young", email="mia@example.org")
    people.add_person(conn, ACTOR, code="leo", name="Leo Young", email="leo@example.org")
    people.add_person(conn, ACTOR, code="chap", name="Cherry Chap", email="chap@example.org")
    young.register_young(
        conn,
        ACTOR,
        "MIA",
        date_of_birth="2014-05-01",
        guardian_name="Mum Mia",
        school_name="Riverside Primary",
    )
    young.register_young(conn, ACTOR, "LEO", date_of_birth="2015-09-10", guardian_name="Dad Leo")
    young.register_chaperone(
        conn,
        ACTOR,
        "CHAP",
        licence_ref="CH-1",
        valid_from="2026-01-01",
        valid_to="2026-12-31",
        max_children=1,
    )
    return conn


def grant(
    conn: sqlite3.Connection,
    person: str = "MIA",
    max_performances: int = 3,
    max_hours: int = 12,
) -> int:
    licence = young.apply_licence(
        conn,
        ACTOR,
        person,
        "HAMLET",
        authority="City Council",
        valid_from="2026-09-01",
        valid_to="2026-12-31",
        max_performances=max_performances,
        max_hours_per_week=max_hours,
    )
    young.set_licence_status(conn, ACTOR, int(licence["id"]), "granted", licence_ref="LIC-9")
    return int(licence["id"])


def test_register_and_licence_window_rules(house: sqlite3.Connection) -> None:
    conn = house
    mia = young.get_young(conn, "MIA")
    assert mia["eighteenth_birthday"] == "2032-05-01"
    assert (
        young.age_on(young.parse_date("2014-05-01", "d"), young.parse_date("2026-04-30", "d")) == 11
    )
    with pytest.raises(ConflictError):
        young.register_young(conn, ACTOR, "MIA", date_of_birth="2014-05-01", guardian_name="X")
    with pytest.raises(NotFoundError):
        young.get_young(conn, "CHAP")
    with pytest.raises(ValidationError):  # past 18th birthday
        young.apply_licence(
            conn,
            ACTOR,
            "MIA",
            "HAMLET",
            authority="City",
            valid_from="2031-01-01",
            valid_to="2032-06-01",
            max_performances=5,
        )
    licence_id = grant(conn)
    with pytest.raises(ConflictError):  # overlapping licence same production
        young.apply_licence(
            conn,
            ACTOR,
            "MIA",
            "HAMLET",
            authority="City",
            valid_from="2026-10-01",
            valid_to="2026-11-01",
            max_performances=5,
        )
    with pytest.raises(StateError):  # granted cannot go back to applied path
        young.set_licence_status(conn, ACTOR, licence_id, "refused")


def test_grant_needs_reference(house: sqlite3.Connection) -> None:
    licence = young.apply_licence(
        house,
        ACTOR,
        "LEO",
        "HAMLET",
        authority="City",
        valid_from="2026-09-01",
        valid_to="2026-12-31",
        max_performances=5,
    )
    with pytest.raises(ValidationError):
        young.set_licence_status(house, ACTOR, int(licence["id"]), "granted")
    granted = young.set_licence_status(
        house, ACTOR, int(licence["id"]), "granted", licence_ref="LIC-2"
    )
    assert granted["licence_ref"] == "LIC-2"
    assert granted["performances_remaining"] == 5


def test_call_rules_age_school_and_caps(house: sqlite3.Connection) -> None:
    conn = house
    licence_id = grant(conn, max_performances=2, max_hours=6)
    # 2022-10-01 is a Thursday; evening performance call is fine.
    call = young.schedule_call(
        conn,
        ACTOR,
        licence_id,
        "CHAP",
        starts_at="2026-10-01T18:00",
        ends_at="2026-10-01T21:30",
    )
    assert call["minutes"] == 210
    with pytest.raises(ValidationError):  # age 12 finishes by 22:00
        young.schedule_call(
            conn,
            ACTOR,
            licence_id,
            "CHAP",
            starts_at="2026-10-02T19:00",
            ends_at="2026-10-02T22:30",
        )
    with pytest.raises(ValidationError):  # weekday school hours, no approval
        young.schedule_call(
            conn,
            ACTOR,
            licence_id,
            "CHAP",
            kind="rehearsal",
            starts_at="2026-10-05T10:00",
            ends_at="2026-10-05T12:00",
        )
    approved = young.schedule_call(
        conn,
        ACTOR,
        licence_id,
        "CHAP",
        kind="rehearsal",
        starts_at="2026-10-05T10:00",
        ends_at="2026-10-05T12:00",
        school_absence_approved=True,
    )
    assert approved["school_absence_approved"] is True
    with pytest.raises(ConflictError):  # overlapping own call
        young.schedule_call(
            conn,
            ACTOR,
            licence_id,
            "CHAP",
            kind="rehearsal",
            starts_at="2026-10-05T11:00",
            ends_at="2026-10-05T13:00",
            school_absence_approved=True,
        )
    # Weekly cap: week of 2022-09-28 already has 210m; 6h cap leaves 150m.
    with pytest.raises(StateError):
        young.schedule_call(
            conn,
            ACTOR,
            licence_id,
            "CHAP",
            starts_at="2026-10-03T18:00",
            ends_at="2026-10-03T21:00",
        )
    # Cancelling frees both the performance cap and the hours.
    young.set_call_status(conn, ACTOR, int(call["id"]), "cancelled")
    again = young.schedule_call(
        conn,
        ACTOR,
        licence_id,
        "CHAP",
        starts_at="2026-10-03T18:00",
        ends_at="2026-10-03T21:00",
    )
    assert again["status"] == "scheduled"
    assert young.get_licence(conn, licence_id)["performances_used"] == 1


def test_performance_cap_and_chaperone_ratio(house: sqlite3.Connection) -> None:
    conn = house
    mia_licence = grant(conn, "MIA", max_performances=1)
    leo_licence = grant(conn, "LEO", max_performances=5)
    young.schedule_call(
        conn,
        ACTOR,
        mia_licence,
        "CHAP",
        starts_at="2026-10-10T18:00",
        ends_at="2026-10-10T21:00",
    )
    with pytest.raises(StateError):  # performance cap
        young.schedule_call(
            conn,
            ACTOR,
            mia_licence,
            "CHAP",
            starts_at="2026-10-17T18:00",
            ends_at="2026-10-17T21:00",
        )
    with pytest.raises(ConflictError):  # chaperone max_children=1, overlapping
        young.schedule_call(
            conn,
            ACTOR,
            leo_licence,
            "CHAP",
            starts_at="2026-10-10T19:00",
            ends_at="2026-10-10T21:00",
        )
    # Non-overlapping is fine.
    young.schedule_call(
        conn,
        ACTOR,
        leo_licence,
        "CHAP",
        starts_at="2026-10-10T13:00",
        ends_at="2026-10-10T15:00",
    )
    young.set_chaperone_status(conn, ACTOR, "CHAP", "suspended")
    with pytest.raises(StateError):
        young.schedule_call(
            conn,
            ACTOR,
            leo_licence,
            "CHAP",
            starts_at="2026-10-11T13:00",
            ends_at="2026-10-11T15:00",
        )


def test_call_must_match_licensed_production(house: sqlite3.Connection) -> None:
    conn = house
    licence_id = grant(conn)
    performance_id = add_performance(conn)
    call = young.schedule_call(
        conn,
        ACTOR,
        licence_id,
        "CHAP",
        starts_at="2026-10-01T18:00",
        ends_at="2026-10-01T21:00",
        performance_id=performance_id,
    )
    assert call["performance_id"] == performance_id
    with pytest.raises(NotFoundError):
        young.schedule_call(
            conn,
            ACTOR,
            licence_id,
            "CHAP",
            starts_at="2026-10-08T18:00",
            ends_at="2026-10-08T21:00",
            performance_id=9999,
        )


def test_ungranted_and_outside_window(house: sqlite3.Connection) -> None:
    licence = young.apply_licence(
        house,
        ACTOR,
        "MIA",
        "HAMLET",
        authority="City",
        valid_from="2026-09-01",
        valid_to="2026-09-30",
        max_performances=5,
    )
    with pytest.raises(StateError):
        young.schedule_call(
            house,
            ACTOR,
            int(licence["id"]),
            "CHAP",
            starts_at="2026-09-10T18:00",
            ends_at="2026-09-10T20:00",
        )
    young.set_licence_status(house, ACTOR, int(licence["id"]), "granted", licence_ref="L1")
    with pytest.raises(StateError):
        young.schedule_call(
            house,
            ACTOR,
            int(licence["id"]),
            "CHAP",
            starts_at="2026-10-10T18:00",
            ends_at="2026-10-10T20:00",
        )


def test_reports(house: sqlite3.Connection) -> None:
    conn = house
    licence_id = grant(conn, max_performances=2)
    young.schedule_call(
        conn,
        ACTOR,
        licence_id,
        "CHAP",
        starts_at="2026-10-01T18:00",
        ends_at="2026-10-01T21:00",
    )
    statement = young.performer_statement(conn, "MIA", as_of="2026-10-01")
    assert statement["age"] == 12
    assert statement["week_minutes_booked"] == 180
    assert statement["performances_booked"] == 1
    compliance = young.compliance_report(conn, as_of="2026-12-15", within_days=30)
    assert len(compliance["licences_expiring"]) == 1
    assert len(compliance["chaperones_expiring"]) == 1
    production = young.production_report(conn, "HAMLET")
    assert production["young_performers"] == 1
    assert production["calls_by_kind"] == {"performance": 1}
    assert production["chaperones_used"] == ["CHAP"]
    load = young.chaperone_load(conn, since="2026-10-01", until="2026-10-31")
    assert load["chaperones"][0]["calls"] == 1
    assert load["chaperones"][0]["children"] == 1


def test_cli_round_trip(run: Callable[..., int], capsys: pytest.CaptureFixture[str]) -> None:
    assert run("venue", "add", "GRAND", "Grand Theatre") == 0
    assert run("production", "add", "HAMLET", "Hamlet") == 0
    assert run("person", "add", "MIA", "Mia Young", "mia@example.org") == 0
    assert run("person", "add", "CHAP", "Cherry Chap", "chap@example.org") == 0
    assert run("young", "register", "MIA", "2014-05-01", "Mum Mia") == 0
    assert (
        run(
            "young",
            "licence-apply",
            "MIA",
            "HAMLET",
            "City Council",
            "2026-09-01",
            "2026-12-31",
            "10",
        )
        == 0
    )
    assert run("young", "licence-status", "1", "granted", "--ref", "LIC-9") == 0
    assert run("young", "chaperone-add", "CHAP", "CH-1", "2026-01-01", "2026-12-31") == 0
    assert run("young", "call-add", "1", "CHAP", "2026-10-01T18:00", "2026-10-01T21:00") == 0
    assert run("young", "call-list", "--person", "MIA") == 0
    assert run("young", "report", "statement", "--person", "MIA", "--as-of", "2026-10-01") == 0
    assert run("young", "report", "compliance", "--as-of", "2026-12-15") == 0
    out = capsys.readouterr().out
    assert "MIA" in out
