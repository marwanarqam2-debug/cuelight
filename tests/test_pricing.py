"""Dynamic pricing: guardrails, approval, occupancy rules, snapshots."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from pathlib import Path

import pytest

from cuelight import boxoffice, pricing
from cuelight.db import MIGRATIONS, SCHEMA_VERSION, connect, current_version
from cuelight.errors import ConflictError, NotFoundError, StateError, ValidationError
from tests.conftest import ACTOR
from tests.test_show import add_performance, make_house

OTHER = "Pat Producer"
NOW = "2026-09-01T10:00"


@pytest.fixture
def house(conn: sqlite3.Connection) -> tuple[sqlite3.Connection, int]:
    make_house(conn)  # 10 stalls seats, STANDARD $50
    performance_id = add_performance(conn)  # 2022-10-01T19:30
    boxoffice.set_performance_status(conn, ACTOR, performance_id, "on_sale")
    return conn, performance_id


def sell(conn: sqlite3.Connection, performance_id: int, seats: str) -> dict:
    return boxoffice.sell(
        conn,
        ACTOR,
        performance_id=performance_id,
        ticket_class_code="STANDARD",
        seat_refs=tuple(seats.split(",")),
        buyer_name="Nora Buyer",
        now=NOW,
    )


def draft_policy(conn: sqlite3.Connection, code: str = "yield-oct") -> None:
    pricing.add_policy(
        conn,
        ACTOR,
        code=code,
        production_code="HAMLET",
        effective_from="2026-10-01",
        effective_to="2026-10-31",
        max_uplift_bp=5_000,
        max_discount_bp=3_000,
    )


def active_policy(conn: sqlite3.Connection, code: str = "yield-oct") -> None:
    draft_policy(conn, code)
    pricing.add_rule(conn, ACTOR, code, min_occupancy_bp=7_000, adjustment_bp=2_000)
    pricing.add_rule(
        conn, ACTOR, code, min_occupancy_bp=0, max_occupancy_bp=3_000, adjustment_bp=-1_000
    )
    pricing.set_policy_status(conn, OTHER, code, "approved")
    pricing.set_policy_status(conn, ACTOR, code, "active", as_of="2026-10-01")


def test_policy_lifecycle_and_separation_of_duties(
    house: tuple[sqlite3.Connection, int],
) -> None:
    conn, _performance_id = house
    draft_policy(conn)
    with pytest.raises(StateError):  # no rules yet
        pricing.set_policy_status(conn, OTHER, "YIELD-OCT", "approved")
    with pytest.raises(StateError):  # cannot skip approval
        pricing.set_policy_status(conn, ACTOR, "YIELD-OCT", "active")
    pricing.add_rule(conn, ACTOR, "YIELD-OCT", min_occupancy_bp=7_000, adjustment_bp=2_000)
    with pytest.raises(StateError):  # creator cannot approve own policy
        pricing.set_policy_status(conn, ACTOR, "YIELD-OCT", "approved")
    approved = pricing.set_policy_status(conn, OTHER, "YIELD-OCT", "approved")
    assert approved["approved_by"] == OTHER
    with pytest.raises(StateError):  # rules frozen after draft
        pricing.add_rule(conn, ACTOR, "YIELD-OCT", min_occupancy_bp=0, adjustment_bp=500)
    with pytest.raises(StateError):  # outside the effective window
        pricing.set_policy_status(conn, ACTOR, "YIELD-OCT", "active", as_of="2026-09-01")
    active = pricing.set_policy_status(conn, ACTOR, "YIELD-OCT", "active", as_of="2026-10-15")
    assert active["status"] == "active"
    with pytest.raises(StateError):  # no way back
        pricing.set_policy_status(conn, ACTOR, "YIELD-OCT", "approved")
    retired = pricing.set_policy_status(conn, ACTOR, "YIELD-OCT", "retired")
    assert retired["status"] == "retired"
    with pytest.raises(ConflictError):
        draft_policy(conn)
    with pytest.raises(NotFoundError):
        pricing.get_policy(conn, "NOPE")


def test_policy_validation(house: tuple[sqlite3.Connection, int]) -> None:
    conn, _performance_id = house
    with pytest.raises(ValidationError):  # window backwards
        pricing.add_policy(
            conn,
            ACTOR,
            code="bad",
            production_code="HAMLET",
            effective_from="2026-10-31",
            effective_to="2026-10-01",
        )
    with pytest.raises(ValidationError):  # price band backwards
        pricing.add_policy(
            conn,
            ACTOR,
            code="bad2",
            production_code="HAMLET",
            effective_from="2026-10-01",
            effective_to="2026-10-31",
            min_price_cents=9_000,
            max_price_cents=1_000,
        )
    with pytest.raises(ValidationError):  # guardrail out of range
        pricing.add_policy(
            conn,
            ACTOR,
            code="bad3",
            production_code="HAMLET",
            effective_from="2026-10-01",
            effective_to="2026-10-31",
            max_discount_bp=10_001,
        )


def test_one_active_policy_per_production_window(
    house: tuple[sqlite3.Connection, int],
) -> None:
    conn, _performance_id = house
    active_policy(conn)
    draft_policy(conn, "yield-oct-2")
    pricing.add_rule(conn, ACTOR, "YIELD-OCT-2", min_occupancy_bp=5_000, adjustment_bp=1_000)
    pricing.set_policy_status(conn, OTHER, "YIELD-OCT-2", "approved")
    with pytest.raises(ConflictError):  # overlapping active window
        pricing.set_policy_status(conn, ACTOR, "YIELD-OCT-2", "active", as_of="2026-10-10")
    pricing.set_policy_status(conn, ACTOR, "YIELD-OCT", "retired")
    assert (
        pricing.set_policy_status(conn, ACTOR, "YIELD-OCT-2", "active", as_of="2026-10-10")[
            "status"
        ]
        == "active"
    )


def test_rule_guardrails_and_ambiguity(house: tuple[sqlite3.Connection, int]) -> None:
    conn, _performance_id = house
    draft_policy(conn)
    with pytest.raises(ValidationError):  # zero adjustment
        pricing.add_rule(conn, ACTOR, "YIELD-OCT", min_occupancy_bp=0, adjustment_bp=0)
    with pytest.raises(ValidationError):  # over max uplift (50%)
        pricing.add_rule(conn, ACTOR, "YIELD-OCT", min_occupancy_bp=0, adjustment_bp=5_001)
    with pytest.raises(ValidationError):  # over max discount (30%)
        pricing.add_rule(conn, ACTOR, "YIELD-OCT", min_occupancy_bp=0, adjustment_bp=-3_001)
    with pytest.raises(ValidationError):  # band backwards
        pricing.add_rule(
            conn,
            ACTOR,
            "YIELD-OCT",
            min_occupancy_bp=8_000,
            max_occupancy_bp=7_000,
            adjustment_bp=1_000,
        )
    with pytest.raises(ValidationError):  # cap below floor
        pricing.add_rule(
            conn,
            ACTOR,
            "YIELD-OCT",
            min_occupancy_bp=0,
            adjustment_bp=1_000,
            floor_cents=9_000,
            cap_cents=1_000,
        )
    with pytest.raises(NotFoundError):
        pricing.add_rule(
            conn,
            ACTOR,
            "YIELD-OCT",
            min_occupancy_bp=0,
            adjustment_bp=1_000,
            ticket_class_code="BALCONY",
        )
    pricing.add_rule(
        conn,
        ACTOR,
        "YIELD-OCT",
        min_occupancy_bp=7_000,
        max_occupancy_bp=9_000,
        adjustment_bp=2_000,
    )
    with pytest.raises(ConflictError):  # same scope/priority, overlapping band
        pricing.add_rule(conn, ACTOR, "YIELD-OCT", min_occupancy_bp=8_000, adjustment_bp=1_000)
    # A class-specific rule at the same priority is unambiguous...
    specific = pricing.add_rule(
        conn,
        ACTOR,
        "YIELD-OCT",
        min_occupancy_bp=8_000,
        adjustment_bp=3_000,
        ticket_class_code="STANDARD",
    )
    # ...and so is a generic rule at a different priority.
    pricing.add_rule(
        conn, ACTOR, "YIELD-OCT", min_occupancy_bp=8_000, adjustment_bp=500, priority=5
    )
    removed = pricing.remove_rule(conn, ACTOR, int(specific["id"]))
    assert removed["ticket_class_code"] == "STANDARD"
    with pytest.raises(NotFoundError):
        pricing.remove_rule(conn, ACTOR, int(specific["id"]))


def test_quote_occupancy_bands_and_clamps(house: tuple[sqlite3.Connection, int]) -> None:
    conn, performance_id = house
    draft_policy(conn)
    pricing.add_rule(
        conn,
        ACTOR,
        "YIELD-OCT",
        min_occupancy_bp=0,
        max_occupancy_bp=3_000,
        adjustment_bp=-1_000,
    )
    pricing.add_rule(
        conn,
        ACTOR,
        "YIELD-OCT",
        min_occupancy_bp=7_000,
        adjustment_bp=2_000,
        cap_cents=5_500,
    )
    # Empty house: early-bird discount band.
    quote = pricing.quote(conn, "YIELD-OCT", performance_id, "STANDARD", now=NOW)
    assert quote["occupancy_bp"] == 0
    assert quote["adjusted_price_cents"] == 4_500
    assert quote["change_cents"] == -500
    # 5 of 10 sold: no band matches, base price stands.
    sell(conn, performance_id, "STALLS:A1,STALLS:A2,STALLS:A3,STALLS:A4,STALLS:A5")
    quote = pricing.quote(conn, "YIELD-OCT", performance_id, "STANDARD", now=NOW)
    assert quote["occupancy_bp"] == 5_000
    assert quote["rule_id"] is None
    assert quote["adjusted_price_cents"] == 5_000
    # 8 of 10 sold: +20% would be $60, the rule cap clamps to $55.
    sell(conn, performance_id, "STALLS:A6,STALLS:A7,STALLS:A8")
    quote = pricing.quote(conn, "YIELD-OCT", performance_id, "STANDARD", now=NOW)
    assert quote["occupancy_bp"] == 8_000
    assert quote["adjusted_price_cents"] == 5_500
    assert quote["clamped"] is True


def test_quote_precedence_priority_then_specificity(
    house: tuple[sqlite3.Connection, int],
) -> None:
    conn, performance_id = house
    boxoffice.add_ticket_class(
        conn,
        ACTOR,
        production_code="HAMLET",
        code="premium",
        name="Premium",
        price_cents=8_000,
    )
    draft_policy(conn)
    pricing.add_rule(conn, ACTOR, "YIELD-OCT", min_occupancy_bp=0, adjustment_bp=1_000)
    pricing.add_rule(
        conn,
        ACTOR,
        "YIELD-OCT",
        min_occupancy_bp=0,
        adjustment_bp=2_000,
        ticket_class_code="STANDARD",
    )
    # Same priority: the class-specific rule wins for STANDARD only.
    assert (
        pricing.quote(conn, "YIELD-OCT", performance_id, "STANDARD", now=NOW)[
            "adjusted_price_cents"
        ]
        == 6_000
    )
    assert (
        pricing.quote(conn, "YIELD-OCT", performance_id, "PREMIUM", now=NOW)["adjusted_price_cents"]
        == 8_800
    )
    # Higher priority generic beats the specific rule.
    pricing.add_rule(conn, ACTOR, "YIELD-OCT", min_occupancy_bp=0, adjustment_bp=500, priority=9)
    assert (
        pricing.quote(conn, "YIELD-OCT", performance_id, "STANDARD", now=NOW)[
            "adjusted_price_cents"
        ]
        == 5_250
    )


def test_apply_snapshot_prices_sales_and_revert(
    house: tuple[sqlite3.Connection, int],
) -> None:
    conn, performance_id = house
    sell(
        conn,
        performance_id,
        "STALLS:A1,STALLS:A2,STALLS:A3,STALLS:A4,STALLS:A5,STALLS:A6,STALLS:A7",
    )  # 70% occupancy
    draft_policy(conn)
    pricing.add_rule(conn, ACTOR, "YIELD-OCT", min_occupancy_bp=7_000, adjustment_bp=2_000)
    with pytest.raises(StateError):  # draft cannot price the house
        pricing.apply_price(conn, ACTOR, "YIELD-OCT", performance_id, "STANDARD", now=NOW)
    pricing.set_policy_status(conn, OTHER, "YIELD-OCT", "approved")
    pricing.set_policy_status(conn, ACTOR, "YIELD-OCT", "active", as_of="2026-10-01")
    applied = pricing.apply_price(conn, ACTOR, "YIELD-OCT", performance_id, "STANDARD", now=NOW)
    assert applied["adjusted_price_cents"] == 6_000
    assert applied["occupancy_bp"] == 7_000
    with pytest.raises(StateError):  # same price again is a no-op
        pricing.apply_price(conn, ACTOR, "YIELD-OCT", performance_id, "STANDARD", now=NOW)
    order = sell(conn, performance_id, "STALLS:A8")
    assert order["total_cents"] == 6_000  # sold at the snapshot price
    assert order["tickets"][0]["price_cents"] == 6_000
    pricing_view = pricing.performance_pricing(conn, performance_id, now=NOW)
    assert pricing_view["classes"][0]["effective_price_cents"] == 6_000
    assert pricing_view["classes"][0]["policy_code"] == "YIELD-OCT"
    # Reverting drops back to the class price for new sales.
    reverted = pricing.revert_adjustment(conn, ACTOR, int(applied["id"]), now=NOW)
    assert reverted["status"] == "reverted"
    with pytest.raises(StateError):
        pricing.revert_adjustment(conn, ACTOR, int(applied["id"]), now=NOW)
    assert sell(conn, performance_id, "STALLS:A9")["total_cents"] == 5_000


def test_apply_supersede_and_retire_stops_snapshot(
    house: tuple[sqlite3.Connection, int],
) -> None:
    conn, performance_id = house
    active_policy(conn)  # -10% up to 30%, +20% from 70%
    first = pricing.apply_price(conn, ACTOR, "YIELD-OCT", performance_id, "STANDARD", now=NOW)
    assert first["adjusted_price_cents"] == 4_500  # empty house discount
    sell(
        conn,
        performance_id,
        "STALLS:A1,STALLS:A2,STALLS:A3,STALLS:A4,STALLS:A5,STALLS:A6,STALLS:A7,STALLS:A8",
    )
    second = pricing.apply_price(conn, ACTOR, "YIELD-OCT", performance_id, "STANDARD", now=NOW)
    assert second["adjusted_price_cents"] == 6_000
    assert pricing.get_adjustment(conn, int(first["id"]))["status"] == "superseded"
    # Retiring the policy stops the snapshot applying, history intact.
    pricing.set_policy_status(conn, ACTOR, "YIELD-OCT", "retired")
    effective = pricing.effective_price(conn, performance_id, int(second["ticket_class_id"]))
    assert effective["effective_price_cents"] == 5_000
    assert sell(conn, performance_id, "STALLS:A9")["total_cents"] == 5_000
    report = pricing.policy_report(conn, "YIELD-OCT")
    assert report["applied"] == 1
    assert report["superseded"] == 1
    assert report["largest_uplift_cents"] == 1_000


def test_apply_guards(house: tuple[sqlite3.Connection, int]) -> None:
    conn, performance_id = house
    active_policy(conn)
    with pytest.raises(NotFoundError):
        pricing.apply_price(conn, ACTOR, "YIELD-OCT", 999, "STANDARD", now=NOW)
    with pytest.raises(StateError):  # curtain already passed
        pricing.apply_price(
            conn, ACTOR, "YIELD-OCT", performance_id, "STANDARD", now="2026-10-02T10:00"
        )
    # A performance outside the policy window cannot be priced.
    november = add_performance(conn, "2026-11-05T19:30")
    boxoffice.set_performance_status(conn, ACTOR, november, "on_sale")
    with pytest.raises(StateError):
        pricing.apply_price(conn, ACTOR, "YIELD-OCT", november, "STANDARD", now=NOW)
    # Mid-band occupancy matches no rule.
    sell(conn, performance_id, "STALLS:A1,STALLS:A2,STALLS:A3,STALLS:A4,STALLS:A5")
    with pytest.raises(StateError):
        pricing.apply_price(conn, ACTOR, "YIELD-OCT", performance_id, "STANDARD", now=NOW)


def test_apply_all_and_yield_report(house: tuple[sqlite3.Connection, int]) -> None:
    conn, performance_id = house
    second = add_performance(conn, "2026-10-02T19:30")
    boxoffice.set_performance_status(conn, ACTOR, second, "on_sale")
    active_policy(conn)
    run = pricing.apply_policy(conn, ACTOR, "YIELD-OCT", now=NOW)
    assert run["performances"] == 2
    assert run["applied_count"] == 2  # both empty houses get the discount
    assert run["skipped"] == 0
    again = pricing.apply_policy(conn, ACTOR, "YIELD-OCT", now=NOW)
    assert again["applied_count"] == 0
    assert again["skipped"] == 2  # unchanged prices skipped
    assert [d["reason_code"] for d in again["skipped_details"]] == ["no_change", "no_change"]
    assert {d["ticket_class_code"] for d in again["skipped_details"]} == {"STANDARD"}
    assert again["excluded_performances"] == []
    report = pricing.yield_report(conn, "HAMLET", now=NOW)
    assert report["active_policies"] == ["YIELD-OCT"]
    assert report["open_performances"] == 2
    assert report["priced_classes"] == 2
    # -$5.00 per seat over 10 available seats, two performances.
    assert report["remaining_uplift_cents"] == -10_000
    one = pricing.apply_policy(conn, ACTOR, "YIELD-OCT", performance_id=performance_id, now=NOW)
    assert one["performances"] == 1
    november = add_performance(conn, "2026-11-05T19:30")
    boxoffice.set_performance_status(conn, ACTOR, november, "on_sale")
    whole = pricing.apply_policy(conn, ACTOR, "YIELD-OCT", now=NOW)
    assert whole["performances"] == 2  # november excluded, with its reason stated
    assert len(whole["excluded_performances"]) == 1
    assert whole["excluded_performances"][0]["performance_id"] == november
    assert whole["excluded_performances"][0]["reason_code"]
    assert whole["excluded_performances"][0]["reason"]
    adjustments = pricing.list_adjustments(conn, policy_code="YIELD-OCT", status="applied")
    assert len(adjustments) == 2
    assert len(pricing.list_adjustments(conn, performance_id=second)) == 1


def test_exchange_uses_target_effective_price(
    house: tuple[sqlite3.Connection, int],
) -> None:
    conn, performance_id = house
    target = add_performance(conn, "2026-10-02T19:30")
    boxoffice.set_performance_status(conn, ACTOR, target, "on_sale")
    order = sell(conn, performance_id, "STALLS:A1")  # $50 base
    active_policy(conn)
    pricing.apply_price(conn, ACTOR, "YIELD-OCT", target, "STANDARD", now=NOW)  # $45
    exchanged = boxoffice.exchange(conn, ACTOR, int(order["id"]), to_performance_id=target, now=NOW)
    assert exchanged["total_cents"] == 4_500
    assert exchanged["balance_cents"] == -500


def test_adjust_cents_rounding() -> None:
    assert pricing.adjust_cents(5_000, 2_000) == 6_000
    assert pricing.adjust_cents(3_333, 1_000) == 3_666  # 333.3 rounds down
    assert pricing.adjust_cents(3_335, 1_000) == 3_669  # 333.5 rounds half up
    assert pricing.adjust_cents(3_335, -1_000) == 3_001  # symmetric discount
    assert pricing.adjust_cents(5_000, -10_000) == 0


def test_migration_from_schema_29(tmp_path: Path) -> None:
    path = tmp_path / "old.db"
    raw = sqlite3.connect(path, isolation_level=None)
    raw.row_factory = sqlite3.Row
    for number, script in MIGRATIONS:
        if number > 29:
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
        assert current_version(conn) == SCHEMA_VERSION >= 30
        tables = {
            row["name"]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            ).fetchall()
        }
        assert {"pricing_policies", "pricing_rules", "price_adjustments"} <= tables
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
    assert run("ticketclass", "add", "HAMLET", "STANDARD", "Standard", "50.00") == 0
    assert run("performance", "add", "HAMLET", "GRAND", "MAIN", "2026-10-01T19:30") == 0
    assert run("performance", "status", "1", "on_sale") == 0
    assert (
        run(
            "pricing",
            "policy-add",
            "YIELD-OCT",
            "HAMLET",
            "2026-10-01",
            "2026-10-31",
            "--max-uplift",
            "50",
            "--max-discount",
            "30",
        )
        == 0
    )
    assert run("pricing", "rule-add", "YIELD-OCT", "0", "-10", "--max-occupancy", "30") == 0
    assert run("pricing", "rule-add", "YIELD-OCT", "70", "+20") == 0
    assert run("pricing", "rule-list", "YIELD-OCT") == 0
    assert run("pricing", "quote", "YIELD-OCT", "1", "STANDARD", "--now", NOW) == 0
    # Creator cannot approve; a second actor can.
    assert run("pricing", "policy-status", "YIELD-OCT", "approved") == 1
    assert run("pricing", "policy-status", "YIELD-OCT", "approved", actor=OTHER) == 0
    assert run("pricing", "policy-status", "YIELD-OCT", "active", "--as-of", "2026-10-01") == 0
    assert run("pricing", "apply-all", "YIELD-OCT", "--now", NOW) == 0
    assert run("pricing", "performance", "1", "--now", NOW) == 0
    assert run("pricing", "adjustments", "--policy", "YIELD-OCT") == 0
    assert run("pricing", "report", "policy", "YIELD-OCT") == 0
    assert run("pricing", "report", "yield", "HAMLET", "--now", NOW) == 0
    assert run("pricing", "policy-list", "--production", "HAMLET") == 0
    assert run("pricing", "revert", "1", "--now", NOW) == 0
    out = capsys.readouterr().out
    assert "YIELD-OCT" in out
    assert "$45.00" in out
