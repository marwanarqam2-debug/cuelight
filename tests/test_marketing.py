"""Marketing: campaign budgets, promo maths, reviews, ROI reports."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable

import pytest

from cuelight import marketing
from cuelight.errors import ConflictError, NotFoundError, StateError, ValidationError
from tests.conftest import ACTOR
from tests.test_show import make_house


def make_campaign(conn: sqlite3.Connection, **overrides: object) -> dict:
    kwargs: dict = {
        "code": "HAMLET-PUSH",
        "title": "Hamlet autumn push",
        "budget_cents": 200_000,
        "starts_on": "2026-09-01",
        "ends_on": "2026-11-30",
        "production_code": "HAMLET",
    }
    kwargs.update(overrides)
    return marketing.add_campaign(conn, ACTOR, **kwargs)


def active_campaign(conn: sqlite3.Connection, **overrides: object) -> dict:
    campaign = make_campaign(conn, **overrides)
    return marketing.set_campaign_status(conn, ACTOR, str(campaign["code"]), "active")


def test_campaign_lifecycle_and_budget(conn: sqlite3.Connection) -> None:
    make_house(conn)
    campaign = make_campaign(conn)
    assert campaign["status"] == "draft"
    assert campaign["budget_remaining_cents"] == 200_000
    with pytest.raises(ConflictError):
        make_campaign(conn)
    with pytest.raises(StateError):
        marketing.set_campaign_status(conn, ACTOR, "HAMLET-PUSH", "completed")
    marketing.set_campaign_status(conn, ACTOR, "HAMLET-PUSH", "active")
    campaign = marketing.add_spend(
        conn,
        ACTOR,
        "HAMLET-PUSH",
        channel="outdoor",
        amount_cents=120_000,
        spent_on="2026-09-05",
        description="Bus shelters",
    )
    assert campaign["spend_cents"] == 120_000
    assert campaign["budget_remaining_cents"] == 80_000
    with pytest.raises(ConflictError):  # over budget
        marketing.add_spend(
            conn,
            ACTOR,
            "HAMLET-PUSH",
            channel="print",
            amount_cents=80_001,
            spent_on="2026-09-06",
        )
    with pytest.raises(ValidationError):
        marketing.add_spend(
            conn,
            ACTOR,
            "HAMLET-PUSH",
            channel="skywriting",
            amount_cents=100,
            spent_on="2026-09-06",
        )
    assert len(marketing.list_spend(conn, "HAMLET-PUSH")) == 1
    marketing.set_campaign_status(conn, ACTOR, "HAMLET-PUSH", "completed")
    with pytest.raises(StateError):  # spend closed
        marketing.add_spend(
            conn,
            ACTOR,
            "HAMLET-PUSH",
            channel="print",
            amount_cents=100,
            spent_on="2026-12-01",
        )
    assert marketing.list_campaigns(conn, status="completed")
    with pytest.raises(NotFoundError):
        marketing.get_campaign(conn, "NOPE")


def test_promo_percent_cap_and_attribution(conn: sqlite3.Connection) -> None:
    make_house(conn)
    active_campaign(conn)
    marketing.add_spend(
        conn,
        ACTOR,
        "HAMLET-PUSH",
        channel="social",
        amount_cents=50_000,
        spent_on="2026-09-05",
    )
    promo = marketing.add_promo(
        conn,
        ACTOR,
        code="EARLY20",
        discount_kind="percent",
        discount_bp=2000,
        cap_cents=3_000,
        campaign_code="HAMLET-PUSH",
        production_code="HAMLET",
        valid_from="2026-09-01",
        valid_until="2026-10-31",
        max_redemptions=2,
        min_basket_cents=5_000,
    )
    assert promo["redemptions_remaining"] == 2
    result = marketing.redeem_promo(
        conn,
        ACTOR,
        "EARLY20",
        basket_cents=10_000,
        redeemed_on="2026-09-10",
        production_code="HAMLET",
        order_reference="ORD-1",
    )
    assert result["discount_cents"] == 2_000  # 20% of $100, under cap
    assert result["payable_cents"] == 8_000
    result = marketing.redeem_promo(
        conn, ACTOR, "EARLY20", basket_cents=100_000, redeemed_on="2026-09-11"
    )
    assert result["discount_cents"] == 3_000  # cap bites
    with pytest.raises(ConflictError):  # limit reached
        marketing.redeem_promo(
            conn, ACTOR, "EARLY20", basket_cents=10_000, redeemed_on="2026-09-12"
        )
    campaign = marketing.get_campaign(conn, "HAMLET-PUSH")
    assert campaign["redemptions"] == 2
    assert campaign["attributed_cents"] == 110_000
    assert campaign["discount_cents"] == 5_000
    assert campaign["net_cents"] == 110_000 - 5_000 - 50_000
    assert campaign["cost_per_redemption_cents"] == 25_000
    assert campaign["return_on_spend"] == 2.2


def test_promo_fixed_window_and_rules(conn: sqlite3.Connection) -> None:
    make_house(conn)
    marketing.add_promo(
        conn,
        ACTOR,
        code="TENOFF",
        discount_kind="fixed",
        discount_cents=1_000,
        valid_from="2026-10-01",
        valid_until="2026-10-31",
        min_basket_cents=2_500,
    )
    with pytest.raises(StateError):  # not started
        marketing.redeem_promo(conn, ACTOR, "TENOFF", basket_cents=5_000, redeemed_on="2026-09-15")
    with pytest.raises(StateError):  # expired
        marketing.redeem_promo(conn, ACTOR, "TENOFF", basket_cents=5_000, redeemed_on="2026-11-15")
    with pytest.raises(ConflictError):  # basket too small
        marketing.redeem_promo(conn, ACTOR, "TENOFF", basket_cents=2_000, redeemed_on="2026-10-15")
    result = marketing.redeem_promo(
        conn, ACTOR, "TENOFF", basket_cents=2_500, redeemed_on="2026-10-15"
    )
    assert result["discount_cents"] == 1_000
    assert result["payable_cents"] == 1_500
    marketing.set_promo_status(conn, ACTOR, "TENOFF", "retired")
    with pytest.raises(StateError):
        marketing.redeem_promo(conn, ACTOR, "TENOFF", basket_cents=5_000, redeemed_on="2026-10-16")
    with pytest.raises(ConflictError):
        marketing.add_promo(conn, ACTOR, code="TENOFF", discount_kind="fixed", discount_cents=500)
    with pytest.raises(ValidationError):  # percent needs a rate
        marketing.add_promo(conn, ACTOR, code="ZERO", discount_kind="percent")
    with pytest.raises(NotFoundError):
        marketing.get_promo(conn, "NOPE")


def test_promo_wrong_production_and_basket_floor(conn: sqlite3.Connection) -> None:
    make_house(conn)
    marketing.add_promo(
        conn,
        ACTOR,
        code="BIG",
        discount_kind="fixed",
        discount_cents=50_000,
        production_code="HAMLET",
    )
    with pytest.raises(ConflictError):
        marketing.redeem_promo(
            conn,
            ACTOR,
            "BIG",
            basket_cents=10_000,
            redeemed_on="2026-10-01",
            production_code="MACBETH",
        )
    # Discount never exceeds the basket.
    result = marketing.redeem_promo(
        conn, ACTOR, "BIG", basket_cents=10_000, redeemed_on="2026-10-01"
    )
    assert result["discount_cents"] == 10_000
    assert result["payable_cents"] == 0
    assert marketing.list_promos(conn)[0]["code"] == "BIG"


def test_reviews_and_summary(conn: sqlite3.Connection) -> None:
    make_house(conn)
    marketing.add_review(
        conn,
        ACTOR,
        production_code="HAMLET",
        outlet="The Gazette",
        stars=4.5,
        published_on="2026-10-03",
        critic="Ada Critic",
        quote="A triumph",
    )
    marketing.add_review(
        conn,
        ACTOR,
        production_code="HAMLET",
        outlet="City Post",
        stars=3.0,
        published_on="2026-10-04",
    )
    marketing.add_review(
        conn,
        ACTOR,
        production_code="HAMLET",
        outlet="Arts Weekly",
        stars=5.0,
        published_on="2026-10-05",
    )
    summary = marketing.review_summary(conn, "HAMLET")
    assert summary["reviews"] == 3
    assert summary["average_stars"] == 4.17
    assert summary["four_star_plus"] == 2
    assert summary["four_star_percent"] == 66.7
    reviews = marketing.list_reviews(conn, production_code="HAMLET")
    assert [r["stars"] for r in reviews] == [5.0, 4.5, 3.0]
    with pytest.raises(ValidationError):  # quarter stars not allowed
        marketing.add_review(
            conn,
            ACTOR,
            production_code="HAMLET",
            outlet="Blog",
            stars=4.25,
            published_on="2026-10-06",
        )
    with pytest.raises(ValidationError):
        marketing.add_review(
            conn,
            ACTOR,
            production_code="HAMLET",
            outlet="Blog",
            stars=6.0,
            published_on="2026-10-06",
        )


def test_channel_and_performance_reports(conn: sqlite3.Connection) -> None:
    make_house(conn)
    active_campaign(conn)
    active_campaign(
        conn, code="HOUSE", title="House brand", budget_cents=50_000, production_code=None
    )
    marketing.add_spend(
        conn,
        ACTOR,
        "HAMLET-PUSH",
        channel="social",
        amount_cents=30_000,
        spent_on="2026-09-05",
    )
    marketing.add_spend(
        conn,
        ACTOR,
        "HAMLET-PUSH",
        channel="print",
        amount_cents=10_000,
        spent_on="2026-09-06",
    )
    marketing.add_spend(
        conn,
        ACTOR,
        "HOUSE",
        channel="social",
        amount_cents=10_000,
        spent_on="2026-10-01",
    )
    report = marketing.channel_report(conn, since="2026-09-01", until="2026-09-30")
    assert report["total_spend_cents"] == 40_000
    social = next(c for c in report["channels"] if c["channel"] == "social")
    assert social["share_percent"] == 75.0
    with pytest.raises(ValidationError):
        marketing.channel_report(conn, since="2026-10-01", until="2026-09-01")
    performance = marketing.performance_report(conn)
    assert performance["total_spend_cents"] == 50_000
    assert performance["campaigns"][0]["code"] == "HOUSE"  # least negative net


def test_cli_marketing_flow(run: Callable[..., int], capsys: pytest.CaptureFixture[str]) -> None:
    assert (
        run(
            "marketing",
            "campaign-add",
            "PUSH",
            "Autumn push",
            "2000",
            "2026-09-01",
            "2026-11-30",
        )
        == 0
    )
    assert run("marketing", "campaign-status", "PUSH", "active") == 0
    assert run("marketing", "spend-add", "PUSH", "social", "500", "2026-09-05") == 0
    assert run("marketing", "spend-list", "PUSH") == 0
    assert (
        run(
            "marketing",
            "promo-add",
            "EARLY20",
            "--percent",
            "20",
            "--cap",
            "30",
            "--campaign",
            "PUSH",
            "--valid-from",
            "2026-09-01",
            "--valid-until",
            "2026-10-31",
            "--max-redemptions",
            "10",
        )
        == 0
    )
    assert run("marketing", "promo-add", "BAD") == 2
    assert run("marketing", "promo-redeem", "EARLY20", "100", "2026-09-10") == 0
    out = capsys.readouterr().out
    assert "Discount $20.00" in out
    assert run("marketing", "promo-list", "--campaign", "PUSH") == 0
    assert run("marketing", "campaign-list", "--status", "active") == 0
    assert run("marketing", "report", "performance") == 0
    assert (
        run("marketing", "report", "channels", "--since", "2026-09-01", "--until", "2026-09-30")
        == 0
    )
    assert run("marketing", "report", "channels") == 2
    assert run("marketing", "promo-status", "EARLY20", "retired") == 0
    capsys.readouterr()
