"""Performances, ticket classes, holds, sales, refunds, exchanges."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable

import pytest

from cuelight import boxoffice, productions, rehearsals, venues
from cuelight.errors import ConflictError, NotFoundError, StateError, ValidationError
from tests.conftest import ACTOR

NOW = "2026-09-01T10:00"


def make_house(conn: sqlite3.Connection, *, on_sale: bool = True) -> int:
    venues.add_venue(conn, ACTOR, code="grand", name="Grand Theatre")
    venues.add_stage(conn, ACTOR, venue_code="GRAND", code="main", name="Main House")
    venues.add_section(
        conn, ACTOR, venue_code="GRAND", stage_code="MAIN", code="stalls", name="Stalls"
    )
    venues.add_section(
        conn,
        ACTOR,
        venue_code="GRAND",
        stage_code="MAIN",
        code="circle",
        name="Circle",
        kind="circle",
        sort_order=1,
    )
    venues.add_seat_row(
        conn,
        ACTOR,
        venue_code="GRAND",
        stage_code="MAIN",
        section_code="STALLS",
        row_label="A",
        seats=20,
        accessible_numbers=(1,),
        companion_numbers=(2,),
        restricted_numbers=(20,),
    )
    venues.add_seat_row(
        conn,
        ACTOR,
        venue_code="GRAND",
        stage_code="MAIN",
        section_code="CIRCLE",
        row_label="B",
        seats=10,
    )
    productions.add_production(
        conn, ACTOR, code="hamlet", title="Hamlet", runtime_minutes=120, intervals=1
    )
    productions.set_production_status(conn, ACTOR, "HAMLET", "approved")
    boxoffice.add_ticket_class(
        conn, ACTOR, production_code="HAMLET", code="standard", name="Standard", price_cents=5_000
    )
    boxoffice.add_ticket_class(
        conn,
        ACTOR,
        production_code="HAMLET",
        code="concession",
        name="Concession",
        price_cents=2_500,
        max_per_order=4,
    )
    boxoffice.add_ticket_class(
        conn, ACTOR, production_code="HAMLET", code="comp", name="Comp", price_cents=0
    )
    boxoffice.add_ticket_class(
        conn,
        ACTOR,
        production_code="HAMLET",
        code="premium",
        name="Premium stalls",
        price_cents=8_000,
        venue_code="GRAND",
        stage_code="MAIN",
        section_code="STALLS",
    )
    performance = boxoffice.add_performance(
        conn,
        ACTOR,
        production_code="HAMLET",
        venue_code="GRAND",
        stage_code="MAIN",
        starts_at="2026-10-01T19:30",
    )
    if on_sale:
        boxoffice.set_performance_status(conn, ACTOR, int(performance["id"]), "on_sale")
    return int(performance["id"])


def sell(conn: sqlite3.Connection, performance_id: int, seats: str, **kwargs: object) -> dict:
    defaults: dict[str, object] = {
        "ticket_class_code": "STANDARD",
        "seat_refs": tuple(seats.split(",")),
        "buyer_name": "Nora Buyer",
        "now": NOW,
    }
    defaults.update(kwargs)
    return boxoffice.sell(conn, ACTOR, performance_id=performance_id, **defaults)  # type: ignore[arg-type]


def test_performance_scheduling_rules(conn: sqlite3.Connection) -> None:
    performance_id = make_house(conn, on_sale=False)
    performance = boxoffice.get_performance(conn, performance_id)
    assert performance["capacity"] == 30
    assert performance["ends_at"] == "2026-10-01T21:50"  # 120 + 20 interval
    assert performance["doors_at"] == "2026-10-01T18:45"
    with pytest.raises(ConflictError):  # same production, same curtain
        boxoffice.add_performance(
            conn,
            ACTOR,
            production_code="HAMLET",
            venue_code="GRAND",
            stage_code="MAIN",
            starts_at="2026-10-01T19:30",
        )
    with pytest.raises(ConflictError):  # overlapping window on the stage
        boxoffice.add_performance(
            conn,
            ACTOR,
            production_code="HAMLET",
            venue_code="GRAND",
            stage_code="MAIN",
            starts_at="2026-10-01T21:00",
        )
    # a rehearsal on the stage blocks a performance window too
    rehearsals.add_rehearsal(
        conn,
        ACTOR,
        production_code="HAMLET",
        starts_at="2026-10-02T18:00",
        ends_at="2026-10-02T21:00",
        venue_code="GRAND",
        stage_code="MAIN",
        kind="tech",
    )
    with pytest.raises(ConflictError):
        boxoffice.add_performance(
            conn,
            ACTOR,
            production_code="HAMLET",
            venue_code="GRAND",
            stage_code="MAIN",
            starts_at="2026-10-02T19:30",
        )
    with pytest.raises(StateError):  # preview before tech
        boxoffice.add_performance(
            conn,
            ACTOR,
            production_code="HAMLET",
            venue_code="GRAND",
            stage_code="MAIN",
            starts_at="2026-09-30T19:30",
            kind="preview",
        )
    with pytest.raises(StateError):  # cannot perform before curtain
        boxoffice.set_performance_status(conn, ACTOR, performance_id, "performed", now=NOW)
    # selling before on-sale is refused
    with pytest.raises(StateError):
        sell(conn, performance_id, "STALLS:A5")


def test_on_sale_requires_class_and_capacity(conn: sqlite3.Connection) -> None:
    venues.add_venue(conn, ACTOR, code="grand", name="Grand")
    venues.add_stage(conn, ACTOR, venue_code="GRAND", code="main", name="Main")
    productions.add_production(conn, ACTOR, code="hamlet", title="Hamlet")
    productions.set_production_status(conn, ACTOR, "HAMLET", "approved")
    performance = boxoffice.add_performance(
        conn,
        ACTOR,
        production_code="HAMLET",
        venue_code="GRAND",
        stage_code="MAIN",
        starts_at="2026-10-01T19:30",
    )
    with pytest.raises(StateError):  # no ticket classes
        boxoffice.set_performance_status(conn, ACTOR, int(performance["id"]), "on_sale")
    boxoffice.add_ticket_class(
        conn, ACTOR, production_code="HAMLET", code="standard", name="Standard", price_cents=100
    )
    with pytest.raises(StateError):  # no seats
        boxoffice.set_performance_status(conn, ACTOR, int(performance["id"]), "on_sale")


def test_sale_money_and_seat_rules(conn: sqlite3.Connection) -> None:
    performance_id = make_house(conn)
    order = sell(
        conn, performance_id, "STALLS:A5,STALLS:A6", fee_cents=300, buyer_email="Nora@Example.com"
    )
    assert order["subtotal_cents"] == 10_000
    assert order["total_cents"] == 10_300
    assert order["buyer_email"] == "nora@example.com"
    with pytest.raises(ConflictError):  # double-sell
        sell(conn, performance_id, "STALLS:A5")
    with pytest.raises(NotFoundError):
        sell(conn, performance_id, "STALLS:Z9")
    with pytest.raises(ValidationError):  # companion without accessible
        sell(conn, performance_id, "STALLS:A2")
    with pytest.raises(ValidationError):  # accessible unconfirmed
        sell(conn, performance_id, "STALLS:A1,STALLS:A2")
    pair = sell(conn, performance_id, "STALLS:A1,STALLS:A2", accessible_confirmed=True)
    assert len(pair["tickets"]) == 2
    with pytest.raises(ValidationError):  # restricted view unacknowledged
        sell(conn, performance_id, "STALLS:A20")
    sell(conn, performance_id, "STALLS:A20", restricted_ack=True)
    with pytest.raises(ValidationError):  # premium is stalls-only
        sell(conn, performance_id, "CIRCLE:B1", ticket_class_code="PREMIUM")
    with pytest.raises(ValidationError):  # concession cap
        sell(
            conn,
            performance_id,
            "CIRCLE:B1,CIRCLE:B2,CIRCLE:B3,CIRCLE:B4,CIRCLE:B5",
            ticket_class_code="CONCESSION",
        )
    with pytest.raises(ValidationError):  # duplicate seat in one order
        sell(conn, performance_id, "CIRCLE:B6,CIRCLE:B6")
    house = boxoffice.house_report(conn, performance_id, now=NOW)
    assert house["sold"] == 5
    assert house["available"] == 25
    assert house["gross_cents"] == 25_000
    assert house["by_section"]["STALLS"]["sold"] == 5


def test_group_discount_and_comp(conn: sqlite3.Connection) -> None:
    performance_id = make_house(conn)
    seats = ",".join(f"STALLS:A{n}" for n in range(3, 13))  # 10 seats
    with pytest.raises(ValidationError):  # group needs a name
        sell(conn, performance_id, seats, channel="group")
    order = sell(conn, performance_id, seats, channel="group", group_name="School Trip")
    assert order["discount_cents"] == 5_000  # 10% of $500
    assert order["total_cents"] == 45_000
    with pytest.raises(ValidationError):  # group too small
        sell(conn, performance_id, "CIRCLE:B1,CIRCLE:B2", channel="group", group_name="Tiny")
    with pytest.raises(ValidationError):  # comp needs a free class
        sell(conn, performance_id, "CIRCLE:B1", channel="comp")
    comp = sell(conn, performance_id, "CIRCLE:B1", channel="comp", ticket_class_code="COMP")
    assert comp["total_cents"] == 0
    assert boxoffice.group_discount_bp(9) == 0
    assert boxoffice.group_discount_bp(10) == 1000
    assert boxoffice.group_discount_bp(20) == 1500


def test_holds_expire_and_confirm(conn: sqlite3.Connection) -> None:
    performance_id = make_house(conn)
    hold = boxoffice.hold(
        conn,
        ACTOR,
        performance_id=performance_id,
        ticket_class_code="STANDARD",
        seat_refs=("STALLS:A5",),
        buyer_name="Holder",
        hold_minutes=60,
        now=NOW,
    )
    assert hold["status"] == "open"
    assert hold["tickets"][0]["hold_expires_at"] == "2026-09-01T11:00"
    with pytest.raises(ConflictError):  # held seat cannot sell
        sell(conn, performance_id, "STALLS:A5")
    house = boxoffice.house_report(conn, performance_id, now="2026-09-01T10:30")
    assert house["held"] == 1
    # after expiry the seat frees lazily on the next sale
    sell(conn, performance_id, "STALLS:A5", now="2026-09-01T11:01")
    assert boxoffice.get_order(conn, int(hold["id"]))["status"] == "cancelled"
    with pytest.raises(StateError):  # confirming a dead hold
        boxoffice.confirm_hold(conn, ACTOR, int(hold["id"]), now="2026-09-01T11:02")
    second = boxoffice.hold(
        conn,
        ACTOR,
        performance_id=performance_id,
        ticket_class_code="STANDARD",
        seat_refs=("STALLS:A6",),
        buyer_name="Holder",
        hold_minutes=30,
        now=NOW,
    )
    confirmed = boxoffice.confirm_hold(conn, ACTOR, int(second["id"]), now="2026-09-01T10:15")
    assert confirmed["status"] == "completed"
    assert confirmed["tickets"][0]["status"] == "sold"
    third = boxoffice.hold(
        conn,
        ACTOR,
        performance_id=performance_id,
        ticket_class_code="STANDARD",
        seat_refs=("STALLS:A7",),
        buyer_name="Holder",
        hold_minutes=30,
        now=NOW,
    )
    released = boxoffice.release_hold(conn, ACTOR, int(third["id"]))
    assert released["status"] == "cancelled"
    sweep = boxoffice.release_expired_holds(conn, ACTOR, now="2026-09-02T10:00")
    assert sweep["released"] == 0


def test_refund_policy(conn: sqlite3.Connection) -> None:
    performance_id = make_house(conn)
    order = sell(conn, performance_id, "STALLS:A5,STALLS:A6", fee_cents=300)
    ticket_id = int(order["tickets"][0]["id"])
    # 48h before curtain: 75% of one $50 ticket, fee retained
    partial = boxoffice.refund(
        conn, ACTOR, int(order["id"]), ticket_ids=(ticket_id,), now="2026-09-29T19:30"
    )
    assert partial["refund_cents"] == 3_750
    assert partial["status"] == "partially_refunded"
    # refunded seat returns to sale
    sell(conn, performance_id, "STALLS:A5", now="2026-09-29T20:00")
    # inside 24h: policy refuses without an override
    with pytest.raises(StateError):
        boxoffice.refund(conn, ACTOR, int(order["id"]), now="2026-10-01T10:00")
    override = boxoffice.refund(
        conn, ACTOR, int(order["id"]), override_bp=5000, now="2026-10-01T10:00"
    )
    assert override["refund_cents"] == 2_500
    assert override["status"] == "refunded"
    assert boxoffice.refund_policy_bp(100) == 10_000
    assert boxoffice.refund_policy_bp(48) == 7_500
    assert boxoffice.refund_policy_bp(2) == 0


def test_exchange_settles_difference(conn: sqlite3.Connection) -> None:
    performance_id = make_house(conn)
    second = boxoffice.add_performance(
        conn,
        ACTOR,
        production_code="HAMLET",
        venue_code="GRAND",
        stage_code="MAIN",
        starts_at="2026-10-02T19:30",
    )
    boxoffice.set_performance_status(conn, ACTOR, int(second["id"]), "on_sale")
    order = sell(conn, performance_id, "STALLS:A5,STALLS:A6")
    # someone else has A5 at the target: same-seat exchange clashes
    sell(conn, int(second["id"]), "STALLS:A5")
    with pytest.raises(ConflictError):
        boxoffice.exchange(
            conn, ACTOR, int(order["id"]), to_performance_id=int(second["id"]), now=NOW
        )
    # prices rise before the exchange: buyer owes the difference
    boxoffice.set_ticket_class_price(conn, ACTOR, "HAMLET", "STANDARD", 6_000)
    moved = boxoffice.exchange(
        conn,
        ACTOR,
        int(order["id"]),
        to_performance_id=int(second["id"]),
        seat_refs=("STALLS:A7", "STALLS:A8"),
        now=NOW,
    )
    assert moved["balance_cents"] == 2_000
    assert moved["exchanged_from_order_id"] == order["id"]
    assert boxoffice.get_order(conn, int(order["id"]))["status"] == "exchanged"
    # original seats are free again
    sell(conn, performance_id, "STALLS:A5")
    with pytest.raises(ValidationError):  # same performance
        boxoffice.exchange(
            conn, ACTOR, int(moved["id"]), to_performance_id=int(second["id"]), now=NOW
        )


def test_cancel_performance_refunds_everything(conn: sqlite3.Connection) -> None:
    performance_id = make_house(conn)
    sell(conn, performance_id, "STALLS:A5,STALLS:A6", fee_cents=300)
    boxoffice.hold(
        conn,
        ACTOR,
        performance_id=performance_id,
        ticket_class_code="STANDARD",
        seat_refs=("STALLS:A7",),
        buyer_name="Holder",
        now=NOW,
    )
    cancelled = boxoffice.set_performance_status(conn, ACTOR, performance_id, "cancelled", now=NOW)
    assert cancelled["refunded_cents"] == 10_300  # tickets + fee, house cancelled
    house = boxoffice.house_report(conn, performance_id, now=NOW)
    assert house["sold"] == 0
    assert house["refunded_cents"] == 10_000
    summary = boxoffice.sales_summary(conn, "HAMLET")
    assert summary["performances"] == 1
    assert summary["refunded_cents"] == 10_000


def test_postpone_and_reschedule(conn: sqlite3.Connection) -> None:
    performance_id = make_house(conn)
    sell(conn, performance_id, "STALLS:A5")
    boxoffice.set_performance_status(conn, ACTOR, performance_id, "postponed")
    moved = boxoffice.reschedule_performance(
        conn, ACTOR, performance_id, starts_at="2026-10-08T19:30"
    )
    assert moved["status"] == "on_sale"  # sold tickets put it back on sale
    assert moved["starts_at"] == "2026-10-08T19:30"
    house = boxoffice.house_report(conn, performance_id, now=NOW)
    assert house["sold"] == 1  # ticket travelled


def test_best_available(conn: sqlite3.Connection) -> None:
    performance_id = make_house(conn)
    sell(conn, performance_id, "STALLS:A10,STALLS:A11")
    best = boxoffice.best_available(conn, performance_id, 2, now=NOW)
    refs = [seat["ref"] for seat in best]
    assert len(refs) == 2
    assert "STALLS:A10" not in refs
    circle = boxoffice.best_available(conn, performance_id, 3, section_code="CIRCLE", now=NOW)
    assert all(seat["section_code"] == "CIRCLE" for seat in circle)
    with pytest.raises(NotFoundError):
        boxoffice.best_available(conn, performance_id, 25, section_code="CIRCLE", now=NOW)


def test_boxoffice_cli(run: Callable[..., int], capsys: pytest.CaptureFixture[str]) -> None:
    assert run("venue", "add", "GRAND", "Grand") == 0
    assert run("stage", "add", "GRAND", "MAIN", "Main House") == 0
    assert run("section", "add", "GRAND", "MAIN", "STALLS", "Stalls") == 0
    assert run("seat", "add-row", "GRAND", "MAIN", "STALLS", "A", "10") == 0
    assert run("production", "add", "HAMLET", "Hamlet") == 0
    assert run("production", "status", "HAMLET", "approved") == 0
    assert run("ticketclass", "add", "HAMLET", "STANDARD", "Standard", "50") == 0
    assert run("ticketclass", "list", "HAMLET") == 0
    assert run("performance", "add", "HAMLET", "GRAND", "MAIN", "2026-10-01T19:30") == 0
    assert run("performance", "status", "1", "on_sale") == 0
    assert run("boxoffice", "best", "1", "2", "--now", NOW) == 0
    assert (
        run(
            "order",
            "sell",
            "1",
            "STANDARD",
            "STALLS:A5,STALLS:A6",
            "--buyer",
            "Nora",
            "--fee",
            "3",
            "--now",
            NOW,
        )
        == 0
    )
    assert run("order", "show", "1") == 0
    assert run("order", "list", "--performance", "1") == 0
    assert run("performance", "house", "1", "--now", NOW) == 0
    assert (
        run(
            "order",
            "hold",
            "1",
            "STANDARD",
            "STALLS:A7",
            "--buyer",
            "Hal",
            "--minutes",
            "30",
            "--now",
            NOW,
        )
        == 0
    )
    assert run("order", "confirm", "2", "--now", "2026-09-01T10:10") == 0
    assert run("order", "refund", "1", "--now", "2026-09-20T10:00") == 0
    assert run("boxoffice", "summary", "HAMLET") == 0
    assert run("boxoffice", "expire-holds", "--now", NOW) == 0
    out = capsys.readouterr().out
    assert "Nora" in out
    assert run("order", "sell", "1", "STANDARD", "STALLS:A8", "--buyer", "X", actor=None) == 2
