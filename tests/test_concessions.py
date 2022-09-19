"""Concessions: FIFO batches, expiry, sale maths, wastage, margins."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable

import pytest

from cuelight import concessions
from cuelight.errors import ConflictError, NotFoundError, StateError, ValidationError
from tests.conftest import ACTOR
from tests.test_show import add_performance, make_house


@pytest.fixture
def house(conn: sqlite3.Connection) -> sqlite3.Connection:
    make_house(conn)
    return conn


def add_wine(conn: sqlite3.Connection, **kwargs: object) -> dict:
    return concessions.add_product(
        conn,
        ACTOR,
        code="WINE",
        name="House red (glass)",
        category="bar",
        price_cents=900,
        cost_cents=300,
        perishable=True,
        reorder_level=6,
        **kwargs,  # type: ignore[arg-type]
    )


def stock_wine(conn: sqlite3.Connection) -> None:
    add_wine(conn)
    concessions.add_batch(
        conn,
        ACTOR,
        "WINE",
        batch_code="B1",
        quantity=10,
        received_on="2026-09-25",
        unit_cost_cents=280,
        expires_on="2026-10-05",
    )
    concessions.add_batch(
        conn,
        ACTOR,
        "WINE",
        batch_code="B2",
        quantity=10,
        received_on="2026-09-28",
        unit_cost_cents=320,
        expires_on="2026-10-20",
    )


def test_product_and_batch_rules(house: sqlite3.Connection) -> None:
    conn = house
    wine = add_wine(conn)
    assert wine["margin_cents"] == 600
    assert wine["margin_percent"] == 66.7
    with pytest.raises(ConflictError):
        add_wine(conn)
    with pytest.raises(ValidationError):  # perishable needs expiry
        concessions.add_batch(
            conn, ACTOR, "WINE", batch_code="B1", quantity=5, received_on="2026-09-25"
        )
    concessions.add_batch(
        conn,
        ACTOR,
        "WINE",
        batch_code="B1",
        quantity=5,
        received_on="2026-09-25",
        expires_on="2026-10-05",
    )
    with pytest.raises(ConflictError):  # duplicate batch code
        concessions.add_batch(
            conn,
            ACTOR,
            "WINE",
            batch_code="B1",
            quantity=5,
            received_on="2026-09-26",
            expires_on="2026-10-06",
        )
    # Default batch cost falls back to the product cost.
    batch = concessions.list_batches(conn, "WINE")[0]
    assert batch["unit_cost_cents"] == 300
    repriced = concessions.set_product_price(conn, ACTOR, "WINE", price_cents=1_000)
    assert repriced["price_cents"] == 1_000
    with pytest.raises(NotFoundError):
        concessions.get_product(conn, "NOPE")


def test_fifo_sale_cost_and_discount(house: sqlite3.Connection) -> None:
    conn = house
    stock_wine(conn)
    concessions.add_product(
        conn,
        ACTOR,
        code="PROG",
        name="Programme",
        category="programme",
        price_cents=500,
        cost_cents=120,
    )
    concessions.add_batch(
        conn, ACTOR, "PROG", batch_code="P1", quantity=50, received_on="2026-09-25"
    )
    performance_id = add_performance(conn)  # 2022-10-01
    sale = concessions.sell(
        conn,
        ACTOR,
        items=[("WINE", 12), ("PROG", 2)],
        sold_on="2026-10-01",
        performance_id=performance_id,
        payment_method="card",
        discount_bp=1_000,
    )
    # Subtotal 12x900 + 2x500 = 11800; 10% off -> 10620.
    assert sale["subtotal_cents"] == 11_800
    assert sale["discount_cents"] == 1_180
    assert sale["total_cents"] == 10_620
    # FIFO cost: 10 @ 280 + 2 @ 320 + 2 @ 120 = 3680.
    assert sale["cost_cents"] == 3_680
    assert sale["margin_cents"] == 10_620 - 3_680
    batches = {
        b["batch_code"]: b for b in concessions.list_batches(conn, "WINE", include_empty=True)
    }
    assert batches["B1"]["quantity_remaining"] == 0
    assert batches["B2"]["quantity_remaining"] == 8
    assert concessions.get_product(conn, "WINE")["units_sold"] == 12


def test_insufficient_and_expired_stock_refused(house: sqlite3.Connection) -> None:
    conn = house
    stock_wine(conn)
    with pytest.raises(ConflictError):  # only 20 on hand
        concessions.sell(conn, ACTOR, items=[("WINE", 21)], sold_on="2026-10-01")
    # On 2022-10-06 batch B1 (expires 10-05) is unsellable: 10 left.
    with pytest.raises(ConflictError):
        concessions.sell(conn, ACTOR, items=[("WINE", 11)], sold_on="2026-10-06")
    sale = concessions.sell(conn, ACTOR, items=[("WINE", 10)], sold_on="2026-10-06")
    assert sale["cost_cents"] == 10 * 320  # drew only from B2
    stock = concessions.stock_report(conn, as_of="2026-10-06")
    wine = next(p for p in stock["products"] if p["code"] == "WINE")
    assert wine["on_hand"] == 10
    assert wine["sellable"] == 0
    assert wine["expired"] == 10
    assert wine["low_stock"] is True
    assert [p["code"] for p in stock["low_stock"]] == ["WINE"]


def test_comp_and_retired_and_refund(house: sqlite3.Connection) -> None:
    conn = house
    stock_wine(conn)
    comp = concessions.sell(
        conn, ACTOR, items=[("WINE", 2)], sold_on="2026-10-01", payment_method="comp"
    )
    assert comp["total_cents"] == 0
    assert comp["discount_cents"] == comp["subtotal_cents"]
    sale = concessions.sell(conn, ACTOR, items=[("WINE", 3)], sold_on="2026-10-01")
    assert concessions.get_product(conn, "WINE")["on_hand"] == 15
    refunded = concessions.refund_sale(
        conn, ACTOR, int(sale["id"]), refunded_on="2026-10-02", reason="Wrong order"
    )
    assert refunded["status"] == "refunded"
    assert concessions.get_product(conn, "WINE")["on_hand"] == 18  # restocked
    with pytest.raises(StateError):  # double refund
        concessions.refund_sale(conn, ACTOR, int(sale["id"]), refunded_on="2026-10-02")
    concessions.set_product_status(conn, ACTOR, "WINE", "retired")
    with pytest.raises(StateError):
        concessions.sell(conn, ACTOR, items=[("WINE", 1)], sold_on="2026-10-01")
    # Refunded sales leave the reports.
    period = concessions.period_report(conn, since="2026-10-01", until="2026-10-31")
    assert period["transactions"] == 1  # only the comp
    assert period["revenue_cents"] == 0


def test_wastage_fifo_and_named_batch(house: sqlite3.Connection) -> None:
    conn = house
    stock_wine(conn)
    result = concessions.record_wastage(
        conn, ACTOR, "WINE", quantity=4, reason="spoilage", recorded_on="2026-10-06"
    )
    assert result["wastage_cost_cents"] == 4 * 280  # oldest batch first
    assert result["on_hand"] == 16
    named = concessions.record_wastage(
        conn,
        ACTOR,
        "WINE",
        quantity=2,
        reason="breakage",
        recorded_on="2026-10-06",
        batch_code="B2",
    )
    assert named["wastage_cost_cents"] == 2 * 320
    with pytest.raises(ConflictError):
        concessions.record_wastage(
            conn, ACTOR, "WINE", quantity=99, reason="theft", recorded_on="2026-10-06"
        )
    records = concessions.list_wastage(conn, product_code="WINE")
    assert len(records) == 2
    period = concessions.period_report(conn, since="2026-10-01", until="2026-10-31")
    assert period["wastage_units"] == 6
    assert period["wastage_cost_cents"] == 4 * 280 + 2 * 320


def test_expiry_and_stock_valuation(house: sqlite3.Connection) -> None:
    conn = house
    stock_wine(conn)
    report = concessions.expiry_report(conn, as_of="2026-10-01", within_days=7)
    assert [b["batch_code"] for b in report["batches"]] == ["B1"]
    assert report["batches"][0]["days_left"] == 4
    assert report["batches"][0]["expired"] is False
    assert report["at_risk_value_cents"] == 10 * 280
    later = concessions.expiry_report(conn, as_of="2026-10-10", within_days=30)
    assert later["batches"][0]["expired"] is True
    stock = concessions.stock_report(conn, as_of="2026-10-01")
    assert stock["stock_value_cents"] == 10 * 280 + 10 * 320
    assert stock["valuation_by_category"][0]["category"] == "bar"


def test_reports_performance_production_best(house: sqlite3.Connection) -> None:
    conn = house
    stock_wine(conn)
    concessions.add_product(
        conn,
        ACTOR,
        code="PROG",
        name="Programme",
        category="programme",
        price_cents=500,
        cost_cents=120,
    )
    concessions.add_batch(
        conn, ACTOR, "PROG", batch_code="P1", quantity=50, received_on="2026-09-25"
    )
    perf1 = add_performance(conn, "2026-10-01T19:30")
    perf2 = add_performance(conn, "2026-10-02T19:30")
    concessions.sell(
        conn, ACTOR, items=[("WINE", 4), ("PROG", 6)], sold_on="2026-10-01", performance_id=perf1
    )
    concessions.sell(
        conn,
        ACTOR,
        items=[("WINE", 2), ("PROG", 1)],
        sold_on="2026-10-02",
        performance_id=perf2,
        payment_method="cash",
    )
    one = concessions.performance_report(conn, perf1)
    assert one["revenue_cents"] == 4 * 900 + 6 * 500
    assert one["units"] == 10
    assert {c["category"] for c in one["by_category"]} == {"bar", "programme"}
    production = concessions.production_report(conn, "HAMLET")
    assert production["transactions"] == 2
    assert len(production["performances"]) == 2
    assert production["revenue_cents"] == one["revenue_cents"] + 2 * 900 + 500
    payments = {p["payment_method"] for p in production["by_payment"]}
    assert payments == {"card", "cash"}
    best = concessions.best_sellers(conn, since="2026-10-01", until="2026-10-31")
    assert [b["product_code"] for b in best] == ["PROG", "WINE"]
    assert best[0]["units"] == 7
    assert best[0]["margin_cents"] == 7 * 500 - 7 * 120
    assert len(concessions.list_sales(conn, performance_id=perf1)) == 1


def test_concessions_cli(run: Callable[..., int], capsys: pytest.CaptureFixture[str]) -> None:
    assert (
        run(
            "concessions",
            "product-add",
            "WINE",
            "House red",
            "bar",
            "9",
            "--cost",
            "3",
            "--perishable",
            "--reorder-level",
            "6",
        )
        == 0
    )
    assert (
        run(
            "concessions",
            "batch-add",
            "WINE",
            "B1",
            "10",
            "2026-09-25",
            "--expires-on",
            "2026-10-05",
        )
        == 0
    )
    assert run("concessions", "product-list") == 0
    assert run("concessions", "batch-list", "WINE") == 0
    assert run("concessions", "sell", "WINE:2", "2026-10-01", "--discount-percent", "10") == 0
    assert run("concessions", "sale-list") == 0
    assert run("concessions", "stock", "2026-10-01") == 0
    assert run("concessions", "expiry", "2026-10-01") == 0
    assert run("concessions", "waste", "WINE", "1", "breakage", "2026-10-01") == 0
    assert run("concessions", "waste-list") == 0
    assert (
        run("concessions", "report", "period", "--since", "2026-10-01", "--until", "2026-10-31")
        == 0
    )
    assert (
        run("concessions", "report", "best", "--since", "2026-10-01", "--until", "2026-10-31") == 0
    )
    assert run("concessions", "sale-refund", "1", "2026-10-02") == 0
    out = capsys.readouterr().out
    assert "WINE" in out
    assert run("concessions", "sell", "WINE:1", "2026-10-01", actor=None) == 2
    assert run("concessions", "sell", "WINE", "2026-10-01") == 2
