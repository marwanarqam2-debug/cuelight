"""Touring: legs, freight state machine, roster conflicts, cost roll-up."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable

import pytest

from cuelight import people, productions, touring, venues
from cuelight.errors import ConflictError, NotFoundError, StateError, ValidationError
from tests.conftest import ACTOR
from tests.test_show import add_person, make_house


def make_tour(conn: sqlite3.Connection) -> None:
    make_house(conn)
    venues.add_venue(conn, ACTOR, code="royal", name="Royal Exchange", city="Alexandria")
    venues.add_venue(conn, ACTOR, code="lyric", name="Lyric", city="Luxor")
    venues.add_venue(conn, ACTOR, code="dark1", name="Dark House")
    venues.set_venue_status(conn, ACTOR, "DARK1", "dark")


def add_leg(conn: sqlite3.Connection, code: str = "alex", **overrides: object) -> dict:
    kwargs: dict = {
        "code": code,
        "production_code": "HAMLET",
        "venue_code": "ROYAL",
        "starts_on": "2026-11-02",
        "ends_on": "2026-11-08",
        "company_capacity": 2,
        "venue_fee_cents": 200_000,
        "guarantee_cents": 500_000,
    }
    kwargs.update(overrides)
    return touring.add_leg(conn, ACTOR, **kwargs)


def test_leg_rules_overlap_dark_venue_and_reschedule(conn: sqlite3.Connection) -> None:
    make_tour(conn)
    leg = add_leg(conn)
    assert leg["days"] == 7
    assert leg["venue_city"] == "Alexandria"
    with pytest.raises(ConflictError):  # same production, overlapping window
        add_leg(conn, "clash", starts_on="2026-11-08", ends_on="2026-11-10")
    with pytest.raises(StateError):  # dark venue
        add_leg(conn, "darkleg", venue_code="DARK1", starts_on="2026-12-01", ends_on="2026-12-03")
    with pytest.raises(ValidationError):  # reversed dates
        add_leg(conn, "rev", starts_on="2026-12-03", ends_on="2026-12-01")
    with pytest.raises(ConflictError):  # duplicate code
        add_leg(conn, "alex", starts_on="2026-12-01", ends_on="2026-12-03")
    with pytest.raises(NotFoundError):
        touring.get_leg(conn, "NOPE")
    second = add_leg(
        conn, "luxor", venue_code="LYRIC", starts_on="2026-11-10", ends_on="2026-11-12"
    )
    assert second["days"] == 3
    with pytest.raises(ConflictError):  # reschedule into the other leg
        touring.reschedule_leg(conn, ACTOR, "LUXOR", starts_on="2026-11-05", ends_on="2026-11-07")
    moved = touring.reschedule_leg(
        conn, ACTOR, "LUXOR", starts_on="2026-11-16", ends_on="2026-11-18"
    )
    assert moved["starts_on"] == "2026-11-16"
    touring.set_leg_status(conn, ACTOR, "ALEX", "confirmed")
    with pytest.raises(StateError):  # confirmed legs do not move
        touring.reschedule_leg(conn, ACTOR, "ALEX", starts_on="2026-11-20", ends_on="2026-11-21")
    with pytest.raises(StateError):  # cannot go backwards
        touring.set_leg_status(conn, ACTOR, "ALEX", "planned")
    assert [row["code"] for row in touring.list_legs(conn, production_code="HAMLET")] == [
        "ALEX",
        "LUXOR",
    ]
    assert len(touring.list_legs(conn, venue_code="ROYAL", status="confirmed")) == 1


def test_freight_lifecycle_and_guards(conn: sqlite3.Connection) -> None:
    make_tour(conn)
    add_leg(conn)
    with pytest.raises(ValidationError):  # same venue both ends
        touring.add_shipment(
            conn,
            ACTOR,
            code="loop",
            production_code="HAMLET",
            from_venue_code="GRAND",
            to_venue_code="GRAND",
            ship_on="2026-10-30",
        )
    with pytest.raises(ConflictError):  # arrives after the leg opens
        touring.add_shipment(
            conn,
            ACTOR,
            code="late1",
            production_code="HAMLET",
            from_venue_code="GRAND",
            to_venue_code="ROYAL",
            ship_on="2026-11-01",
            arrive_by="2026-11-03",
            to_leg_code="ALEX",
        )
    with pytest.raises(ConflictError):  # leg is at another venue
        touring.add_shipment(
            conn,
            ACTOR,
            code="wrong",
            production_code="HAMLET",
            from_venue_code="GRAND",
            to_venue_code="LYRIC",
            ship_on="2026-10-30",
            to_leg_code="ALEX",
        )
    shipment = touring.add_shipment(
        conn,
        ACTOR,
        code="set1",
        production_code="HAMLET",
        from_venue_code="GRAND",
        to_venue_code="ROYAL",
        ship_on="2026-10-30",
        arrive_by="2026-11-01",
        to_leg_code="ALEX",
        cost_cents=75_000,
    )
    assert shipment["to_leg_code"] == "ALEX"
    with pytest.raises(StateError):  # no items, no carrier yet
        touring.set_shipment_status(conn, ACTOR, "SET1", "booked")
    touring.add_freight_item(
        conn,
        ACTOR,
        shipment_code="SET1",
        description="Castle flat",
        quantity=4,
        weight_grams=25_000,
        volume_litres=300,
        fragile=True,
    )
    touring.add_freight_item(
        conn,
        ACTOR,
        shipment_code="SET1",
        description="Costume rail",
        category="costume",
        quantity=2,
        weight_grams=10_000,
        volume_litres=120,
    )
    with pytest.raises(StateError):  # still no carrier
        touring.set_shipment_status(conn, ACTOR, "SET1", "booked")
    booked = touring.set_shipment_status(conn, ACTOR, "SET1", "booked", carrier="Nile Freight")
    assert booked["pieces"] == 6
    assert booked["weight_grams"] == 120_000
    assert booked["volume_litres"] == 1_440
    assert booked["fragile_pieces"] == 4
    with pytest.raises(ValidationError):  # cannot ship before planned date
        touring.set_shipment_status(conn, ACTOR, "SET1", "in_transit", on="2026-10-29")
    touring.set_shipment_status(conn, ACTOR, "SET1", "in_transit", on="2026-10-30")
    with pytest.raises(StateError):  # in transit cannot cancel
        touring.set_shipment_status(conn, ACTOR, "SET1", "cancelled")
    with pytest.raises(StateError):  # items fixed once moving
        touring.add_freight_item(conn, ACTOR, shipment_code="SET1", description="Extra")
    with pytest.raises(ValidationError):  # cannot deliver before shipping
        touring.set_shipment_status(conn, ACTOR, "SET1", "delivered", on="2026-10-29")
    touring.set_leg_status(conn, ACTOR, "ALEX", "confirmed")
    with pytest.raises(StateError):  # leg cannot complete with freight out
        touring.set_leg_status(conn, ACTOR, "ALEX", "completed")
    with pytest.raises(StateError):  # nor cancel under a moving truck
        touring.set_leg_status(conn, ACTOR, "ALEX", "cancelled")
    delivered = touring.set_shipment_status(conn, ACTOR, "SET1", "delivered", on="2026-11-02")
    assert delivered["late"] is True  # due 2022-11-01
    done = touring.set_leg_status(conn, ACTOR, "ALEX", "completed")
    assert done["status"] == "completed"
    assert len(touring.list_shipments(conn, status="delivered")) == 1
    with pytest.raises(NotFoundError):
        touring.get_shipment(conn, "NOPE")


def test_roster_capacity_conflicts_and_allowances(conn: sqlite3.Connection) -> None:
    make_tour(conn)
    add_leg(conn)  # capacity 2, 7 days
    add_person(conn, "alice")
    add_person(conn, "bob", "technician")
    add_person(conn, "cara", "musician")
    alice = touring.add_roster_member(
        conn, ACTOR, leg_code="ALEX", person_code="ALICE", daily_allowance_cents=5_000
    )
    assert alice["allowance_total_cents"] == 35_000
    touring.set_roster_status(conn, ACTOR, int(alice["id"]), "confirmed")
    bob = touring.add_roster_member(
        conn,
        ACTOR,
        leg_code="ALEX",
        person_code="BOB",
        role="crew",
        daily_allowance_cents=4_000,
        accommodation="Hotel Cecil",
    )
    with pytest.raises(ConflictError):  # company full at 2
        touring.add_roster_member(conn, ACTOR, leg_code="ALEX", person_code="CARA")
    touring.set_roster_status(conn, ACTOR, int(bob["id"]), "declined")
    cara = touring.add_roster_member(
        conn, ACTOR, leg_code="ALEX", person_code="CARA", role="musician"
    )
    assert cara["status"] == "invited"
    with pytest.raises(ConflictError):  # already on the leg
        touring.add_roster_member(conn, ACTOR, leg_code="ALEX", person_code="ALICE")
    # A second production's overlapping leg cannot take Alice.
    productions.add_production(conn, ACTOR, code="othello", title="Othello")
    touring.add_leg(
        conn,
        ACTOR,
        code="oth1",
        production_code="OTHELLO",
        venue_code="LYRIC",
        starts_on="2026-11-05",
        ends_on="2026-11-07",
    )
    with pytest.raises(ConflictError):
        touring.add_roster_member(conn, ACTOR, leg_code="OTH1", person_code="ALICE")
    # Unavailability blocks Bob on a later leg.
    touring.add_leg(
        conn,
        ACTOR,
        code="luxor",
        production_code="HAMLET",
        venue_code="LYRIC",
        starts_on="2026-11-16",
        ends_on="2026-11-18",
    )
    people.add_unavailability(
        conn, ACTOR, person_code="BOB", starts_on="2026-11-17", ends_on="2026-11-17"
    )
    with pytest.raises(ConflictError):
        touring.add_roster_member(conn, ACTOR, leg_code="LUXOR", person_code="BOB")
    # Re-inviting Bob to ALEX re-checks and passes (no clash there),
    # but the leg is full again with Alice + Cara.
    with pytest.raises(ConflictError):
        touring.set_roster_status(conn, ACTOR, int(bob["id"]), "invited")
    leg = touring.get_leg(conn, "ALEX")
    assert leg["confirmed_count"] == 1
    assert leg["allowance_cents"] == 35_000  # confirmed only
    assert [r["person_code"] for r in touring.list_roster(conn, "ALEX")] == [
        "ALICE",
        "BOB",
        "CARA",
    ]


def test_tour_summary_roll_up(conn: sqlite3.Connection) -> None:
    make_tour(conn)
    add_leg(conn)
    add_leg(
        conn,
        "luxor",
        venue_code="LYRIC",
        starts_on="2026-11-10",
        ends_on="2026-11-12",
        company_capacity=0,
        venue_fee_cents=90_000,
        guarantee_cents=200_000,
    )
    add_person(conn, "alice")
    member = touring.add_roster_member(
        conn, ACTOR, leg_code="ALEX", person_code="ALICE", daily_allowance_cents=5_000
    )
    touring.set_roster_status(conn, ACTOR, int(member["id"]), "confirmed")
    touring.add_shipment(
        conn,
        ACTOR,
        code="set1",
        production_code="HAMLET",
        from_venue_code="GRAND",
        to_venue_code="ROYAL",
        ship_on="2026-10-30",
        to_leg_code="ALEX",
        carrier="Nile Freight",
        cost_cents=75_000,
    )
    touring.add_freight_item(
        conn, ACTOR, shipment_code="SET1", description="Flat", weight_grams=50_000
    )
    cancelled = touring.add_shipment(
        conn,
        ACTOR,
        code="junk",
        production_code="HAMLET",
        from_venue_code="ROYAL",
        to_venue_code="LYRIC",
        ship_on="2026-11-09",
        cost_cents=999_999,
    )
    touring.set_shipment_status(conn, ACTOR, str(cancelled["code"]), "cancelled")
    summary = touring.tour_summary(conn, "HAMLET")
    assert summary["leg_count"] == 2
    assert summary["cities"] == ["Alexandria", "Luxor"]
    assert summary["tour_days"] == 10
    assert summary["venue_fees_cents"] == 290_000
    assert summary["allowances_cents"] == 35_000
    assert summary["freight_cents"] == 75_000  # cancelled excluded
    assert summary["freight_weight_grams"] == 50_000
    assert summary["total_cost_cents"] == 400_000
    assert summary["guarantees_cents"] == 700_000
    assert summary["net_cents"] == 300_000
    leg = touring.get_leg(conn, "ALEX")
    assert leg["freight_cents"] == 75_000
    assert leg["total_cost_cents"] == 200_000 + 75_000 + 35_000
    assert leg["net_cents"] == 500_000 - leg["total_cost_cents"]


def test_tour_cli_round_trip(run: Callable[..., int], capsys: pytest.CaptureFixture) -> None:
    assert run("venue", "add", "GRAND", "Grand Theatre") == 0
    assert run("venue", "add", "ROYAL", "Royal", "--city", "Alexandria") == 0
    assert run("production", "add", "HAMLET", "Hamlet") == 0
    assert run("person", "add", "ALICE", "Alice", "alice@example.com") == 0
    assert (
        run(
            "tour",
            "leg-add",
            "ALEX",
            "HAMLET",
            "ROYAL",
            "2026-11-02",
            "2026-11-08",
            "--capacity",
            "10",
            "--venue-fee",
            "2000",
            "--guarantee",
            "5000",
        )
        == 0
    )
    assert run("tour", "roster-add", "ALEX", "ALICE", "--daily-allowance", "50") == 0
    assert run("tour", "roster-status", "1", "confirmed") == 0
    assert run("tour", "roster-list", "ALEX") == 0
    assert (
        run(
            "tour",
            "freight-add",
            "SET1",
            "HAMLET",
            "GRAND",
            "ROYAL",
            "2026-10-30",
            "--to-leg",
            "ALEX",
            "--carrier",
            "Nile Freight",
            "--cost",
            "750",
        )
        == 0
    )
    assert run("tour", "freight-item-add", "SET1", "Castle flat", "--weight-grams", "25000") == 0
    assert run("tour", "freight-status", "SET1", "booked") == 0
    assert run("tour", "freight-status", "SET1", "in_transit", "--on", "2026-10-30") == 0
    assert run("tour", "freight-status", "SET1", "delivered", "--on", "2026-11-01") == 0
    assert run("tour", "freight-list", "--production", "HAMLET") == 0
    assert run("tour", "freight-show", "SET1") == 0
    assert run("tour", "leg-list", "--production", "HAMLET") == 0
    assert run("tour", "leg-show", "ALEX") == 0
    assert run("tour", "leg-status", "ALEX", "confirmed") == 0
    assert run("tour", "summary", "HAMLET") == 0
    out = capsys.readouterr().out
    assert "Alexandria" in out
    assert run("tour", "leg-add", "X1", "HAMLET", "ROYAL", "2026-11-03", "2026-11-04") == 1
    assert run("tour", "leg-show", "NOPE") == 1
