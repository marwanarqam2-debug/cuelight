"""Props/costume stock: assignments, fittings, care, checkouts, charges."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable

import pytest

from cuelight import boxoffice, people, productions, stock, venues
from cuelight.errors import ConflictError, StateError, ValidationError
from tests.conftest import ACTOR


def make_house(conn: sqlite3.Connection) -> int:
    venues.add_venue(conn, ACTOR, code="grand", name="Grand Theatre")
    venues.add_stage(conn, ACTOR, venue_code="GRAND", code="main", name="Main House")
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
    productions.add_production(conn, ACTOR, code="cabaret", title="Cabaret")
    for code in ("HAMLET", "CABARET"):
        productions.set_production_status(conn, ACTOR, code, "approved")
    productions.add_role(conn, ACTOR, "HAMLET", code="hamlet", name="Hamlet")
    people.add_person(
        conn, ACTOR, code="ada", name="Ada", email="ada@example.com", disciplines=("actor",)
    )
    people.add_person(
        conn, ACTOR, code="ben", name="Ben", email="ben@example.com", disciplines=("actor",)
    )
    boxoffice.add_ticket_class(
        conn, ACTOR, production_code="HAMLET", code="standard", name="Standard", price_cents=5_000
    )
    performance = boxoffice.add_performance(
        conn,
        ACTOR,
        production_code="HAMLET",
        venue_code="GRAND",
        stage_code="MAIN",
        starts_at="2026-10-01T19:30",
    )
    boxoffice.set_performance_status(conn, ACTOR, int(performance["id"]), "on_sale")
    stock.add_item(
        conn,
        ACTOR,
        code="doublet",
        kind="costume",
        name="Black doublet",
        size_label="M",
        chest_cm=100,
        waist_cm=84,
        hip_cm=98,
        replacement_value_cents=40_000,
        location="Wardrobe 2",
        laundry_after_wears=2,
    )
    stock.add_item(
        conn,
        ACTOR,
        code="skull",
        kind="prop",
        name="Yorick skull",
        category="hand props",
        replacement_value_cents=12_000,
        location="Props store",
    )
    return int(performance["id"])


def test_item_validation(conn: sqlite3.Connection) -> None:
    make_house(conn)
    with pytest.raises(ConflictError):
        stock.add_item(conn, ACTOR, code="SKULL", kind="prop", name="Copy")
    with pytest.raises(ValidationError):  # prop with measurements
        stock.add_item(conn, ACTOR, code="x", kind="prop", name="X", chest_cm=90)
    with pytest.raises(ValidationError):  # unsized costume
        stock.add_item(conn, ACTOR, code="y", kind="costume", name="Y")
    with pytest.raises(StateError):  # working states are not settable
        stock.set_item_status(conn, ACTOR, "SKULL", "assigned")
    retired = stock.set_item_status(conn, ACTOR, "SKULL", "retired")
    assert retired["status"] == "retired"
    stock.set_item_status(conn, ACTOR, "SKULL", "available")
    items = stock.list_items(conn, kind="costume")
    assert [i["code"] for i in items] == ["DOUBLET"]
    report = stock.stock_report(conn)
    assert report["items"] == 2
    assert report["replacement_value_cents"] == 52_000


def test_assignment_and_return_flows(conn: sqlite3.Connection) -> None:
    make_house(conn)
    assignment = stock.assign_item(
        conn,
        ACTOR,
        "DOUBLET",
        production_code="HAMLET",
        role_code="HAMLET",
        person_code="ADA",
        assigned_on="2026-09-15",
        due_back_on="2026-10-15",
    )
    assert assignment["item_code"] == "DOUBLET"
    assert stock.get_item(conn, "DOUBLET")["status"] == "assigned"
    with pytest.raises(StateError):  # already assigned
        stock.assign_item(
            conn, ACTOR, "DOUBLET", production_code="CABARET", assigned_on="2026-09-16"
        )
    overdue = stock.overdue_report(conn, as_of="2026-10-20T10:00")
    assert len(overdue["overdue_assignments"]) == 1
    # unworn return goes straight back to available
    returned = stock.return_item(conn, ACTOR, "DOUBLET", returned_on="2026-10-20")
    assert returned["item_status"] == "available"
    with pytest.raises(StateError):  # nothing to return now
        stock.return_item(conn, ACTOR, "DOUBLET", returned_on="2026-10-21")
    # damaged prop return opens a repair ticket
    stock.assign_item(conn, ACTOR, "SKULL", production_code="HAMLET", assigned_on="2026-09-15")
    returned = stock.return_item(
        conn, ACTOR, "SKULL", returned_on="2026-10-20", condition="damaged"
    )
    assert returned["item_status"] == "maintenance"
    care = stock.list_care(conn, item_code="SKULL", status="open")
    assert care[0]["kind"] == "repair"
    stock.finish_care(
        conn,
        ACTOR,
        int(care[0]["id"]),
        finished_on="2026-10-25",
        cost_cents=3_000,
        condition_after="good",
    )
    item = stock.get_item(conn, "SKULL")
    assert item["status"] == "available"
    assert item["condition"] == "good"


def test_fittings_and_fit_rules(conn: sqlite3.Connection) -> None:
    make_house(conn)
    assessment = stock.assess_fit(
        {"chest_cm": 100, "waist_cm": 84, "hip_cm": 98},
        chest_cm=108,
        waist_cm=86,
        hip_cm=99,
    )
    assert assessment["suggested"] == "too_small"
    assert stock.assess_fit({"chest_cm": 100}, chest_cm=85)["suggested"] == "too_large"
    assert stock.assess_fit({"chest_cm": 100}, chest_cm=102)["suggested"] == "perfect"
    assert stock.assess_fit({"chest_cm": 100})["suggested"] is None
    with pytest.raises(ValidationError):  # props do not get fittings
        stock.schedule_fitting(
            conn, ACTOR, "SKULL", person_code="ADA", scheduled_at="2026-09-10T10:00"
        )
    fitting = stock.schedule_fitting(
        conn,
        ACTOR,
        "DOUBLET",
        person_code="ADA",
        scheduled_at="2026-09-10T10:00",
        production_code="HAMLET",
    )
    assert stock.get_item(conn, "DOUBLET")["status"] == "fitting"
    with pytest.raises(ConflictError):  # same costume, overlapping hour
        stock.schedule_fitting(
            conn, ACTOR, "DOUBLET", person_code="BEN", scheduled_at="2026-09-10T10:30"
        )
    completed = stock.complete_fitting(
        conn, ACTOR, int(fitting["id"]), chest_cm=108, waist_cm=86, hip_cm=99
    )
    assert completed["fit_result"] == "too_small"
    assert stock.get_item(conn, "DOUBLET")["status"] == "available"
    # a too-small costume cannot be assigned to that person
    with pytest.raises(StateError):
        stock.assign_item(
            conn,
            ACTOR,
            "DOUBLET",
            production_code="HAMLET",
            person_code="ADA",
            assigned_on="2026-09-15",
        )
    # alteration path: Ben fits after tailoring
    fitting = stock.schedule_fitting(
        conn, ACTOR, "DOUBLET", person_code="BEN", scheduled_at="2026-09-11T10:00"
    )
    completed = stock.complete_fitting(
        conn,
        ACTOR,
        int(fitting["id"]),
        chest_cm=98,
        waist_cm=82,
        hip_cm=96,
        fit_result="alteration_needed",
        alteration_notes="take in waist",
        alteration_cost_cents=4_500,
    )
    assert completed["fit_result"] == "alteration_needed"
    assert stock.get_item(conn, "DOUBLET")["status"] == "maintenance"
    care = stock.list_care(conn, item_code="DOUBLET", status="open")
    assert care[0]["kind"] == "alteration"
    assert care[0]["cost_cents"] == 4_500
    stock.finish_care(conn, ACTOR, int(care[0]["id"]), finished_on="2026-09-13")
    assert stock.get_item(conn, "DOUBLET")["status"] == "available"
    # no-show frees the costume
    fitting = stock.schedule_fitting(
        conn, ACTOR, "DOUBLET", person_code="BEN", scheduled_at="2026-09-14T10:00"
    )
    stock.set_fitting_status(conn, ACTOR, int(fitting["id"]), "no_show")
    assert stock.get_item(conn, "DOUBLET")["status"] == "available"


def test_care_cycle_and_laundry(conn: sqlite3.Connection) -> None:
    make_house(conn)
    with pytest.raises(ValidationError):  # props are cleaned, not laundered
        stock.start_care(conn, ACTOR, "SKULL", kind="laundry", started_on="2026-09-10")
    care = stock.start_care(
        conn, ACTOR, "DOUBLET", kind="laundry", started_on="2026-09-10", cost_cents=1_200
    )
    assert stock.get_item(conn, "DOUBLET")["status"] == "laundry"
    with pytest.raises(StateError):  # already in care
        stock.start_care(conn, ACTOR, "DOUBLET", kind="repair", started_on="2026-09-11")
    with pytest.raises(StateError):  # cannot assign from laundry
        stock.assign_item(
            conn, ACTOR, "DOUBLET", production_code="HAMLET", assigned_on="2026-09-11"
        )
    stock.finish_care(conn, ACTOR, int(care["id"]), finished_on="2026-09-12")
    item = stock.get_item(conn, "DOUBLET")
    assert item["status"] == "available"
    assert item["last_laundered_on"] == "2026-09-12"
    assert item["wears_since_laundry"] == 0


def test_checkout_wears_damage_and_loss(conn: sqlite3.Connection) -> None:
    performance_id = make_house(conn)
    with pytest.raises(StateError):  # not assigned yet
        stock.checkout_item(
            conn, ACTOR, "DOUBLET", performance_id=performance_id, checked_out_at="2026-10-01T18:00"
        )
    stock.assign_item(
        conn,
        ACTOR,
        "DOUBLET",
        production_code="HAMLET",
        person_code="BEN",
        assigned_on="2026-09-15",
    )
    stock.assign_item(conn, ACTOR, "SKULL", production_code="CABARET", assigned_on="2026-09-15")
    with pytest.raises(ConflictError):  # assigned to another production
        stock.checkout_item(
            conn, ACTOR, "SKULL", performance_id=performance_id, checked_out_at="2026-10-01T18:00"
        )
    # two performances wear the costume to its laundry threshold
    for day in ("2026-10-01", "2026-10-02"):
        if day == "2026-10-02":
            second = boxoffice.add_performance(
                conn,
                ACTOR,
                production_code="HAMLET",
                venue_code="GRAND",
                stage_code="MAIN",
                starts_at="2026-10-02T19:30",
            )
            boxoffice.set_performance_status(conn, ACTOR, int(second["id"]), "on_sale")
            performance_id = int(second["id"])
        checkout = stock.checkout_item(
            conn,
            ACTOR,
            "DOUBLET",
            performance_id=performance_id,
            person_code="BEN",
            checked_out_at=f"{day}T18:00",
        )
        assert checkout["due_back_at"] == f"{day}T21:30"  # curtain + runtime
        result = stock.checkin_item(
            conn, ACTOR, "DOUBLET", returned_at=f"{day}T22:00", condition="good"
        )
    assert result["item_status"] == "laundry"  # 2 wears = threshold
    care = stock.list_care(conn, item_code="DOUBLET", status="open")
    assert care[0]["kind"] == "laundry"
    stock.finish_care(conn, ACTOR, int(care[0]["id"]), finished_on="2026-10-03")
    assert stock.get_item(conn, "DOUBLET")["status"] == "assigned"  # still assigned
    # damage charges 25% of replacement and opens repair
    stock.checkout_item(
        conn,
        ACTOR,
        "DOUBLET",
        performance_id=performance_id,
        checked_out_at="2026-10-03T18:00",
        due_back_at="2026-10-03T23:00",
    )
    damaged = stock.checkin_item(
        conn, ACTOR, "DOUBLET", returned_at="2026-10-03T22:00", condition="damaged"
    )
    assert damaged["charge_cents"] == 10_000
    assert damaged["item_status"] == "maintenance"
    charges = stock.charges_report(conn, "HAMLET")
    assert charges["damage_total_cents"] == 10_000
    care = stock.list_care(conn, item_code="DOUBLET", status="open")
    stock.finish_care(
        conn, ACTOR, int(care[0]["id"]), finished_on="2026-10-05", condition_after="fair"
    )
    # loss charges full replacement and closes the assignment
    stock.checkout_item(
        conn,
        ACTOR,
        "DOUBLET",
        performance_id=performance_id,
        checked_out_at="2026-10-05T18:00",
        due_back_at="2026-10-05T23:00",
    )
    lost = stock.checkin_item(
        conn, ACTOR, "DOUBLET", returned_at="2026-10-05T22:00", condition="lost"
    )
    assert lost["charge_cents"] == 40_000
    item = stock.get_item(conn, "DOUBLET")
    assert item["status"] == "lost"
    assert item["assignment"] is None
    charges = stock.charges_report(conn, "HAMLET")
    assert charges["damage_total_cents"] == 50_000
    # found again
    stock.set_item_status(conn, ACTOR, "DOUBLET", "available")


def test_stock_cli(run: Callable[..., int], capsys: pytest.CaptureFixture[str]) -> None:
    assert run("venue", "add", "GRAND", "Grand") == 0
    assert run("stage", "add", "GRAND", "MAIN", "Main House") == 0
    assert run("section", "add", "GRAND", "MAIN", "STALLS", "Stalls") == 0
    assert run("seat", "add-row", "GRAND", "MAIN", "STALLS", "A", "10") == 0
    assert run("production", "add", "HAMLET", "Hamlet") == 0
    assert run("production", "status", "HAMLET", "approved") == 0
    assert run("person", "add", "ADA", "Ada", "ada@example.com") == 0
    assert run("ticketclass", "add", "HAMLET", "STANDARD", "Standard", "50") == 0
    assert run("performance", "add", "HAMLET", "GRAND", "MAIN", "2026-10-01T19:30") == 0
    assert run("performance", "status", "1", "on_sale") == 0
    assert (
        run(
            "stock",
            "add",
            "DOUBLET",
            "costume",
            "Black doublet",
            "--size",
            "M",
            "--chest",
            "100",
            "--waist",
            "84",
            "--replacement-value",
            "400",
        )
        == 0
    )
    assert run("stock", "add", "SKULL", "prop", "Yorick skull", "--replacement-value", "120") == 0
    assert run("stock", "list") == 0
    assert run("stock", "show", "DOUBLET") == 0
    assert run("stock", "fitting", "DOUBLET", "ADA", "2026-09-10T10:00") == 0
    assert run("stock", "fitting-complete", "1", "--chest", "102", "--waist", "85") == 0
    assert run("stock", "fittings") == 0
    assert (
        run(
            "stock",
            "assign",
            "DOUBLET",
            "HAMLET",
            "--person",
            "ADA",
            "--on",
            "2026-09-15",
            "--due",
            "2026-10-15",
        )
        == 0
    )
    assert run("stock", "assignments", "--production", "HAMLET") == 0
    assert (
        run("stock", "checkout", "DOUBLET", "1", "--person", "ADA", "--at", "2026-10-01T18:00") == 0
    )
    assert run("stock", "checkouts", "--status", "out") == 0
    assert (
        run("stock", "checkin", "DOUBLET", "--at", "2026-10-01T22:00", "--condition", "damaged")
        == 0
    )
    assert run("stock", "care-list", "--item", "DOUBLET") == 0
    assert run("stock", "charges", "HAMLET") == 0
    assert run("stock", "overdue", "--as-of", "2026-10-20T10:00") == 0
    assert run("stock", "report") == 0
    out = capsys.readouterr().out
    assert "DOUBLET" in out
    assert run("stock", "add", "X", "prop", "X", actor=None) == 2
