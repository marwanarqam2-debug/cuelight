"""Fundraising: donors, tiers, campaigns, gift aid, pledges, sponsors."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable

import pytest

from cuelight import giving
from cuelight.errors import ConflictError, NotFoundError, StateError, ValidationError
from tests.conftest import ACTOR
from tests.test_show import make_house


def make_donor(conn: sqlite3.Connection, **overrides: object) -> dict:
    kwargs: dict = {
        "code": "PATRON-1",
        "name": "Pat Patron",
        "kind": "individual",
        "email": "pat@example.com",
    }
    kwargs.update(overrides)
    return giving.add_donor(conn, ACTOR, **kwargs)


def open_campaign(conn: sqlite3.Connection, **overrides: object) -> dict:
    kwargs: dict = {
        "code": "ROOF",
        "title": "Raise the roof",
        "target_cents": 1_000_000,
        "starts_on": "2026-09-01",
        "ends_on": "2026-12-31",
    }
    kwargs.update(overrides)
    campaign = giving.add_campaign(conn, ACTOR, **kwargs)
    return giving.set_campaign_status(conn, ACTOR, str(campaign["code"]), "open")


def test_donor_rules_and_tiers(conn: sqlite3.Connection) -> None:
    make_house(conn)
    donor = make_donor(conn)
    assert donor["tier"] == "supporter"
    assert donor["lifetime_cents"] == 0
    with pytest.raises(ConflictError):
        make_donor(conn)
    with pytest.raises(ValidationError):
        make_donor(conn, code="X", kind="alien")
    with pytest.raises(NotFoundError):
        giving.get_donor(conn, "NOPE")
    assert giving.tier_for(0) == "supporter"
    assert giving.tier_for(9_999) == "supporter"
    assert giving.tier_for(10_000) == "friend"
    assert giving.tier_for(50_000) == "patron"
    assert giving.tier_for(250_000) == "benefactor"
    assert giving.tier_for(1_000_000) == "founder"


def test_campaign_lifecycle_and_progress(conn: sqlite3.Connection) -> None:
    make_house(conn)
    make_donor(conn)
    campaign = giving.add_campaign(
        conn,
        ACTOR,
        code="ROOF",
        title="Raise the roof",
        target_cents=100_000,
        starts_on="2026-09-01",
        ends_on="2026-12-31",
        production_code="HAMLET",
    )
    assert campaign["status"] == "draft"
    with pytest.raises(StateError):  # draft accepts no money
        giving.add_donation(
            conn,
            ACTOR,
            donor_code="PATRON-1",
            amount_cents=1_000,
            given_on="2026-09-05",
            campaign_code="ROOF",
        )
    with pytest.raises(StateError):  # cannot skip open
        giving.set_campaign_status(conn, ACTOR, "ROOF", "closed")
    giving.set_campaign_status(conn, ACTOR, "ROOF", "open")
    giving.add_donation(
        conn,
        ACTOR,
        donor_code="PATRON-1",
        amount_cents=25_000,
        given_on="2026-09-05",
        campaign_code="ROOF",
    )
    campaign = giving.get_campaign(conn, "ROOF")
    assert campaign["raised_cents"] == 25_000
    assert campaign["percent_of_target"] == 25.0
    assert campaign["remaining_cents"] == 75_000
    giving.set_campaign_status(conn, ACTOR, "ROOF", "closed")
    with pytest.raises(StateError):
        giving.add_pledge(
            conn,
            ACTOR,
            donor_code="PATRON-1",
            total_cents=1_200,
            instalments=12,
            starts_on="2026-10-01",
            campaign_code="ROOF",
        )
    assert [c["code"] for c in giving.list_campaigns(conn, status="closed")] == ["ROOF"]
    with pytest.raises(ValidationError):  # inverted window
        giving.add_campaign(
            conn,
            ACTOR,
            code="BAD",
            title="x",
            target_cents=100,
            starts_on="2026-12-31",
            ends_on="2026-09-01",
        )
    with pytest.raises(ConflictError):
        giving.add_campaign(
            conn,
            ACTOR,
            code="ROOF",
            title="again",
            target_cents=100,
            starts_on="2026-09-01",
            ends_on="2026-12-31",
        )


def test_donation_gift_aid_anonymity_and_refund(conn: sqlite3.Connection) -> None:
    make_house(conn)
    make_donor(conn, anonymous_default=True)
    open_campaign(conn)
    donation = giving.add_donation(
        conn,
        ACTOR,
        donor_code="PATRON-1",
        amount_cents=40_000,
        given_on="2026-09-10",
        campaign_code="ROOF",
        gift_aid=True,
    )
    assert donation["reclaim_cents"] == 10_000  # 25% reclaim
    assert donation["anonymous"] == 1  # donor default honoured
    plain = giving.add_donation(
        conn,
        ACTOR,
        donor_code="PATRON-1",
        amount_cents=10_000,
        given_on="2026-09-11",
        anonymous=False,
    )
    assert plain["reclaim_cents"] == 0
    assert plain["anonymous"] == 0
    donor = giving.get_donor(conn, "PATRON-1")
    assert donor["lifetime_cents"] == 50_000
    assert donor["tier"] == "patron"
    assert donor["last_gift_on"] == "2026-09-11"

    report = giving.reclaim_report(conn, since="2026-09-01", until="2026-09-30")
    assert report["donation_count"] == 1
    assert report["gifted_cents"] == 40_000
    assert report["reclaim_cents"] == 10_000
    with pytest.raises(ValidationError):
        giving.reclaim_report(conn, since="2026-10-01", until="2026-09-01")

    refunded = giving.refund_donation(conn, ACTOR, int(donation["id"]), reason="Donor changed mind")
    assert refunded["status"] == "refunded"
    with pytest.raises(StateError):
        giving.refund_donation(conn, ACTOR, int(donation["id"]), reason="again")
    donor = giving.get_donor(conn, "PATRON-1")
    assert donor["lifetime_cents"] == 10_000
    assert donor["tier"] == "friend"
    report = giving.reclaim_report(conn, since="2026-09-01", until="2026-09-30")
    assert report["reclaim_cents"] == 0
    assert len(giving.list_donations(conn, donor_code="PATRON-1")) == 2
    assert len(giving.list_donations(conn, since="2026-09-11")) == 1


def test_pledge_schedule_payments_and_arrears(conn: sqlite3.Connection) -> None:
    make_house(conn)
    make_donor(conn)
    open_campaign(conn)
    pledge = giving.add_pledge(
        conn,
        ACTOR,
        donor_code="PATRON-1",
        total_cents=10_001,
        instalments=4,
        starts_on="2026-01-31",
        frequency="quarterly",
        campaign_code="ROOF",
    )
    schedule = pledge["schedule"]
    # Remainder cents ride on the first instalment; quarter ends clamp.
    assert [s["amount_cents"] for s in schedule] == [2_501, 2_500, 2_500, 2_500]
    assert [s["due_on"] for s in schedule] == [
        "2026-01-31",
        "2026-04-30",
        "2026-07-31",
        "2026-10-31",
    ]
    pledge_id = int(pledge["id"])
    pledge = giving.pay_pledge(conn, ACTOR, pledge_id, amount_cents=2_501, paid_on="2026-02-01")
    assert pledge["schedule"][0]["covered"] is True
    assert pledge["schedule"][1]["covered"] is False
    view = giving.get_pledge(conn, pledge_id, as_of="2026-08-01")
    assert view["due_cents"] == 7_501
    assert view["arrears_cents"] == 5_000
    report = giving.arrears_report(conn, as_of="2026-08-01")
    assert report["total_arrears_cents"] == 5_000
    with pytest.raises(ConflictError):
        giving.pay_pledge(conn, ACTOR, pledge_id, amount_cents=99_999, paid_on="2026-08-02")
    pledge = giving.pay_pledge(conn, ACTOR, pledge_id, amount_cents=7_500, paid_on="2026-08-02")
    assert pledge["status"] == "fulfilled"
    assert pledge["balance_cents"] == 0
    with pytest.raises(StateError):
        giving.pay_pledge(conn, ACTOR, pledge_id, amount_cents=1, paid_on="2026-08-03")
    campaign = giving.get_campaign(conn, "ROOF")
    assert campaign["pledge_paid_cents"] == 10_001
    donor = giving.get_donor(conn, "PATRON-1")
    assert donor["pledge_paid_cents"] == 10_001


def test_pledge_cancel_and_validation(conn: sqlite3.Connection) -> None:
    make_house(conn)
    make_donor(conn)
    with pytest.raises(ValidationError):  # instalment under a cent
        giving.add_pledge(
            conn,
            ACTOR,
            donor_code="PATRON-1",
            total_cents=5,
            instalments=12,
            starts_on="2026-10-01",
        )
    pledge = giving.add_pledge(
        conn,
        ACTOR,
        donor_code="PATRON-1",
        total_cents=12_000,
        instalments=12,
        starts_on="2026-10-01",
    )
    giving.pay_pledge(conn, ACTOR, int(pledge["id"]), amount_cents=1_000, paid_on="2026-10-01")
    cancelled = giving.cancel_pledge(conn, ACTOR, int(pledge["id"]), reason="Donor moved abroad")
    assert cancelled["status"] == "cancelled"
    assert cancelled["paid_cents"] == 1_000  # paid money stays given
    with pytest.raises(StateError):
        giving.cancel_pledge(conn, ACTOR, int(pledge["id"]), reason="again")
    assert giving.list_pledges(conn, donor_code="PATRON-1", status="cancelled")


def test_sponsorship_lifecycle(conn: sqlite3.Connection) -> None:
    make_house(conn)
    make_donor(conn, code="ACME-FDN", name="Acme Foundation", kind="foundation")
    sponsorship = giving.add_sponsorship(
        conn,
        ACTOR,
        donor_code="ACME-FDN",
        production_code="HAMLET",
        amount_cents=500_000,
        benefits="Logo in programme, 10 tickets",
        starts_on="2026-09-01",
        ends_on="2026-12-31",
    )
    sid = int(sponsorship["id"])
    assert sponsorship["status"] == "proposed"
    with pytest.raises(StateError):  # proposed takes no money
        giving.pay_sponsorship(conn, ACTOR, sid, amount_cents=1_000, paid_on="2026-09-02")
    with pytest.raises(StateError):  # cannot skip agreed
        giving.set_sponsorship_status(conn, ACTOR, sid, "active")
    giving.set_sponsorship_status(conn, ACTOR, sid, "agreed")
    giving.pay_sponsorship(conn, ACTOR, sid, amount_cents=200_000, paid_on="2026-09-02")
    giving.set_sponsorship_status(conn, ACTOR, sid, "active")
    with pytest.raises(StateError):  # not paid in full
        giving.set_sponsorship_status(conn, ACTOR, sid, "fulfilled")
    with pytest.raises(ConflictError):
        giving.pay_sponsorship(conn, ACTOR, sid, amount_cents=300_001, paid_on="2026-09-03")
    giving.pay_sponsorship(conn, ACTOR, sid, amount_cents=300_000, paid_on="2026-09-03")
    done = giving.set_sponsorship_status(conn, ACTOR, sid, "fulfilled")
    assert done["balance_cents"] == 0
    donor = giving.get_donor(conn, "ACME-FDN")
    assert donor["sponsorship_paid_cents"] == 500_000
    assert donor["tier"] == "benefactor"
    assert giving.list_sponsorships(conn, production_code="HAMLET", status="fulfilled")
    with pytest.raises(NotFoundError):
        giving.get_sponsorship(conn, 9999)


def test_tier_and_top_donor_reports(conn: sqlite3.Connection) -> None:
    make_house(conn)
    make_donor(conn)
    make_donor(conn, code="SHY", name="Shy Giver", anonymous_default=True)
    make_donor(conn, code="SMALL", name="Small Giver")
    giving.add_donation(
        conn, ACTOR, donor_code="PATRON-1", amount_cents=60_000, given_on="2026-09-01"
    )
    giving.add_donation(conn, ACTOR, donor_code="SHY", amount_cents=300_000, given_on="2026-09-01")
    giving.add_donation(conn, ACTOR, donor_code="SMALL", amount_cents=500, given_on="2026-09-01")
    report = giving.tier_report(conn)
    by_tier = {t["tier"]: t for t in report["tiers"]}
    assert by_tier["benefactor"]["donors"] == 1
    assert by_tier["patron"]["donors"] == 1
    assert by_tier["supporter"]["donors"] == 1
    assert report["total_lifetime_cents"] == 360_500
    top = giving.top_donors(conn, limit=2)
    assert [d["code"] for d in top["donors"]] == ["SHY", "PATRON-1"]
    assert top["donors"][0]["name"] == "Anonymous"
    assert [d["code"] for d in giving.list_donors(conn, tier="patron")] == ["PATRON-1"]


def test_cli_giving_flow(run: Callable[..., int], capsys: pytest.CaptureFixture[str]) -> None:
    assert run("giving", "donor-add", "PATRON-1", "Pat Patron", "--email", "pat@example.com") == 0
    assert (
        run(
            "giving",
            "campaign-add",
            "ROOF",
            "Raise the roof",
            "10000",
            "2026-09-01",
            "2026-12-31",
        )
        == 0
    )
    assert run("giving", "campaign-status", "ROOF", "open") == 0
    assert (
        run(
            "giving",
            "donate",
            "PATRON-1",
            "400",
            "2026-09-10",
            "--campaign",
            "ROOF",
            "--gift-aid",
        )
        == 0
    )
    out = capsys.readouterr().out
    assert "$100.00" in out  # reclaim at 25%
    assert run("giving", "donor-list") == 0
    assert run("giving", "donor-show", "PATRON-1") == 0
    assert run("giving", "campaign-list", "--status", "open") == 0
    assert run("giving", "donation-list", "--campaign", "ROOF") == 0
    assert (
        run(
            "giving",
            "pledge-add",
            "PATRON-1",
            "120",
            "12",
            "2026-10-01",
            "--campaign",
            "ROOF",
        )
        == 0
    )
    assert run("giving", "pledge-show", "1", "--as-of", "2026-12-01") == 0
    assert run("giving", "pledge-pay", "1", "10", "2026-10-01") == 0
    assert run("giving", "pledge-list", "--as-of", "2026-12-01") == 0
    assert run("giving", "report", "arrears", "--as-of", "2026-12-01") == 0
    assert run("giving", "report", "reclaim", "--since", "2026-09-01", "--until", "2026-09-30") == 0
    assert run("giving", "report", "tiers") == 0
    assert run("giving", "report", "top", "--limit", "5") == 0
    assert run("giving", "report", "reclaim") == 2
    assert run("giving", "report", "arrears") == 2
    assert run("giving", "pledge-cancel", "1", "Moved abroad") == 0
    assert run("giving", "donation-refund", "1", "Changed mind") == 0
    capsys.readouterr()
