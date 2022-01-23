"""Venue, stage, section and seat rules."""

from __future__ import annotations

import sqlite3

import pytest

from cuelight import venues
from cuelight.errors import ConflictError, NotFoundError, StateError, ValidationError
from tests.conftest import ACTOR


def make_house(conn: sqlite3.Connection, licensed: int = 10) -> None:
    venues.add_venue(conn, ACTOR, code="grand", name="Grand Theatre", city="Cairo")
    venues.add_stage(
        conn,
        ACTOR,
        venue_code="GRAND",
        code="main",
        name="Main House",
        licensed_capacity=licensed,
    )
    venues.add_section(
        conn,
        ACTOR,
        venue_code="GRAND",
        stage_code="MAIN",
        code="stalls",
        name="Stalls",
    )


def test_venue_codes_normalised_and_unique(conn: sqlite3.Connection) -> None:
    venue = venues.add_venue(conn, ACTOR, code="grand", name="Grand Theatre")
    assert venue["code"] == "GRAND"
    assert venue["status"] == "open"
    with pytest.raises(ConflictError):
        venues.add_venue(conn, ACTOR, code="GRAND", name="Copy")


def test_bad_code_rejected(conn: sqlite3.Connection) -> None:
    with pytest.raises(ValidationError):
        venues.add_venue(conn, ACTOR, code="bad code!", name="Nope")


def test_missing_venue(conn: sqlite3.Connection) -> None:
    with pytest.raises(NotFoundError):
        venues.get_venue(conn, "NOPE")


def test_close_venue_blocked_by_active_stage(conn: sqlite3.Connection) -> None:
    make_house(conn)
    with pytest.raises(StateError):
        venues.set_venue_status(conn, ACTOR, "GRAND", "closed")
    venues.set_stage_status(conn, ACTOR, "GRAND", "MAIN", "retired")
    closed = venues.set_venue_status(conn, ACTOR, "GRAND", "closed")
    assert closed["status"] == "closed"
    with pytest.raises(StateError):
        venues.add_stage(conn, ACTOR, venue_code="GRAND", code="studio", name="Studio")


def test_venue_status_no_change(conn: sqlite3.Connection) -> None:
    venues.add_venue(conn, ACTOR, code="grand", name="Grand")
    with pytest.raises(StateError):
        venues.set_venue_status(conn, ACTOR, "GRAND", "open")
    dark = venues.set_venue_status(conn, ACTOR, "GRAND", "dark")
    assert dark["status"] == "dark"


def test_stage_uniqueness_and_types(conn: sqlite3.Connection) -> None:
    make_house(conn)
    with pytest.raises(ConflictError):
        venues.add_stage(conn, ACTOR, venue_code="GRAND", code="MAIN", name="Again")
    with pytest.raises(ValidationError):
        venues.add_stage(conn, ACTOR, venue_code="GRAND", code="x", name="X", stage_type="arena")


def test_retired_stage_returns_via_maintenance(conn: sqlite3.Connection) -> None:
    make_house(conn)
    venues.set_stage_status(conn, ACTOR, "GRAND", "MAIN", "retired")
    with pytest.raises(StateError):
        venues.set_stage_status(conn, ACTOR, "GRAND", "MAIN", "active")
    venues.set_stage_status(conn, ACTOR, "GRAND", "MAIN", "maintenance")
    stage = venues.set_stage_status(conn, ACTOR, "GRAND", "MAIN", "active")
    assert stage["status"] == "active"


def test_section_on_retired_stage_refused(conn: sqlite3.Connection) -> None:
    make_house(conn)
    venues.set_stage_status(conn, ACTOR, "GRAND", "MAIN", "retired")
    with pytest.raises(StateError):
        venues.add_section(
            conn,
            ACTOR,
            venue_code="GRAND",
            stage_code="MAIN",
            code="circle",
            name="Circle",
            kind="circle",
        )


def test_seat_row_generation_with_flags(conn: sqlite3.Connection) -> None:
    make_house(conn)
    result = venues.add_seat_row(
        conn,
        ACTOR,
        venue_code="GRAND",
        stage_code="MAIN",
        section_code="STALLS",
        row_label="a",
        seats=6,
        accessible_numbers=(1,),
        companion_numbers=(2,),
        restricted_numbers=(6,),
    )
    assert result["seats_added"] == 6
    assert result["stage_seats"] == 6
    seats = venues.list_seats(conn, "GRAND", "MAIN", "STALLS")
    assert [s["label"] for s in seats] == ["A1", "A2", "A3", "A4", "A5", "A6"]
    assert seats[0]["accessible"] == 1
    assert seats[1]["companion"] == 1
    assert seats[5]["restricted_view"] == 1


