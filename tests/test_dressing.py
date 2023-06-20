"""Dressing rooms: allocation clashes, occupants, turnovers, keys."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable

import pytest

from cuelight import dressing, people, productions
from cuelight.db import SCHEMA_VERSION, current_version
from cuelight.errors import ConflictError, NotFoundError, StateError, ValidationError
from tests.conftest import ACTOR
from tests.test_show import make_house

START = "2026-09-28"
END = "2026-10-31"


def cast(conn: sqlite3.Connection, person: str, role: str, kind: str = "principal") -> None:
    contract = people.add_contract(
        conn,
        ACTOR,
        person_code=person,
        production_code="HAMLET",
        engagement="cast",
        starts_on="2026-09-01",
        ends_on="2026-11-30",
        weekly_fee_cents=60_000,
    )
    people.set_contract_status(conn, ACTOR, int(contract["id"]), "offered")
    people.set_contract_status(conn, ACTOR, int(contract["id"]), "signed")
    offer = people.offer_casting(
        conn, ACTOR, production_code="HAMLET", role_code=role, person_code=person, kind=kind
    )
    people.set_casting_status(conn, ACTOR, int(offer["id"]), "confirmed")


@pytest.fixture
def house(conn: sqlite3.Connection) -> sqlite3.Connection:
    make_house(conn)
    productions.add_production(conn, ACTOR, code="cabaret", title="Cabaret")
    productions.set_production_status(conn, ACTOR, "CABARET", "approved")
    productions.add_role(conn, ACTOR, "HAMLET", code="hamlet", name="Hamlet")
    productions.add_role(conn, ACTOR, "HAMLET", code="ophelia", name="Ophelia")
    productions.add_role(
        conn, ACTOR, "HAMLET", code="courtiers", name="Courtiers", is_ensemble=True
    )
    for code, name in (
        ("ada", "Ada Actor"),
        ("ben", "Ben Actor"),
        ("cy", "Cy Actor"),
        ("dee", "Dee Dresser"),
        ("eve", "Eve Visitor"),
    ):
        people.add_person(
            conn, ACTOR, code=code, name=name, email=f"{code}@example.com", disciplines=("actor",)
        )
    cast(conn, "ADA", "HAMLET")
    cast(conn, "BEN", "OPHELIA")
    cast(conn, "CY", "COURTIERS", kind="swing")
    contract = people.add_contract(
        conn,
        ACTOR,
        person_code="DEE",
        production_code="HAMLET",
        engagement="crew",
        starts_on="2026-09-01",
        ends_on="2026-11-30",
        weekly_fee_cents=50_000,
    )
    people.set_contract_status(conn, ACTOR, int(contract["id"]), "offered")
    people.set_contract_status(conn, ACTOR, int(contract["id"]), "signed")
    dressing.add_room(
        conn, ACTOR, venue_code="GRAND", code="star1", name="Star Room", kind="star", stations=1
    )
    dressing.add_room(
        conn,
        ACTOR,
        venue_code="GRAND",
        code="ens1",
        name="Ensemble One",
        kind="ensemble",
        stations=2,
    )
    dressing.add_room(
        conn,
        ACTOR,
        venue_code="GRAND",
        code="qc1",
        name="Quick Change SR",
        kind="quick_change",
        stations=4,
    )
    return conn


def allocate(
    house: sqlite3.Connection, room: str = "ENS1", production: str = "HAMLET", **kw: object
) -> dict:
    return dressing.allocate_room(
        house,
        ACTOR,
        venue_code="GRAND",
        room_code=room,
        production_code=production,
        starts_on=START,
        ends_on=END,
        **kw,  # type: ignore[arg-type]
    )


def test_room_rules(house: sqlite3.Connection) -> None:
    with pytest.raises(ValidationError):  # a star room is not an ensemble room
        dressing.add_room(
            house, ACTOR, venue_code="GRAND", code="star2", name="Big Star", kind="star", stations=9
        )
    with pytest.raises(ConflictError):
        dressing.add_room(
            house, ACTOR, venue_code="GRAND", code="ENS1", name="Copy", kind="ensemble", stations=4
        )
    with pytest.raises(NotFoundError):
        dressing.get_room(house, "GRAND", "nope")
    assert next(r["code"] for r in dressing.list_rooms(house)) == "STAR1"
    allocation = allocate(house)
    with pytest.raises(StateError):  # cannot retire from under a company
        dressing.set_room_status(house, ACTOR, "GRAND", "ENS1", status="retired")
    dressing.cancel_allocation(house, ACTOR, int(allocation["id"]))
    retired = dressing.set_room_status(house, ACTOR, "GRAND", "ENS1", status="retired")
    assert retired["status"] == "retired"
    with pytest.raises(StateError):  # retired rooms take no allocations
        allocate(house)


def test_allocation_clashes(house: sqlite3.Connection) -> None:
    allocate(house, room="STAR1", exclusive=True)
    with pytest.raises(ConflictError):  # exclusive blocks any overlap
        allocate(house, room="STAR1", production="CABARET")
    shared = allocate(house, room="ENS1")
    with pytest.raises(ConflictError):  # same production twice in one room
        allocate(house, room="ENS1")
    other = allocate(house, room="ENS1", production="CABARET")  # shared is fine
    assert other["status"] == "planned"
    with pytest.raises(ConflictError):  # exclusive cannot barge into shared
        allocate(house, room="ENS1", production="CABARET", exclusive=True)
    # Non-overlapping dates never clash, even exclusive.
    november = dressing.allocate_room(
        house,
        ACTOR,
        venue_code="GRAND",
        room_code="STAR1",
        production_code="CABARET",
        starts_on="2026-11-01",
        ends_on="2026-11-30",
        exclusive=True,
    )
    assert november["exclusive"] is True
    assert shared["occupants"] == 0


def test_occupant_rules(house: sqlite3.Connection) -> None:
    star = allocate(house, room="STAR1", exclusive=True)
    ada = dressing.add_occupant(
        house, ACTOR, int(star["id"]), person_code="ADA", billing="principal", station_label="1"
    )
    assert ada["room_code"] == "STAR1"
    ensemble = allocate(house, room="ENS1")
    with pytest.raises(ConflictError):  # Ada cannot dress in two rooms at once
        dressing.add_occupant(house, ACTOR, int(ensemble["id"]), person_code="ADA")
    with pytest.raises(StateError):  # Eve is not in the company
        dressing.add_occupant(house, ACTOR, int(ensemble["id"]), person_code="EVE")
    guest = dressing.add_occupant(
        house, ACTOR, int(ensemble["id"]), person_code="EVE", billing="guest"
    )
    assert guest["billing"] == "guest"
    with pytest.raises(ValidationError):  # ensemble billing in a star room
        dressing.add_occupant(house, ACTOR, int(star["id"]), person_code="BEN", billing="ensemble")
    dressing.add_occupant(house, ACTOR, int(ensemble["id"]), person_code="CY", station_label="A")
    with pytest.raises(ConflictError):  # room full: 2 stations, Eve + Cy
        dressing.add_occupant(house, ACTOR, int(ensemble["id"]), person_code="BEN")
    dressing.remove_occupant(house, ACTOR, int(guest["id"]))
    with pytest.raises(ConflictError):  # station label taken
        dressing.add_occupant(
            house, ACTOR, int(ensemble["id"]), person_code="BEN", station_label="A"
        )
    ben = dressing.add_occupant(house, ACTOR, int(ensemble["id"]), person_code="BEN")
    assert ben["billing"] == "ensemble"


def test_shared_room_capacity_across_productions(house: sqlite3.Connection) -> None:
    hamlet = allocate(house, room="ENS1")
    cabaret = allocate(house, room="ENS1", production="CABARET")
    dressing.add_occupant(house, ACTOR, int(hamlet["id"]), person_code="CY")
    dressing.add_occupant(house, ACTOR, int(hamlet["id"]), person_code="BEN")
    # The room has two stations and both are taken, whichever
    # production asks next.
    with pytest.raises(ConflictError):
        dressing.add_occupant(house, ACTOR, int(cabaret["id"]), person_code="EVE", billing="guest")


def test_turnover_blocks_confirmation(house: sqlite3.Connection) -> None:
    turnover = dressing.schedule_turnover(
        house, ACTOR, venue_code="GRAND", room_code="ENS1", kind="clean", scheduled_on="2026-09-27"
    )
    allocation = allocate(house)
    with pytest.raises(StateError):
        dressing.confirm_allocation(house, ACTOR, int(allocation["id"]))
    with pytest.raises(ValidationError):  # waiving needs a reason
        dressing.complete_turnover(
            house, ACTOR, int(turnover["id"]), outcome="waived", completed_on="2026-09-27"
        )
    dressing.complete_turnover(
        house, ACTOR, int(turnover["id"]), outcome="done", completed_on="2026-09-27"
    )
    confirmed = dressing.confirm_allocation(house, ACTOR, int(allocation["id"]))
    assert confirmed["status"] == "confirmed"
    released = dressing.release_allocation(
        house, ACTOR, int(allocation["id"]), schedule_turnover="clean"
    )
    assert released["status"] == "released"
    queue = dressing.turnover_queue(house, venue_code="GRAND")
    assert len(queue) == 1
    assert queue[0]["scheduled_on"] == "2026-11-01"  # day after the run ends
    assert queue[0]["production_code"] == "HAMLET"


def test_keys(house: sqlite3.Connection) -> None:
    allocation = allocate(house, room="STAR1", exclusive=True)
    dressing.add_occupant(
        house, ACTOR, int(allocation["id"]), person_code="ADA", billing="principal"
    )
    with pytest.raises(StateError):  # keys go to occupants only
        dressing.issue_key(
            house,
            ACTOR,
            venue_code="GRAND",
            room_code="STAR1",
            person_code="BEN",
            issued_on=START,
            due_on=END,
        )
    key = dressing.issue_key(
        house,
        ACTOR,
        venue_code="GRAND",
        room_code="STAR1",
        person_code="ADA",
        issued_on=START,
        due_on=END,
        deposit_cents=2_500,
    )
    with pytest.raises(ConflictError):
        dressing.issue_key(
            house,
            ACTOR,
            venue_code="GRAND",
            room_code="STAR1",
            person_code="ADA",
            issued_on=START,
            due_on=END,
        )
    overdue = dressing.overdue_keys(house, as_of="2026-11-05")
    assert [(k["person_code"], k["days_overdue"]) for k in overdue] == [("ADA", 5)]
    lost = dressing.lose_key(house, ACTOR, int(key["id"]), lost_on="2026-11-05")
    assert lost["forfeited_cents"] == 2_500
    assert dressing.overdue_keys(house, as_of="2026-11-06") == []
    # A fresh key can be issued and returned with the deposit intact.
    key2 = dressing.issue_key(
        house,
        ACTOR,
        venue_code="GRAND",
        room_code="STAR1",
        person_code="ADA",
        issued_on=START,
        due_on=END,
        deposit_cents=2_500,
    )
    returned = dressing.return_key(house, ACTOR, int(key2["id"]), returned_on=END)
    assert returned["forfeited_cents"] == 0


def test_board_plan_and_venue_report(house: sqlite3.Connection) -> None:
    star = allocate(house, room="STAR1", exclusive=True)
    dressing.add_occupant(house, ACTOR, int(star["id"]), person_code="ADA", billing="principal")
    ensemble = allocate(house, room="ENS1")
    dressing.add_occupant(house, ACTOR, int(ensemble["id"]), person_code="CY")
    dressing.issue_key(
        house,
        ACTOR,
        venue_code="GRAND",
        room_code="STAR1",
        person_code="ADA",
        issued_on=START,
        due_on=END,
        deposit_cents=2_500,
    )
    board = dressing.board(house, on="2026-10-15", venue_code="GRAND")
    by_room = {row["room_code"]: row for row in board}
    assert by_room["STAR1"]["occupant_count"] == 1
    assert by_room["ENS1"]["stations_free"] == 1
    assert by_room["QC1"]["productions"] == []
    plan = dressing.production_plan(house, "HAMLET")
    assert plan["rooms"] == 2
    assert plan["occupants"] == 2
    assert plan["keys_out"] == 1
    assert plan["deposits_held_cents"] == 2_500
    # Ben (cast) and Dee (contracted crew) have nowhere to dress yet.
    assert {p["code"] for p in plan["unassigned"] if p} == {"BEN", "DEE"}
    report = dressing.venue_report(house, "GRAND", since="2026-10-01", until="2026-10-31")
    star_row = next(r for r in report["rooms"] if r["room_code"] == "STAR1")
    assert star_row["allocated_days"] == 31
    assert star_row["utilisation_pct"] == 100.0


def test_cli_round_trip(run: Callable[..., int], capsys: pytest.CaptureFixture[str]) -> None:
    assert run("venue", "add", "GRAND", "Grand Theatre") == 0
    assert run("production", "add", "HAMLET", "Hamlet") == 0
    assert run("production", "status", "HAMLET", "approved") == 0
    assert run("person", "add", "ada", "Ada Actor", "ada@example.com") == 0
    assert run("dressing", "room-add", "GRAND", "star1", "Star Room", "star", "1", "--shower") == 0
    assert run("dressing", "allocate", "GRAND", "STAR1", "HAMLET", START, END, "--exclusive") == 0
    assert run("dressing", "allocation-confirm", "1") == 0
    # Ada is not cast/contracted, so she is billed as a guest here.
    assert run("dressing", "occupant-add", "1", "ADA", "--billing", "guest") == 0
    assert (
        run(
            "dressing",
            "key-issue",
            "GRAND",
            "STAR1",
            "ADA",
            START,
            END,
            "--deposit",
            "25.00",
        )
        == 0
    )
    assert run("dressing", "board", "2026-10-15", "--venue", "GRAND") == 0
    assert "ADA (guest)" in capsys.readouterr().out
    assert run("dressing", "plan", "HAMLET") == 0
    assert run("dressing", "keys-overdue", "2026-11-05") == 0
    assert run("dressing", "key-return", "1", "2026-11-05") == 0
    assert run("dressing", "allocation-release", "1", "--turnover", "clean") == 0
    assert run("dressing", "turnover-queue", "--venue", "GRAND") == 0
    assert run("dressing", "turnover-done", "1", "2026-11-01") == 0
    assert run("dressing", "venue-report", "GRAND", "2026-10-01", "2026-10-31") == 0
    assert run("dressing", "room-list", "--venue", "GRAND") == 0


def test_schema_version(house: sqlite3.Connection) -> None:
    assert current_version(house) == SCHEMA_VERSION >= 42
