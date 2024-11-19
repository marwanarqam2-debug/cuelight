"""Merchandise: products, stalls, stock, sales, refunds, counts, royalty."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable
from pathlib import Path

import pytest

from cuelight import merch, productions, venues
from cuelight.db import MIGRATIONS, SCHEMA_VERSION, connect, current_version
from cuelight.errors import ConflictError, NotFoundError, StateError, ValidationError
from tests.conftest import ACTOR


@pytest.fixture
def house(conn: sqlite3.Connection) -> sqlite3.Connection:
    venues.add_venue(conn, ACTOR, code="grand", name="Grand Theatre")
    productions.add_production(conn, ACTOR, code="hamlet", title="Hamlet", runtime_minutes=120)
    productions.set_production_status(conn, ACTOR, "HAMLET", "approved")
    merch.add_stall(conn, ACTOR, "GRAND", code="foyer", name="Foyer stall", float_cents=10_000)
    merch.add_stall(conn, ACTOR, "GRAND", code="circle", name="Circle stall")
    merch.add_product(
        conn,
        ACTOR,
        code="prog",
        name="Hamlet programme",
        category="programme",
        price_cents=600,
        cost_cents=150,
        production_code="HAMLET",
        royalty_bp=1000,
        reorder_level=5,
    )
    merch.set_product_status(conn, ACTOR, "PROG", "on_sale")
    merch.add_product(
        conn,
        ACTOR,
        code="shirt-m",
        name="Hamlet shirt",
        category="apparel",
        price_cents=2500,
        cost_cents=900,
        production_code="HAMLET",
        family_code="SHIRT",
        variant="M",
        royalty_bp=500,
        tax_bp=2000,
    )
    merch.set_product_status(conn, ACTOR, "SHIRT-M", "on_sale")
    merch.deliver_stock(conn, ACTOR, "GRAND", "FOYER", "PROG", units=50, delivered_on="2026-08-01")
    merch.deliver_stock(
        conn, ACTOR, "GRAND", "FOYER", "SHIRT-M", units=20, delivered_on="2026-08-01"
    )
    return conn


def sell_prog(conn: sqlite3.Connection, units: int = 2, **overrides: object) -> dict:
    values: dict[str, object] = {
        "lines": [{"product_code": "PROG", "units": units}],
        "payment_method": "cash",
        "sold_at": "2026-08-14T19:00",
        "tendered_cents": 10_000,
    }
    values.update(overrides)
    return merch.sell(conn, ACTOR, "GRAND", "FOYER", **values)  # type: ignore[arg-type]


def test_product_lifecycle(house: sqlite3.Connection) -> None:
    product = merch.get_product(house, "PROG")
    assert product["total_units"] == 50
    assert product["margin_cents"] == 450
    with pytest.raises(ConflictError):
        merch.add_product(house, ACTOR, code="prog", name="dup", category="other", price_cents=100)
    with pytest.raises(StateError):  # stock still held
        merch.set_product_status(house, ACTOR, "PROG", "discontinued")
    merch.set_product_price(house, ACTOR, "PROG", 700)
    assert merch.get_product(house, "PROG")["price_cents"] == 700
    merch.set_product_price(house, ACTOR, "PROG", 600)
    assert len(merch.list_products(house, production_code="HAMLET")) == 2
    with pytest.raises(NotFoundError):
        merch.get_product(house, "ZZ")


def test_stock_moves_and_write_off(house: sqlite3.Connection) -> None:
    moved = merch.transfer_stock(
        house, ACTOR, "GRAND", "FOYER", "CIRCLE", "PROG", units=10, moved_on="2026-08-02"
    )
    assert moved["source_on_hand"] == 40
    assert moved["target_on_hand"] == 10
    with pytest.raises(ConflictError):  # more than the shelf
        merch.transfer_stock(
            house,
            ACTOR,
            "GRAND",
            "CIRCLE",
            "FOYER",
            "PROG",
            units=99,
            moved_on="2026-08-02",
        )
    with pytest.raises(StateError):  # approver is the actor
        merch.write_off_stock(
            house,
            ACTOR,
            "GRAND",
            "FOYER",
            "PROG",
            units=1,
            written_off_on="2026-08-03",
            reason="water damage",
            approver=ACTOR,
        )
    written = merch.write_off_stock(
        house,
        ACTOR,
        "GRAND",
        "FOYER",
        "PROG",
        units=2,
        written_off_on="2026-08-03",
        reason="water damage",
        approver="House Manager",
    )
    assert written["on_hand"] == 38
    assert written["value_cents"] == 300
    kinds = [m["kind"] for m in merch.list_movements(house, product_code="PROG")]
    assert kinds == ["delivery", "transfer_out", "transfer_in", "write_off"]


def test_cash_sale_discount_royalty_tax(house: sqlite3.Connection) -> None:
    sale = merch.sell(
        house,
        ACTOR,
        "GRAND",
        "FOYER",
        lines=[
            {"product_code": "PROG", "units": 2},
            {"product_code": "SHIRT-M", "units": 1, "discount_bp": 1000},
        ],
        payment_method="cash",
        sold_at="2026-08-14T19:00",
        tendered_cents=5000,
    )
    # 2x600 + 2500*0.9 = 1200 + 2250
    assert sale["total_cents"] == 3450
    assert sale["change_cents"] == 1550
    lines = {line["product_code"]: line for line in sale["lines"]}
    assert lines["PROG"]["royalty_cents"] == 120  # 10% of 1200
    assert lines["SHIRT-M"]["discount_cents"] == 250
    assert lines["SHIRT-M"]["royalty_cents"] == 113  # 5% of 2250, half up
    assert lines["SHIRT-M"]["tax_cents"] == 450  # 20% of 2250
    shelf = {
        row["product_code"]: row["units"] for row in merch.stall_stock(house, "GRAND", "FOYER")
    }
    assert shelf == {"PROG": 48, "SHIRT-M": 19}
    with pytest.raises(ValidationError):  # under-tendered
        sell_prog(house, tendered_cents=100)
    with pytest.raises(ValidationError):  # duplicate line
        merch.sell(
            house,
            ACTOR,
            "GRAND",
            "FOYER",
            lines=[{"product_code": "PROG", "units": 1}, {"product_code": "PROG", "units": 1}],
            payment_method="card",
            sold_at="2026-08-14T19:05",
        )
    with pytest.raises(ConflictError):  # oversell
        sell_prog(house, units=999, payment_method="card")


def test_draft_and_withdrawn_cannot_sell(house: sqlite3.Connection) -> None:
    merch.add_product(
        house, ACTOR, code="poster", name="Poster", category="poster", price_cents=1200
    )
    merch.deliver_stock(
        house, ACTOR, "GRAND", "FOYER", "POSTER", units=5, delivered_on="2026-08-01"
    )
    with pytest.raises(StateError):  # still draft
        merch.sell(
            house,
            ACTOR,
            "GRAND",
            "FOYER",
            lines=[{"product_code": "POSTER", "units": 1}],
            payment_method="card",
            sold_at="2026-08-14T19:00",
        )
    merch.set_product_status(house, ACTOR, "POSTER", "on_sale")
    merch.set_product_status(house, ACTOR, "POSTER", "withdrawn")
    with pytest.raises(StateError):
        merch.sell(
            house,
            ACTOR,
            "GRAND",
            "FOYER",
            lines=[{"product_code": "POSTER", "units": 1}],
            payment_method="card",
            sold_at="2026-08-14T19:00",
        )


def test_comp_sale_rules(house: sqlite3.Connection) -> None:
    with pytest.raises(ValidationError):  # no reason
        sell_prog(house, payment_method="comp", tendered_cents=0)
    with pytest.raises(StateError):  # authoriser is seller (actor)
        sell_prog(
            house,
            payment_method="comp",
            tendered_cents=0,
            comp_reason="press",
            comp_authoriser=ACTOR,
        )
    sale = sell_prog(
        house,
        payment_method="comp",
        tendered_cents=0,
        comp_reason="press night",
        comp_authoriser="Producer",
    )
    assert sale["total_cents"] == 1200
    assert sale["tendered_cents"] == 0
    with pytest.raises(StateError):  # comps cannot refund
        merch.refund_line(house, ACTOR, sale["id"], "PROG", units=1, refunded_on="2026-08-15")


def test_refunds_partial_full_and_damaged(house: sqlite3.Connection) -> None:
    sale = sell_prog(house, units=4)  # 2400, royalty 240
    first = merch.refund_line(
        house, ACTOR, sale["id"], "PROG", units=1, refunded_on="2026-08-15", reason="changed mind"
    )
    assert first["refund_cents"] == 600
    assert first["royalty_reversed_cents"] == 60
    assert first["sale_status"] == "part_refunded"
    shelf = {
        row["product_code"]: row["units"] for row in merch.stall_stock(house, "GRAND", "FOYER")
    }
    assert shelf["PROG"] == 47  # 50 - 4 + 1
    with pytest.raises(ConflictError):  # only 3 remain
        merch.refund_line(house, ACTOR, sale["id"], "PROG", units=4, refunded_on="2026-08-15")
    rest = merch.refund_line(
        house, ACTOR, sale["id"], "PROG", units=3, refunded_on="2026-08-16", damaged=True
    )
    assert rest["refund_cents"] == 1800
    assert rest["sale_status"] == "refunded"
    shelf = {
        row["product_code"]: row["units"] for row in merch.stall_stock(house, "GRAND", "FOYER")
    }
    assert shelf["PROG"] == 47  # damaged units do not return
    with pytest.raises(StateError):
        merch.refund_line(house, ACTOR, sale["id"], "PROG", units=1, refunded_on="2026-08-17")


def test_void_sale(house: sqlite3.Connection) -> None:
    sale = sell_prog(house, units=3)
    with pytest.raises(StateError):  # authoriser is seller
        merch.void_sale(house, ACTOR, sale["id"], reason="mis-key", authoriser=ACTOR)
    voided = merch.void_sale(house, ACTOR, sale["id"], reason="mis-key", authoriser="House Manager")
    assert voided["status"] == "void"
    shelf = {
        row["product_code"]: row["units"] for row in merch.stall_stock(house, "GRAND", "FOYER")
    }
    assert shelf["PROG"] == 50
    margin = merch.margin_report(house)
    prog = next(p for p in margin["products"] if p["product_code"] == "PROG")
    assert prog["units_kept"] == 0
    assert prog["net_kept_cents"] == 0


def test_stock_count_variance_and_posting(house: sqlite3.Connection) -> None:
    count = merch.start_count(
        house, ACTOR, "GRAND", "FOYER", counted_on="2026-08-31", counted_by="Counter"
    )
    assert len(count["lines"]) == 2
    with pytest.raises(ConflictError):  # one open count per stall
        merch.start_count(
            house, ACTOR, "GRAND", "FOYER", counted_on="2026-08-31", counted_by="Other"
        )
    updated = merch.record_count_line(house, ACTOR, count["id"], "PROG", counted_units=47)
    assert updated["variance_units"] == -3
    assert updated["variance_value_cents"] == -450
    with pytest.raises(StateError):  # counter cannot approve
        merch.post_count(house, ACTOR, count["id"], approved_by="Counter")
    posted = merch.post_count(house, ACTOR, count["id"], approved_by="House Manager")
    assert posted["status"] == "posted"
    shelf = {
        row["product_code"]: row["units"] for row in merch.stall_stock(house, "GRAND", "FOYER")
    }
    assert shelf["PROG"] == 47
    kinds = [m["kind"] for m in merch.list_movements(house, product_code="PROG")]
    assert kinds[-1] == "count_adjustment"


def test_takings_margin_royalty_reports(house: sqlite3.Connection) -> None:
    sell_prog(house, units=2)  # cash 1200
    merch.sell(
        house,
        ACTOR,
        "GRAND",
        "FOYER",
        lines=[{"product_code": "SHIRT-M", "units": 2}],
        payment_method="card",
        sold_at="2026-08-14T21:30",
    )
    takings = merch.takings_report(house, "GRAND", "FOYER", on="2026-08-14")
    assert takings["by_method"]["cash"]["total_cents"] == 1200
    assert takings["by_method"]["card"]["total_cents"] == 5000
    assert takings["expected_cash_cents"] == 10_000 + 1200
    royalty = merch.royalty_report(house)
    # prog 10% of 1200 = 120; shirts 5% of 5000 = 250
    assert royalty["due_cents"] == 370
    with pytest.raises(ConflictError):  # overpay
        merch.settle_royalty(
            house, ACTOR, "HAMLET", amount_cents=371, settled_on="2026-09-01", reference="PAY-1"
        )
    settled = merch.settle_royalty(
        house, ACTOR, "HAMLET", amount_cents=370, settled_on="2026-09-01", reference="PAY-1"
    )
    assert settled["due_after_cents"] == 0
    margin = merch.margin_report(house)
    shirt = next(p for p in margin["products"] if p["product_code"] == "SHIRT-M")
    # net 5000 - royalty 250 - tax 1000 - cost 1800
    assert shirt["margin_cents"] == 1950
    low = merch.low_stock_report(house)
    assert low["count"] == 0
    merch.sell(
        house,
        ACTOR,
        "GRAND",
        "FOYER",
        lines=[{"product_code": "PROG", "units": 44}],
        payment_method="card",
        sold_at="2026-08-15T19:00",
    )
    low = merch.low_stock_report(house)
    assert low["count"] == 1  # 4 left, reorder at 5


def test_cli_round_trip(run: Callable[..., int], capsys: pytest.CaptureFixture[str]) -> None:
    assert run("venue", "add", "grand", "Grand Theatre") == 0
    assert run("production", "add", "hamlet", "Hamlet") == 0
    assert run("production", "status", "HAMLET", "approved") == 0
    assert run("merch", "stall-add", "GRAND", "foyer", "Foyer", "--float", "100") == 0
    assert (
        run(
            "merch",
            "product-add",
            "prog",
            "Programme",
            "programme",
            "6",
            "--cost",
            "1.50",
            "--production",
            "HAMLET",
            "--royalty-percent",
            "10",
        )
        == 0
    )
    assert run("merch", "product-status", "PROG", "on_sale") == 0
    assert run("merch", "deliver", "GRAND", "FOYER", "PROG", "50", "2026-08-01") == 0
    assert (
        run(
            "merch",
            "sell",
            "GRAND",
            "FOYER",
            "cash",
            "2026-08-14T19:00",
            "PROG:2",
            "--tendered",
            "20",
        )
        == 0
    )
    out = capsys.readouterr().out
    assert "Sale 1" in out
    assert run("merch", "takings", "GRAND", "FOYER", "2026-08-14") == 0
    assert run("merch", "royalty") == 1  # royalty due
    assert run("merch", "refund", "1", "PROG", "1", "2026-08-15") == 0
    assert run("merch", "margin") == 0
    assert run("merch", "stock", "GRAND", "FOYER") == 0


def test_migration_and_export(house: sqlite3.Connection, tmp_path: Path) -> None:
    assert SCHEMA_VERSION >= 64
    assert [n for n, _ in MIGRATIONS] == sorted(n for n, _ in MIGRATIONS)
    conn = connect(tmp_path / "fresh.db")
    try:
        assert current_version(conn) == SCHEMA_VERSION
        tables = {
            row[0]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            ).fetchall()
        }
        assert {
            "merch_products",
            "merch_stalls",
            "merch_stock",
            "merch_sales",
            "merch_sale_lines",
            "merch_refunds",
            "merch_counts",
        } <= tables
    finally:
        conn.close()
    from cuelight import portability

    sell_prog(house)
    target = tmp_path / "export.json"
    result = portability.export_to_file(house, ACTOR, target)
    payload = json.loads(target.read_text())
    assert result["counts"]["merch_products"] == 2
    assert payload["tables"]["merch_sales"][0]["total_cents"] == 1200
