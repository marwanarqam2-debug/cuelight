"""Subscriptions: plans, credits, redemption rules, renewal, liability."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable

import pytest

from cuelight import boxoffice, productions, subscriptions, venues
from cuelight.errors import ConflictError, NotFoundError, StateError, ValidationError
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
    productions.add_season(
        conn,
        ACTOR,
        code="s26",
        name="2026 Season",
        starts_on="2026-09-01",
        ends_on="2027-06-30",
    )
    productions.add_production(
        conn,
        ACTOR,
        code="hamlet",
        title="Hamlet",
        season_code="S26",
        runtime_minutes=120,
    )
    productions.set_production_status(conn, ACTOR, "HAMLET", "approved")
    boxoffice.add_ticket_class(
        conn,
        ACTOR,
        production_code="HAMLET",
        code="standard",
        name="Standard",
        price_cents=5_000,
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
    return int(performance["id"])


def make_flex(conn: sqlite3.Connection) -> None:
    subscriptions.add_plan(
        conn,
        ACTOR,
        code="flex6",
        name="Flex 6",
        kind="flex_pass",
        price_cents=24_000,
        valid_from="2026-09-01",
        valid_to="2027-06-30",
        credits=6,
        max_per_performance=2,
    )


def test_plan_validation(conn: sqlite3.Connection) -> None:
    make_house(conn)
    with pytest.raises(ValidationError):
        subscriptions.add_plan(
            conn,
            ACTOR,
            code="bad",
            name="Bad",
            kind="flex_pass",
            price_cents=100,
            valid_from="2026-09-01",
            valid_to="2027-06-30",
        )
    with pytest.raises(ValidationError):
        subscriptions.add_plan(
            conn,
            ACTOR,
            code="bad2",
            name="Bad",
            kind="membership",
            price_cents=100,
            valid_from="2026-09-01",
            valid_to="2027-06-30",
        )
    with pytest.raises(ValidationError):
        subscriptions.add_plan(
            conn,
            ACTOR,
            code="bad3",
            name="Bad",
            kind="fixed_series",
            price_cents=100,
            valid_from="2026-09-01",
            valid_to="2027-06-30",
            credits=4,
        )
    make_flex(conn)
    with pytest.raises(ConflictError):
        make_flex(conn)
    with pytest.raises(NotFoundError):
        subscriptions.get_plan(conn, "nope")
    plan = subscriptions.get_plan(conn, "flex6")
    assert plan["credits"] == 6
    assert plan["active_subscribers"] == 0


def test_subscribe_and_duplicate_rules(conn: sqlite3.Connection) -> None:
    make_house(conn)
    make_flex(conn)
    subscriber = subscriptions.subscribe(
        conn,
        ACTOR,
        code="pat1",
        plan_code="FLEX6",
        name="Pat",
        email="pat@example.com",
        starts_on="2026-09-15",
    )
    assert subscriber["credits_total"] == 6
    assert subscriber["credits_remaining"] == 6
    assert subscriber["ends_on"] == "2027-06-30"
    assert subscriber["paid_cents"] == 24_000
    with pytest.raises(ConflictError):
        subscriptions.subscribe(
            conn,
            ACTOR,
            code="pat2",
            plan_code="FLEX6",
            name="Pat Again",
            email="pat@example.com",
            starts_on="2026-09-16",
        )
    with pytest.raises(StateError):
        subscriptions.subscribe(
            conn,
            ACTOR,
            code="late",
            plan_code="FLEX6",
            name="Late",
            email="late@example.com",
            starts_on="2027-07-01",
        )
    subscriptions.set_plan_status(conn, ACTOR, "FLEX6", "retired")
    with pytest.raises(StateError):
        subscriptions.subscribe(
            conn,
            ACTOR,
            code="new",
            plan_code="FLEX6",
            name="New",
            email="new@example.com",
            starts_on="2026-10-01",
        )
    # Existing subscribers survive retirement.
    assert subscriptions.get_subscriber(conn, "PAT1")["status"] == "active"


def test_redemption_rules(conn: sqlite3.Connection) -> None:
    performance_id = make_house(conn)
    make_flex(conn)
    subscriptions.subscribe(
        conn,
        ACTOR,
        code="pat1",
        plan_code="FLEX6",
        name="Pat",
        email="pat@example.com",
        starts_on="2026-09-15",
    )
    redemption = subscriptions.redeem(
        conn,
        ACTOR,
        subscriber_code="PAT1",
        performance_id=performance_id,
        seats=2,
        redeemed_at="2026-09-20T10:00",
    )
    assert redemption["seats"] == 2
    assert subscriptions.get_subscriber(conn, "PAT1")["credits_remaining"] == 4
    # Per-performance cap is 2.
    with pytest.raises(ConflictError):
        subscriptions.redeem(
            conn,
            ACTOR,
            subscriber_code="PAT1",
            performance_id=performance_id,
            seats=1,
            redeemed_at="2026-09-21T10:00",
        )
    # Cancelling before curtain returns the credits.
    cancelled = subscriptions.cancel_redemption(
        conn, ACTOR, int(redemption["id"]), now="2026-09-25T10:00"
    )
    assert cancelled["status"] == "cancelled"
    assert subscriptions.get_subscriber(conn, "PAT1")["credits_remaining"] == 6
    with pytest.raises(StateError):
        subscriptions.cancel_redemption(conn, ACTOR, int(redemption["id"]), now="2026-09-26T10:00")
    # More seats than credits, and more than the cap allows anyway.
    with pytest.raises(ConflictError):
        subscriptions.redeem(
            conn,
            ACTOR,
            subscriber_code="PAT1",
            performance_id=performance_id,
            seats=7,
            redeemed_at="2026-09-27T10:00",
        )
    again = subscriptions.redeem(
        conn,
        ACTOR,
        subscriber_code="PAT1",
        performance_id=performance_id,
        seats=2,
        redeemed_at="2026-09-28T10:00",
    )
    with pytest.raises(StateError):
        subscriptions.cancel_redemption(conn, ACTOR, int(again["id"]), now="2026-10-01T20:00")
    listed = subscriptions.list_redemptions(conn, subscriber_code="PAT1")
    assert [row["status"] for row in listed] == ["cancelled", "redeemed"]


def test_season_and_window_rules(conn: sqlite3.Connection) -> None:
    performance_id = make_house(conn)
    productions.add_production(conn, ACTOR, code="outsider", title="Outsider")
    productions.set_production_status(conn, ACTOR, "OUTSIDER", "approved")
    boxoffice.add_ticket_class(
        conn,
        ACTOR,
        production_code="OUTSIDER",
        code="standard",
        name="Standard",
        price_cents=5_000,
    )
    other = boxoffice.add_performance(
        conn,
        ACTOR,
        production_code="OUTSIDER",
        venue_code="GRAND",
        stage_code="MAIN",
        starts_at="2026-10-03T19:30",
    )
    boxoffice.set_performance_status(conn, ACTOR, int(other["id"]), "on_sale")
    subscriptions.add_plan(
        conn,
        ACTOR,
        code="series",
        name="Season Series",
        kind="fixed_series",
        price_cents=16_000,
        valid_from="2026-09-01",
        valid_to="2027-06-30",
        season_code="S26",
        credits=4,
    )
    subscriptions.subscribe(
        conn,
        ACTOR,
        code="sam1",
        plan_code="SERIES",
        name="Sam",
        email="sam@example.com",
        starts_on="2026-09-10",
    )
    subscriptions.redeem(
        conn,
        ACTOR,
        subscriber_code="SAM1",
        performance_id=performance_id,
        seats=1,
        redeemed_at="2026-09-20T10:00",
    )
    with pytest.raises(StateError):
        subscriptions.redeem(
            conn,
            ACTOR,
            subscriber_code="SAM1",
            performance_id=int(other["id"]),
            seats=1,
            redeemed_at="2026-09-20T11:00",
        )


def test_membership_discount_and_status(conn: sqlite3.Connection) -> None:
    make_house(conn)
    subscriptions.add_plan(
        conn,
        ACTOR,
        code="member",
        name="House Member",
        kind="membership",
        price_cents=5_000,
        valid_from="2026-09-01",
        valid_to="2027-08-31",
        discount_bp=1500,
    )
    subscriptions.subscribe(
        conn,
        ACTOR,
        code="mem1",
        plan_code="MEMBER",
        name="Mem",
        email="mem@example.com",
        starts_on="2026-09-05",
    )
    quote = subscriptions.member_price_cents(conn, "MEM1", 5_000)
    assert quote["discount_cents"] == 750
    assert quote["member_price_cents"] == 4_250
    subscriptions.set_subscriber_status(conn, ACTOR, "MEM1", "suspended")
    with pytest.raises(StateError):
        subscriptions.member_price_cents(conn, "MEM1", 5_000)
    with pytest.raises(StateError):
        subscriptions.renew(conn, ACTOR, "MEM1", renewed_on="2027-08-01")
    subscriptions.set_subscriber_status(conn, ACTOR, "MEM1", "active")
    subscriptions.set_subscriber_status(conn, ACTOR, "MEM1", "cancelled")
    with pytest.raises(StateError):
        subscriptions.set_subscriber_status(conn, ACTOR, "MEM1", "active")


def test_renewal_and_report(conn: sqlite3.Connection) -> None:
    performance_id = make_house(conn)
    make_flex(conn)
    subscriptions.subscribe(
        conn,
        ACTOR,
        code="pat1",
        plan_code="FLEX6",
        name="Pat",
        email="pat@example.com",
        starts_on="2026-09-15",
    )
    subscriptions.redeem(
        conn,
        ACTOR,
        subscriber_code="PAT1",
        performance_id=performance_id,
        seats=2,
        redeemed_at="2026-09-20T10:00",
    )
    report = subscriptions.subscription_report(conn, as_of="2027-06-01")
    assert report["active_subscribers"] == 1
    assert report["credits_sold"] == 6
    assert report["credits_redeemed"] == 2
    assert report["credits_outstanding"] == 4
    assert report["redemption_rate_bp"] == 3333
    assert report["revenue_cents"] == 24_000
    assert [row["code"] for row in report["expiring"]] == ["PAT1"]

    subscriptions.set_subscriber_status(conn, ACTOR, "PAT1", "expired")
    renewed = subscriptions.renew(conn, ACTOR, "PAT1", renewed_on="2027-07-15")
    assert renewed["status"] == "active"
    assert renewed["credits_total"] == 12
    assert renewed["credits_remaining"] == 10
    assert renewed["paid_cents"] == 48_000
    assert renewed["renewals"] == 1
    # Term length is the plan window (2026-09-01..2027-06-30 = 302 days)
    # from the later of old end (2027-06-30) and renewal date.
    assert renewed["ends_on"] == "2028-05-12"


def test_subs_cli(run: Callable[..., int], capsys: pytest.CaptureFixture[str]) -> None:
    assert (
        run(
            "subs",
            "plan-add",
            "flex6",
            "Flex 6",
            "flex_pass",
            "240",
            "2026-09-01",
            "2027-06-30",
            "--credits",
            "6",
            "--max-per-performance",
            "2",
        )
        == 0
    )
    assert run("subs", "subscribe", "pat1", "flex6", "Pat", "pat@example.com", "2026-09-15") == 0
    assert run("subs", "plans") == 0
    assert run("subs", "subscribers") == 0
    assert run("subs", "show", "pat1") == 0
    out = capsys.readouterr().out
    assert "Credits left" in out
    assert run("subs", "report", "2026-10-01") == 0
    assert run("subs", "show", "nobody") == 1
    assert run("subs", "member-price", "pat1", "bad") == 2
