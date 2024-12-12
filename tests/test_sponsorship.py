"""Sponsorship: sponsors, packages, agreements, benefits, money, reports."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable
from pathlib import Path

import pytest

from cuelight import productions, sponsorship
from cuelight.db import MIGRATIONS, SCHEMA_VERSION, connect, current_version
from cuelight.errors import ConflictError, NotFoundError, StateError, ValidationError
from tests.conftest import ACTOR

APPROVER = "Finance Lead"


@pytest.fixture
def house(conn: sqlite3.Connection) -> sqlite3.Connection:
    productions.add_production(conn, ACTOR, code="hamlet", title="Hamlet", runtime_minutes=120)
    sponsorship.add_sponsor(
        conn,
        ACTOR,
        code="acme",
        name="Acme Ltd",
        sector="banking",
        contact_name="Jo Bloggs",
        contact_email="jo@acme.example",
    )
    sponsorship.add_sponsor(conn, ACTOR, code="beta", name="Beta plc", sector="retail")
    sponsorship.add_sponsor(conn, ACTOR, code="gamma", name="Gamma LLP", sector="banking")
    sponsorship.add_package(
        conn,
        ACTOR,
        code="title",
        name="Title Sponsor",
        tier="title",
        headline_value_cents=10_000_000,
        max_available=1,
        production_code="HAMLET",
    )
    sponsorship.add_package_benefit(
        conn,
        ACTOR,
        "TITLE",
        kind="naming_rights",
        description="Season naming rights",
        quantity=1,
        unit_value_cents=2_000_000,
    )
    sponsorship.add_package_benefit(
        conn,
        ACTOR,
        "TITLE",
        kind="tickets",
        description="Opening-night tickets",
        quantity=100,
        unit_value_cents=10_000,
    )
    sponsorship.set_package_status(conn, ACTOR, "TITLE", "on_sale")
    sponsorship.add_package(
        conn,
        ACTOR,
        code="partner",
        name="Season Partner",
        tier="partner",
        headline_value_cents=2_000_000,
        max_available=3,
    )
    sponsorship.add_package_benefit(
        conn,
        ACTOR,
        "PARTNER",
        kind="logo_placement",
        description="Programme logo",
        quantity=1,
        unit_value_cents=500_000,
    )
    sponsorship.add_package_benefit(
        conn,
        ACTOR,
        "PARTNER",
        kind="tickets",
        description="Guest tickets",
        quantity=20,
        unit_value_cents=10_000,
    )
    sponsorship.set_package_status(conn, ACTOR, "PARTNER", "on_sale")
    return conn


def agree(conn: sqlite3.Connection, code: str = "A1", **overrides: object) -> dict:
    values: dict[str, object] = {
        "code": code,
        "sponsor_code": "ACME",
        "package_code": "TITLE",
        "term_start": "2027-01-01",
        "term_end": "2027-12-31",
        "cash_cents": 6_000_000,
        "in_kind_cents": 1_000_000,
    }
    values.update(overrides)
    return sponsorship.create_agreement(conn, ACTOR, **values)  # type: ignore[arg-type]


def signed(conn: sqlite3.Connection, code: str = "A1") -> dict:
    sponsorship.propose_agreement(conn, ACTOR, code, on="2026-11-01")
    return sponsorship.sign_agreement(conn, ACTOR, code, signed_on="2026-11-15")


def active(conn: sqlite3.Connection, code: str = "A1") -> dict:
    signed(conn, code)
    sponsorship.generate_instalments(
        conn, ACTOR, code, count=4, first_due_on="2027-01-01", interval_days=90
    )
    return sponsorship.activate_agreement(conn, ACTOR, code, on="2026-12-15")


def benefit_id(conn: sqlite3.Connection, code: str, kind: str) -> int:
    rows = sponsorship.list_benefits(conn, code)
    return int(next(r["id"] for r in rows if r["kind"] == kind))


def test_sponsor_lifecycle(house: sqlite3.Connection) -> None:
    with pytest.raises(ConflictError):
        sponsorship.add_sponsor(house, ACTOR, code="acme", name="Duplicate")
    with pytest.raises(ValidationError):
        sponsorship.add_sponsor(
            house, ACTOR, code="bad", name="Bad Email", contact_email="not-an-email"
        )
    with pytest.raises(NotFoundError):
        sponsorship.get_sponsor(house, "NOPE")
    assert sponsorship.get_sponsor(house, "ACME")["status"] == "prospect"
    # Blocking needs a reason; a blocked sponsor re-enters only as prospect.
    with pytest.raises(ValidationError):
        sponsorship.set_sponsor_status(house, ACTOR, "GAMMA", "blocked")
    sponsorship.set_sponsor_status(house, ACTOR, "GAMMA", "blocked", reason="sanctions hit")
    with pytest.raises(StateError):
        sponsorship.set_sponsor_status(house, ACTOR, "GAMMA", "active")
    with pytest.raises(StateError):
        agree(house, "GX", sponsor_code="GAMMA")
    sponsorship.set_sponsor_status(house, ACTOR, "GAMMA", "prospect")
    assert sponsorship.get_sponsor(house, "GAMMA")["status"] == "prospect"
    # Contact replacement and sector filtering.
    updated = sponsorship.update_sponsor_contact(
        house, ACTOR, "ACME", contact_name="New Person", contact_email="new@acme.example"
    )
    assert updated["contact_name"] == "New Person"
    assert updated["contact_email"] == "new@acme.example"
    assert [s["code"] for s in sponsorship.list_sponsors(house, sector="bank")] == [
        "ACME",
        "GAMMA",
    ]
    # A sponsor holding a signed agreement cannot lapse or be blocked.
    agree(house)
    signed(house)
    assert sponsorship.get_sponsor(house, "ACME")["status"] == "active"  # promoted on signing
    with pytest.raises(StateError):
        sponsorship.set_sponsor_status(house, ACTOR, "ACME", "lapsed")
    with pytest.raises(StateError):
        sponsorship.set_sponsor_status(house, ACTOR, "ACME", "blocked", reason="x")
    with pytest.raises(StateError):
        sponsorship.set_sponsor_status(house, ACTOR, "ACME", "active")  # no change


def test_package_template_and_rollup(house: sqlite3.Connection) -> None:
    title = sponsorship.get_package(house, "TITLE")
    assert title["benefit_value_cents"] == 3_000_000
    assert title["benefit_value_bp"] == 3000  # 30% of the $100k headline
    assert title["production_code"] == "HAMLET"
    assert title["slots_available"] == 1
    # On-sale template and headline are frozen until withdrawn.
    with pytest.raises(StateError):
        sponsorship.add_package_benefit(
            house, ACTOR, "TITLE", kind="other", description="Extra", unit_value_cents=1
        )
    with pytest.raises(StateError):
        sponsorship.set_package_headline(house, ACTOR, "TITLE", 11_000_000)
    sponsorship.set_package_status(house, ACTOR, "TITLE", "withdrawn")
    with pytest.raises(StateError):
        sponsorship.set_package_status(house, ACTOR, "TITLE", "draft")
    with pytest.raises(ConflictError):
        sponsorship.add_package_benefit(
            house,
            ACTOR,
            "TITLE",
            kind="naming_rights",
            description="Season naming rights",
            unit_value_cents=1,
        )
    extra = sponsorship.add_package_benefit(
        house,
        ACTOR,
        "TITLE",
        kind="activation",
        description="Foyer stand",
        quantity=2,
        unit_value_cents=50_000,
    )
    assert extra["benefit_value_cents"] == 3_100_000
    sponsorship.remove_package_benefit(house, ACTOR, "TITLE", int(extra["benefit_id"]))
    assert sponsorship.get_package(house, "TITLE")["benefit_value_cents"] == 3_000_000
    sponsorship.set_package_headline(house, ACTOR, "TITLE", 12_000_000)
    sponsorship.set_package_status(house, ACTOR, "TITLE", "on_sale")
    # A package with no promised benefits cannot go on sale.
    sponsorship.add_package(
        house, ACTOR, code="bare", name="Bare", tier="supporter", headline_value_cents=100_000
    )
    with pytest.raises(StateError):
        sponsorship.set_package_status(house, ACTOR, "BARE", "on_sale")
    with pytest.raises(NotFoundError):
        sponsorship.add_package(
            house,
            ACTOR,
            code="ghost",
            name="Ghost",
            headline_value_cents=100_000,
            production_code="NOPE",
        )
    assert [p["code"] for p in sponsorship.list_packages(house, tier="partner")] == ["PARTNER"]


def test_agreement_value_floor_and_validation(house: sqlite3.Connection) -> None:
    # Headline $100k: the 50% floor is $50k exactly, one cent under fails.
    assert sponsorship.headline_floor_cents(10_000_000) == 5_000_000
    assert sponsorship.headline_floor_cents(101) == 51  # odd headline rounds up
    with pytest.raises(ValidationError):
        agree(house, "LOW", cash_cents=4_999_999, in_kind_cents=0)
    at_floor = agree(house, "FLOOR", cash_cents=4_000_000, in_kind_cents=1_000_000)
    assert at_floor["total_cents"] == 5_000_000
    assert at_floor["discount_bp"] == 5000
    with pytest.raises(ValidationError):
        agree(house, "ZERO", cash_cents=0, in_kind_cents=0)
    with pytest.raises(ValidationError):
        agree(house, "TERM", term_start="2027-12-31", term_end="2027-01-01")
    with pytest.raises(ConflictError):
        agree(house, "FLOOR")
    # Draft package cannot be sold.
    sponsorship.add_package(
        house, ACTOR, code="drafty", name="Drafty", headline_value_cents=100_000
    )
    with pytest.raises(StateError):
        agree(house, "DP", package_code="DRAFTY", cash_cents=100_000, in_kind_cents=0)
    # Renegotiation respects the floor and the scheduled instalments.
    agree(house, "A1")
    sponsorship.generate_instalments(
        house, ACTOR, "A1", count=2, first_due_on="2027-01-01", interval_days=180
    )
    with pytest.raises(ConflictError):
        sponsorship.set_agreement_value(
            house, ACTOR, "A1", cash_cents=5_000_000, in_kind_cents=1_000_000
        )
    renegotiated = sponsorship.set_agreement_value(
        house, ACTOR, "A1", cash_cents=6_500_000, in_kind_cents=500_000
    )
    assert renegotiated["total_cents"] == 7_000_000
    assert renegotiated["schedule_shortfall_cents"] == 500_000


def test_signing_snapshot_and_exclusivity(house: sqlite3.Connection) -> None:
    agree(house, "A1")
    agree(house, "A2", sponsor_code="BETA")  # same title package, overlapping term
    with pytest.raises(StateError):
        sponsorship.sign_agreement(house, ACTOR, "A1", signed_on="2026-11-15")  # not proposed
    sponsorship.propose_agreement(house, ACTOR, "A1", on="2026-11-01")
    with pytest.raises(ValidationError):
        sponsorship.sign_agreement(house, ACTOR, "A1", signed_on="2026-10-01")  # before proposal
    with pytest.raises(ValidationError):
        sponsorship.sign_agreement(house, ACTOR, "A1", signed_on="2028-01-01")  # after term
    view = sponsorship.sign_agreement(house, ACTOR, "A1", signed_on="2026-11-15")
    assert view["status"] == "signed"
    assert view["benefits_snapshotted"] == 2
    assert view["benefits_promised_value_cents"] == 3_000_000
    assert all(b["due_on"] == "2027-12-31" for b in view["benefits"])
    # The single title slot is taken for overlapping terms...
    sponsorship.propose_agreement(house, ACTOR, "A2", on="2026-11-02")
    with pytest.raises(ConflictError):
        sponsorship.sign_agreement(house, ACTOR, "A2", signed_on="2026-11-16")
    # ...but a non-overlapping successor term signs fine.
    agree(
        house,
        "A3",
        sponsor_code="BETA",
        term_start="2028-01-01",
        term_end="2028-12-31",
    )
    sponsorship.propose_agreement(house, ACTOR, "A3", on="2026-11-02")
    assert sponsorship.sign_agreement(house, ACTOR, "A3", signed_on="2026-11-16")["status"] == (
        "signed"
    )
    # Partner cap of 3: three overlapping sign, the fourth is refused.
    for index, sponsor in enumerate(("ACME", "BETA", "GAMMA"), start=1):
        agree(
            house,
            f"P{index}",
            sponsor_code=sponsor,
            package_code="PARTNER",
            cash_cents=1_500_000,
            in_kind_cents=0,
        )
        signed(house, f"P{index}")
    sponsorship.add_sponsor(house, ACTOR, code="delta", name="Delta Inc")
    agree(
        house,
        "P4",
        sponsor_code="DELTA",
        package_code="PARTNER",
        cash_cents=1_500_000,
        in_kind_cents=0,
    )
    sponsorship.propose_agreement(house, ACTOR, "P4", on="2026-11-01")
    with pytest.raises(ConflictError):
        sponsorship.sign_agreement(house, ACTOR, "P4", signed_on="2026-11-15")
    # Inventory cap cannot drop below holders.
    with pytest.raises(ConflictError):
        sponsorship.set_package_inventory(house, ACTOR, "PARTNER", 2)
    assert sponsorship.set_package_inventory(house, ACTOR, "PARTNER", 4)["slots_available"] == 1


def test_activation_requires_exact_schedule(house: sqlite3.Connection) -> None:
    agree(house)
    signed(house)
    with pytest.raises(StateError):
        sponsorship.activate_agreement(house, ACTOR, "A1", on="2026-12-15")  # no schedule
    sponsorship.add_instalment(
        house, ACTOR, "A1", seq=1, due_on="2027-01-01", amount_cents=3_000_000
    )
    with pytest.raises(StateError):
        sponsorship.activate_agreement(house, ACTOR, "A1", on="2026-12-15")  # half scheduled
    with pytest.raises(ConflictError):
        sponsorship.add_instalment(
            house, ACTOR, "A1", seq=2, due_on="2027-07-01", amount_cents=3_000_001
        )
    with pytest.raises(ConflictError):
        sponsorship.add_instalment(house, ACTOR, "A1", seq=1, due_on="2027-07-01", amount_cents=1)
    with pytest.raises(ValidationError):
        sponsorship.add_instalment(
            house, ACTOR, "A1", seq=2, due_on="2026-01-01", amount_cents=1
        )  # more than 90 days before the term
    sponsorship.add_instalment(
        house, ACTOR, "A1", seq=2, due_on="2027-07-01", amount_cents=3_000_000
    )
    with pytest.raises(ValidationError):
        sponsorship.activate_agreement(house, ACTOR, "A1", on="2026-09-01")  # too early
    with pytest.raises(ValidationError):
        sponsorship.activate_agreement(house, ACTOR, "A1", on="2028-01-01")  # term passed
    view = sponsorship.activate_agreement(house, ACTOR, "A1", on="2026-12-15")
    assert view["status"] == "active"
    assert view["schedule_shortfall_cents"] == 0
    # Schedule and value lock at activation.
    with pytest.raises(StateError):
        sponsorship.remove_instalment(house, ACTOR, "A1", 1)
    with pytest.raises(StateError):
        sponsorship.set_agreement_value(
            house, ACTOR, "A1", cash_cents=6_000_000, in_kind_cents=1_000_000
        )
    # An all-in-kind agreement activates with no schedule at all.
    agree(
        house,
        "K1",
        sponsor_code="BETA",
        package_code="PARTNER",
        cash_cents=0,
        in_kind_cents=1_500_000,
    )
    signed(house, "K1")
    with pytest.raises(StateError):
        sponsorship.generate_instalments(house, ACTOR, "K1", count=2, first_due_on="2027-01-01")
    assert sponsorship.activate_agreement(house, ACTOR, "K1", on="2027-01-05")["status"] == (
        "active"
    )


def test_instalment_split_arithmetic() -> None:
    assert sponsorship.split_instalments(100_001, 3) == [33_333, 33_333, 33_335]
    assert sponsorship.split_instalments(6_000_000, 4) == [1_500_000] * 4
    assert sponsorship.split_instalments(5, 5) == [1, 1, 1, 1, 1]
    assert sum(sponsorship.split_instalments(999_983, 7)) == 999_983
    with pytest.raises(ValidationError):
        sponsorship.split_instalments(3, 4)  # an instalment would be zero cents
    with pytest.raises(ValidationError):
        sponsorship.split_instalments(0, 1)


def test_generate_instalments_replace_rules(house: sqlite3.Connection) -> None:
    agree(house, cash_cents=6_000_001, in_kind_cents=1_000_000)
    view = sponsorship.generate_instalments(
        house, ACTOR, "A1", count=3, first_due_on="2027-01-01", interval_days=120
    )
    amounts = [i["amount_cents"] for i in view["instalments"]]
    assert amounts == [2_000_000, 2_000_000, 2_000_001]  # remainder to the last
    assert [i["due_on"] for i in view["instalments"]] == [
        "2027-01-01",
        "2027-05-01",
        "2027-08-29",
    ]
    with pytest.raises(ConflictError):
        sponsorship.generate_instalments(house, ACTOR, "A1", count=2, first_due_on="2027-01-01")
    replaced = sponsorship.generate_instalments(
        house,
        ACTOR,
        "A1",
        count=2,
        first_due_on="2027-02-01",
        interval_days=180,
        replace=True,
    )
    assert [i["amount_cents"] for i in replaced["instalments"]] == [3_000_000, 3_000_001]
    with pytest.raises(ValidationError):
        sponsorship.generate_instalments(
            house,
            ACTOR,
            "A1",
            count=12,
            first_due_on="2027-01-01",
            interval_days=60,
            replace=True,
        )  # runs past the instalment window


def test_fifo_allocation_and_overdue_states(house: sqlite3.Connection) -> None:
    agree(house)
    active(house)  # four instalments of $15k due Jan/Apr/Jun/Sep-ish
    dues = [i["due_on"] for i in sponsorship.list_instalments(house, "A1", as_of="2027-01-01")]
    assert dues == ["2027-01-01", "2027-04-01", "2027-06-30", "2027-09-28"]
    sponsorship.record_payment(
        house, ACTOR, "A1", amount_cents=2_000_000, paid_on="2027-01-02", reference="PAY-1"
    )
    rows = sponsorship.list_instalments(house, "A1", as_of="2027-04-15")
    # FIFO: instalment 1 paid in full, instalment 2 part-paid but overdue.
    assert [r["state"] for r in rows] == ["paid", "overdue", "unpaid", "unpaid"]
    assert rows[1]["allocated_cents"] == 500_000
    assert rows[1]["outstanding_cents"] == 1_000_000
    assert rows[1]["days_overdue"] == 14
    rows = sponsorship.list_instalments(house, "A1", as_of="2027-03-01")
    assert [r["state"] for r in rows] == ["paid", "part_paid", "unpaid", "unpaid"]
    overdue = sponsorship.overdue_instalments_report(house, on="2027-07-15")
    assert overdue["overdue_count"] == 2
    assert overdue["overdue_cents"] == 1_000_000 + 1_500_000
    assert [r["seq"] for r in overdue["rows"]] == [2, 3]
    # Paying the rest clears every state.
    sponsorship.record_payment(
        house, ACTOR, "A1", amount_cents=4_000_000, paid_on="2027-07-16", reference="PAY-2"
    )
    rows = sponsorship.list_instalments(house, "A1", as_of="2027-12-31")
    assert [r["state"] for r in rows] == ["paid"] * 4
    assert sponsorship.overdue_instalments_report(house, on="2027-12-31")["overdue_count"] == 0


def test_payment_and_refund_rules(house: sqlite3.Connection) -> None:
    agree(house)
    with pytest.raises(StateError):
        sponsorship.record_payment(
            house, ACTOR, "A1", amount_cents=1, paid_on="2027-01-01", reference="EARLY"
        )  # draft takes no money
    active(house)
    with pytest.raises(ValidationError):
        sponsorship.record_payment(
            house, ACTOR, "A1", amount_cents=1, paid_on="2026-11-01", reference="EARLY"
        )  # before signing
    sponsorship.record_payment(
        house, ACTOR, "A1", amount_cents=5_000_000, paid_on="2027-01-02", reference="PAY-1"
    )
    with pytest.raises(ConflictError):
        sponsorship.record_payment(
            house,
            ACTOR,
            "A1",
            amount_cents=1_000_001,
            paid_on="2027-01-03",
            reference="PAY-2",
        )  # overpays the $60k cash
    with pytest.raises(ConflictError):
        sponsorship.record_payment(
            house, ACTOR, "A1", amount_cents=1, paid_on="2027-01-03", reference="PAY-1"
        )  # duplicate reference
    # Refunds: reason + approver who is neither creator nor recorder.
    with pytest.raises(ValidationError):
        sponsorship.record_payment(
            house,
            ACTOR,
            "A1",
            kind="refund",
            amount_cents=100,
            paid_on="2027-02-01",
            reference="REF-1",
            approved_by=APPROVER,
        )
    with pytest.raises(StateError):
        sponsorship.record_payment(
            house,
            ACTOR,
            "A1",
            kind="refund",
            amount_cents=100,
            paid_on="2027-02-01",
            reference="REF-1",
            approved_by=ACTOR,
            reason="overbilled",
        )
    with pytest.raises(ConflictError):
        sponsorship.record_payment(
            house,
            ACTOR,
            "A1",
            kind="refund",
            amount_cents=5_000_001,
            paid_on="2027-02-01",
            reference="REF-1",
            approved_by=APPROVER,
            reason="overbilled",
        )
    view = sponsorship.record_payment(
        house,
        ACTOR,
        "A1",
        kind="refund",
        amount_cents=500_000,
        paid_on="2027-02-01",
        reference="REF-1",
        approved_by=APPROVER,
        reason="activation stand cancelled",
    )
    assert view["net_paid_cents"] == 4_500_000
    assert view["outstanding_cash_cents"] == 1_500_000
    assert len(sponsorship.list_payments(house, "A1", kind="refund")) == 1


def test_benefit_delivery_partial_and_term_rules(house: sqlite3.Connection) -> None:
    agree(house)
    active(house)
    tickets = benefit_id(house, "A1", "tickets")
    naming = benefit_id(house, "A1", "naming_rights")
    # Must schedule before delivering; dates must sit inside the term.
    with pytest.raises(StateError):
        sponsorship.deliver_benefit(house, ACTOR, "A1", tickets, delivered_on="2027-02-01")
    with pytest.raises(ValidationError):
        sponsorship.schedule_benefit(house, ACTOR, "A1", tickets, scheduled_on="2026-12-31")
    with pytest.raises(ValidationError):
        sponsorship.schedule_benefit(
            house, ACTOR, "A1", tickets, scheduled_on="2027-06-01", due_on="2027-05-01"
        )
    sponsorship.schedule_benefit(
        house, ACTOR, "A1", tickets, scheduled_on="2027-03-01", due_on="2027-03-31"
    )
    with pytest.raises(ValidationError):
        sponsorship.deliver_benefit(
            house, ACTOR, "A1", tickets, delivered_on="2028-01-05", quantity=10
        )  # outside the term
    with pytest.raises(ValidationError):
        sponsorship.deliver_benefit(
            house, ACTOR, "A1", tickets, delivered_on="2027-03-01", quantity=101
        )
    partial = sponsorship.deliver_benefit(
        house, ACTOR, "A1", tickets, delivered_on="2027-03-01", quantity=40
    )
    assert partial["benefit_complete"] is False
    assert partial["benefits_delivered_value_cents"] == 400_000
    rows = {r["id"]: r for r in sponsorship.list_benefits(house, "A1")}
    assert rows[tickets]["status"] == "scheduled"
    assert rows[tickets]["remaining_quantity"] == 60
    done = sponsorship.deliver_benefit(house, ACTOR, "A1", tickets, delivered_on="2027-03-15")
    assert done["benefit_complete"] is True
    assert done["benefits_delivered_value_cents"] == 1_000_000
    # Naming rights: waive with a reason; delivered benefits cannot waive.
    with pytest.raises(StateError):
        sponsorship.waive_benefit(house, ACTOR, "A1", tickets, on="2027-04-01", reason="x")
    waived = sponsorship.waive_benefit(
        house, ACTOR, "A1", naming, on="2027-04-01", reason="sponsor rebranded"
    )
    assert waived["benefits_waived_value_cents"] == 2_000_000
    assert waived["benefits_promised_value_cents"] == 1_000_000  # waived leaves the promise
    assert waived["fulfilment_bp"] == 10_000


def test_benefit_missed_overdue_and_adhoc(house: sqlite3.Connection) -> None:
    agree(house)
    active(house)
    adhoc = sponsorship.add_benefit(
        house,
        ACTOR,
        "A1",
        kind="advertising",
        description="Programme advert",
        quantity=2,
        unit_value_cents=100_000,
        due_on="2027-02-28",
    )
    advert = int(adhoc["benefit_id"])
    with pytest.raises(ValidationError):
        sponsorship.add_benefit(
            house, ACTOR, "A1", kind="other", description="Late", due_on="2028-02-01"
        )
    # Not missed before the due date passes.
    with pytest.raises(StateError):
        sponsorship.mark_benefit_missed(house, ACTOR, "A1", advert, on="2027-02-28")
    report = sponsorship.benefits_due_report(house, on="2027-03-10", within_days=30)
    assert report["overdue_count"] == 1
    assert report["overdue"][0]["benefit_id"] == advert
    assert report["overdue"][0]["days_overdue"] == 10
    assert report["overdue_value_cents"] == 200_000
    missed = sponsorship.mark_benefit_missed(house, ACTOR, "A1", advert, on="2027-03-10")
    assert missed["benefits_missed_value_cents"] == 200_000
    # Removing an untouched promised benefit works; a missed one stays.
    extra = sponsorship.add_benefit(
        house,
        ACTOR,
        "A1",
        kind="hospitality",
        description="Suite night",
        quantity=1,
        unit_value_cents=50_000,
        due_on="2027-06-01",
    )
    sponsorship.remove_benefit(house, ACTOR, "A1", int(extra["benefit_id"]))
    with pytest.raises(StateError):
        sponsorship.remove_benefit(house, ACTOR, "A1", advert)
    due_soon = sponsorship.benefits_due_report(house, on="2027-12-01", within_days=31)
    assert due_soon["due_soon_count"] == 2  # the two snapshotted benefits, due term end


def test_decline_terminate_complete(house: sqlite3.Connection) -> None:
    agree(
        house,
        "D1",
        sponsor_code="BETA",
        package_code="PARTNER",
        cash_cents=1_500_000,
        in_kind_cents=0,
    )
    sponsorship.propose_agreement(house, ACTOR, "D1", on="2026-11-01")
    declined = sponsorship.decline_agreement(
        house, ACTOR, "D1", on="2026-11-20", reason="budget frozen"
    )
    assert declined["status"] == "declined"
    with pytest.raises(StateError):
        sponsorship.record_payment(
            house, ACTOR, "D1", amount_cents=1, paid_on="2027-01-01", reference="X"
        )
    # Termination: due benefits missed, future benefits waived, cash settles.
    agree(house, "A1")
    active(house)
    sponsorship.add_benefit(
        house,
        ACTOR,
        "A1",
        kind="advertising",
        description="Spring advert",
        quantity=1,
        unit_value_cents=100_000,
        due_on="2027-03-31",
    )
    sponsorship.record_payment(
        house, ACTOR, "A1", amount_cents=1_500_000, paid_on="2027-01-02", reference="PAY-1"
    )
    with pytest.raises(ValidationError):
        sponsorship.terminate_agreement(house, ACTOR, "A1", on="2028-01-15", reason="outside term")
    terminated = sponsorship.terminate_agreement(
        house, ACTOR, "A1", on="2027-06-30", reason="sponsor acquired"
    )
    assert terminated["benefits_missed"] == 1  # the spring advert was already due
    assert terminated["benefits_waived"] == 2  # naming + tickets due at term end
    settled = sponsorship.record_payment(
        house, ACTOR, "A1", amount_cents=500_000, paid_on="2027-07-15", reference="SETTLE"
    )
    assert settled["net_paid_cents"] == 2_000_000
    # Completion only after term end; open benefits fall to missed.
    agree(
        house,
        "C1",
        sponsor_code="GAMMA",
        package_code="PARTNER",
        cash_cents=1_500_000,
        in_kind_cents=0,
    )
    signed(house, "C1")
    sponsorship.generate_instalments(house, ACTOR, "C1", count=1, first_due_on="2027-01-01")
    sponsorship.activate_agreement(house, ACTOR, "C1", on="2027-01-01")
    with pytest.raises(StateError):
        sponsorship.complete_agreement(house, ACTOR, "C1", on="2027-12-31")
    completed = sponsorship.complete_agreement(house, ACTOR, "C1", on="2028-01-05")
    assert completed["status"] == "completed"
    assert completed["benefits_missed"] == 2
    assert completed["fulfilment_bp"] == 0


def test_renewal_pipeline_and_uplift(house: sqlite3.Connection) -> None:
    agree(house)
    active(house)
    with pytest.raises(StateError):
        sponsorship.renew_agreement(
            house,
            ACTOR,
            "A1",
            new_code="A2",
            term_start="2028-01-01",
            term_end="2028-12-31",
            uplift_bp=500,
        )  # not in the renewal pipeline yet
    with pytest.raises(StateError):
        sponsorship.set_renewal_status(house, ACTOR, "A1", "renewed")  # never by hand
    with pytest.raises(StateError):
        sponsorship.set_renewal_status(house, ACTOR, "A1", "offered")  # discuss first
    sponsorship.set_renewal_status(house, ACTOR, "A1", "in_discussion")
    sponsorship.set_renewal_status(house, ACTOR, "A1", "offered")
    with pytest.raises(ValidationError):
        sponsorship.renew_agreement(
            house,
            ACTOR,
            "A1",
            new_code="A2",
            term_start="2027-12-31",
            term_end="2028-12-31",
            uplift_bp=500,
        )  # overlaps the old term
    renewed = sponsorship.renew_agreement(
        house,
        ACTOR,
        "A1",
        new_code="A2",
        term_start="2028-01-01",
        term_end="2028-12-31",
        uplift_bp=500,
    )
    # 5% uplift on $60k cash and $10k in-kind, exact to the cent.
    assert renewed["cash_cents"] == 6_300_000
    assert renewed["in_kind_cents"] == 1_050_000
    assert renewed["total_cents"] == 7_350_000
    assert renewed["status"] == "draft"
    assert renewed["renewed_from_code"] == "A1"
    assert sponsorship.get_agreement(house, "A1")["renewal_status"] == "renewed"
    with pytest.raises(StateError):
        sponsorship.renew_agreement(
            house,
            ACTOR,
            "A1",
            new_code="A3",
            term_start="2029-01-01",
            term_end="2029-12-31",
        )  # never twice
    # Expiry report drops the renewed agreement but keeps unrenewed ones.
    agree(
        house,
        "E1",
        sponsor_code="BETA",
        package_code="PARTNER",
        cash_cents=1_500_000,
        in_kind_cents=0,
    )
    signed(house, "E1")
    sponsorship.generate_instalments(house, ACTOR, "E1", count=1, first_due_on="2027-01-01")
    sponsorship.activate_agreement(house, ACTOR, "E1", on="2027-01-01")
    expiry = sponsorship.expiry_report(house, on="2027-11-01", within_days=90)
    assert [r["code"] for r in expiry["rows"]] == ["E1"]
    assert expiry["rows"][0]["days_to_end"] == 60
    assert expiry["expiring_value_cents"] == 1_500_000
    # Still active past term end: negative days, still reported.
    expiry = sponsorship.expiry_report(house, on="2028-01-10", within_days=90)
    assert expiry["rows"][0]["days_to_end"] == -10


def test_reports_valuation_pipeline_digest(house: sqlite3.Connection) -> None:
    agree(house, "A1")
    active(house, "A1")
    tickets = benefit_id(house, "A1", "tickets")
    sponsorship.schedule_benefit(
        house, ACTOR, "A1", tickets, scheduled_on="2027-03-01", due_on="2027-03-31"
    )
    sponsorship.deliver_benefit(house, ACTOR, "A1", tickets, delivered_on="2027-03-01", quantity=50)
    sponsorship.record_payment(
        house, ACTOR, "A1", amount_cents=1_500_000, paid_on="2027-01-02", reference="PAY-1"
    )
    agree(
        house,
        "B1",
        sponsor_code="BETA",
        package_code="PARTNER",
        cash_cents=1_500_000,
        in_kind_cents=500_000,
    )
    sponsorship.propose_agreement(house, ACTOR, "B1", on="2026-11-01")

    valuation = sponsorship.valuation_report(house)
    row = next(r for r in valuation["rows"] if r["code"] == "A1")
    assert row["total_cents"] == 7_000_000
    assert row["discount_bp"] == 3000  # $70k against a $100k headline
    assert row["benefits_promised_value_cents"] == 3_000_000
    assert row["benefits_delivered_value_cents"] == 500_000
    assert row["fulfilment_bp"] == 1666  # 500k / 3,000k
    acme = next(r for r in valuation["by_sponsor"] if r["sponsor_code"] == "ACME")
    assert acme["outstanding_cash_cents"] == 4_500_000
    assert valuation["total_cents"] == 9_000_000

    pipeline = sponsorship.pipeline_report(house)
    assert pipeline["by_status"]["active"]["agreements"] == 1
    assert pipeline["by_status"]["proposed"]["total_cents"] == 2_000_000
    assert pipeline["by_status"]["declined"]["agreements"] == 0
    assert pipeline["pipeline_value_cents"] == 2_000_000
    assert pipeline["committed_value_cents"] == 7_000_000

    summary = sponsorship.sponsor_summary_report(house)
    acme_row = next(r for r in summary["rows"] if r["code"] == "ACME")
    assert acme_row["committed_cents"] == 7_000_000
    assert acme_row["live_agreements"] == 1
    assert summary["pipeline_cents"] == 2_000_000

    digest = sponsorship.digest(house, on="2027-04-15")
    assert digest["overdue_instalment_count"] == 1  # second instalment, unpaid
    assert digest["overdue_instalment_cents"] == 1_500_000
    assert digest["live_fulfilment_bp"] == 1666
    assert len(sponsorship.list_agreements(house, sponsor_code="acme")) == 1
    assert len(sponsorship.list_agreements(house, status="active")) == 1


def test_cli_round_trip(run: Callable[..., int], capsys: pytest.CaptureFixture[str]) -> None:
    assert run("sponsorship", "sponsor-add", "acme", "Acme Ltd", "--sector", "banking") == 0
    assert run("sponsorship", "sponsor-add", "beta", "Beta plc") == 0
    assert (
        run(
            "sponsorship",
            "package-add",
            "title",
            "Title Sponsor",
            "100000",
            "--tier",
            "title",
            "--max-available",
            "1",
        )
        == 0
    )
    assert (
        run(
            "sponsorship",
            "package-benefit-add",
            "TITLE",
            "naming_rights",
            "Season naming rights",
            "--unit-value",
            "20000",
        )
        == 0
    )
    assert (
        run(
            "sponsorship",
            "package-benefit-add",
            "TITLE",
            "tickets",
            "Opening-night tickets",
            "--quantity",
            "100",
            "--unit-value",
            "100",
        )
        == 0
    )
    assert run("sponsorship", "package-status", "TITLE", "on_sale") == 0
    assert (
        run(
            "sponsorship",
            "agreement-add",
            "A1",
            "ACME",
            "TITLE",
            "2027-01-01",
            "2027-12-31",
            "60000",
            "--in-kind",
            "10000",
        )
        == 0
    )
    out = capsys.readouterr().out
    assert "total $70000.00" in out
    assert run("sponsorship", "propose", "A1", "2026-11-01") == 0
    assert run("sponsorship", "sign", "A1", "2026-11-15") == 0
    out = capsys.readouterr().out
    assert "2 benefit(s) snapshotted" in out
    assert (
        run(
            "sponsorship",
            "instalments-generate",
            "A1",
            "4",
            "2027-01-01",
            "--interval-days",
            "90",
        )
        == 0
    )
    assert run("sponsorship", "activate", "A1", "2026-12-15") == 0
    assert run("sponsorship", "pay", "A1", "payment", "15000", "2027-01-02", "PAY-1") == 0
    assert (
        run("sponsorship", "benefit-schedule", "A1", "2", "2027-03-01", "--due-on", "2027-03-31")
        == 0
    )
    assert run("sponsorship", "benefit-deliver", "A1", "2", "2027-03-01", "--quantity", "50") == 0
    assert run("sponsorship", "agreements", "--status", "active") == 0
    assert run("sponsorship", "agreement-show", "A1", "--as-of", "2027-04-15") == 0
    assert run("sponsorship", "sponsors") == 0
    assert run("sponsorship", "sponsor-show", "ACME") == 0
    assert run("sponsorship", "packages") == 0
    assert run("sponsorship", "package-show", "TITLE") == 0
    assert run("sponsorship", "benefits", "A1") == 0
    assert run("sponsorship", "instalments", "A1", "--as-of", "2027-02-01") == 0
    assert run("sponsorship", "instalments", "A1", "--as-of", "2027-04-15") == 1  # overdue
    assert run("sponsorship", "payments", "A1") == 0
    assert run("sponsorship", "valuation") == 0
    assert run("sponsorship", "pipeline") == 0
    assert run("sponsorship", "overdue-instalments", "2027-02-01") == 0
    assert run("sponsorship", "overdue-instalments", "2027-04-15") == 1
    assert run("sponsorship", "benefits-due", "2027-03-15") == 0
    assert run("sponsorship", "expiry", "2027-11-01") == 0
    assert run("sponsorship", "sponsor-summary") == 0
    assert run("sponsorship", "digest", "2027-02-01") == 0
    assert run("sponsorship", "digest", "2027-04-15") == 1
    # JSON output carries the same numbers.
    capsys.readouterr()
    assert run("--json", "sponsorship", "valuation") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["total_cents"] == 7_000_000
    # Renewal through the CLI with a percent uplift.
    assert run("sponsorship", "renewal-status", "A1", "in_discussion") == 0
    assert run("sponsorship", "renewal-status", "A1", "offered") == 0
    assert (
        run(
            "sponsorship",
            "renew",
            "A1",
            "A2",
            "2028-01-01",
            "2028-12-31",
            "--uplift-percent",
            "5",
        )
        == 0
    )
    out = capsys.readouterr().out
    assert "total $73500.00" in out
    # Anonymous mutation is refused with exit code 2.
    assert run("sponsorship", "sponsor-add", "anon", "Anon", actor=None) == 2


def test_cli_lifecycle_commands(run: Callable[..., int]) -> None:
    assert run("sponsorship", "sponsor-add", "acme", "Acme Ltd") == 0
    assert (
        run(
            "sponsorship",
            "sponsor-contact",
            "ACME",
            "Jo Bloggs",
            "--contact-email",
            "jo@acme.example",
            "--sector",
            "banking",
        )
        == 0
    )
    assert (
        run(
            "sponsorship",
            "package-add",
            "partner",
            "Season Partner",
            "20000",
            "--max-available",
            "3",
        )
        == 0
    )
    assert (
        run(
            "sponsorship",
            "package-benefit-add",
            "PARTNER",
            "logo_placement",
            "Programme logo",
            "--unit-value",
            "5000",
        )
        == 0
    )
    assert run("sponsorship", "package-benefit-remove", "PARTNER", "1") == 0
    assert (
        run(
            "sponsorship",
            "package-benefit-add",
            "PARTNER",
            "logo_placement",
            "Programme logo",
            "--unit-value",
            "5000",
        )
        == 0
    )
    assert run("sponsorship", "package-headline", "PARTNER", "21000") == 0
    assert run("sponsorship", "package-inventory", "PARTNER", "2") == 0
    assert run("sponsorship", "package-status", "PARTNER", "on_sale") == 0
    # A1: decline path.
    assert (
        run(
            "sponsorship",
            "agreement-add",
            "A1",
            "ACME",
            "PARTNER",
            "2027-01-01",
            "2027-12-31",
            "15000",
        )
        == 0
    )
    assert run("sponsorship", "agreement-value", "A1", "16000", "--in-kind", "1000") == 0
    assert run("sponsorship", "propose", "A1", "2026-11-01") == 0
    assert run("sponsorship", "decline", "A1", "2026-11-20", "budget frozen") == 0
    # A2: manual instalments, ad-hoc benefit, waive, terminate, settle, refund.
    assert (
        run(
            "sponsorship",
            "agreement-add",
            "A2",
            "ACME",
            "PARTNER",
            "2027-01-01",
            "2027-12-31",
            "16000",
        )
        == 0
    )
    assert run("sponsorship", "instalment-add", "A2", "1", "2027-01-01", "8000") == 0
    assert run("sponsorship", "instalment-add", "A2", "2", "2027-07-01", "8000") == 0
    assert run("sponsorship", "instalment-remove", "A2", "2") == 0
    assert run("sponsorship", "instalment-add", "A2", "2", "2027-07-01", "8000") == 0
    assert run("sponsorship", "propose", "A2", "2026-11-01") == 0
    assert run("sponsorship", "sign", "A2", "2026-11-15") == 0
    assert run("sponsorship", "activate", "A2", "2026-12-15") == 0
    assert (
        run(
            "sponsorship",
            "benefit-add",
            "A2",
            "advertising",
            "Spring advert",
            "2027-03-31",
            "--unit-value",
            "1000",
        )
        == 0
    )
    assert run("sponsorship", "benefit-waive", "A2", "2", "2027-02-01", "sponsor rebranded") == 0
    assert run("sponsorship", "benefit-add", "A2", "other", "Foyer stand", "2027-02-28") == 0
    assert run("sponsorship", "benefit-remove", "A2", "3") == 0
    assert run("sponsorship", "benefit-add", "A2", "other", "Foyer stand", "2027-02-28") == 0
    assert run("sponsorship", "benefit-missed", "A2", "3", "2027-03-05") == 1
    assert run("sponsorship", "pay", "A2", "payment", "8000", "2027-01-02", "PAY-1") == 0
    assert run("sponsorship", "terminate", "A2", "2027-06-30", "sponsor acquired") == 0
    assert run("sponsorship", "pay", "A2", "payment", "1000", "2027-07-15", "SETTLE") == 0
    assert (
        run(
            "sponsorship",
            "pay",
            "A2",
            "refund",
            "500",
            "2027-07-20",
            "REF-1",
            "--approved-by",
            APPROVER,
            "--reason",
            "overpaid",
        )
        == 0
    )
    assert run("sponsorship", "sponsor-status", "ACME", "lapsed") == 0
    assert run("sponsorship", "sponsors", "--status", "lapsed") == 0
    # A3: run to completion.
    assert run("sponsorship", "sponsor-status", "ACME", "active") == 0
    assert (
        run(
            "sponsorship",
            "agreement-add",
            "A3",
            "ACME",
            "PARTNER",
            "2027-01-01",
            "2027-12-31",
            "16000",
        )
        == 0
    )
    assert run("sponsorship", "instalments-generate", "A3", "1", "2027-01-01") == 0
    assert run("sponsorship", "propose", "A3", "2026-11-01") == 0
    assert run("sponsorship", "sign", "A3", "2026-11-15") == 0
    assert run("sponsorship", "activate", "A3", "2026-12-15") == 0
    assert run("sponsorship", "pay", "A3", "payment", "16000", "2027-01-02", "PAY-3") == 0
    assert run("sponsorship", "complete", "A3", "2028-01-05") == 0


def test_migration_and_export(house: sqlite3.Connection, tmp_path: Path) -> None:
    assert SCHEMA_VERSION >= 67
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
            "sponsors",
            "sponsorship_packages",
            "sponsorship_package_benefits",
            "sponsorship_agreements",
            "sponsorship_benefits",
            "sponsorship_instalments",
            "sponsorship_agreement_payments",
        } <= tables
    finally:
        conn.close()
    from cuelight import portability

    agree(house)
    signed(house)
    target = tmp_path / "export.json"
    result = portability.export_to_file(house, ACTOR, target)
    payload = json.loads(target.read_text())
    assert result["counts"]["sponsors"] == 3
    assert payload["tables"]["sponsorship_agreements"][0]["total_cents"] == 7_000_000
    assert {
        "sponsors",
        "sponsorship_packages",
        "sponsorship_package_benefits",
        "sponsorship_agreements",
        "sponsorship_benefits",
        "sponsorship_instalments",
        "sponsorship_agreement_payments",
    } <= set(portability.EXPORT_TABLES)
