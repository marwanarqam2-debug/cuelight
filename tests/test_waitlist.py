"""Waitlist: returns pool, allocation order, offers, cascade, reports."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from cuelight import boxoffice, productions, venues, waitlist
from cuelight.db import MIGRATIONS, SCHEMA_VERSION, connect, current_version
from cuelight.errors import ConflictError, NotFoundError, StateError, ValidationError
from tests.conftest import ACTOR

EARLY = "2026-09-30T10:00"


@pytest.fixture
def house(conn: sqlite3.Connection) -> tuple[sqlite3.Connection, int]:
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
        accessible_numbers=(1,),
        companion_numbers=(2,),
    )
    productions.add_production(conn, ACTOR, code="hamlet", title="Hamlet", runtime_minutes=120)
    productions.set_production_status(conn, ACTOR, "HAMLET", "approved")
    boxoffice.add_ticket_class(
        conn, ACTOR, production_code="HAMLET", code="standard", name="Standard", price_cents=5_000
    )
    boxoffice.add_ticket_class(
        conn, ACTOR, production_code="HAMLET", code="premium", name="Premium", price_cents=9_000
    )
    performance = boxoffice.add_performance(
        conn,
        ACTOR,
        production_code="HAMLET",
        venue_code="GRAND",
        stage_code="MAIN",
        starts_at="2026-10-01T19:30",
    )
    performance_id = int(performance["id"])
    boxoffice.set_performance_status(conn, ACTOR, performance_id, "on_sale")
    waitlist.set_policy(conn, ACTOR, "HAMLET", offer_window_minutes=60, return_fee_bp=1_000)
    return conn, performance_id


def sell(
    conn: sqlite3.Connection,
    performance_id: int,
    seats: tuple[str, ...],
    *,
    ticket_class: str = "STANDARD",
    buyer: str = "First Buyer",
    accessible: bool = False,
) -> dict[str, Any]:
    return boxoffice.sell(
        conn,
        ACTOR,
        performance_id=performance_id,
        ticket_class_code=ticket_class,
        seat_refs=seats,
        buyer_name=buyer,
        accessible_confirmed=accessible,
        now=EARLY,
    )


def queue(
    conn: sqlite3.Connection,
    performance_id: int,
    name: str,
    *,
    party: int = 2,
    tier: str = "public",
    joined: str = EARLY,
    **kwargs: Any,
) -> dict[str, Any]:
    return waitlist.join(
        conn,
        ACTOR,
        performance_id=performance_id,
        patron_name=name,
        party_size=party,
        tier=tier,
        joined_at=joined,
        **kwargs,
    )


def test_policy_defaults_and_validation(house: tuple[sqlite3.Connection, int]) -> None:
    conn, _ = house
    policy = waitlist.get_policy(conn, "HAMLET")
    assert policy["offer_window_minutes"] == 60
    assert policy["return_fee_bp"] == 1_000
    assert policy["is_default"] is False
    with pytest.raises(ValidationError) as exc:
        waitlist.set_policy(conn, ACTOR, "HAMLET", offer_window_minutes=1)
    assert exc.value.code == "out_of_range"
    with pytest.raises(ValidationError):
        waitlist.set_policy(conn, ACTOR, "HAMLET", return_fee_bp=9_000)
    with pytest.raises(NotFoundError):
        waitlist.get_policy(conn, "NOPE")


def test_return_credits_less_fee_and_pools(
    house: tuple[sqlite3.Connection, int],
) -> None:
    conn, performance_id = house
    order = sell(conn, performance_id, ("STALLS:A3", "STALLS:A4"))
    ticket_id = int(order["tickets"][0]["id"])
    pooled = waitlist.return_ticket(conn, ACTOR, ticket_id, now=EARLY)
    assert pooled["price_cents"] == 5_000
    assert pooled["credit_cents"] == 4_500  # 10% handling fee
    assert pooled["status"] == "pooled"
    assert pooled["seat_ref"] == "STALLS:A3"
    refreshed = boxoffice.get_order(conn, int(order["id"]))
    assert refreshed["status"] == "partially_refunded"
    assert refreshed["refunded_cents"] == 4_500
    with pytest.raises(StateError) as exc:
        waitlist.return_ticket(conn, ACTOR, ticket_id, now=EARLY)
    assert exc.value.code == "ticket_not_sold"
    with pytest.raises(NotFoundError):
        waitlist.return_ticket(conn, ACTOR, 999, now=EARLY)


def test_return_after_curtain_refused(house: tuple[sqlite3.Connection, int]) -> None:
    conn, performance_id = house
    order = sell(conn, performance_id, ("STALLS:A3",))
    with pytest.raises(StateError) as exc:
        waitlist.return_ticket(conn, ACTOR, int(order["tickets"][0]["id"]), now="2026-10-01T20:00")
    assert exc.value.code == "already_started"


def test_join_validation_and_duplicate(house: tuple[sqlite3.Connection, int]) -> None:
    conn, performance_id = house
    with pytest.raises(ValidationError):
        queue(conn, performance_id, "Pat", party=0)
    with pytest.raises(ValidationError):
        queue(conn, performance_id, "Pat", tier="vip")
    with pytest.raises(ValidationError):
        queue(conn, performance_id, "Pat", patron_email="not-an-email")
    entry = queue(conn, performance_id, "Pat", patron_email="pat@example.com")
    assert entry["status"] == "waiting"
    with pytest.raises(ConflictError) as exc:
        queue(conn, performance_id, "Pat Again", patron_email="pat@example.com")
    assert exc.value.code == "already_waiting"
    cancelled = waitlist.cancel_entry(conn, ACTOR, int(entry["id"]))
    assert cancelled["status"] == "cancelled"
    with pytest.raises(StateError):
        waitlist.cancel_entry(conn, ACTOR, int(entry["id"]))
    # After cancelling, the same patron may queue again.
    assert queue(conn, performance_id, "Pat", patron_email="pat@example.com")["status"] == "waiting"


def test_allocation_tier_then_fifo_and_accept(
    house: tuple[sqlite3.Connection, int],
) -> None:
    conn, performance_id = house
    order = sell(conn, performance_id, ("STALLS:A3", "STALLS:A4", "STALLS:A5", "STALLS:A6"))
    public_first = queue(conn, performance_id, "Public", joined="2026-09-30T09:00")
    member_later = queue(conn, performance_id, "Member", tier="member", joined="2026-09-30T09:30")
    for ticket in order["tickets"]:
        waitlist.return_ticket(conn, ACTOR, int(ticket["id"]), now=EARLY)
    offers = waitlist.list_offers(conn, performance_id=performance_id, status="offered")
    assert len(offers) == 2
    by_entry = {int(o["entry_id"]): o for o in offers}
    # Member tier beats the earlier public entry for the first bundle.
    assert by_entry[int(member_later["id"])]["seat_refs"] == ["STALLS:A3", "STALLS:A4"]
    assert by_entry[int(public_first["id"])]["seat_refs"] == ["STALLS:A5", "STALLS:A6"]
    assert by_entry[int(member_later["id"])]["total_cents"] == 10_000
    assert by_entry[int(member_later["id"])]["expires_at"] == "2026-09-30T11:00"
    accepted = waitlist.accept_offer(
        conn, ACTOR, int(by_entry[int(member_later["id"])]["id"]), now="2026-09-30T10:30"
    )
    assert accepted["status"] == "accepted"
    assert accepted["order"]["buyer_name"] == "Member"
    assert accepted["order"]["total_cents"] == 10_000
    assert accepted["price_drift_cents"] == 0
    assert waitlist.get_entry(conn, int(member_later["id"]))["status"] == "fulfilled"
    assert all(
        r["status"] == "allocated"
        for r in waitlist.list_returns(conn, performance_id=performance_id)
        if r["seat_ref"] in ("STALLS:A3", "STALLS:A4")
    )
    with pytest.raises(StateError) as exc:
        waitlist.accept_offer(conn, ACTOR, int(accepted["id"]), now=EARLY)
    assert exc.value.code == "offer_final"


def test_party_size_and_price_cap_gate_offers(
    house: tuple[sqlite3.Connection, int],
) -> None:
    conn, performance_id = house
    order = sell(conn, performance_id, ("STALLS:A3", "STALLS:A4"))
    big_party = queue(conn, performance_id, "Big", party=3, tier="member")
    capped = queue(conn, performance_id, "Capped", party=2, max_price_cents=4_000)
    fits = queue(conn, performance_id, "Fits", party=2, max_price_cents=5_000)
    for ticket in order["tickets"]:
        waitlist.return_ticket(conn, ACTOR, int(ticket["id"]), now=EARLY)
    offers = waitlist.list_offers(conn, performance_id=performance_id, status="offered")
    assert [int(o["entry_id"]) for o in offers] == [int(fits["id"])]
    assert waitlist.get_entry(conn, int(big_party["id"]))["status"] == "waiting"
    assert waitlist.get_entry(conn, int(capped["id"]))["status"] == "waiting"


def test_class_preference_and_any_class(house: tuple[sqlite3.Connection, int]) -> None:
    conn, performance_id = house
    order = sell(conn, performance_id, ("STALLS:A3",), ticket_class="PREMIUM")
    standard_only = queue(
        conn, performance_id, "Std", party=1, ticket_class_code="STANDARD", tier="member"
    )
    any_class = queue(conn, performance_id, "Any", party=1)
    waitlist.return_ticket(conn, ACTOR, int(order["tickets"][0]["id"]), now=EARLY)
    offers = waitlist.list_offers(conn, performance_id=performance_id, status="offered")
    assert [int(o["entry_id"]) for o in offers] == [int(any_class["id"])]
    assert offers[0]["ticket_class_code"] == "PREMIUM"
    assert offers[0]["total_cents"] == 9_000
    assert waitlist.get_entry(conn, int(standard_only["id"]))["status"] == "waiting"


def test_accessible_seats_reserved(house: tuple[sqlite3.Connection, int]) -> None:
    conn, performance_id = house
    order = sell(conn, performance_id, ("STALLS:A1", "STALLS:A2"), accessible=True)
    plain = queue(conn, performance_id, "Plain", party=2, tier="member")
    needs = queue(conn, performance_id, "Needs", party=2, needs_accessible=True)
    for ticket in order["tickets"]:
        waitlist.return_ticket(conn, ACTOR, int(ticket["id"]), now=EARLY)
    offers = waitlist.list_offers(conn, performance_id=performance_id, status="offered")
    assert [int(o["entry_id"]) for o in offers] == [int(needs["id"])]
    assert set(offers[0]["seat_refs"]) == {"STALLS:A1", "STALLS:A2"}
    assert waitlist.get_entry(conn, int(plain["id"]))["status"] == "waiting"
    accepted = waitlist.accept_offer(conn, ACTOR, int(offers[0]["id"]), now=EARLY)
    assert accepted["order"]["status"] == "completed"


def test_decline_cascades_and_never_reoffers(
    house: tuple[sqlite3.Connection, int],
) -> None:
    conn, performance_id = house
    order = sell(conn, performance_id, ("STALLS:A3", "STALLS:A4"))
    first = queue(conn, performance_id, "First", tier="member")
    second = queue(conn, performance_id, "Second")
    for ticket in order["tickets"]:
        waitlist.return_ticket(conn, ACTOR, int(ticket["id"]), now=EARLY)
    offer = waitlist.list_offers(conn, performance_id=performance_id, status="offered")[0]
    assert int(offer["entry_id"]) == int(first["id"])
    declined = waitlist.decline_offer(conn, ACTOR, int(offer["id"]), now="2026-09-30T10:15")
    assert declined["status"] == "declined"
    assert declined["offers_made"] == 1
    entry = waitlist.get_entry(conn, int(first["id"]))
    assert entry["status"] == "waiting"
    assert entry["declines"] == 1
    live = waitlist.list_offers(conn, performance_id=performance_id, status="offered")
    assert [int(o["entry_id"]) for o in live] == [int(second["id"])]
    # Declining again cascades nowhere: First already passed on these seats.
    again = waitlist.decline_offer(conn, ACTOR, int(live[0]["id"]), now="2026-09-30T10:20")
    assert again["offers_made"] == 0
    assert all(
        r["status"] == "pooled" for r in waitlist.list_returns(conn, performance_id=performance_id)
    )
    with pytest.raises(StateError):
        waitlist.decline_offer(conn, ACTOR, int(offer["id"]), now=EARLY)


def test_expire_cascades_and_accept_expired_refused(
    house: tuple[sqlite3.Connection, int],
) -> None:
    conn, performance_id = house
    order = sell(conn, performance_id, ("STALLS:A3", "STALLS:A4"))
    first = queue(conn, performance_id, "First", tier="member")
    second = queue(conn, performance_id, "Second")
    for ticket in order["tickets"]:
        waitlist.return_ticket(conn, ACTOR, int(ticket["id"]), now=EARLY)
    result = waitlist.expire_offers(
        conn, ACTOR, performance_id=performance_id, now="2026-09-30T11:01"
    )
    assert result["expired"] == 1
    assert result["offers_made"] == 1
    assert waitlist.get_entry(conn, int(first["id"]))["expiries"] == 1
    live = waitlist.list_offers(conn, performance_id=performance_id, status="offered")
    assert [int(o["entry_id"]) for o in live] == [int(second["id"])]
    assert live[0]["expires_at"] == "2026-09-30T12:01"
    # Accepting after the window expires it instead of selling.
    with pytest.raises(StateError) as exc:
        waitlist.accept_offer(conn, ACTOR, int(live[0]["id"]), now="2026-09-30T12:30")
    assert exc.value.code == "offer_expired"
    assert waitlist.get_offer(conn, int(live[0]["id"]))["status"] == "expired"


def test_withdraw_and_cancel_guards(house: tuple[sqlite3.Connection, int]) -> None:
    conn, performance_id = house
    order = sell(conn, performance_id, ("STALLS:A3",))
    pooled = waitlist.return_ticket(conn, ACTOR, int(order["tickets"][0]["id"]), now=EARLY)
    withdrawn = waitlist.withdraw_return(conn, ACTOR, int(pooled["id"]))
    assert withdrawn["status"] == "withdrawn"
    with pytest.raises(StateError):
        waitlist.withdraw_return(conn, ACTOR, int(pooled["id"]))
    entry = queue(conn, performance_id, "Solo", party=1)
    order2 = sell(conn, performance_id, ("STALLS:A4",))
    waitlist.return_ticket(conn, ACTOR, int(order2["tickets"][0]["id"]), now=EARLY)
    assert waitlist.get_entry(conn, int(entry["id"]))["status"] == "offered"
    with pytest.raises(StateError) as exc:
        waitlist.cancel_entry(conn, ACTOR, int(entry["id"]))
    assert exc.value.code == "entry_offered"
    offered_return = waitlist.list_returns(conn, performance_id=performance_id, status="offered")
    with pytest.raises(StateError):
        waitlist.withdraw_return(conn, ACTOR, int(offered_return[0]["id"]))


def test_depth_report(house: tuple[sqlite3.Connection, int]) -> None:
    conn, performance_id = house
    order = sell(conn, performance_id, ("STALLS:A3", "STALLS:A4", "STALLS:A5", "STALLS:A6"))
    queue(conn, performance_id, "Member", tier="member")
    queue(conn, performance_id, "Public", party=3)
    for ticket in order["tickets"][:2]:
        waitlist.return_ticket(conn, ACTOR, int(ticket["id"]), now=EARLY)
    offer = waitlist.list_offers(conn, performance_id=performance_id, status="offered")[0]
    waitlist.accept_offer(conn, ACTOR, int(offer["id"]), now=EARLY)
    for ticket in order["tickets"][2:]:
        waitlist.return_ticket(conn, ACTOR, int(ticket["id"]), now=EARLY)
    report = waitlist.depth_report(conn, performance_id, now="2026-09-30T10:30")
    assert report["waiting_entries"] == 1
    assert report["waiting_seats"] == 3
    assert report["by_tier"]["public"] == {"entries": 1, "seats": 3}
    assert report["pool"]["pooled"] == 2
    assert report["pool"]["allocated"] == 2
    assert report["pool_value_cents"] == 10_000
    assert report["credits_cents"] == 18_000
    assert report["fees_kept_cents"] == 2_000
    assert report["offers_accepted"] == 1
    assert report["conversion_bp"] == 10_000
    assert report["expiring_offers"] == []
    assert report["overdue_offers"] == []


def test_migration_from_schema_31(tmp_path: Path) -> None:
    path = tmp_path / "old.db"
    raw = sqlite3.connect(path, isolation_level=None)
    for number, script in MIGRATIONS:
        if number > 31:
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
        assert current_version(conn) == SCHEMA_VERSION >= 32
        tables = {
            row["name"]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            ).fetchall()
        }
        assert {
            "waitlist_policies",
            "ticket_returns",
            "waitlist_entries",
            "waitlist_offers",
            "waitlist_offer_returns",
        } <= tables
        assert conn.execute("SELECT code FROM venues").fetchone()["code"] == "GRAND"
    finally:
        conn.close()


def test_cli_round_trip(run: Callable[..., int], capsys: pytest.CaptureFixture[str]) -> None:
    assert run("venue", "add", "GRAND", "Grand Theatre") == 0
    assert run("stage", "add", "GRAND", "MAIN", "Main House") == 0
    assert run("section", "add", "GRAND", "MAIN", "STALLS", "Stalls") == 0
    assert run("seat", "add-row", "GRAND", "MAIN", "STALLS", "A", "10") == 0
    assert run("production", "add", "HAMLET", "Hamlet") == 0
    assert run("production", "status", "HAMLET", "approved") == 0
    assert run("ticketclass", "add", "HAMLET", "STANDARD", "Standard", "50") == 0
    assert run("performance", "add", "HAMLET", "GRAND", "MAIN", "2026-10-01T19:30") == 0
    assert run("performance", "status", "1", "on_sale") == 0
    assert (
        run(
            "waitlist",
            "policy-set",
            "HAMLET",
            "--offer-window-minutes",
            "30",
            "--return-fee-percent",
            "10",
        )
        == 0
    )
    assert run("waitlist", "policy-show", "HAMLET") == 0
    assert (
        run(
            "order",
            "sell",
            "1",
            "STANDARD",
            "STALLS:A1,STALLS:A2",
            "--buyer",
            "First",
            "--now",
            EARLY,
        )
        == 0
    )
    assert (
        run(
            "waitlist",
            "join",
            "1",
            "Queued Patron",
            "--email",
            "q@example.com",
            "--party-size",
            "2",
            "--tier",
            "member",
            "--joined-at",
            EARLY,
        )
        == 0
    )
    assert run("waitlist", "return", "1", "--now", EARLY) == 0
    assert run("waitlist", "return", "2", "--now", EARLY) == 0
    assert run("waitlist", "entries", "--performance-id", "1") == 0
    assert run("waitlist", "returns", "--performance-id", "1") == 0
    assert run("waitlist", "offers", "--performance-id", "1") == 0
    capsys.readouterr()
    assert run("--json", "waitlist", "report", "1", "--now", EARLY) == 0
    out = capsys.readouterr().out
    assert '"waiting_entries": 1' in out
    assert run("waitlist", "accept", "1", "--now", "2026-09-30T10:10") == 0
    assert run("waitlist", "expire", "--performance-id", "1", "--now", EARLY) == 0
    assert run("waitlist", "allocate", "1", "--now", EARLY) == 0
    assert run("waitlist", "decline", "1", "--now", EARLY) == 1  # already accepted
    assert run("waitlist", "cancel", "1") == 1  # fulfilled
    assert run("waitlist", "withdraw", "1") == 1  # allocated
    assert run("waitlist", "join", "99", "Nobody") == 1