def test_seat_row_duplicate_and_flag_errors(conn: sqlite3.Connection) -> None:
    make_house(conn)
    venues.add_seat_row(
        conn,
        ACTOR,
        venue_code="GRAND",
        stage_code="MAIN",
        section_code="STALLS",
        row_label="A",
        seats=4,
    )
    with pytest.raises(ConflictError):
        venues.add_seat_row(
            conn,
            ACTOR,
            venue_code="GRAND",
            stage_code="MAIN",
            section_code="STALLS",
            row_label="A",
            seats=4,
        )
    with pytest.raises(ValidationError):
        venues.add_seat_row(
            conn,
            ACTOR,
            venue_code="GRAND",
            stage_code="MAIN",
            section_code="STALLS",
            row_label="B",
            seats=4,
            accessible_numbers=(9,),
        )
    with pytest.raises(ValidationError):
        venues.add_seat_row(
            conn,
            ACTOR,
            venue_code="GRAND",
            stage_code="MAIN",
            section_code="STALLS",
            row_label="B",
            seats=4,
            accessible_numbers=(1,),
            companion_numbers=(1,),
        )


def test_licensed_capacity_enforced(conn: sqlite3.Connection) -> None:
    make_house(conn, licensed=5)
    venues.add_seat_row(
        conn,
        ACTOR,
        venue_code="GRAND",
        stage_code="MAIN",
        section_code="STALLS",
        row_label="A",
        seats=5,
    )
    with pytest.raises(ConflictError):
        venues.add_seat_row(
            conn,
            ACTOR,
            venue_code="GRAND",
            stage_code="MAIN",
            section_code="STALLS",
            row_label="B",
            seats=1,
        )
    # Taking a seat out of service frees licensed headroom for a new row,
    # but returning it afterwards would breach the licence again.
    venues.set_seat_status(
        conn,
        ACTOR,
        venue_code="GRAND",
        stage_code="MAIN",
        section_code="STALLS",
        seat_label="A5",
        status="out_of_service",
    )
    venues.add_seat_row(
        conn,
        ACTOR,
        venue_code="GRAND",
        stage_code="MAIN",
        section_code="STALLS",
        row_label="B",
        seats=1,
    )
    with pytest.raises(ConflictError):
        venues.set_seat_status(
            conn,
            ACTOR,
            venue_code="GRAND",
            stage_code="MAIN",
            section_code="STALLS",
            seat_label="A5",
            status="available",
        )


def test_seat_status_and_listing(conn: sqlite3.Connection) -> None:
    make_house(conn)
    venues.add_seat_row(
        conn,
        ACTOR,
        venue_code="GRAND",
        stage_code="MAIN",
        section_code="STALLS",
        row_label="A",
        seats=3,
    )
    seat = venues.set_seat_status(
        conn,
        ACTOR,
        venue_code="GRAND",
        stage_code="MAIN",
        section_code="STALLS",
        seat_label="a2",
        status="removed",
    )
    assert seat["status"] == "removed"
    removed = venues.list_seats(conn, "GRAND", "MAIN", "STALLS", status="removed")
    assert [s["label"] for s in removed] == ["A2"]
    with pytest.raises(NotFoundError):
        venues.set_seat_status(
            conn,
            ACTOR,
            venue_code="GRAND",
            stage_code="MAIN",
            section_code="STALLS",
            seat_label="Z9",
            status="removed",
        )
    with pytest.raises(StateError):
        venues.set_seat_status(
            conn,
            ACTOR,
            venue_code="GRAND",
            stage_code="MAIN",
            section_code="STALLS",
            seat_label="A2",
            status="removed",
        )


def test_listings_carry_counts(conn: sqlite3.Connection) -> None:
    make_house(conn)
    venues.add_seat_row(
        conn,
        ACTOR,
        venue_code="GRAND",
        stage_code="MAIN",
        section_code="STALLS",
        row_label="A",
        seats=4,
        accessible_numbers=(1,),
    )
    venue_rows = venues.list_venues(conn)
    assert venue_rows[0]["stages"] == 1
    assert venue_rows[0]["seats"] == 4
    stage_rows = venues.list_stages(conn, "GRAND")
    assert stage_rows[0]["seats"] == 4
    section_rows = venues.list_sections(conn, "GRAND", "MAIN")
    assert section_rows[0]["accessible_seats"] == 1
